"""Controlled Developer RAG Reranker evaluation on frozen 48-validation & 33-reserve held-out sets.

Evaluates 4 arms against the exact Git revision 5af1d890195dda4524634b33fd81beb414467079 index:
- Arm B: Existing full-question recall + `_prioritize_symbol`
- Arm C: Explicit bare-symbol lookup (`symbol_query`, no Cross-Encoder)
- Arm D0: `code_nav_rerank_ambiguity_only=True` + zero-shot `BAAI/bge-reranker-v2-m3`
- Arm D1: `code_nav_rerank_ambiguity_only=True` + AST hard-negative fine-tuned `cand-reranker-bge-v2m3`

Uses a persistent `.venv-train` Cross-Encoder worker over stdio JSONL so `agent-runtime`'s
locked uv environment (`tree-sitter==0.26.0`, `llama-index-core==0.14.25`) stays untouched.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import itertools
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

_SRC_ROOT = str(Path(__file__).resolve().parents[2])
if _SRC_ROOT not in sys.path:
    sys.path.insert(0, _SRC_ROOT)

from agentruntime_learning.post_training.leakage_guard import repo_root_from

REV = "5af1d890195dda4524634b33fd81beb414467079"
DEFAULT_TRAIN_PY = "/home/hanwen/ml-lab/.venv-train/bin/python"
DEFAULT_FINETUNED_DIR = "/home/hanwen/ml-lab/runs/track1-runtime/reranker-bge-v2m3"
DEFAULT_OUT_PATH = Path("docs/plan/evidence/post-training-20261201/rag-reranker-eval.json")


def _wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def _worker_main(model_path: str, device: str, max_length: int) -> int:
    """Persistent stdin/stdout JSONL cross-encoder scorer running in .venv-train."""
    os.environ.setdefault("HF_HOME", "/home/hanwen/ml-lab/hf-cache")
    os.environ.setdefault("HUGGINGFACE_HUB_CACHE", "/home/hanwen/ml-lab/hf-cache/hub")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    use_device = device
    if use_device == "auto":
        use_device = "cuda" if torch.cuda.is_available() else "cpu"

    tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
    dtype = torch.bfloat16 if use_device.startswith("cuda") else torch.float32
    model = AutoModelForSequenceClassification.from_pretrained(
        model_path, local_files_only=True, torch_dtype=dtype
    ).to(use_device)
    model.eval()
    print(json.dumps({"ready": True, "device": use_device, "model": model_path}), flush=True)

    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        if req.get("cmd") == "quit":
            break
        query = str(req["query"])
        passages = list(req["passages"])
        if not passages:
            print(json.dumps({"scores": []}), flush=True)
            continue
        scores: list[float] = []
        with torch.inference_mode():
            for start in range(0, len(passages), 16):
                batch = passages[start : start + 16]
                enc = tokenizer(
                    [query] * len(batch),
                    batch,
                    padding=True,
                    truncation=True,
                    max_length=max_length,
                    return_tensors="pt",
                )
                enc = {k: v.to(use_device) for k, v in enc.items()}
                logits = model(**enc).logits.squeeze(-1).float()
                probs = torch.sigmoid(logits).detach().cpu().tolist()
                if isinstance(probs, float):
                    probs = [probs]
                scores.extend(float(x) for x in probs)
        print(json.dumps({"scores": scores}), flush=True)
    return 0


class SubprocessReranker:
    """Async rerank callable backed by a persistent .venv-train Cross-Encoder process."""

    def __init__(self, python_bin: str, model_path: str, device: str = "auto", max_length: int = 1024) -> None:
        self._proc = subprocess.Popen(
            [
                python_bin,
                str(Path(__file__).resolve()),
                "--worker",
                "--worker-model",
                model_path,
                "--device",
                device,
                "--max-length",
                str(max_length),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert self._proc.stdout is not None and self._proc.stdin is not None
        ready_line = self._proc.stdout.readline().strip()
        if not ready_line:
            err = self._proc.stderr.read() if self._proc.stderr else ""
            raise RuntimeError(f"Cross-Encoder worker failed to start for {model_path}: {err}")
        self.ready_info = json.loads(ready_line)
        self._lock = asyncio.Lock()

    async def __call__(self, _identity: Any, query: str, passages: list[str] | tuple[str, ...]) -> list[float]:
        async with self._lock:
            assert self._proc.stdin is not None and self._proc.stdout is not None
            self._proc.stdin.write(json.dumps({"query": query, "passages": list(passages)}, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()
            resp = json.loads(self._proc.stdout.readline())
            return [float(x) for x in resp["scores"]]

    def close(self) -> None:
        if self._proc.poll() is None:
            try:
                assert self._proc.stdin is not None
                self._proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                self._proc.stdin.flush()
                self._proc.stdin.close()
            except Exception:
                pass
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=5)


async def evaluate_rag(
    *,
    repo_root: Path,
    train_python: str,
    zeroshot_model: str,
    finetuned_model: str,
    device: str,
    max_length: int,
    repeats: int,
) -> dict[str, Any]:
    from agentruntime_core.dev.relational_store import SQLiteRelationalStoreProvider
    from agentruntime_core.dev.vector_store import InMemoryVectorStoreProvider
    from agentruntime_core.providers.relational_store import Migration
    from agentruntime_memory.embedding import HashingEmbedder
    from agentruntime_memory.identity import Identity
    from agentruntime_memory.knowledge import CatalogAuthorizer, KnowledgeService
    from agentruntime_memory.metrics import MemoryMetricsRegistry
    from agentruntime_memory.retrieval import RetrievalEngine
    from agentruntime_memory.retrieval import engine as engine_module
    from agentruntime_worker.files.code import code_read
    from agentruntime_worker.files.models import Context

    rag_dir = repo_root / "docs" / "plan" / "evidence" / "resume-exp-20261123" / "developer-rag"
    cohort = json.loads((rag_dir / "cohort.json").read_text("utf-8"))
    reserve = json.loads((rag_dir / "reserve.json").read_text("utf-8"))

    acl = Migration(
        719,
        "developer_rag_catalog_fixture",
        (
            "CREATE TABLE runtime_files(file_id TEXT PRIMARY KEY,workspace_id TEXT,created_by TEXT,lifecycle TEXT)",
            "CREATE TABLE runtime_file_versions(version_id TEXT PRIMARY KEY,file_id TEXT)",
            "CREATE TABLE runtime_file_grants(file_id TEXT,workspace_id TEXT,subject_type TEXT,subject_id TEXT,permission TEXT)",
        ),
    )
    identity = Identity("rag_eval", "owner", "work")
    params = {"collection_id": "repository", "generation": "snapshot"}
    version = "offline-hash-64"

    def digest(b: bytes) -> str:
        return hashlib.sha256(b).hexdigest()

    def read_git(rel_path: str) -> bytes:
        return subprocess.check_output(["git", "show", f"{REV}:{rel_path}"], cwd=repo_root)

    def build_corpus(root: Path) -> tuple[list[dict[str, Any]], dict[str, tuple[str, bytes]]]:
        docs, files = [], {}
        for rel_path in cohort["source_paths"]:
            content = read_git(rel_path)
            p = root / rel_path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content)
            parsed = code_read(Context(p, root, root.parent, {}, {}, "read"), lambda ctx: None)
            if not parsed or parsed["status"] != "ready":
                raise ValueError(f"Expected ready structural parse for {rel_path}")
            if not any(b["text"].strip() for b in parsed["blocks"]):
                continue
            ver = "v_" + digest(rel_path.encode())
            docs.append({"version_id": ver, "representation_id": "rep_" + digest(content), "blocks": parsed["blocks"]})
            files[ver] = (rel_path, content)
        return docs, files

    def rank_of(top: list[dict[str, Any]], case: dict[str, Any]) -> int | None:
        ranks = [
            i
            for i, hit in enumerate(top, 1)
            if hit["file"] == case["gold_file"] and hit["start_line"] <= case["gold_line"] <= hit["end_line"]
        ]
        return min(ranks, default=None)

    def summarize(rows: list[dict[str, Any]], arm: str) -> dict[str, Any]:
        ranks = [r[arm]["rank"] for r in rows]
        elapsed = sorted(t for r in rows for t in r[arm]["search_ms"])
        n = len(ranks)
        hit1 = ranks.count(1)
        hit8 = sum(x is not None for x in ranks)
        rerank_calls = sum(1 for r in rows if r[arm].get("reranked"))
        return {
            "cases": n,
            "hit1": hit1,
            "hit1_rate": round(hit1 / n, 4),
            "hit1_wilson_95ci": _wilson_ci(hit1, n),
            "hit8": hit8,
            "hit8_rate": round(hit8 / n, 4),
            "hit8_wilson_95ci": _wilson_ci(hit8, n),
            "mrr8": round(sum(1 / x for x in ranks if x) / n, 6),
            "p50_ms": round(statistics.median(elapsed), 3),
            "p95_ms": round(elapsed[math.ceil(len(elapsed) * 0.95) - 1], 3),
            "timed_searches": len(elapsed),
            "rerank_triggered_cases": rerank_calls,
            "rerank_skip_rate": round(1.0 - (rerank_calls / n), 4) if n else 0.0,
        }

    r_zero = SubprocessReranker(train_python, zeroshot_model, device=device, max_length=max_length)
    r_ft = SubprocessReranker(train_python, finetuned_model, device=device, max_length=max_length)

    try:
        with tempfile.TemporaryDirectory(prefix="rag-posttrain-eval-") as tmp:
            root = Path(tmp)
            docs, files = build_corpus(root / "src")
            db = SQLiteRelationalStoreProvider(root / "db")
            await db.migrate((acl,))
            async with db.bind(identity.tenant_context()).transaction() as tx:
                for ver in files:
                    await tx.execute("INSERT INTO runtime_files VALUES($1,$2,$3,'active')", (ver, identity.workspace_id, identity.user_id))
                    await tx.execute("INSERT INTO runtime_file_versions VALUES($1,$2)", (ver, ver))

            vectors = InMemoryVectorStoreProvider()
            embedder = HashingEmbedder(version=version)
            auth = CatalogAuthorizer(db)

            svc_base = KnowledgeService(RetrievalEngine(vectors=vectors, embedder=embedder, relational=db, authorize=auth))
            svc_d0 = KnowledgeService(
                RetrievalEngine(
                    vectors=vectors,
                    embedder=embedder,
                    relational=db,
                    authorize=auth,
                    rerank=r_zero,
                    code_nav_rerank_ambiguity_only=True,
                    metrics=MemoryMetricsRegistry(),
                )
            )
            svc_d1 = KnowledgeService(
                RetrievalEngine(
                    vectors=vectors,
                    embedder=embedder,
                    relational=db,
                    authorize=auth,
                    rerank=r_ft,
                    code_nav_rerank_ambiguity_only=True,
                    metrics=MemoryMetricsRegistry(),
                )
            )
            await svc_base.engine.setup()
            staged = await svc_base.execute(identity, "index", {**params, "documents": docs})

            async def run_search(arm: str, query: str, who: Identity = identity) -> tuple[dict[str, Any], float]:
                t_start = time.perf_counter_ns()
                if arm == "B":
                    res = await svc_base.execute(who, "search", {**params, "query": query, "embedding_version": version, "limit": 8})
                elif arm == "C":
                    term = engine_module._definition_symbol(query) or query
                    res = await svc_base.execute(who, "search", {**params, "query": term, "embedding_version": version, "limit": 8})
                elif arm == "D0":
                    res = await svc_d0.execute(who, "search", {**params, "query": query, "embedding_version": version, "limit": 8})
                elif arm == "D1":
                    res = await svc_d1.execute(who, "search", {**params, "query": query, "embedding_version": version, "limit": 8})
                else:
                    raise ValueError(arm)
                return res, round((time.perf_counter_ns() - t_start) / 1e6, 3)

            async def resolve_hits(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
                if not hits:
                    return []
                ev = (await svc_base.execute(identity, "resolve", {**params, "node_ids": [h["id"] for h in hits]}))["evidence"]
                out = []
                for e in ev:
                    rel_p, blob = files[e["version_id"]]
                    anc = e["anchor"]
                    assert digest(blob[anc["start_byte"] : anc["end_byte"]]) == e["quote_hash"] == digest(e["text"].encode())
                    out.append(
                        {
                            "id": e["id"],
                            "file": rel_p,
                            "start_line": anc["start_line"],
                            "end_line": anc["end_line"],
                            "symbol": anc.get("symbol"),
                            "quote_sha256": e["quote_hash"],
                        }
                    )
                return out

            # Warmup all 4 arms + Cross-Encoders
            for arm in ("B", "C", "D0", "D1"):
                await run_search(arm, "Find the definition of `score_case` used by warmup.")

            splits = {
                "validation_48": [q for q in cohort["questions"] if q["split"] == "validation"],
                "reserve_33": list(reserve["questions"]),
            }
            arms = ("B", "C", "D0", "D1")
            arm_perms = list(itertools.permutations(arms))

            split_outputs: dict[str, Any] = {}
            for split_name, cases in splits.items():
                rows = []
                controls = []
                for idx, case in enumerate(cases):
                    rec: dict[str, Any] = {
                        "id": case["id"],
                        "symbol": case["symbol"],
                        "gold_file": case["gold_file"],
                        "gold_line": case["gold_line"],
                    }
                    for rep in range(repeats):
                        order = arm_perms[(idx + rep * 3) % len(arm_perms)]
                        for arm in order:
                            res, ms = await run_search(arm, case["question"])
                            hits = res["hits"]
                            if rep == 0:
                                top8 = await resolve_hits(hits)
                                rec[arm] = {
                                    "rank": rank_of(top8, case),
                                    "top3": [{"file": x["file"], "start_line": x["start_line"], "end_line": x["end_line"]} for x in top8[:3]],
                                    "reranked": bool(res["retrieval"].get("reranked")),
                                    "rerank_skipped": res["retrieval"].get("rerank_skipped", ""),
                                    "search_ms": [],
                                }
                            rec[arm]["search_ms"].append(ms)
                    rows.append(rec)
                    if idx % 4 == 0:
                        sym = case["symbol"]
                        for kind, q in (
                            ("bare", sym),
                            ("behaviour", f"调用 `{sym}` 后，怎样校验返回结果？"),
                            ("multiple", f"找 `{sym}` 与 `another_fn` 的定义"),
                        ):
                            top_ids = [[h["id"] for h in (await run_search(arm, q))[0]["hits"]] for arm in arms]
                            controls.append(
                                {
                                    "id": case["id"],
                                    "kind": kind,
                                    "identical_all_arms": len({tuple(x) for x in top_ids}) == 1,
                                }
                            )

                # Paired C vs D1 flip analysis
                flips_c_to_d1 = []
                for r in rows:
                    c_hit = r["C"]["rank"] == 1
                    d1_hit = r["D1"]["rank"] == 1
                    if c_hit != d1_hit or r["C"]["rank"] != r["D1"]["rank"]:
                        flips_c_to_d1.append(
                            {
                                "id": r["id"],
                                "symbol": r["symbol"],
                                "rank_B": r["B"]["rank"],
                                "rank_C": r["C"]["rank"],
                                "rank_D0": r["D0"]["rank"],
                                "rank_D1": r["D1"]["rank"],
                            }
                        )

                denied = Identity("rag_eval", "unshared_reader", "work")
                unauth = {arm: len((await run_search(arm, cases[0]["question"], denied))[0]["hits"]) for arm in arms}
                assert not any(unauth.values())
                assert all(c["identical_all_arms"] for c in controls)

                split_outputs[split_name] = {
                    "cases": len(rows),
                    "metrics": {arm: summarize(rows, arm) for arm in arms},
                    "controls_total": len(controls),
                    "controls_all_identical": all(c["identical_all_arms"] for c in controls),
                    "unauthorized_results": unauth,
                    "rank_changes_vs_C": flips_c_to_d1,
                    "rows": rows,
                }

            await db.aclose()

        return {
            "revision": REV,
            "device_requested": device,
            "worker_zeroshot": r_zero.ready_info,
            "worker_finetuned": r_ft.ready_info,
            "measured_on": [platform.machine(), platform.system(), platform.python_version()],
            "index": {"files": len(files), "chunks": staged["chunks"]},
            "repeats": repeats,
            "splits": split_outputs,
        }
    finally:
        r_zero.close()
        r_ft.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Developer RAG Reranker on frozen 48/33 held-out sets")
    parser.add_argument("--worker", action="store_true", help="Internal cross-encoder worker mode")
    parser.add_argument("--worker-model", default="BAAI/bge-reranker-v2-m3")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--max-length", type=int, default=1024)
    parser.add_argument("--train-python", default=DEFAULT_TRAIN_PY)
    parser.add_argument("--zeroshot-model", default="BAAI/bge-reranker-v2-m3")
    parser.add_argument("--finetuned-model", default=DEFAULT_FINETUNED_DIR)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH)
    args = parser.parse_args()

    if args.worker:
        return _worker_main(args.worker_model, args.device, args.max_length)

    root = repo_root_from()
    result = asyncio.run(
        evaluate_rag(
            repo_root=root,
            train_python=args.train_python,
            zeroshot_model=args.zeroshot_model,
            finetuned_model=args.finetuned_model,
            device=args.device,
            max_length=args.max_length,
            repeats=args.repeats,
        )
    )
    out_path = args.out if args.out.is_absolute() else root / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {
        sname: {
            arm: {k: v for k, v in m.items() if k != "hit1_wilson_95ci"}
            for arm, m in sdata["metrics"].items()
        }
        for sname, sdata in result["splits"].items()
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
