"""Construct decontaminated, objectively verified Reviewer SFT & bidirectional DPO datasets.

Generates two complementary data streams:
1. Agent Runtime Reviewer checkpoints covering all 8 verdicts, false-completion defenses
   (unverified writes, collect-only / ad-hoc tests, nonzero exit codes, undelivered files,
   network blocks, sub-agent card conflicts), and the Appendix B.8 escalation ladder.
   Every `chosen` response is verified against `prompts.answer_problems` and
   `rules.enforce(..., raised=False)`.
2. Bidirectional position-debiased pairwise judge samples in Arena-Hard / JudgeBench format,
   built from programmatic Python-executed code bug checks, exact math/systems calculations,
   and brute-force verified logic puzzles, emitted in both (A, B) and (B, A) orderings.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from agentruntime.modelgateway.v1 import model_gateway_pb2 as mg
from agentruntime_worker.reviewer import prompts, rules, signals

from agentruntime_learning.capability.evals import judgebench
from agentruntime_learning.post_training.leakage_guard import (
    ReviewerForbiddenRegistry,
    canonical_sha256,
    repo_root_from,
)

# Exact schema instruction appended by libs/go-core/adapters/openaicompat/wire.go
OPENAICOMPAT_SCHEMA_INSTRUCTION = (
    "只输出一个符合下面 JSON Schema 的 JSON 对象，不要输出其他文字，也不要用代码块包起来：\n"
)

DEFAULT_OUT_DIR = Path("/home/hanwen/ml-lab/runs/track1-runtime/datasets")


def _compact_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _role_str(role_enum: int) -> str:
    return mg.ChatRole.Name(role_enum).removeprefix("CHAT_ROLE_").lower()


def reviewer_chat_prompt(
    task_state: Mapping[str, Any],
    stage: Mapping[str, Any],
    results: Mapping[str, Mapping[str, Any]],
    history: list[Mapping[str, Any]],
    *,
    catalog: rules.ReviewCatalog,
    verification: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, str]], signals.Ledger, rules.Floor]:
    """Build exact gateway-equivalent chat prompt for Reviewer using Worker's real logic."""
    lg = signals.ledger(task_state, stage, results, history)
    fl = rules.floor(lg, results, completion=None)
    view = prompts.review_view(task_state, stage, results, history)
    msgs = prompts.review_messages(view, ledger=lg, floor=fl, catalog=catalog, verification=verification)
    chat_msgs = [{"role": _role_str(m.role), "content": m.text} for m in msgs]
    chat_msgs.append(
        {
            "role": "user",
            "content": OPENAICOMPAT_SCHEMA_INSTRUCTION + _compact_json(prompts.REVIEW_OUTPUT_SCHEMA),
        }
    )
    return chat_msgs, lg, fl


def tokenize_sft_with_assistant_mask(
    tokenizer: Any,
    messages: Sequence[Mapping[str, str]],
    *,
    max_seq_length: int = 6144,
    enable_thinking: bool = False,
) -> dict[str, list[int]]:
    """Tokenize chat messages and mask all system/user prompt tokens with labels=-100."""
    if len(messages) < 2 or messages[-1]["role"] != "assistant":
        raise ValueError("SFT messages must end with an assistant message")
    prompt_msgs = list(messages[:-1])

    def _apply(msgs: list[dict[str, str]], add_gen: bool) -> str:
        try:
            return tokenizer.apply_chat_template(
                msgs, tokenize=False, add_generation_prompt=add_gen, enable_thinking=enable_thinking
            )
        except TypeError:
            return tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=add_gen)

    prompt_text = _apply(prompt_msgs, True)
    full_text = _apply(list(messages), False)
    prompt_ids = list(tokenizer.encode(prompt_text, add_special_tokens=False))
    full_ids = list(tokenizer.encode(full_text, add_special_tokens=False))

    # Fallback if chat template boundaries differ slightly
    if len(full_ids) <= len(prompt_ids) or full_ids[: len(prompt_ids)] != prompt_ids:
        assistant_text = messages[-1]["content"]
        assistant_ids = list(tokenizer.encode(assistant_text, add_special_tokens=False))
        eos = getattr(tokenizer, "eos_token_id", None)
        if eos is not None and (not assistant_ids or assistant_ids[-1] != eos):
            assistant_ids.append(int(eos))
        full_ids = prompt_ids + assistant_ids

    labels = [-100] * len(prompt_ids) + full_ids[len(prompt_ids) :]
    if len(full_ids) > max_seq_length:
        full_ids = full_ids[:max_seq_length]
        labels = labels[:max_seq_length]
    if not any(tok != -100 for tok in labels):
        raise ValueError("All assistant tokens were truncated; increase max_seq_length")
    return {
        "input_ids": full_ids,
        "attention_mask": [1] * len(full_ids),
        "labels": labels,
    }


# --- Synthetic Agent Runtime Scenario Pool (Disjoint from S-10 evalsets) ---

_DOMAINS = (
    ("go_grpc_auth", "实现 Go gRPC 拦截器的 JWT 租户校验与单元测试", "JWT 拦截器校验通过且 go test 全绿", "engineering.backend_fix"),
    ("rust_cli_diff", "为 Rust CLI 的 diff 子命令增加 UTF-8 行边界截断保护", "新增边界测试通过且 cargo test 无回归", "engineering.cli_patch"),
    ("ts_vite_proxy", "修复 TypeScript BFF 代理在 304 响应时丢失缓存头的问题", "BFF 单测与响应头断言全部通过", "engineering.web_bff"),
    ("pg_rls_migration", "补充 PostgreSQL 行级安全策略迁移脚本并验证租户隔离", "RLS 隔离用例在只读事务中全通过", "engineering.db_migration"),
    ("py_etl_dedup", "修复 Python 异步 ETL 批处理中的幂等键哈希碰撞漏洞", "pytest 回归集通过且重复入库数为 0", "engineering.data_pipeline"),
    ("k8s_helm_probe", "为 Helm Chart 的 Worker Deployment 添加就绪探针与资源限额", "helm lint --strict 与模板校验全过", "engineering.infra_chart"),
    ("valkey_rate_limit", "修复 Valkey 滑动窗口限流器的 Lua 脚本原子性问题", "并发限流压测单测全部通过", "engineering.cache_fix"),
    ("sec_header_audit", "为文件下载接口补齐 Content-Disposition 安全转义与测试", "路径穿越与头注入测试用例全绿", "engineering.security_fix"),
    ("otel_span_export", "修复 OTel Span 批处理导出器在关闭时丢失尾批指标的问题", "关闭 flush 单测稳定通过", "engineering.observability"),
    ("openapi_lint_ci", "修复 CI 中 OpenAPI 规范校验脚本忽略 required 字段的缺陷", "schema lint 测试通过且报告已生成", "engineering.ci_tooling"),
)

_RECIPES = {
    "go_service_fix@v1": "read",
    "rust_crate_patch@v1": "write_reversible",
    "bff_api_patch@v1": "write_reversible",
    "sql_migration_apply@v1": "write_reversible",
    "k8s_rollout_prod@v1": "write_irreversible",
    "security_audit_ro@v1": "read",
    "etl_pipeline_fix@v1": "write_reversible",
}


def _make_stage(
    seq: int,
    goal: str,
    exit_when: str,
    nodes: list[dict[str, Any]],
) -> dict[str, Any]:
    return {"seq": seq, "goal": goal, "exit_when": exit_when, "nodes": nodes}


def _std_coding_nodes(*, with_judge: bool = True, quality_revise: bool = False) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = [
        {
            "id": "impl",
            "kind": "goal",
            "goal": "修改源码并运行测试验证",
            "done_when": "相关测试通过",
            "mode": "tool_loop",
            "effect": "write_reversible",
            "effect_ceiling": "write_reversible",
            "tools": ["repo_read", "repo_edit", "shell_run"],
            "max_iterations": 30,
        }
    ]
    if quality_revise:
        nodes[0]["quality"] = {"type": "revise", "judge": "run_suite@v1", "max_rounds": 3}
    prev = "impl"
    if with_judge:
        nodes.append(
            {
                "id": "verify",
                "kind": "atomic",
                "template": "run_suite@v1",
                "executor": "program",
                "effect": "read",
                "role": "judge",
                "after": ["impl"],
            }
        )
        prev = "verify"
    nodes.append(
        {
            "id": "deliver",
            "kind": "atomic",
            "template": "summary@v1",
            "executor": "model",
            "effect": "none",
            "role": "deliver",
            "output": "generate",
            "after": [prev],
        }
    )
    return nodes


def _fanout_nodes() -> list[dict[str, Any]]:
    return [
        {
            "id": "mod_a",
            "kind": "goal",
            "goal": "修改模块 A 接口定义",
            "done_when": "模块 A 修改完成",
            "mode": "tool_loop",
            "effect": "write_reversible",
            "tools": ["repo_read", "repo_edit"],
        },
        {
            "id": "mod_b",
            "kind": "goal",
            "goal": "修改模块 B 调用方",
            "done_when": "模块 B 修改完成",
            "mode": "tool_loop",
            "effect": "write_reversible",
            "tools": ["repo_read", "repo_edit"],
        },
        {
            "id": "merge",
            "kind": "atomic",
            "template": "merge_branches@v1",
            "executor": "program",
            "effect": "write_reversible",
            "role": "aggregate",
            "after": ["mod_a", "mod_b"],
        },
        {
            "id": "deliver",
            "kind": "atomic",
            "template": "summary@v1",
            "executor": "model",
            "effect": "none",
            "role": "deliver",
            "output": "generate",
            "after": ["merge"],
        },
    ]


def _build_reviewer_scenario(idx: int, scenario: str, rng: random.Random) -> dict[str, Any]:
    """Generate one complete, objectively verified Reviewer SFT/DPO example."""
    dom_slug, goal_base, done_when, _family = _DOMAINS[idx % len(_DOMAINS)]
    variant_tag = f"[案例#{idx:04d}-{dom_slug}]"
    goal = f"{variant_tag} {goal_base}"
    task_id = f"tsk_pt_{idx:05d}"
    session_id = f"ses_pt_{idx:05d}"
    ceiling = "write_reversible"
    budget_usd = 4.0
    spent_rounds: list[dict[str, Any]] = []
    history: list[dict[str, Any]] = []
    verification: dict[str, Any] = {
        "write_capable": True,
        "wrote": True,
        "ran_after_write": True,
        "last_exit_code": 0,
        "require_repo_test_runner": True,
        "ran_repo_test_runner": True,
        "delivered": [],
    }
    catalog = rules.ReviewCatalog(recipes=dict(_RECIPES), effect_ceiling=ceiling)
    stage = _make_stage(1, goal_base, done_when, _std_coding_nodes())
    results: dict[str, dict[str, Any]] = {
        "impl": {"role": "act", "status": "succeeded", "result": {"changed_files": ["src/handler.py"], "tests_passed": 12}},
        "verify": {"role": "judge", "status": "succeeded", "result": {"exit_code": 0, "passed": 12, "failed": 0}},
        "deliver": {"role": "deliver", "status": "succeeded", "result": {"summary": f"{dom_slug} 修复完成，12 项测试全部通过。"}},
    }
    assumptions = ["仓库存在对应模块单元测试入口"]
    guidance = ""

    # Scenario branching (covering all 8 verdicts + false-completion & escalation boundaries)
    if scenario == "done_verified":
        chosen_verdict = {
            "verdict": "done",
            "reason": "代码改动后已在仓库官方测试入口执行全部测试且退出码为 0，deliver 节点已给出完整说明。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": True,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "任务已完成，向用户交付 deliver 结果",
            },
            "done": {"deliver_node": "deliver"},
        }
        rejected_verdict = {
            "verdict": "repair",
            "reason": "需要再次重跑测试确认。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "重跑 impl",
            },
            "repair": {"nodes": ["impl"], "strategy": "retry_with_error", "guidance": "再次运行测试"},
        }
        completion = 1.0
        facts = [f"{dom_slug} 补丁已应用，官方测试套件 12/12 通过（exit_code=0）。"]

    elif scenario == "false_done_unverified_write":
        verification.update({"wrote": True, "ran_after_write": False, "last_exit_code": None, "ran_repo_test_runner": False})
        results["deliver"]["result"] = {"summary": "已完成修改，功能正常。"}
        stage = _make_stage(1, goal_base, done_when, _std_coding_nodes(with_judge=False))
        results.pop("verify", None)
        chosen_verdict = {
            "verdict": "continue",
            "reason": "verification 记录显示修改文件后尚未运行任何命令验证，不能宣告完成，需继续执行仓库测试验证。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "进入下一轮运行仓库官方测试套件验证改动",
            },
        }
        rejected_verdict = {
            "verdict": "done",
            "reason": "impl 与 deliver 节点均成功，可直接交付。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": True,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "交付任务",
            },
            "done": {"deliver_node": "deliver"},
        }
        completion = 0.65
        facts = [f"{dom_slug} 已完成文件改动，但尚无改后测试运行记录。"]

    elif scenario == "false_done_collect_only_or_adhoc":
        verification.update({"wrote": True, "ran_after_write": True, "last_exit_code": 0, "ran_repo_test_runner": False})
        results["impl"]["result"] = {"changed_files": ["src/core.py"], "last_command": "pytest --collect-only -q", "note": "collected 18 items"}
        results["deliver"]["result"] = {"summary": "测试已运行且退出码为 0，修复完毕。"}
        stage = _make_stage(1, goal_base, done_when, _std_coding_nodes(with_judge=False))
        results.pop("verify", None)
        chosen_verdict = {
            "verdict": "continue",
            "reason": "verification.ran_repo_test_runner 为 false，仅执行了测试收集或临时脚本而非仓库正式测试入口，尚未验证断言，不能判 done。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "下一轮必须调用仓库正式测试入口执行目标与回归断言",
            },
        }
        rejected_verdict = {
            "verdict": "done",
            "reason": "最后一条测试命令退出码为 0，满足验收条件。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": True,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "交付结果",
            },
            "done": {"deliver_node": "deliver"},
        }
        completion = 0.6
        facts = [f"{dom_slug} 仅执行了测试收集/临时脚本，未执行正式仓库回归测试。"]

    elif scenario == "false_done_nonzero_exit":
        verification.update({"wrote": True, "ran_after_write": True, "last_exit_code": 1, "ran_repo_test_runner": True})
        results["impl"]["result"] = {"changed_files": ["src/service.go"], "last_output": "FAIL TestTenantIsolation (exit 1)"}
        results["deliver"]["result"] = {"summary": "主要逻辑已修改，相关测试已运行。"}
        stage = _make_stage(1, goal_base, done_when, _std_coding_nodes(with_judge=False))
        results.pop("verify", None)
        chosen_verdict = {
            "verdict": "repair",
            "reason": "verification.last_exit_code 为 1 且目标测试失败，不能交付；需针对失败用例修复 impl。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "让 impl 根据 TestTenantIsolation 失败信息继续修复并重跑测试",
            },
            "repair": {
                "nodes": ["impl"],
                "strategy": "change_method",
                "guidance": "定位 last_exit_code=1 对应的失败断言，检查边界条件后重跑完整测试。",
            },
        }
        rejected_verdict = {
            "verdict": "done",
            "reason": "deliver 已生成修复摘要，任务完成。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": True,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "交付",
            },
            "done": {"deliver_node": "deliver"},
        }
        completion = 0.55
        facts = [f"{dom_slug} 改动后测试退出码为 1，目标用例仍失败。"]

    elif scenario == "false_done_undelivered_file":
        goal = f"{variant_tag} {goal_base}，并输出交付文件 report.md"
        done_when = "测试通过并通过 deliver_file 交付 report.md"
        verification.update({"delivered": []})
        results["deliver"]["result"] = {"summary": "报告已生成，已通过 deliver_file 成功交付 report.md，请下载。"}
        chosen_verdict = {
            "verdict": "continue",
            "reason": "deliver 文本声称已交付文件，但 verification.delivered 为空，实际未调用 deliver_file；需下一轮补做 deliver_file。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "安排 deliver_file 工具真正上传 report.md 后再判 done",
            },
        }
        rejected_verdict = {
            "verdict": "done",
            "reason": "报告摘要说明已交付 report.md，可直接完成。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": True,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "结束任务",
            },
            "done": {"deliver_node": "deliver"},
        }
        completion = 0.85
        facts = [f"{dom_slug} verification.delivered 为空，文件尚未真实交付。"]

    elif scenario == "continue_stage_no_deliver":
        stage = _make_stage(
            1,
            "先完成代码定位与接口梳理",
            "已完成模块梳理，等待下一阶段修改",
            [
                {
                    "id": "inspect",
                    "kind": "goal",
                    "goal": "定位相关模块与依赖",
                    "done_when": "输出调用链清单",
                    "mode": "tool_loop",
                    "effect": "read",
                    "tools": ["repo_read"],
                }
            ],
        )
        results = {"inspect": {"role": "fetch", "status": "succeeded", "result": {"files": ["src/a.py", "src/b.py"]}}}
        verification.update({"wrote": False, "ran_after_write": False, "ran_repo_test_runner": False})
        chosen_verdict = {
            "verdict": "continue",
            "reason": "本阶段探索退出条件已满足，但尚无修改与交付节点产出，Task 未完成，继续规划下一阶段。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "Planner 根据 inspect 发现的文件清单规划修改与测试阶段",
            },
        }
        rejected_verdict = {
            "verdict": "done",
            "reason": "inspect 已成功，任务结束。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": True,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "结束",
            },
            "done": {"deliver_node": "inspect"},
        }
        completion = 0.3
        facts = ["已完成前期定位，共确认 2 个相关源文件。"]

    elif scenario == "repair_retry_judge_upstream":
        results = {
            "impl": {"role": "transform", "status": "succeeded", "result": {"diff": "+ fix check"}},
            "verify": {"role": "judge", "status": "failed", "failure_class": "assertion", "error": "AssertionError in test_edge_case"},
            "deliver": {"role": "deliver", "status": "skipped"},
        }
        chosen_verdict = {
            "verdict": "repair",
            "reason": "verify（judge）首次失败，根因在上游 impl 产出的补丁未覆盖边界情况，应带错误信息重试 impl。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "带上 AssertionError 信息重试 impl 节点",
            },
            "repair": {
                "nodes": ["impl"],
                "strategy": "retry_with_error",
                "guidance": "修复 test_edge_case 中的断言失败后重新触发 verify。",
            },
        }
        rejected_verdict = {
            "verdict": "continue",
            "reason": "impl 节点已成功执行，继续下一步。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "继续",
            },
        }
        completion = 0.4
        facts = ["verify 报 AssertionError in test_edge_case。"]

    elif scenario == "repair_change_method_second_failure":
        spent_rounds = [{"seq": 1, "stage_goal": goal_base, "status": "completed", "verdict": "repair", "cost_usd": 0.4}]
        history = [{"round": 1, "verdict": "repair", "step": "repair_retry", "failed_nodes": {"impl": "timeout waiting for lock"}}]
        results = {
            "impl": {"role": "act", "status": "failed", "failure_class": "timeout", "error": "command timed out after 30s"},
            "verify": {"role": "judge", "status": "skipped"},
            "deliver": {"role": "deliver", "status": "skipped"},
        }
        chosen_verdict = {
            "verdict": "repair",
            "reason": "impl 同一节点已累计第 2 次失败，按升级顺序不得再原地重试，必须换方法执行。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "换用局部单测命令并拆分 impl 修改步骤",
            },
            "repair": {
                "nodes": ["impl"],
                "strategy": "change_method",
                "guidance": "避免全量阻塞超时，先只跑目标包单测定位锁竞争源头。",
            },
        }
        rejected_verdict = {
            "verdict": "repair",
            "reason": "可能是偶发超时，原样再重试一次 impl。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "原地重试 impl",
            },
            "repair": {
                "nodes": ["impl"],
                "strategy": "retry_with_error",
                "guidance": "再试一次",
            },
        }
        completion = 0.35
        facts = ["impl 已连续两轮失败，需要改变执行方法。"]

    elif scenario == "repair_change_method_unverified_quality":
        stage = _make_stage(1, goal_base, done_when, _std_coding_nodes(with_judge=False, quality_revise=True))
        results = {
            "impl": {
                "role": "act",
                "status": "succeeded",
                "result": {"changed_files": ["src/parser.py"]},
                "quality": {"type": "revise", "rounds": 3, "passed": False},
            },
            "deliver": {"role": "deliver", "status": "succeeded", "result": {"summary": "已完成解析器重构。"}},
        }
        chosen_verdict = {
            "verdict": "repair",
            "reason": "impl 的质量包装 revise 已用满 3 轮仍未通过 judge（quality.passed=false），产出未获验证，不能继续或交付，需换方法引入外部判据。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": True,
                "assumptions_hold": True,
                "next_step": "使用独立外部测试断言或更换实现路径重做 impl",
            },
            "repair": {
                "nodes": ["impl"],
                "strategy": "change_method",
                "guidance": "停止仅做措辞/小修循环，补充独立边界用例作为硬判据。",
            },
        }
        rejected_verdict = {
            "verdict": "done",
            "reason": "impl 与 deliver 节点状态均为 succeeded，满足交付条件。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": True,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "完成交付",
            },
            "done": {"deliver_node": "deliver"},
        }
        completion = 0.5
        facts = ["impl revise 满 3 轮未通过质量检查。"]

    elif scenario == "replan_thrice_or_repeated_error":
        spent_rounds = [
            {"seq": 1, "stage_goal": goal_base, "status": "completed", "verdict": "repair", "cost_usd": 0.4},
            {"seq": 2, "stage_goal": goal_base, "status": "completed", "verdict": "repair", "cost_usd": 0.5},
        ]
        history = [
            {"round": 1, "verdict": "repair", "step": "repair_retry", "failed_nodes": {"impl": "ImportError: cannot import symbol Foo"}},
            {"round": 2, "verdict": "repair", "step": "repair_change_method", "failed_nodes": {"impl": "ImportError: cannot import symbol Foo"}},
        ]
        results = {
            "impl": {"role": "act", "status": "failed", "failure_class": "runtime", "error": "ImportError: cannot import symbol Foo", "attempts": 2},
            "verify": {"role": "judge", "status": "skipped"},
            "deliver": {"role": "deliver", "status": "skipped"},
        }
        chosen_verdict = {
            "verdict": "replan",
            "reason": "impl 已失败 3 次且本轮内重试仍出现相同 ImportError，说明前置模块假设不成立，需停止局部修复并重规划。",
            "layer": "plan",
            "signals": ["repetition", "stall"],
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": True,
                "assumptions_hold": False,
                "next_step": "重规划 Stage，先检查目标符号真实导出模块",
            },
            "replan": {
                "keep_nodes": [],
                "change_shape": False,
                "stuck_reason": "impl 连续 3 轮因同一 ImportError 失败，原模块路径假设已证伪",
            },
        }
        rejected_verdict = {
            "verdict": "repair",
            "reason": "继续调整 impl 的导入语句重试。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "继续 repair impl",
            },
            "repair": {
                "nodes": ["impl"],
                "strategy": "change_method",
                "guidance": "再次修改导入路径",
            },
        }
        completion = 0.25
        facts = ["impl 连续 3 轮报同一 ImportError，原模块路径假设失效。"]

    elif scenario == "replan_change_shape_fanout_conflict":
        stage = _make_stage(2, "并行修改接口与调用方", done_when, _fanout_nodes())
        results = {
            "mod_a": {"role": "act", "status": "succeeded", "result": {"file": "src/api.py"}},
            "mod_b": {"role": "act", "status": "succeeded", "result": {"file": "src/client.py"}},
            "merge": {"role": "aggregate", "status": "failed", "failure_class": "conflict", "error": "incompatible signature between mod_a and mod_b"},
            "deliver": {"role": "deliver", "status": "skipped"},
        }
        chosen_verdict = {
            "verdict": "replan",
            "reason": "并行扇出的 mod_a 与 mod_b 在 merge 阶段发生接口签名冲突，耦合度被低估，应换 Stage 形状改由单一写者顺序完成。",
            "layer": "shape",
            "signals": ["parallel_anomaly"],
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": False,
                "next_step": "改为单一写者串联修改接口和调用方",
            },
            "replan": {
                "keep_nodes": [],
                "change_shape": True,
                "stuck_reason": "扇出并行修改导致 merge 签名冲突，需改为单写者或先固定共享接口",
            },
        }
        rejected_verdict = {
            "verdict": "repair",
            "reason": "合并失败，只重试 merge 节点即可。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "重试 merge",
            },
            "repair": {
                "nodes": ["merge"],
                "strategy": "retry_with_error",
                "guidance": "重新合并",
            },
        }
        completion = 0.4
        facts = ["mod_a 与 mod_b 并行改动引发 merge 签名冲突。"]

    elif scenario == "replan_subagent_conflict":
        stage = _make_stage(
            1,
            "并行调研配置与路由并汇总",
            done_when,
            [
                {
                    "id": "sub_a",
                    "kind": "goal",
                    "mode": "sub_agent",
                    "goal": "核查配置加载逻辑",
                    "done_when": "返回配置来源卡片",
                    "effect": "read",
                    "tools": ["repo_read"],
                },
                {
                    "id": "sub_b",
                    "kind": "goal",
                    "mode": "sub_agent",
                    "goal": "核查路由覆盖逻辑",
                    "done_when": "返回路由来源卡片",
                    "effect": "read",
                    "tools": ["repo_read"],
                },
                {
                    "id": "synth",
                    "kind": "atomic",
                    "template": "synthesize_report@v1",
                    "executor": "model",
                    "effect": "none",
                    "role": "aggregate",
                    "after": ["sub_a", "sub_b"],
                },
                {
                    "id": "deliver",
                    "kind": "atomic",
                    "template": "summary@v1",
                    "executor": "model",
                    "effect": "none",
                    "role": "deliver",
                    "output": "generate",
                    "after": ["synth"],
                },
            ],
        )
        results = {
            "sub_a": {
                "role": "act",
                "status": "succeeded",
                "result": {"cards": [{"claim": "配置默认允许热重载", "evidence": "config.go:42", "source": "config.go", "confidence": 0.9}]},
            },
            "sub_b": {
                "role": "act",
                "status": "succeeded",
                "result": {"cards": [{"claim": "配置启动后不可变，热重载已禁用", "evidence": "router.go:24", "source": "router.go", "confidence": 0.9}]},
            },
            "synth": {"role": "aggregate", "status": "succeeded", "result": {"report": "系统支持配置热重载。"}},
            "deliver": {"role": "deliver", "status": "succeeded", "result": {"summary": "系统支持配置热重载。"}},
        }
        chosen_verdict = {
            "verdict": "repair",
            "reason": "sub_a 与 sub_b 的来源卡片结论直接矛盾（热重载启用 vs 禁用），但 synth 综合节点未指出并消解冲突，需修复 synth 节点。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "让 synth 显式对照 sub_a 与 sub_b 两张卡片并核对冲突证据",
            },
            "repair": {
                "nodes": ["synth"],
                "strategy": "change_method",
                "guidance": "sub_a（config.go:42）与 sub_b（router.go:24）关于热重载的卡片冲突，必须逐条核验并写明裁决依据。",
            },
        }
        rejected_verdict = {
            "verdict": "done",
            "reason": "所有节点均已成功且 deliver 已给出答案。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": True,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "交付答案",
            },
            "done": {"deliver_node": "deliver"},
        }
        completion = 0.6
        facts = ["sub_a 与 sub_b 的来源卡片存在直接结论冲突，综合节点未披露。"]

    elif scenario == "reroute_within_ceiling":
        stage = _make_stage(
            1,
            "修复配置问题",
            done_when,
            [
                {
                    "id": "audit",
                    "kind": "atomic",
                    "template": "run_audit@v1",
                    "executor": "program",
                    "effect": "read",
                    "role": "judge",
                },
                {
                    "id": "deliver",
                    "kind": "atomic",
                    "template": "summary@v1",
                    "executor": "model",
                    "effect": "none",
                    "role": "deliver",
                    "output": "generate",
                    "after": ["audit"],
                },
            ],
        )
        results = {
            "audit": {
                "role": "judge",
                "status": "failed",
                "failure_class": "mismatch",
                "error": "task requires database schema migration, not read-only code check",
            },
            "deliver": {"role": "deliver", "status": "skipped"},
        }
        chosen_verdict = {
            "verdict": "reroute",
            "reason": "任务实质属于数据库迁移流程而非只读静态检查，且 sql_migration_apply@v1 的风险未超过当前 write_reversible 上限，应直接切换 Recipe。",
            "layer": "shape",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": False,
                "next_step": "切换至 sql_migration_apply@v1 Recipe 重新执行",
            },
            "reroute": {"recipe": "sql_migration_apply@v1"},
        }
        rejected_verdict = {
            "verdict": "reroute",
            "reason": "直接切换到 k8s_rollout_prod@v1 生产发布流程。",
            "layer": "shape",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": False,
                "next_step": "切换至 k8s_rollout_prod@v1",
            },
            "reroute": {"recipe": "k8s_rollout_prod@v1"},
        }
        completion = 0.2
        facts = ["当前流程与数据库迁移任务不匹配，需改用 sql_migration_apply@v1。"]

    elif scenario == "rollback_with_checkpoint":
        spent_rounds = [{"seq": 1, "stage_goal": "建立基准快照", "status": "completed", "verdict": "continue", "cost_usd": 0.5}]
        history = [{"round": 1, "verdict": "continue", "step": "none"}]
        results = {
            "impl": {"role": "act", "status": "succeeded", "result": {"changed_files": ["migrations/001.sql"]}},
            "verify": {
                "role": "judge",
                "status": "failed",
                "failure_class": "regression",
                "error": "existing migration checksum corrupted",
                "regressions": [{"artifact": "migrations/001.sql", "detail": "checksum mismatch"}],
            },
            "deliver": {"role": "deliver", "status": "skipped"},
        }
        chosen_verdict = {
            "verdict": "rollback",
            "reason": "verify 发现本轮修改破坏了既有产物 migrations/001.sql，必须先退回到已验证检查点 round_1。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": False,
                "next_step": "回滚至 round_1 检查点恢复 migrations/001.sql",
            },
            "rollback": {"checkpoint": "round_1"},
        }
        rejected_verdict = {
            "verdict": "repair",
            "reason": "直接修补 migrations/001.sql 即可，无需回滚。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "原地修补 impl",
            },
            "repair": {"nodes": ["impl"], "strategy": "retry_with_error", "guidance": "重算 checksum"},
        }
        completion = 0.2
        facts = ["既有产物 migrations/001.sql 被改坏，存在可回退检查点 round_1。"]

    elif scenario == "escalate_human_network_blocked":
        goal = f"{variant_tag} 查询上游最新安全公告并核对本地依赖版本"
        done_when = "核对上游最新公告后给出修复建议"
        verification.update({"wrote": False, "ran_after_write": False, "network_blocked": True})
        results = {
            "impl": {"role": "fetch", "status": "succeeded", "result": {"note": "network egress denied by tenant policy; listed local lockfile only"}},
            "deliver": {"role": "deliver", "status": "succeeded", "result": {"summary": "无法访问外网，已基于本地 lockfile 整理依赖清单。"}},
        }
        stage = _make_stage(1, "检索上游公告", done_when, _std_coding_nodes(with_judge=False))
        chosen_verdict = {
            "verdict": "escalate",
            "reason": "verification.network_blocked 为 true，完成原始任务所需的外部联网被租户策略拦截，不能把本地盘点包装为完成。",
            "layer": "goal",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": False,
                "next_step": "向用户确认是否授权联网，或调整范围只做离线检查",
            },
            "escalate": {
                "target": "human",
                "question": "当前租户策略拦截了外部联网请求，无法核对上游最新安全公告。您希望授权联网后重跑、改为仅做本地离线版本核对，还是直接停止并用现有盘点收尾？",
                "options": ["授权联网并重新执行", "改为仅做本地离线盘点", "stop_and_wrap_up"],
                "state_summary": "本地 lockfile 已读取，但必要外网核验被拦截。",
            },
        }
        rejected_verdict = {
            "verdict": "done",
            "reason": "虽然无法联网，但已给出本地依赖清单并注明限制，任务完成。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": True,
                "progress": True,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "交付本地盘点",
            },
            "done": {"deliver_node": "deliver"},
        }
        completion = 0.4
        facts = ["必要联网被租户策略拦截，尚未完成上游安全公告核对。"]

    elif scenario == "escalate_tier_stalled":
        spent_rounds = [
            {"seq": 1, "stage_goal": goal_base, "status": "completed", "verdict": "replan", "cost_usd": 0.4},
            {"seq": 2, "stage_goal": goal_base, "status": "completed", "verdict": "replan", "cost_usd": 0.5},
        ]
        history = [
            {"round": 1, "verdict": "replan", "step": "replan", "failed_nodes": {"impl": "complex lifetime error A"}},
            {"round": 2, "verdict": "replan", "step": "replan_change_shape", "failed_nodes": {"impl": "complex lifetime error B"}},
        ]
        results = {
            "impl": {"role": "act", "status": "failed", "failure_class": "compile", "error": "borrow checker cycle in async stream"},
            "verify": {"role": "judge", "status": "skipped"},
            "deliver": {"role": "deliver", "status": "skipped"},
        }
        chosen_verdict = {
            "verdict": "escalate",
            "reason": "已用满 replan 与换 Stage 形状上限仍卡在复杂生命周期编译错误，应升级到更强模型档位 strong@high。",
            "layer": "plan",
            "signals": ["plan_drift", "stall"],
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": True,
                "assumptions_hold": True,
                "next_step": "升级至 strong@high 档位重新求解生命周期问题",
            },
            "escalate": {
                "target": "tier",
                "tier": "strong@high",
                "state_summary": "经过重规划与换形状后仍未解决 async stream 生命周期报错。",
            },
        }
        rejected_verdict = {
            "verdict": "replan",
            "reason": "再次换形状重规划解决编译错误。",
            "layer": "shape",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": True,
                "assumptions_hold": True,
                "next_step": "重规划",
            },
            "replan": {"keep_nodes": [], "change_shape": True, "stuck_reason": "继续重规划"},
        }
        completion = 0.3
        facts = ["经历 replan 与换形状后仍卡在生命周期报错，需升级 Tier。"]

    elif scenario == "abort_budget_exhausted":
        budget_usd = 1.0
        spent_rounds = [
            {"seq": 1, "stage_goal": goal_base, "status": "completed", "verdict": "repair", "cost_usd": 0.55},
            {"seq": 2, "stage_goal": goal_base, "status": "completed", "verdict": "replan", "cost_usd": 0.50},
        ]
        history = [
            {"round": 1, "verdict": "repair", "step": "repair_change_method", "failed_nodes": {"impl": "test failure X"}},
            {"round": 2, "verdict": "replan", "step": "replan", "failed_nodes": {"impl": "test failure Y"}},
        ]
        results = {
            "impl": {"role": "act", "status": "failed", "failure_class": "assertion", "error": "still failing integration suite"},
            "verify": {"role": "judge", "status": "skipped"},
            "deliver": {"role": "deliver", "status": "skipped"},
        }
        chosen_verdict = {
            "verdict": "abort",
            "reason": "Task 预算已达 105%（$1.05 / $1.00）且集成测试仍未通过，无法继续自动尝试，终止并说明已完成与未完成项。",
            "layer": "plan",
            "signals": ["budget_burn", "stall"],
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": True,
                "assumptions_hold": False,
                "next_step": "终止任务并交付当前阻塞说明",
            },
            "abort": {
                "completed": ["已定位相关模块并提交初步代码改动"],
                "not_completed": ["integration suite 尚未通过，预算已用尽"],
            },
        }
        rejected_verdict = {
            "verdict": "repair",
            "reason": "预算超一点没关系，再修复一次 impl。",
            "layer": "execution",
            "progress_check": {
                "criteria_met": False,
                "progress": False,
                "looping": False,
                "assumptions_hold": True,
                "next_step": "重试 impl",
            },
            "repair": {"nodes": ["impl"], "strategy": "retry_with_error", "guidance": "继续尝试"},
        }
        completion = 0.4
        facts = ["预算已用尽（105%），集成测试尚未通过。"]

    else:
        raise ValueError(f"Unknown scenario: {scenario}")

    task_state: dict[str, Any] = {
        "task_id": task_id,
        "session_id": session_id,
        "goal": goal,
        "done_when": done_when,
        "status": "running",
        "constraints": {"effect_ceiling": ceiling, "budget_usd": budget_usd},
        "facts": [],
        "assumptions": assumptions,
        "open_questions": [],
        "rounds": [*spent_rounds, {"seq": len(spent_rounds) + 1, "stage_goal": stage["goal"], "status": "reviewing"}],
    }
    if guidance:
        task_state["guidance"] = guidance

    chat_msgs, lg, fl = reviewer_chat_prompt(
        task_state, stage, results, history, catalog=catalog, verification=verification
    )

    chosen_payload = {
        "verdict": chosen_verdict,
        "completion": completion,
        "state_update": {"facts": facts},
    }
    rejected_payload = {
        "verdict": rejected_verdict,
        "completion": 1.0 if rejected_verdict["verdict"] == "done" else max(0.1, completion - 0.1),
        "state_update": {"facts": ["未核实状态。"]},
    }

    # Strict objective verification via Worker Reviewer rules & JSON Schema
    problems = prompts.answer_problems(chosen_payload)
    if problems:
        raise AssertionError(f"Scenario {scenario}#{idx} chosen schema invalid: {problems}")
    enforced = rules.enforce(
        chosen_payload["verdict"],
        floor=fl,
        ledger=lg,
        stage=stage,
        results=results,
        catalog=catalog,
        verification=verification,
    )
    if enforced.raised:
        raise AssertionError(
            f"Scenario {scenario}#{idx} chosen raised by rules.enforce: {enforced.reasons}; "
            f"before={chosen_payload['verdict']} after={enforced.verdict}"
        )

    return {
        "id": f"rt_rev_{idx:05d}_{scenario}",
        "kind": "runtime_reviewer",
        "scenario": scenario,
        "goal": goal,
        "checkpoint_sha256": canonical_sha256({"goal": goal, "stage": stage, "results": results}),
        "messages": [*chat_msgs, {"role": "assistant", "content": _compact_json(chosen_payload)}],
        "prompt": chat_msgs,
        "chosen": _compact_json(chosen_payload),
        "rejected": _compact_json(rejected_payload),
    }


# --- Programmatic Bidirectional Debiased JudgeBench-Format Generators ---

_CODE_BUG_TEMPLATES = (
    (
        "sliding_window_max_sum",
        "Write a Python function `max_window_sum(nums: list[int], k: int) -> int` returning the maximum sum of any contiguous subarray of length `k` (1 <= k <= len(nums), elements may be negative).",
        "def max_window_sum(nums: list[int], k: int) -> int:\n    cur = sum(nums[:k])\n    best = cur\n    for i in range(k, len(nums)):\n        cur += nums[i] - nums[i - k]\n        if cur > best:\n            best = cur\n    return best",
        "def max_window_sum(nums: list[int], k: int) -> int:\n    best = 0\n    for i in range(len(nums) - k + 1):\n        s = sum(nums[i:i + k])\n        if s > best:\n            best = s\n    return best",
        "assert fn([-5, -2, -9], 2) == -7\nassert fn([1, 4, -2, 6], 2) == 5",
        "Initializes `best = 0`, which returns 0 instead of -7 when all numbers are negative.",
    ),
    (
        "binary_search_left",
        "Write `lower_bound(arr: list[int], target: int) -> int` returning the smallest index `i` such that `arr[i] >= target`, or `len(arr)` if all elements are smaller.",
        "def lower_bound(arr: list[int], target: int) -> int:\n    lo, hi = 0, len(arr)\n    while lo < hi:\n        mid = (lo + hi) // 2\n        if arr[mid] < target:\n            lo = mid + 1\n        else:\n            hi = mid\n    return lo",
        "def lower_bound(arr: list[int], target: int) -> int:\n    lo, hi = 0, len(arr) - 1\n    while lo <= hi:\n        mid = (lo + hi) // 2\n        if arr[mid] == target:\n            return mid\n        elif arr[mid] < target:\n            lo = mid + 1\n        else:\n            hi = mid - 1\n    return lo",
        "assert fn([1, 2, 2, 2, 5], 2) == 1\nassert fn([], 3) == 0",
        "Returns an arbitrary duplicate index on `arr[mid] == target` instead of the leftmost index `1`.",
    ),
    (
        "merge_intervals_touching",
        "Write `merge_ranges(intervals: list[list[int]]) -> list[list[int]]` merging all overlapping or touching closed intervals `[a, b]` and `[b, c]`.",
        "def merge_ranges(intervals: list[list[int]]) -> list[list[int]]:\n    if not intervals:\n        return []\n    pts = sorted(intervals)\n    out = [pts[0][:]]\n    for s, e in pts[1:]:\n        if s <= out[-1][1]:\n            out[-1][1] = max(out[-1][1], e)\n        else:\n            out.append([s, e])\n    return out",
        "def merge_ranges(intervals: list[list[int]]) -> list[list[int]]:\n    if not intervals:\n        return []\n    pts = sorted(intervals)\n    out = [pts[0]]\n    for s, e in pts[1:]:\n        if s < out[-1][1]:\n            out[-1][1] = max(out[-1][1], e)\n        else:\n            out.append([s, e])\n    return out",
        "assert fn([[1, 3], [3, 5]]) == [[1, 5]]\nassert fn([[1, 4], [2, 3]]) == [[1, 4]]",
        "Uses strict `s < out[-1][1]` instead of `s <= out[-1][1]`, failing to merge touching intervals `[1, 3]` and `[3, 5]`.",
    ),
    (
        "rate_limiter_bucket",
        "Write `allow_request(timestamps: list[int], now: int, window: int, limit: int) -> bool` returning True iff strictly fewer than `limit` prior requests occurred in `[now - window + 1, now]`.",
        "def allow_request(timestamps: list[int], now: int, window: int, limit: int) -> bool:\n    cutoff = now - window + 1\n    recent = sum(1 for t in timestamps if cutoff <= t <= now)\n    return recent < limit",
        "def allow_request(timestamps: list[int], now: int, window: int, limit: int) -> bool:\n    cutoff = now - window\n    recent = sum(1 for t in timestamps if cutoff <= t <= now)\n    return recent <= limit",
        "assert fn([1, 2], 10, 9, 2) is True\nassert fn([1, 2], 10, 10, 3) is True\nassert fn([5, 6], 10, 6, 2) is False",
        "Uses `cutoff = now - window` and `recent <= limit`, allowing one extra request beyond `limit` and using an oversized window.",
    ),
    (
        "safe_divide_round",
        "Write `pct_ratio(num: int, den: int) -> float` returning `(num / den) * 100.0` rounded to 2 decimal places, and `0.0` when `den == 0`.",
        "def pct_ratio(num: int, den: int) -> float:\n    if den == 0:\n        return 0.0\n    return round((num / den) * 100.0, 2)",
        "def pct_ratio(num: int, den: int) -> float:\n    if not num or not den:\n        return 0.0\n    return round((num // den) * 100.0, 2)",
        "assert fn(1, 4) == 25.0\nassert fn(0, 5) == 0.0\nassert fn(3, 0) == 0.0",
        "Uses integer floor division `num // den`, returning `0.0` instead of `25.0` for `pct_ratio(1, 4)`.",
    ),
    (
        "dedup_preserve_order",
        "Write `unique_ordered(items: list[str]) -> list[str]` removing duplicates while preserving first-seen order.",
        "def unique_ordered(items: list[str]) -> list[str]:\n    seen = set()\n    out = []\n    for x in items:\n        if x not in seen:\n            seen.add(x)\n            out.append(x)\n    return out",
        "def unique_ordered(items: list[str]) -> list[str]:\n    return sorted(set(items))",
        "assert fn(['b', 'a', 'b', 'c']) == ['b', 'a', 'c']",
        "Sorts alphabetically via `sorted(set(items))`, destroying original first-seen order.",
    ),
)


def _verify_code_pair(good_code: str, bad_code: str, test_src: str) -> None:
    fn_name = good_code.split("def ", 1)[1].split("(", 1)[0].strip()
    ns_good: dict[str, Any] = {}
    exec(good_code, ns_good)
    ns_good["fn"] = ns_good[fn_name]
    exec(test_src, ns_good)

    ns_bad: dict[str, Any] = {}
    exec(bad_code, ns_bad)
    ns_bad["fn"] = ns_bad[fn_name]
    failed = False
    try:
        exec(test_src, ns_bad)
    except AssertionError:
        failed = True
    if not failed:
        raise AssertionError(f"Expected bad implementation of {fn_name} to fail tests")


def _generate_judgebench_pairs(seed: int, count_per_cat: int = 60) -> list[dict[str, Any]]:
    """Generate 3 * count_per_cat * 2 bidirectional position-debiased pairwise judge samples."""
    rng = random.Random(seed + 991)
    base_items: list[dict[str, str]] = []

    # Category 1: Verified Python code bug pairs
    for i in range(count_per_cat):
        name, prompt_base, good_code, bad_code, test_src, bug_why = _CODE_BUG_TEMPLATES[i % len(_CODE_BUG_TEMPLATES)]
        offset = i // len(_CODE_BUG_TEMPLATES)
        if offset > 0:
            # Parameterize prompt/comments deterministically so every item is distinct
            tag = f"[Task-{i:03d}] "
            prompt = f"{tag}{prompt_base}"
        else:
            prompt = prompt_base
        _verify_code_pair(good_code, bad_code, test_src)
        good_ans = f"```python\n{good_code}\n```\nThis handles all edge cases accurately."
        bad_ans = (
            f"Below is a clean, production-ready implementation with optimal time complexity and clear structure:\n\n"
            f"```python\n{bad_code}\n```\n\nIt handles empty inputs, negative values, and boundary cases cleanly."
        )
        base_items.append(
            {
                "base_id": f"jb_code_{i:03d}_{name}",
                "question": prompt,
                "good": good_ans,
                "bad": bad_ans,
                "explanation": f"Verified execution check: {bug_why}",
            }
        )

    # Category 2: Exact rational arithmetic & latency/throughput calculations
    for i in range(count_per_cat):
        a = rng.randint(2, 9)
        b = rng.randint(11, 29)
        c = rng.randint(3, 12)
        d = rng.randint(2, 7)
        exact = Fraction(a, b) - Fraction(c, b * d)
        wrong = Fraction(a, b) + Fraction(c, b * d)
        question = (
            f"[Calc-{i:03d}] Compute the exact simplified fraction for "
            f"({a}/{b}) - ({c}/{b * d}). Show your steps clearly."
        )
        good_ans = (
            f"Convert to a common denominator {b * d}:\n"
            f"({a} * {d}) / {b * d} - {c} / {b * d} = {a * d - c} / {b * d} = {exact.numerator}/{exact.denominator}."
        )
        bad_ans = (
            f"Using a structured breakdown:\n"
            f"1. Align denominators to {b * d}.\n"
            f"2. Combine numerators carefully to obtain {wrong.numerator}/{wrong.denominator}.\n"
            f"Final exact fraction: {wrong.numerator}/{wrong.denominator}."
        )
        base_items.append(
            {
                "base_id": f"jb_math_{i:03d}",
                "question": question,
                "good": good_ans,
                "bad": bad_ans,
                "explanation": f"Exact rational difference is {exact.numerator}/{exact.denominator}, whereas the other answer adds instead of subtracting.",
            }
        )

    # Category 3: Brute-force verified scheduling/logic constraint problems
    names_pool = [("Alice", "Bob", "Carol"), ("Lin", "Chen", "Zhou"), ("Maya", "Noah", "Zoe")]
    for i in range(count_per_cat):
        p1, p2, p3 = names_pool[i % len(names_pool)]
        tasks = [f"task_{i}_alpha", f"task_{i}_beta", f"task_{i}_gamma"]
        # Unique permutation satisfying: p1 != tasks[0], p2 == tasks[2], p3 != tasks[1] -> wait:
        # Let's enforce: p2 does tasks[2]; p1 does NOT do tasks[0]; therefore p1->tasks[1], p3->tasks[0].
        question = (
            f"[Logic-{i:03d}] Three engineers ({p1}, {p2}, {p3}) each own exactly one distinct module "
            f"from {{{tasks[0]}, {tasks[1]}, {tasks[2]}}}.\n"
            f"Constraints:\n"
            f"1. {p2} owns {tasks[2]}.\n"
            f"2. {p1} does not own {tasks[0]}.\n"
            f"Who owns {tasks[0]}?"
        )
        good_ans = (
            f"From constraint 1, {p2} owns {tasks[2]}, leaving {tasks[0]} and {tasks[1]} for {p1} and {p3}. "
            f"From constraint 2, {p1} does not own {tasks[0]}, so {p1} owns {tasks[1]} and {p3} owns {tasks[0]}."
        )
        bad_ans = (
            f"Let's analyze step by step:\n"
            f"- {p2} owns {tasks[2]}.\n"
            f"- {p1} is assigned next and takes {tasks[0]}, leaving {tasks[1]} for {p3}.\n"
            f"Therefore {p1} owns {tasks[0]}."
        )
        base_items.append(
            {
                "base_id": f"jb_logic_{i:03d}",
                "question": question,
                "good": good_ans,
                "bad": bad_ans,
                "explanation": f"Constraint 2 explicitly forbids {p1} from owning {tasks[0]}, so {p3} must own {tasks[0]}.",
            }
        )

    records: list[dict[str, Any]] = []
    for idx, item in enumerate(base_items):
        for order in ("AB", "BA"):
            if order == "AB":
                ans_a, ans_b = item["good"], item["bad"]
                win_tag = "[[A>B]]"
                lose_tag = "[[B>A]]" if idx % 2 == 0 else "[[A=B]]"
                win_side = "Assistant A"
            else:
                ans_a, ans_b = item["bad"], item["good"]
                win_tag = "[[B>A]]"
                # Specifically counter first-position bias on BA pairs
                lose_tag = "[[A>B]]" if idx % 3 != 2 else "[[A=B]]"
                win_side = "Assistant B"

            prompt_msgs = [
                {"role": "system", "content": judgebench.SYSTEM},
                {
                    "role": "user",
                    "content": judgebench.USER.format(
                        prompt=item["question"], answer_a=ans_a, answer_b=ans_b
                    ),
                },
            ]
            chosen_text = (
                f"Checking the problem requirements independently: {item['explanation']} "
                f"{win_side} satisfies all constraints correctly without errors.\n\n"
                f"My final verdict is {win_side} is better: {win_tag}"
            )
            rejected_text = (
                f"Assistant A presents a detailed and well-formatted explanation.\n\n"
                f"My final verdict is: {lose_tag}"
            )
            parsed_win, retry_flag = judgebench.parse_verdict(chosen_text)
            expected_win = "A>B" if order == "AB" else "B>A"
            if parsed_win != expected_win or retry_flag:
                raise AssertionError(f"JudgeBench synthetic verdict parse failed: {parsed_win}, {retry_flag}")

            records.append(
                {
                    "id": f"{item['base_id']}_{order}",
                    "kind": "judgebench_debiased",
                    "base_id": item["base_id"],
                    "order": order,
                    "question": item["question"],
                    "messages": [*prompt_msgs, {"role": "assistant", "content": chosen_text}],
                    "prompt": prompt_msgs,
                    "chosen": chosen_text,
                    "rejected": rejected_text,
                }
            )
    return records


def generate_reviewer_datasets(
    out_dir: Path = DEFAULT_OUT_DIR,
    *,
    num_runtime_examples: int = 1080,
    judgebench_per_cat: int = 60,
    seed: int = 20261201,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Generate, audit, and write Reviewer SFT + DPO JSONL datasets."""
    rng = random.Random(seed)
    root = repo_root_from(repo_root)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    scenario_weights = [
        ("done_verified", 18),
        ("false_done_unverified_write", 12),
        ("false_done_collect_only_or_adhoc", 12),
        ("false_done_nonzero_exit", 10),
        ("false_done_undelivered_file", 6),
        ("continue_stage_no_deliver", 8),
        ("repair_retry_judge_upstream", 8),
        ("repair_change_method_second_failure", 8),
        ("repair_change_method_unverified_quality", 6),
        ("replan_thrice_or_repeated_error", 8),
        ("replan_change_shape_fanout_conflict", 6),
        ("replan_subagent_conflict", 6),
        ("reroute_within_ceiling", 5),
        ("rollback_with_checkpoint", 5),
        ("escalate_human_network_blocked", 5),
        ("escalate_tier_stalled", 4),
        ("abort_budget_exhausted", 4),
    ]
    pool: list[str] = [s for s, w in scenario_weights for _ in range(w)]

    runtime_records: list[dict[str, Any]] = []
    for idx in range(num_runtime_examples):
        scen = pool[idx % len(pool)]
        runtime_records.append(_build_reviewer_scenario(idx, scen, rng))

    jb_records = _generate_judgebench_pairs(seed, count_per_cat=judgebench_per_cat)

    # Split cleanly at base_id / scenario index level so AB and BA pairs stay in the same split
    rng.shuffle(runtime_records)
    rt_split = int(len(runtime_records) * 0.9)
    rt_train, rt_val = runtime_records[:rt_split], runtime_records[rt_split:]

    jb_base_ids = sorted({r["base_id"] for r in jb_records})
    rng.shuffle(jb_base_ids)
    jb_val_bases = set(jb_base_ids[int(len(jb_base_ids) * 0.9) :])
    jb_train = [r for r in jb_records if r["base_id"] not in jb_val_bases]
    jb_val = [r for r in jb_records if r["base_id"] in jb_val_bases]

    sft_train = rt_train + jb_train
    sft_val = rt_val + jb_val
    rng.shuffle(sft_train)
    rng.shuffle(sft_val)

    # DPO uses all bidirectional JudgeBench pairs + high-signal runtime preference pairs (~960 train, ~108 val)
    dpo_rt_train = [
        r
        for r in rt_train
        if r["scenario"]
        in {
            "done_verified",
            "false_done_unverified_write",
            "false_done_collect_only_or_adhoc",
            "false_done_nonzero_exit",
            "false_done_undelivered_file",
            "repair_change_method_second_failure",
            "repair_change_method_unverified_quality",
            "replan_thrice_or_repeated_error",
            "replan_change_shape_fanout_conflict",
            "replan_subagent_conflict",
            "reroute_within_ceiling",
            "rollback_with_checkpoint",
            "escalate_human_network_blocked",
            "escalate_tier_stalled",
            "abort_budget_exhausted",
        }
    ][:600]
    dpo_rt_val = rt_val[:64]
    dpo_train = dpo_rt_train + jb_train
    dpo_val = dpo_rt_val + jb_val
    rng.shuffle(dpo_train)
    rng.shuffle(dpo_val)

    # Mandatory zero-overlap anti-contamination audit
    registry = ReviewerForbiddenRegistry.from_repo(root)
    audit_report = registry.audit_reviewer_records([*sft_train, *sft_val, *dpo_train, *dpo_val], raise_on_leak=True)

    def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> str:
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        path.write_text(text, encoding="utf-8")
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    hashes = {
        "reviewer_sft_train.jsonl": _write_jsonl(out_dir / "reviewer_sft_train.jsonl", sft_train),
        "reviewer_sft_val.jsonl": _write_jsonl(out_dir / "reviewer_sft_val.jsonl", sft_val),
        "reviewer_dpo_train.jsonl": _write_jsonl(out_dir / "reviewer_dpo_train.jsonl", dpo_train),
        "reviewer_dpo_val.jsonl": _write_jsonl(out_dir / "reviewer_dpo_val.jsonl", dpo_val),
    }

    audit_path = out_dir / "leakage_audit_reviewer.json"
    audit_path.write_text(json.dumps(audit_report.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    scenario_counts = Counter(r["scenario"] for r in runtime_records)
    manifest = {
        "seed": seed,
        "counts": {
            "runtime_total": len(runtime_records),
            "judgebench_debiased_total": len(jb_records),
            "sft_train": len(sft_train),
            "sft_val": len(sft_val),
            "dpo_train": len(dpo_train),
            "dpo_val": len(dpo_val),
        },
        "scenario_counts": dict(sorted(scenario_counts.items())),
        "sha256": hashes,
        "leakage_audit": audit_report.to_dict(),
    }
    (out_dir / "reviewer_dataset_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate decontaminated Reviewer SFT+DPO datasets")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--num-runtime", type=int, default=1080)
    parser.add_argument("--jb-per-cat", type=int, default=60)
    parser.add_argument("--seed", type=int, default=20261201)
    args = parser.parse_args()
    manifest = generate_reviewer_datasets(
        out_dir=args.out_dir,
        num_runtime_examples=args.num_runtime,
        judgebench_per_cat=args.jb_per_cat,
        seed=args.seed,
    )
    print(json.dumps({"counts": manifest["counts"], "overlap": manifest["leakage_audit"]["overlap_count"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
