"""Unit tests for AST homonymous symbol hard-negative dataset generator."""

from __future__ import annotations

import json
from pathlib import Path

from agentruntime_learning.post_training.rag_hard_negatives import generate_rag_datasets


def test_generate_rag_datasets_extracts_homonymous_hard_negatives_and_audits(tmp_path: Path) -> None:
    extra_repo = tmp_path / "sample_repo"
    (extra_repo / "pkg_a").mkdir(parents=True)
    (extra_repo / "pkg_b").mkdir(parents=True)
    (extra_repo / "tests").mkdir(parents=True)

    (extra_repo / "pkg_a" / "alpha.py").write_text(
        "def compute_metric(alpha_rows):\n"
        "    '''Compute metric for alpha billing module.'''\n"
        "    return len(alpha_rows) * 2\n\n"
        "def helper_alpha(x):\n"
        "    return x + 1\n",
        encoding="utf-8",
    )
    (extra_repo / "pkg_b" / "beta.py").write_text(
        "def compute_metric(beta_events):\n"
        "    '''Compute metric for beta telemetry events.'''\n"
        "    return sum(beta_events)\n",
        encoding="utf-8",
    )
    (extra_repo / "tests" / "test_alpha_billing.py").write_text(
        "from pkg_a.alpha import compute_metric\n\n"
        "def test_alpha_billing_count():\n"
        "    assert compute_metric([1, 2]) == 4\n",
        encoding="utf-8",
    )

    out_dir = tmp_path / "out"
    manifest = generate_rag_datasets(
        out_dir=out_dir,
        extra_roots=[extra_repo],
        include_default_roots=False,
        max_groups=100,
        max_negatives=4,
        seed=7,
    )
    assert manifest["leakage_audit"]["overlap_count"] == 0
    assert manifest["counts"]["total_pairs"] > 0
    assert manifest["label_breakdown"].get("homonymous_symbol", 0) > 0

    all_rows = [
        json.loads(line)
        for p in (out_dir / "rag_reranker_train.jsonl", out_dir / "rag_reranker_val.jsonl")
        for line in p.read_text("utf-8").splitlines()
        if line.strip()
    ]
    alpha_groups = [r for r in all_rows if r["symbol"] == "compute_metric" and r["target_file"] == "pkg_a/alpha.py"]
    assert any(r["label"] == 1.0 for r in alpha_groups)
    assert any(
        r["label"] == 0.0 and r["neg_kind"] == "homonymous_symbol" and r["passage_file"] == "pkg_b/beta.py"
        for r in alpha_groups
    )

    repo_out = tmp_path / "repo_out"
    repo_manifest = generate_rag_datasets(
        out_dir=repo_out,
        include_default_roots=True,
        max_groups=150,
        max_negatives=4,
        seed=20261201,
    )
    assert repo_manifest["leakage_audit"]["overlap_count"] == 0
    assert repo_manifest["counts"]["total_pairs"] > 200
