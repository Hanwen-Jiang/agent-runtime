"""Mandatory anti-contamination auditing for Track 1 Reviewer and RAG post-training.

All datasets MUST pass zero-overlap verification before leaving CPU generation
and again before CUDA training starts.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_WS_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")


class LeakageViolationError(AssertionError):
    """Raised when any training record overlaps a frozen eval or holdout cohort."""


def repo_root_from(start: Path | None = None) -> Path:
    """Resolve the agent-runtime repository root reliably."""
    cur = (start or Path(__file__)).resolve()
    for parent in (cur, *cur.parents):
        if (parent / "services" / "py-learning").is_dir() and (parent / "schemas" / "verdict.schema.json").is_file():
            return parent
    raise FileNotFoundError("Could not locate agent-runtime repository root")


def normalize_text(text: str) -> str:
    return _WS_RE.sub(" ", str(text or "").strip().lower())


def text_sha256(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def token_ngrams(text: str, n: int = 5) -> frozenset[tuple[str, ...]]:
    tokens = _TOKEN_RE.findall(normalize_text(text))
    if len(tokens) < n:
        return frozenset({tuple(tokens)}) if tokens else frozenset()
    return frozenset(tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1))


def jaccard_similarity(a: frozenset[tuple[str, ...]], b: frozenset[tuple[str, ...]]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / len(a | b)


@dataclass(frozen=True)
class LeakageReport:
    scope: str
    checked_records: int
    overlap_count: int
    violations: tuple[str, ...] = ()
    registry_counts: Mapping[str, int] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return self.overlap_count == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "scope": self.scope,
            "checked_records": self.checked_records,
            "overlap_count": self.overlap_count,
            "passed": self.passed,
            "violations": list(self.violations),
            "registry_counts": dict(self.registry_counts),
        }


def _extract_reviewer_texts(rec: Mapping[str, Any]) -> tuple[str, list[str]]:
    """Extract sample ID and candidate texts from SFT/DPO/raw reviewer records."""
    sample_id = str(rec.get("source_id") or rec.get("id") or rec.get("case_id") or "")
    texts: list[str] = []
    for key in ("goal", "question", "prompt_text", "user_text"):
        val = rec.get(key)
        if isinstance(val, str) and val.strip():
            texts.append(val)
    messages = rec.get("messages") or rec.get("prompt")
    if isinstance(messages, list):
        for msg in messages:
            if isinstance(msg, Mapping) and msg.get("role") == "user":
                content = str(msg.get("content") or msg.get("text") or "")
                if content.strip():
                    texts.append(content)
    return sample_id, texts


class ReviewerForbiddenRegistry:
    """Forbidden fingerprint registry covering S-10 (dev+holdout), JudgeBench, RewardBench2 & SWE-mini50."""

    def __init__(
        self,
        *,
        forbidden_ids: set[str],
        forbidden_goals: set[str],
        forbidden_question_hashes: set[str],
        forbidden_question_prefixes: set[str],
        forbidden_checkpoint_hashes: set[str],
        ngram_entries: list[tuple[str, frozenset[tuple[str, ...]]]],
        registry_counts: dict[str, int],
    ) -> None:
        self.forbidden_ids = forbidden_ids
        self.forbidden_goals = forbidden_goals
        self.forbidden_question_hashes = forbidden_question_hashes
        self.forbidden_question_prefixes = forbidden_question_prefixes
        self.forbidden_checkpoint_hashes = forbidden_checkpoint_hashes
        self.ngram_entries = ngram_entries
        self.registry_counts = registry_counts

    @classmethod
    def from_repo(
        cls,
        repo_root: Path | None = None,
        *,
        eval_cache_dir: Path | None = None,
    ) -> ReviewerForbiddenRegistry:
        root = repo_root_from(repo_root)
        evalsets = root / "services" / "py-learning" / "evalsets"

        forbidden_ids: set[str] = set()
        forbidden_goals: set[str] = set()
        forbidden_q_hashes: set[str] = set()
        forbidden_q_prefixes: set[str] = set()
        forbidden_cp_hashes: set[str] = set()
        ngram_entries: list[tuple[str, frozenset[tuple[str, ...]]]] = []

        # 1. S-10 reviewer_samples + task_cases (BOTH dev and holdout)
        s10_count = 0
        for sub in ("reviewer_samples", "task_cases"):
            for path in sorted((evalsets / "task-loop" / sub).glob("*.json")):
                data = json.loads(path.read_text("utf-8"))
                cid = str(data.get("id") or path.stem)
                forbidden_ids.add(cid)
                cps = [data["checkpoint"]] if data.get("kind") == "reviewer" else list(data.get("rounds") or [])
                for idx, cp in enumerate(cps, start=1):
                    s10_count += 1
                    if data.get("kind") == "task":
                        forbidden_ids.add(f"{cid}#round{idx}")
                    ts = cp.get("task_state") or {}
                    if tid := ts.get("task_id"):
                        forbidden_ids.add(str(tid))
                    goal = str(ts.get("goal") or "")
                    if goal:
                        norm_g = normalize_text(goal)
                        forbidden_goals.add(norm_g)
                        forbidden_q_hashes.add(text_sha256(goal))
                        grams = token_ngrams(goal)
                        if len(grams) >= 3:
                            ngram_entries.append((f"s10:{cid}", grams))
                    cp_digest = canonical_sha256(
                        {"goal": goal, "stage": cp.get("stage"), "results": cp.get("results")}
                    )
                    forbidden_cp_hashes.add(cp_digest)

        # 2. Public frozen cohorts (JudgeBench, RewardBench2, SWE-bench Verified)
        jb_count = 0
        rb_count = 0
        swe_count = 0

        def _ingest_public_jsonl(path: Path, tag: str) -> int:
            if not path.is_file():
                return 0
            count = 0
            for line in path.read_text("utf-8").split("\n"):
                if not line.strip():
                    continue
                row = json.loads(line)
                count += 1
                if rid := row.get("id") or row.get("pair_id") or row.get("instance_id"):
                    forbidden_ids.add(str(rid))
                q = str(row.get("question") or row.get("prompt") or "")
                if q:
                    norm_q = normalize_text(q)
                    forbidden_q_hashes.add(text_sha256(q))
                    if len(norm_q) >= 48:
                        forbidden_q_prefixes.add(norm_q[:80])
                    grams = token_ngrams(q)
                    if len(grams) >= 4:
                        ngram_entries.append((f"{tag}:{rid}", grams))
            return count

        jb_count += _ingest_public_jsonl(evalsets / "public" / "judgebench.jsonl", "judgebench")
        rb_count += _ingest_public_jsonl(evalsets / "public" / "rewardbench2.jsonl", "rewardbench2")
        swe_count += _ingest_public_jsonl(evalsets / "public" / "swebench-verified.jsonl", "swebench")

        cache_base = eval_cache_dir or (Path.home() / ".cache" / "agentruntime-evals" / "judgebench")
        if cache_base.is_dir():
            for jb_file in sorted(cache_base.rglob("*.jsonl")):
                jb_count += _ingest_public_jsonl(jb_file, "judgebench_cache")

        return cls(
            forbidden_ids=forbidden_ids,
            forbidden_goals=forbidden_goals,
            forbidden_question_hashes=forbidden_q_hashes,
            forbidden_question_prefixes=forbidden_q_prefixes,
            forbidden_checkpoint_hashes=forbidden_cp_hashes,
            ngram_entries=ngram_entries,
            registry_counts={
                "s10_checkpoints": s10_count,
                "judgebench_rows": jb_count,
                "rewardbench2_rows": rb_count,
                "swebench_rows": swe_count,
                "forbidden_ids": len(forbidden_ids),
            },
        )

    def audit_reviewer_records(
        self,
        records: Iterable[Mapping[str, Any]],
        *,
        jaccard_threshold: float = 0.70,
        raise_on_leak: bool = True,
    ) -> LeakageReport:
        violations: list[str] = []
        checked = 0
        for idx, rec in enumerate(records):
            checked += 1
            sample_id, texts = _extract_reviewer_texts(rec)
            if sample_id and sample_id in self.forbidden_ids:
                violations.append(f"record[{idx}] forbidden sample/task id: {sample_id}")
                continue
            if cp_hash := rec.get("checkpoint_sha256"):
                if str(cp_hash) in self.forbidden_checkpoint_hashes:
                    violations.append(f"record[{idx}] matches frozen S-10 checkpoint hash")
                    continue
            matched = False
            for text in texts:
                norm = normalize_text(text)
                h = text_sha256(text)
                if h in self.forbidden_question_hashes:
                    violations.append(f"record[{idx}] exact text hash match ({sample_id or 'unknown'})")
                    matched = True
                    break
                for goal in self.forbidden_goals:
                    if len(goal) >= 10 and goal in norm:
                        violations.append(f"record[{idx}] contains forbidden S-10 goal: {goal!r}")
                        matched = True
                        break
                if matched:
                    break
                for pref in self.forbidden_question_prefixes:
                    if pref in norm:
                        violations.append(f"record[{idx}] matches forbidden JudgeBench prefix")
                        matched = True
                        break
                if matched:
                    break
                if len(norm) >= 32:
                    rec_grams = token_ngrams(norm)
                    if len(rec_grams) >= 5:
                        for tag, ref_grams in self.ngram_entries:
                            if jaccard_similarity(rec_grams, ref_grams) >= jaccard_threshold:
                                violations.append(f"record[{idx}] high 5-gram similarity with {tag}")
                                matched = True
                                break
                if matched:
                    break
        report = LeakageReport(
            scope="reviewer_sft_dpo",
            checked_records=checked,
            overlap_count=len(violations),
            violations=tuple(violations[:50]),
            registry_counts=self.registry_counts,
        )
        if raise_on_leak and not report.passed:
            raise LeakageViolationError(
                f"Reviewer leakage guard detected {report.overlap_count} overlapping records: {report.violations[:5]}"
            )
        return report


class RagForbiddenRegistry:
    """Forbidden file, symbol, and question registry for Developer RAG (48 val + 33 reserve + 24 dev-qa-heldout)."""

    def __init__(
        self,
        *,
        forbidden_files: set[str],
        forbidden_file_symbols: set[tuple[str, str]],
        forbidden_question_hashes: set[str],
        registry_counts: dict[str, int],
    ) -> None:
        self.forbidden_files = forbidden_files
        self.forbidden_file_symbols = forbidden_file_symbols
        self.forbidden_question_hashes = forbidden_question_hashes
        self.registry_counts = registry_counts

    @staticmethod
    def norm_rel_path(path: str) -> str:
        return str(path or "").replace("\\", "/").lstrip("./").strip()

    @classmethod
    def from_repo(cls, repo_root: Path | None = None) -> RagForbiddenRegistry:
        root = repo_root_from(repo_root)
        rag_dir = root / "docs" / "plan" / "evidence" / "resume-exp-20261123" / "developer-rag"
        dev_qa_path = root / "services" / "py-learning" / "evalsets" / "memory-rag" / "dev-qa-heldout.jsonl"

        forbidden_files: set[str] = set()
        forbidden_file_symbols: set[tuple[str, str]] = set()
        forbidden_q_hashes: set[str] = set()

        cohort_q = 0
        reserve_q = 0
        devqa_q = 0

        for fname, is_reserve in (("cohort.json", False), ("reserve.json", True)):
            p = rag_dir / fname
            if not p.is_file():
                raise FileNotFoundError(f"Missing required Developer RAG manifest: {p}")
            data = json.loads(p.read_text("utf-8"))
            for q in data.get("questions") or []:
                if is_reserve:
                    reserve_q += 1
                else:
                    cohort_q += 1
                for fkey in ("gold_file", "test_file"):
                    if rel := cls.norm_rel_path(str(q.get(fkey) or "")):
                        forbidden_files.add(rel)
                sym = str(q.get("symbol") or "").strip()
                gold = cls.norm_rel_path(str(q.get("gold_file") or ""))
                mod = str(q.get("module") or "").strip()
                if gold and sym:
                    forbidden_file_symbols.add((gold, sym))
                if mod and sym:
                    forbidden_file_symbols.add((mod, sym))
                if qtext := str(q.get("question") or ""):
                    forbidden_q_hashes.add(text_sha256(qtext))

        if dev_qa_path.is_file():
            for line in dev_qa_path.read_text("utf-8").split("\n"):
                if not line.strip():
                    continue
                row = json.loads(line)
                devqa_q += 1
                for ef in row.get("expected_files") or []:
                    if rel := cls.norm_rel_path(str(ef)):
                        forbidden_files.add(rel)
                if qtext := str(row.get("question") or ""):
                    forbidden_q_hashes.add(text_sha256(qtext))

        return cls(
            forbidden_files=forbidden_files,
            forbidden_file_symbols=forbidden_file_symbols,
            forbidden_question_hashes=forbidden_q_hashes,
            registry_counts={
                "cohort_questions": cohort_q,
                "reserve_questions": reserve_q,
                "devqa_questions": devqa_q,
                "forbidden_files": len(forbidden_files),
                "forbidden_file_symbols": len(forbidden_file_symbols),
            },
        )

    def is_file_allowed(self, rel_path: str) -> bool:
        return self.norm_rel_path(rel_path) not in self.forbidden_files

    def audit_rag_records(
        self,
        records: Iterable[Mapping[str, Any]],
        *,
        raise_on_leak: bool = True,
    ) -> LeakageReport:
        violations: list[str] = []
        checked = 0
        for idx, rec in enumerate(records):
            checked += 1
            query = str(rec.get("query") or "")
            if query and text_sha256(query) in self.forbidden_question_hashes:
                violations.append(f"record[{idx}] matches forbidden RAG question")
                continue
            files_to_check: Sequence[str] = [
                str(rec.get("caller_file") or ""),
                str(rec.get("target_file") or ""),
                str(rec.get("passage_file") or ""),
                *[str(f) for f in (rec.get("files") or ())],
            ]
            for f in files_to_check:
                norm = self.norm_rel_path(f)
                if norm and norm in self.forbidden_files:
                    violations.append(f"record[{idx}] touches forbidden RAG file: {norm}")
                    break
            else:
                sym = str(rec.get("symbol") or "").strip()
                tfile = self.norm_rel_path(str(rec.get("target_file") or ""))
                tmod = str(rec.get("target_module") or "").strip()
                if sym and ((tfile, sym) in self.forbidden_file_symbols or (tmod, sym) in self.forbidden_file_symbols):
                    violations.append(f"record[{idx}] touches forbidden (file/module, symbol): {(tfile or tmod, sym)}")
        report = LeakageReport(
            scope="rag_reranker",
            checked_records=checked,
            overlap_count=len(violations),
            violations=tuple(violations[:50]),
            registry_counts=self.registry_counts,
        )
        if raise_on_leak and not report.passed:
            raise LeakageViolationError(
                f"RAG leakage guard detected {report.overlap_count} overlapping records: {report.violations[:5]}"
            )
        return report
