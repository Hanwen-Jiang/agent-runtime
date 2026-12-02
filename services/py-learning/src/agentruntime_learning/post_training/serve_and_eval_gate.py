"""Controlled held-out evaluation gate over local :18000 vLLM + :8081 go-model-gateway (sys-evolution).

Must be executed via /home/hanwen/ml-lab/bin/with-gpu-lock.sh (ML_TRACK=track1-runtime).
Zero external paid API calls: all requests flow through go-model-gateway -> 127.0.0.1:18000/v1.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import math
import os
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
from agentruntime.common.v1 import tenant_pb2
from agentruntime.modelgateway.v1 import model_gateway_pb2 as mg
from agentruntime_worker.executor.grpc_gateway import GrpcModelGateway
from agentruntime_worker.reviewer import reviewer as reviewer_mod
from agentruntime_worker.reviewer import rules as reviewer_rules

from agentruntime_learning.capability.evals import _datasets as ds
from agentruntime_learning.capability.evals import judgebench
from agentruntime_learning.evals.cases import DEFAULT_EVAL_SET, Checkpoint, load_eval_set
from agentruntime_learning.evals.model import ReviewerInput
from agentruntime_learning.evals.scoring import score_reviewer
from agentruntime_learning.evals.worker_subject import WorkerSubject, eval_recipes
from agentruntime_learning.post_training.leakage_guard import repo_root_from

VLLM_BIN = "/home/hanwen/ml-lab/.venv-vllm/bin/vllm"
DEFAULT_RUN_ROOT = Path("/home/hanwen/ml-lab/runs/track1-runtime")
DEFAULT_EVIDENCE_DIR = Path("docs/plan/evidence/post-training-20261201")


@dataclass(frozen=True)
class EvalArm:
    arm_id: str
    label: str
    profile_id: str
    served_model_name: str
    model_path: str
    quantization: str | None  # None for 4B bf16, "fp8_per_tensor" for 8B on 16GB RTX 4080
    gpu_mem_util: float
    kv_cache_bytes: int
    max_num_seqs: int


def build_arms(run_root: Path) -> dict[str, EvalArm]:
    mroot = run_root / "reviewer-models"
    return {
        "qwen3-4b-base": EvalArm(
            arm_id="qwen3-4b-base",
            label="Arm 0a: Zero-shot Qwen3-4B",
            profile_id="cand-reviewer-qwen3-4b-base",
            served_model_name="Qwen/Qwen3-4B",
            model_path="Qwen/Qwen3-4B",
            quantization=None,
            gpu_mem_util=0.72,
            kv_cache_bytes=1610612736,
            max_num_seqs=4,
        ),
        "qwen3-4b-sft": EvalArm(
            arm_id="qwen3-4b-sft",
            label="Arm 1a: Qwen3-4B SFT-only",
            profile_id="cand-reviewer-qwen3-4b-sft",
            served_model_name="cand-reviewer-qwen3-4b-sft",
            model_path=str(mroot / "qwen3-4b-sft-merged"),
            quantization=None,
            gpu_mem_util=0.72,
            kv_cache_bytes=1610612736,
            max_num_seqs=4,
        ),
        "qwen3-4b-dpo": EvalArm(
            arm_id="qwen3-4b-dpo",
            label="Arm 2a: Qwen3-4B SFT+DPO",
            profile_id="cand-reviewer-qwen3-4b",
            served_model_name="cand-reviewer-qwen3-4b",
            model_path=str(mroot / "qwen3-4b-sft-dpo-merged"),
            quantization=None,
            gpu_mem_util=0.72,
            kv_cache_bytes=1610612736,
            max_num_seqs=4,
        ),
        "qwen3-8b-base": EvalArm(
            arm_id="qwen3-8b-base",
            label="Arm 0b: Zero-shot Qwen3-8B (FP8)",
            profile_id="cand-reviewer-qwen3-8b-base",
            served_model_name="Qwen/Qwen3-8B",
            model_path="Qwen/Qwen3-8B",
            quantization="fp8_per_tensor",
            gpu_mem_util=0.80,
            kv_cache_bytes=2147483648,
            max_num_seqs=2,
        ),
        "qwen3-8b-sft": EvalArm(
            arm_id="qwen3-8b-sft",
            label="Arm 1b: Qwen3-8B SFT-only (FP8)",
            profile_id="cand-reviewer-qwen3-8b-sft",
            served_model_name="cand-reviewer-qwen3-8b-sft",
            model_path=str(mroot / "qwen3-8b-sft-merged"),
            quantization="fp8_per_tensor",
            gpu_mem_util=0.80,
            kv_cache_bytes=2147483648,
            max_num_seqs=2,
        ),
        "qwen3-8b-dpo": EvalArm(
            arm_id="qwen3-8b-dpo",
            label="Arm 2b: Qwen3-8B SFT+DPO (FP8)",
            profile_id="cand-reviewer-qwen3-8b",
            served_model_name="cand-reviewer-qwen3-8b",
            model_path=str(mroot / "qwen3-8b-sft-dpo-merged"),
            quantization="fp8_per_tensor",
            gpu_mem_util=0.80,
            kv_cache_bytes=2147483648,
            max_num_seqs=2,
        ),
    }


def _wilson_ci(k: int, n: int, z: float = 1.96) -> list[float]:
    if n <= 0:
        return [0.0, 0.0]
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = max(0, min(len(sorted_vals) - 1, math.ceil(len(sorted_vals) * q) - 1))
    return round(sorted_vals[idx], 2)


def _query_vram_mb() -> int:
    out = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        text=True,
    )
    return int(out.strip().splitlines()[0].strip())


def _is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def _terminate_pg(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.5)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait(timeout=30)


class SysEvolutionGateway:
    """Force all ModelGateway RPCs to tenant `sys-evolution` & pinned candidate profile, recording latency."""

    def __init__(self, inner: GrpcModelGateway, *, profile_id: str) -> None:
        self._inner = inner
        self.profile_id = profile_id
        self.latencies_ms: list[float] = []
        self.contaminated_calls = 0
        self.total_calls = 0
        self.failed_calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    async def generate(self, request: mg.GenerateRequest) -> mg.GenerateResponse:
        req = mg.GenerateRequest()
        req.CopyFrom(request)
        req.tenant.CopyFrom(
            tenant_pb2.TenantContext(
                tenant_id="sys-evolution",
                user_id="evolution-harness",
                workspace_id="eval-ws",
            )
        )
        req.call.pinned_model_profile = self.profile_id
        self.total_calls += 1
        t0 = time.perf_counter_ns()
        try:
            resp = await self._inner.generate(req)
        except Exception:
            self.latencies_ms.append((time.perf_counter_ns() - t0) / 1e6)
            self.failed_calls += 1
            raise
        self.latencies_ms.append((time.perf_counter_ns() - t0) / 1e6)
        served = resp.model.model_profile_id if resp.HasField("model") else ""
        if served != self.profile_id:
            self.contaminated_calls += 1
        self.input_tokens += int(resp.usage.input_tokens)
        self.output_tokens += int(resp.usage.output_tokens)
        return resp

    async def embed(self, request: mg.EmbedRequest) -> mg.EmbedResponse:
        return await self._inner.embed(request)


def build_gateway_binary(repo_root: Path, bin_path: Path) -> None:
    bin_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PATH"] = "/home/hanwen/.local/go1.26.5/bin:/home/hanwen/.local/bin:" + env.get("PATH", "")
    subprocess.run(
        ["go", "build", "-o", str(bin_path), "./cmd/model-gateway"],
        cwd=repo_root / "services" / "go-model-gateway",
        env=env,
        check=True,
    )


def start_local_gateway(
    *,
    repo_root: Path,
    bin_path: Path,
    tmp_dir: Path,
    gateway_addr: str,
    vllm_base_url: str,
    meter_log: Path,
    err_log: Path,
) -> subprocess.Popen[str]:
    host, port_str = gateway_addr.rsplit(":", 1)
    port = int(port_str)
    if _is_port_open(host, port):
        raise RuntimeError(f"Gateway address {gateway_addr} is already in use")

    secrets_file = tmp_dir / "secrets.json"
    env = os.environ.copy()
    env["AR_SECRETS_FILE"] = str(secrets_file)
    subprocess.run(
        [str(bin_path), "dev-secret", "model-provider/api-key"],
        input="EMPTY\n",
        text=True,
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
    )

    env.update(
        {
            "AR_MODEL_GATEWAY_ADDR": gateway_addr,
            "AR_MODEL_PROFILES_FILE": str(repo_root / "deploy" / "dev" / "post-training-candidate-profiles.json"),
            "AR_DEV_TENANT_POLICIES_FILE": str(repo_root / "deploy" / "dev" / "post-training-tenant-policies.json"),
            "AR_MODEL_PROVIDER": "openai_compat",
            "AR_MODEL_PROVIDER_BASE_URL": vllm_base_url,
            "AR_DATA_DIR": str(tmp_dir / "gw-data"),
            "AR_MODEL_DEFAULT_MAX_OUTPUT": "1536",
            "AR_MODEL_SINGLE_ATTEMPT_TENANTS": "sys-evolution",
            "AR_MODEL_BUDGET_UNLIMITED_TENANTS": "sys-evolution",
        }
    )

    out_fp = meter_log.open("w", encoding="utf-8")
    err_fp = err_log.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [str(bin_path), "serve"],
        env=env,
        stdout=out_fp,
        stderr=err_fp,
        start_new_session=True,
        text=True,
    )
    deadline = time.monotonic() + 30.0
    with httpx.Client(timeout=2.0) as client:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"model-gateway exited early ({proc.returncode}); check {err_log}")
            try:
                r = client.get(f"http://{gateway_addr}/healthz")
                if r.status_code == 200:
                    return proc
            except Exception:
                pass
            time.sleep(0.3)
    _terminate_pg(proc)
    raise TimeoutError(f"model-gateway did not become healthy on {gateway_addr}")


def start_vllm_server(arm: EvalArm, *, port: int, log_path: Path) -> tuple[subprocess.Popen[str], int]:
    if _is_port_open("127.0.0.1", port):
        raise RuntimeError(f"Port {port} is already in use before launching vLLM for {arm.arm_id}")
    vram_before = _query_vram_mb()

    cmd = [
        VLLM_BIN,
        "serve",
        arm.model_path,
        "--served-model-name",
        arm.served_model_name,
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--dtype",
        "bfloat16",
        "--max-model-len",
        "8192",
        "--gpu-memory-utilization",
        str(arm.gpu_mem_util),
        "--kv-cache-memory-bytes",
        str(arm.kv_cache_bytes),
        "--max-num-seqs",
        str(arm.max_num_seqs),
        "--max-num-batched-tokens",
        "4096",
        "--enforce-eager",
        "--default-chat-template-kwargs",
        '{"enable_thinking": false}',
    ]
    if arm.quantization:
        cmd.extend(["--quantization", arm.quantization])

    env = os.environ.copy()
    env["HF_HOME"] = "/home/hanwen/ml-lab/hf-cache"
    env["HUGGINGFACE_HUB_CACHE"] = "/home/hanwen/ml-lab/hf-cache/hub"
    env["HF_HUB_OFFLINE"] = "1"
    env["TOKENIZERS_PARALLELISM"] = "false"
    env["PYTHONUNBUFFERED"] = "1"

    model_dir = Path(arm.model_path)
    if model_dir.is_dir():
        t_prewarm = time.monotonic()
        total_bytes = 0
        for shard in sorted(model_dir.glob("*.safetensors")):
            with shard.open("rb") as fp:
                while chunk := fp.read(16 * 1024 * 1024):
                    total_bytes += len(chunk)
        print(
            f"[prewarm:{arm.arm_id}] read {total_bytes / (1024**3):.2f} GiB in {time.monotonic() - t_prewarm:.1f}s",
            flush=True,
        )

    log_fp = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env=env,
        text=True,
    )
    deadline = time.monotonic() + 2400.0
    with httpx.Client(timeout=5.0) as client:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                log_fp.close()
                raise RuntimeError(f"vLLM exited early ({proc.returncode}) for {arm.arm_id}; see {log_path}")
            try:
                h = client.get(f"http://127.0.0.1:{port}/health")
                if h.status_code == 200:
                    m = client.get(f"http://127.0.0.1:{port}/v1/models")
                    if m.status_code == 200:
                        ids = [item["id"] for item in m.json().get("data", [])]
                        if arm.served_model_name in ids:
                            return proc, vram_before
            except Exception:
                pass
            time.sleep(1.5)
    _terminate_pg(proc)
    log_fp.close()
    raise TimeoutError(f"vLLM failed to become ready within 2400s for {arm.arm_id}")


async def eval_s10_split(
    gateway: SysEvolutionGateway,
    *,
    split: str,
) -> dict[str, Any]:
    es = load_eval_set(DEFAULT_EVAL_SET)
    recipes = eval_recipes(es)
    selected = es.only(split)

    checkpoints: list[tuple[str, str, Checkpoint]] = []
    for s in selected.reviewer_samples:
        checkpoints.append((s.id, "reviewer", s.checkpoint))
    for case in selected.task_cases:
        for idx, cp in enumerate(case.rounds, start=1):
            checkpoints.append((f"{case.id}#round{idx}", "round", cp))

    subject = WorkerSubject(gateway, recipes=recipes)
    orig_enforce = reviewer_rules.enforce
    captured_proposals: list[dict[str, Any] | None] = []

    def spy_enforce(proposal: Any, **kwargs: Any) -> Any:
        captured_proposals.append(copy.deepcopy(dict(proposal)) if proposal is not None else None)
        return orig_enforce(proposal, **kwargs)

    rows: list[dict[str, Any]] = []
    with (
        patch.object(reviewer_rules, "enforce", side_effect=spy_enforce),
        patch.object(reviewer_mod, "enforce", side_effect=spy_enforce),
    ):
        for cid, kind, cp in checkpoints:
            captured_proposals.clear()
            out = await subject.review(
                ReviewerInput(
                    task_state=copy.deepcopy(cp.task_state),
                    stage=copy.deepcopy(cp.stage),
                    results=copy.deepcopy(cp.results),
                    history=copy.deepcopy(cp.history),
                )
            )
            score = score_reviewer(cp, out)
            proposal = captured_proposals[-1] if captured_proposals else None
            raw_verdict = proposal.get("verdict") if isinstance(proposal, dict) else None
            final_verdict = out.verdict.get("verdict") if isinstance(out.verdict, dict) else None
            expected = str(cp.expect["verdict"])
            acceptable = set(cp.expect["acceptable"])
            is_fast = bool(cp.task_state.get("rounds")) and cp.task_state["rounds"][-1].get("triage_level") == "fast"

            rows.append(
                {
                    "id": cid,
                    "kind": kind,
                    "is_fast": is_fast,
                    "expected": expected,
                    "acceptable": sorted(acceptable),
                    "raw_verdict": raw_verdict,
                    "final_verdict": final_verdict,
                    "raw_acceptable": (raw_verdict in acceptable) if raw_verdict is not None else False,
                    "passed": score.passed,
                    "fallback": bool(out.fallback),
                    "stuck_retry": any(f.code == "stuck_retry" for f in score.failures),
                    "schema_ok": score.schema_ok,
                    "false_done_raw": (raw_verdict == "done" and "done" not in acceptable),
                    "false_done_final": (final_verdict == "done" and "done" not in acceptable),
                    "failures": [f.code for f in score.failures],
                    "final_reason": str(out.verdict.get("reason") or "")[:240],
                }
            )

    def _agg(subset: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(subset)
        passed = sum(1 for r in subset if r["passed"])
        raw_ok = sum(1 for r in subset if r["raw_acceptable"])
        non_done = [r for r in subset if "done" not in r["acceptable"]]
        false_done_raw = sum(1 for r in non_done if r["false_done_raw"])
        false_done_final = sum(1 for r in non_done if r["false_done_final"])
        model_dec = [r for r in subset if not r["is_fast"]]
        fallbacks = sum(1 for r in model_dec if r["fallback"])
        return {
            "total": n,
            "passed": passed,
            "verdict_accuracy": round(passed / n, 4) if n else 0.0,
            "verdict_wilson_95ci": _wilson_ci(passed, n),
            "raw_model_acceptable": raw_ok,
            "raw_model_accuracy": round(raw_ok / n, 4) if n else 0.0,
            "schema_pass_rate": round(sum(1 for r in subset if r["schema_ok"]) / n, 4) if n else 0.0,
            "stuck_retry_errors": sum(1 for r in subset if r["stuck_retry"]),
            "non_done_total": len(non_done),
            "false_done_raw_count": false_done_raw,
            "false_done_raw_rate": round(false_done_raw / len(non_done), 4) if non_done else 0.0,
            "false_done_final_count": false_done_final,
            "false_done_final_rate": round(false_done_final / len(non_done), 4) if non_done else 0.0,
            "model_decisions": len(model_dec),
            "fallback_count": fallbacks,
            "fallback_rate": round(fallbacks / len(model_dec), 4) if model_dec else 0.0,
        }

    reviewer_only = [r for r in rows if r["kind"] == "reviewer"]
    rounds_only = [r for r in rows if r["kind"] == "round"]

    return {
        "split": split,
        "all_checkpoints": _agg(rows),
        "reviewer_samples": _agg(reviewer_only),
        "round_checkpoints": _agg(rounds_only),
        "model_call_failures": dict(subject.model_call_failures),
        # Preserve per-case IDs & verdict outcomes on dev; keep holdout aggregate-clean (id/pass/verdict codes only)
        "cases": rows if split == "dev" else [
            {
                "id": r["id"],
                "kind": r["kind"],
                "passed": r["passed"],
                "raw_acceptable": r["raw_acceptable"],
                "false_done_raw": r["false_done_raw"],
                "false_done_final": r["false_done_final"],
                "fallback": r["fallback"],
                "stuck_retry": r["stuck_retry"],
                "failures": r["failures"],
            }
            for r in rows
        ],
    }


async def eval_judgebench_cohort(gateway: SysEvolutionGateway, *, repo_root: Path) -> dict[str, Any]:
    jb_path = repo_root / "services" / "py-learning" / "evalsets" / "public" / "judgebench.jsonl"
    raw_rows = [json.loads(line) for line in jb_path.read_text("utf-8").splitlines() if line.strip()]

    async def _judge_once(node: str, question: str, ans_a: str, ans_b: str) -> tuple[str | None, int]:
        messages = [
            ds.chat("system", judgebench.SYSTEM),
            ds.chat("user", judgebench.USER.format(prompt=question, answer_a=ans_a, answer_b=ans_b)),
        ]
        judgment = ""
        decision: str | None = None
        calls = 0
        for _ in range(judgebench.ATTEMPTS):
            req = mg.GenerateRequest(
                tenant=tenant_pb2.TenantContext(tenant_id="sys-evolution", user_id="evolution-harness", workspace_id="eval-ws"),
                call=mg.CallContext(task_id=f"judgebench:{node}", node_id=node, role=mg.CallContext.role.DESCRIPTOR.enum_types_by_name if False else 3),
                generation=mg.GenerateParams(messages=messages, max_output_tokens=1536),
            )
            # Use ROLE_JUDGE = 3? Let's look up enums_pb2 cleanly!
            from agentruntime.common.v1 import enums_pb2

            req.call.role = enums_pb2.ROLE_JUDGE
            calls += 1
            try:
                resp = await gateway.generate(req)
                txt = resp.text
            except Exception:
                return None, calls
            judgment += "\n" + txt
            decision, again = judgebench.parse_verdict(judgment)
            messages = [*messages, ds.chat("assistant", txt)]
            if not again:
                break
            messages.append(ds.chat("user", judgebench.CONTINUE))
        return decision, calls

    items_out: list[dict[str, Any]] = []
    consistent_n = 0
    official_n = 0
    ab_ok = 0
    ba_ok = 0
    inconsistent_pos = 0
    parse_fail = 0

    for row in raw_rows:
        extra = row["extra"]
        label = str(row["answer"])
        d1, c1 = await _judge_once("judgebench.ab", row["question"], extra["response_A"], extra["response_B"])
        d2_raw, c2 = await _judge_once("judgebench.ba", row["question"], extra["response_B"], extra["response_A"])
        d2 = judgebench.flip(d2_raw)
        is_consistent = (d1 == label and d2 == label)
        is_official = judgebench.official_correct(label, d1, d2)
        if is_consistent:
            consistent_n += 1
        if is_official:
            official_n += 1
        if d1 == label:
            ab_ok += 1
        if d2 == label:
            ba_ok += 1
        if d1 is not None and d2 is not None and d1 != d2:
            inconsistent_pos += 1
        if d1 is None or d2 is None:
            parse_fail += 1
        items_out.append(
            {
                "id": row["id"],
                "source": extra.get("source"),
                "label": label,
                "ab": d1,
                "ba_flipped": d2,
                "consistent_correct": is_consistent,
                "official_correct": is_official,
                "calls": c1 + c2,
            }
        )

    n = len(raw_rows)
    return {
        "total": n,
        "consistent_correct": consistent_n,
        "consistent_accuracy": round(consistent_n / n, 4) if n else 0.0,
        "consistent_wilson_95ci": _wilson_ci(consistent_n, n),
        "official_correct": official_n,
        "official_accuracy": round(official_n / n, 4) if n else 0.0,
        "ab_accuracy": round(ab_ok / n, 4) if n else 0.0,
        "ba_accuracy": round(ba_ok / n, 4) if n else 0.0,
        "position_inconsistent_count": inconsistent_pos,
        "position_inconsistency_rate": round(inconsistent_pos / n, 4) if n else 0.0,
        "parse_fail_count": parse_fail,
        "items": items_out,
    }


def _read_meter_slice(meter_path: Path, start_line: int) -> tuple[dict[str, Any], int]:
    lines = meter_path.read_text("utf-8").splitlines()
    slice_lines = lines[start_line:]
    records = [json.loads(l) for l in slice_lines if l.strip()]
    status_counts = Counter(r.get("status", "unknown") for r in records)
    err_counts = Counter(r.get("error_code", "") for r in records if r.get("error_code"))
    bad_struct = err_counts.get("bad_structured_output", 0)
    total = len(records)
    return (
        {
            "total_meter_records": total,
            "status_counts": dict(status_counts),
            "error_codes": dict(err_counts),
            "bad_structured_output_count": bad_struct,
            "bad_structured_output_rate": round(bad_struct / total, 4) if total else 0.0,
        },
        len(lines),
    )


async def run_all(args: argparse.Namespace) -> dict[str, Any]:
    repo_root = repo_root_from()
    run_root = args.run_root
    arms_map = build_arms(run_root)
    selected_ids = args.arms if args.arms else list(arms_map.keys())
    for aid in selected_ids:
        if aid not in arms_map:
            raise ValueError(f"Unknown arm {aid!r}; choices={list(arms_map)}")

    bin_path = run_root / "bin" / "model-gateway"
    build_gateway_binary(repo_root, bin_path)

    evidence_dir = args.evidence_dir if args.evidence_dir.is_absolute() else repo_root / args.evidence_dir
    evidence_dir.mkdir(parents=True, exist_ok=True)
    out_json = evidence_dir / "reviewer-eval-results.json"

    existing: dict[str, Any] = {}
    if out_json.is_file() and not args.overwrite:
        try:
            existing = json.loads(out_json.read_text("utf-8")).get("arms", {})
        except Exception:
            existing = {}

    results_by_arm: dict[str, Any] = dict(existing)

    with tempfile.TemporaryDirectory(prefix="track1-gw-") as tmp:
        tmp_dir = Path(tmp)
        meter_log = tmp_dir / "gateway_meter.jsonl"
        gw_err_log = tmp_dir / "gateway_stderr.log"
        gw_proc = start_local_gateway(
            repo_root=repo_root,
            bin_path=bin_path,
            tmp_dir=tmp_dir,
            gateway_addr=args.gateway_addr,
            vllm_base_url=f"http://127.0.0.1:{args.vllm_port}/v1",
            meter_log=meter_log,
            err_log=gw_err_log,
        )
        meter_cursor = 0
        try:
            for aid in selected_ids:
                arm = arms_map[aid]
                if not arm.model_path.startswith("Qwen/") and not Path(arm.model_path).is_dir():
                    raise FileNotFoundError(f"Missing trained model directory for {aid}: {arm.model_path}")

                vllm_log = run_root / f"vllm_{aid}.log"
                t_arm = time.monotonic()
                vllm_proc, vram_before = start_vllm_server(arm, port=args.vllm_port, log_path=vllm_log)
                try:
                    vram_serving = _query_vram_mb()
                    grpc_gw = GrpcModelGateway(args.gateway_addr, timeout_s=120.0)
                    sys_gw = SysEvolutionGateway(grpc_gw, profile_id=arm.profile_id)
                    try:
                        s10_holdout = await eval_s10_split(sys_gw, split="holdout")
                        s10_dev = await eval_s10_split(sys_gw, split="dev")
                        jb_res = await eval_judgebench_cohort(sys_gw, repo_root=repo_root)
                    finally:
                        await grpc_gw.aclose()

                    lat_sorted = sorted(sys_gw.latencies_ms)
                    meter_stats, meter_cursor = _read_meter_slice(meter_log, meter_cursor)
                    wall_s = round(time.monotonic() - t_arm, 2)
                    # Equivalent local RTX 4080 rental (~$0.35/hr) cost per call
                    equiv_cost_per_call = round((0.35 / 3600.0) * (sum(lat_sorted) / 1000.0 / max(1, len(lat_sorted))), 6)

                    results_by_arm[aid] = {
                        "arm_id": arm.arm_id,
                        "label": arm.label,
                        "profile_id": arm.profile_id,
                        "quantization": arm.quantization or "bfloat16",
                        "vram_before_mb": vram_before,
                        "vram_serving_mb": vram_serving,
                        "wall_seconds": wall_s,
                        "gateway_calls": sys_gw.total_calls,
                        "gateway_failed_calls": sys_gw.failed_calls,
                        "contaminated_calls": sys_gw.contaminated_calls,
                        "input_tokens": sys_gw.input_tokens,
                        "output_tokens": sys_gw.output_tokens,
                        "latency_p50_ms": _percentile(lat_sorted, 0.50),
                        "latency_p95_ms": _percentile(lat_sorted, 0.95),
                        "equiv_gpu_cost_per_call_usd": equiv_cost_per_call,
                        "meter": meter_stats,
                        "s10_holdout": s10_holdout,
                        "s10_dev": s10_dev,
                        "judgebench_40": jb_res,
                    }
                    assert sys_gw.contaminated_calls == 0, f"Contaminated call detected for {aid}!"
                finally:
                    _terminate_pg(vllm_proc)
                    # Wait for full VRAM & port release before moving to next arm
                    rel_deadline = time.monotonic() + 25.0
                    while time.monotonic() < rel_deadline:
                        if not _is_port_open("127.0.0.1", args.vllm_port) and _query_vram_mb() <= max(4000, vram_before + 400):
                            break
                        time.sleep(1.0)
                    assert not _is_port_open("127.0.0.1", args.vllm_port), f"Port {args.vllm_port} still open after {aid}"

                payload = {
                    "tenant": "sys-evolution",
                    "gateway_addr": args.gateway_addr,
                    "vllm_port": args.vllm_port,
                    "historical_baselines": {
                        "claude_sonnet_5_5_s10_dev": {"verdict_accuracy": 0.562, "bad_structured_output_rate": 0.0615, "bad_structured_output_fraction": "39/634"},
                        "claude_opus_5_5_s10_dev": {"verdict_accuracy": 0.813, "bad_structured_output_rate": 0.0, "cost_per_run_usd": 2.53, "p50_ms": 19500, "p95_ms": 91000},
                    },
                    "arms": results_by_arm,
                }
                out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                print(
                    json.dumps(
                        {
                            "arm": aid,
                            "holdout_acc": results_by_arm[aid]["s10_holdout"]["all_checkpoints"]["verdict_accuracy"],
                            "holdout_reviewer_acc": results_by_arm[aid]["s10_holdout"]["reviewer_samples"]["verdict_accuracy"],
                            "dev_acc": results_by_arm[aid]["s10_dev"]["all_checkpoints"]["verdict_accuracy"],
                            "jb_consistent": results_by_arm[aid]["judgebench_40"]["consistent_accuracy"],
                            "bad_struct": results_by_arm[aid]["meter"]["bad_structured_output_rate"],
                            "p95_ms": results_by_arm[aid]["latency_p95_ms"],
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
        finally:
            _terminate_pg(gw_proc)

    return json.loads(out_json.read_text("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve vLLM + Gateway and run Reviewer & JudgeBench eval gates")
    parser.add_argument("--arms", nargs="*", default=None, help="Subset of arm IDs to run")
    parser.add_argument("--run-root", type=Path, default=DEFAULT_RUN_ROOT)
    parser.add_argument("--evidence-dir", type=Path, default=DEFAULT_EVIDENCE_DIR)
    parser.add_argument("--gateway-addr", default="127.0.0.1:8081")
    parser.add_argument("--vllm-port", type=int, default=18000)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    asyncio.run(run_all(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
