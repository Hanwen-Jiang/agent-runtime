"""Unit tests for Track 1 anti-contamination leakage guard."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentruntime_learning.post_training.leakage_guard import (
    LeakageViolationError,
    RagForbiddenRegistry,
    ReviewerForbiddenRegistry,
    repo_root_from,
)


def test_reviewer_registry_passes_clean_and_rejects_s10_and_judgebench() -> None:
    root = repo_root_from()
    reg = ReviewerForbiddenRegistry.from_repo(root)
    assert reg.registry_counts["s10_checkpoints"] >= 24
    assert reg.registry_counts["judgebench_rows"] >= 40

    clean = [
        {
            "id": "rt_clean_0001",
            "goal": "修复 Go gRPC 拦截器的 JWT 租户校验并运行 go test",
            "messages": [{"role": "user", "content": "检查 go_grpc_auth 改动与测试退出码"}],
        }
    ]
    report = reg.audit_reviewer_records(clean, raise_on_leak=True)
    assert report.passed
    assert report.overlap_count == 0

    # Inject an S-10 sample ID
    with pytest.raises(LeakageViolationError):
        reg.audit_reviewer_records([{"id": "rs_done_report_verified", "goal": "other"}], raise_on_leak=True)

    # Inject an S-10 goal string
    s10_sample = json.loads(
        (root / "services/py-learning/evalsets/task-loop/reviewer_samples/rs_done_report_verified.json").read_text("utf-8")
    )
    goal = s10_sample["checkpoint"]["task_state"]["goal"]
    with pytest.raises(LeakageViolationError):
        reg.audit_reviewer_records(
            [{"id": "rt_fake", "messages": [{"role": "user", "content": f"任务目标：{goal}"}]}],
            raise_on_leak=True,
        )

    # Inject a frozen JudgeBench question
    first_jb = json.loads(
        (root / "services/py-learning/evalsets/public/judgebench.jsonl").read_text("utf-8").splitlines()[0]
    )
    with pytest.raises(LeakageViolationError):
        reg.audit_reviewer_records(
            [{"id": "jb_leak", "question": first_jb["question"]}],
            raise_on_leak=True,
        )


def test_rag_registry_passes_clean_and_rejects_heldout_files_and_symbols() -> None:
    root = repo_root_from()
    reg = RagForbiddenRegistry.from_repo(root)
    assert reg.registry_counts["cohort_questions"] == 72
    assert reg.registry_counts["reserve_questions"] == 33
    assert reg.registry_counts["devqa_questions"] == 24

    clean = [
        {
            "query": "Where is `synthetic_helper` defined?",
            "caller_file": "services/py-learning/src/agentruntime_learning/post_training/leakage_guard.py",
            "target_file": "services/py-learning/src/agentruntime_learning/post_training/reviewer_dataset.py",
            "target_module": "agentruntime_learning.post_training.reviewer_dataset",
            "passage_file": "services/py-learning/src/agentruntime_learning/post_training/reviewer_dataset.py",
            "symbol": "synthetic_helper",
        }
    ]
    report = reg.audit_rag_records(clean, raise_on_leak=True)
    assert report.passed
    assert report.overlap_count == 0

    # Inject reserve res-20 gold_file
    with pytest.raises(LeakageViolationError):
        reg.audit_rag_records(
            [
                {
                    "query": "Where is `score_case` defined?",
                    "caller_file": "some/caller.py",
                    "target_file": "services/py-learning/src/agentruntime_learning/evals/deepeval_metrics.py",
                    "passage_file": "services/py-learning/src/agentruntime_learning/evals/deepeval_metrics.py",
                    "symbol": "score_case",
                }
            ],
            raise_on_leak=True,
        )

    # Inject dev-qa-heldout expected file
    devqa_row = json.loads(
        (root / "services/py-learning/evalsets/memory-rag/dev-qa-heldout.jsonl").read_text("utf-8").splitlines()[0]
    )
    if devqa_row.get("expected_files"):
        with pytest.raises(LeakageViolationError):
            reg.audit_rag_records(
                [
                    {
                        "query": "uncontaminated query",
                        "caller_file": devqa_row["expected_files"][0],
                        "target_file": "clean/file.py",
                        "symbol": "foo",
                    }
                ],
                raise_on_leak=True,
            )
