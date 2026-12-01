"""AST-based homonymous symbol Hard-Negative dataset generator for Developer RAG Reranker.

Extracts real `from pkg.mod import Symbol` call sites and top-level/method definitions
from non-heldout Python files (enforcing zero overlap with Developer RAG 48/33/24
held-out files and symbols), pairing each contextual definition query with:
- Positive: the actual imported definition snippet (with file path + symbol header)
- Hard Negatives: homonymous definitions of the SAME symbol in other modules
  plus same-file sibling definitions.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import random
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentruntime_learning.post_training.leakage_guard import (
    RagForbiddenRegistry,
    repo_root_from,
)

DEFAULT_OUT_DIR = Path("/home/hanwen/ml-lab/runs/track1-runtime/datasets")
_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "target", "dist", "build", "__pycache__", "gen"})
_MAX_SNIPPET_BYTES = 2400

_QUERY_TEMPLATES = (
    "Find the definition of `{symbol}` used by {context}.",
    "Where is `{symbol}` defined? It is used in {context}.",
    "定位 `{symbol}` 的定义，我在看 {context}。",
    "维护 {context} 时，`{symbol}` 的定义在哪个文件、哪一行？",
    "{caller_module} 里导入调用的 `{symbol}` 定义在哪里？",
    "Where is `{symbol}` imported by {caller_module} defined?",
)


@dataclass(frozen=True)
class SymbolDef:
    repo: str
    module: str
    rel_path: str
    symbol: str
    qualified_symbol: str
    start_line: int
    end_line: int
    snippet: str


def _iter_python_files(root: Path) -> list[Path]:
    out: list[Path] = []
    if not root.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.startswith("."))
        for fname in sorted(filenames):
            if fname.endswith(".py"):
                out.append(Path(dirpath) / fname)
    return out


def _module_name_from_path(rel_posix: str) -> str:
    parts = list(Path(rel_posix).with_suffix("").parts)
    if "src" in parts:
        idx = parts.index("src")
        parts = parts[idx + 1 :]
    elif parts and parts[0] in ("tests", "test", "scripts"):
        pass
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _truncate_utf8(text: str, max_bytes: int = _MAX_SNIPPET_BYTES) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[:max_bytes]
    while cut and (cut[-1] & 0xC0) == 0x80:
        cut = cut[:-1]
    return cut.decode("utf-8", errors="ignore")


def _format_passage(sdef: SymbolDef) -> str:
    return _truncate_utf8(sdef.snippet)


def _extract_defs_and_imports(
    path: Path,
    *,
    repo_name: str,
    rel_posix: str,
) -> tuple[list[SymbolDef], list[tuple[str, str, str]]]:
    """Parse definitions and (caller_context, imported_module, symbol) tuples."""
    try:
        src = path.read_text("utf-8")
        tree = ast.parse(src, filename=rel_posix)
    except (OSError, UnicodeDecodeError, SyntaxError):
        return [], []

    lines = src.splitlines()
    mod_name = _module_name_from_path(rel_posix)
    defs: list[SymbolDef] = []

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = node.lineno
            end = getattr(node, "end_lineno", start) or start
            snippet = "\n".join(lines[start - 1 : end])
            if snippet.strip():
                defs.append(
                    SymbolDef(
                        repo=repo_name,
                        module=mod_name,
                        rel_path=rel_posix,
                        symbol=node.name,
                        qualified_symbol=node.name,
                        start_line=start,
                        end_line=end,
                        snippet=_truncate_utf8(snippet),
                    )
                )
            if isinstance(node, ast.ClassDef):
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        cstart = child.lineno
                        cend = getattr(child, "end_lineno", cstart) or cstart
                        csnip = "\n".join(lines[cstart - 1 : cend])
                        if csnip.strip():
                            defs.append(
                                SymbolDef(
                                    repo=repo_name,
                                    module=mod_name,
                                    rel_path=rel_posix,
                                    symbol=child.name,
                                    qualified_symbol=f"{node.name}.{child.name}",
                                    start_line=cstart,
                                    end_line=cend,
                                    snippet=_truncate_utf8(csnip),
                                )
                            )

    # Map local alias -> (target_module, orig_symbol)
    imported: dict[str, tuple[str, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                if alias.name == "*":
                    continue
                local_name = alias.asname or alias.name
                imported[local_name] = (node.module, alias.name)

    calls: list[tuple[str, str, str]] = []
    if not imported:
        return defs, calls

    # Inspect functions/methods to associate imported symbol usages with caller context
    fn_nodes = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    seen_pairs: set[tuple[str, str, str]] = set()
    for fn in fn_nodes:
        doc = ast.get_docstring(fn) or ""
        first_doc = doc.splitlines()[0].strip() if doc.strip() else ""
        human_fn = re.sub(r"^test_", "", fn.name).replace("_", " ").strip() or fn.name
        ctx_desc = f"{human_fn} ({first_doc[:80]})" if first_doc else f"{mod_name.split('.')[-1]} {human_fn}"
        used_names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
        for name in sorted(used_names):
            if name in imported:
                tgt_mod, orig_sym = imported[name]
                key = (ctx_desc, tgt_mod, orig_sym)
                if key not in seen_pairs:
                    seen_pairs.add(key)
                    calls.append(key)

    # Also capture module-level imports if no function reference existed
    for local_name, (tgt_mod, orig_sym) in sorted(imported.items()):
        ctx_desc = f"{mod_name} {local_name}"
        if not any(c[1] == tgt_mod and c[2] == orig_sym for c in calls):
            calls.append((ctx_desc, tgt_mod, orig_sym))

    return defs, calls


def generate_rag_datasets(
    out_dir: Path = DEFAULT_OUT_DIR,
    *,
    repo_root: Path | None = None,
    extra_roots: Sequence[Path] | None = None,
    include_default_roots: bool = True,
    max_negatives: int = 4,
    max_groups: int = 1200,
    seed: int = 20261201,
) -> dict[str, Any]:
    """Build AST homonymous hard-negative training/validation pairs for Cross-Encoder Reranker."""
    rng = random.Random(seed)
    root = repo_root_from(repo_root)
    registry = RagForbiddenRegistry.from_repo(root)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    scan_roots: list[tuple[str, Path, bool]] = []
    if include_default_roots:
        scan_roots.append(("agent-runtime", root, True))
        if extra_roots is None:
            cd_root = root.parent / "coding-dance"
            if cd_root.is_dir():
                scan_roots.append(("coding-dance", cd_root, False))
    if extra_roots is not None:
        for idx, er in enumerate(extra_roots):
            scan_roots.append((f"extra-{idx}", Path(er), False))

    all_defs: list[SymbolDef] = []
    # (caller_repo, caller_rel, caller_mod, context_desc, target_mod, symbol)
    call_sites: list[tuple[str, str, str, str, str, str]] = []

    scanned_files = 0
    excluded_files = 0
    for repo_name, sroot, apply_forbidden in scan_roots:
        for fpath in _iter_python_files(sroot):
            rel = fpath.relative_to(sroot).as_posix()
            if apply_forbidden and not registry.is_file_allowed(rel):
                excluded_files += 1
                continue
            scanned_files += 1
            defs, calls = _extract_defs_and_imports(fpath, repo_name=repo_name, rel_posix=rel)
            if apply_forbidden:
                defs = [
                    d
                    for d in defs
                    if (d.rel_path, d.symbol) not in registry.forbidden_file_symbols
                    and (d.module, d.symbol) not in registry.forbidden_file_symbols
                ]
            all_defs.extend(defs)
            cmod = _module_name_from_path(rel)
            for ctx_desc, tgt_mod, sym in calls:
                if apply_forbidden and (tgt_mod, sym) in registry.forbidden_file_symbols:
                    continue
                call_sites.append((repo_name, rel, cmod, ctx_desc, tgt_mod, sym))

    by_mod_sym: dict[tuple[str, str], list[SymbolDef]] = defaultdict(list)
    by_sym: dict[str, list[SymbolDef]] = defaultdict(list)
    by_file: dict[str, list[SymbolDef]] = defaultdict(list)
    for d in all_defs:
        if d.module:
            by_mod_sym[(d.module, d.symbol)].append(d)
        by_sym[d.symbol].append(d)
        by_file[d.rel_path].append(d)

    groups: list[dict[str, Any]] = []
    seen_group_keys: set[tuple[str, str, str]] = set()

    # Sort call sites so homonymous multi-module symbols come first!
    def _priority(site: tuple[str, str, str, str, str, str]) -> tuple[int, str, str]:
        _, caller_rel, _, _, tgt_mod, sym = site
        homonyms = {d.rel_path for d in by_sym.get(sym, ())}
        return (0 if len(homonyms) >= 2 else 1, caller_rel, sym)

    for caller_repo, caller_rel, caller_mod, ctx_desc, tgt_mod, sym in sorted(call_sites, key=_priority):
        if len(groups) >= max_groups:
            break
        pos_candidates = [
            d for d in by_mod_sym.get((tgt_mod, sym), ()) if d.qualified_symbol == sym
        ] or by_mod_sym.get((tgt_mod, sym), ())
        if not pos_candidates:
            continue
        pos = pos_candidates[0]
        if caller_repo == "agent-runtime" and not registry.is_file_allowed(pos.rel_path):
            continue
        if (pos.rel_path, sym) in registry.forbidden_file_symbols:
            continue

        gkey = (caller_rel, pos.rel_path, sym)
        if gkey in seen_group_keys:
            continue

        # Build Hard Negatives:
        # 1) Homonymous definitions of the SAME symbol in other modules/files
        homonym_negs = [
            d
            for d in by_sym.get(sym, ())
            if d.rel_path != pos.rel_path and d.snippet != pos.snippet
        ]
        # 2) Same-file / same-module sibling definitions
        sibling_negs = [
            d
            for d in by_file.get(pos.rel_path, ())
            if d.symbol != pos.symbol and d.snippet != pos.snippet
        ]

        negs: list[tuple[SymbolDef, str]] = []
        seen_snips = {pos.snippet}
        for d in homonym_negs:
            if d.snippet not in seen_snips:
                seen_snips.add(d.snippet)
                negs.append((d, "homonymous_symbol"))
                if len(negs) >= max_negatives:
                    break
        if len(negs) < max_negatives:
            rng.shuffle(sibling_negs)
            for d in sibling_negs:
                if d.snippet not in seen_snips:
                    seen_snips.add(d.snippet)
                    negs.append((d, "same_file_sibling"))
                    if len(negs) >= max_negatives:
                        break
        if not negs:
            continue

        seen_group_keys.add(gkey)
        gid = f"rag_{len(groups):05d}_{sym}"
        # Create 1 primary template + 1 alternate template when homonymous to reinforce disambiguation
        templates = list(_QUERY_TEMPLATES)
        tmpl_primary = templates[len(groups) % 4]
        tmpl_caller = templates[4 + (len(groups) % 2)]
        chosen_templates = [tmpl_primary, tmpl_caller] if homonym_negs else [tmpl_primary]

        for t_idx, tmpl in enumerate(chosen_templates):
            query = tmpl.format(
                symbol=sym,
                context=ctx_desc,
                caller_module=caller_mod or caller_rel,
            )
            groups.append(
                {
                    "group_id": f"{gid}_v{t_idx}",
                    "split_key": f"{pos.rel_path}::{sym}",
                    "symbol": sym,
                    "caller_file": caller_rel,
                    "caller_module": caller_mod,
                    "target_file": pos.rel_path,
                    "target_module": pos.module,
                    "query": query,
                    "positive": pos,
                    "negatives": negs,
                }
            )

    # Split cleanly by target (target_file::symbol) into 90% train / 10% val
    split_keys = sorted({g["split_key"] for g in groups})
    rng.shuffle(split_keys)
    val_keys = set(split_keys[int(len(split_keys) * 0.9) :])

    train_rows: list[dict[str, Any]] = []
    val_rows: list[dict[str, Any]] = []
    for g in groups:
        target_bucket = val_rows if g["split_key"] in val_keys else train_rows
        pos: SymbolDef = g["positive"]
        target_bucket.append(
            {
                "group_id": g["group_id"],
                "query": g["query"],
                "passage": _format_passage(pos),
                "label": 1.0,
                "neg_kind": "positive",
                "symbol": g["symbol"],
                "caller_file": g["caller_file"],
                "target_file": g["target_file"],
                "target_module": g["target_module"],
                "passage_file": pos.rel_path,
            }
        )
        for neg_def, neg_kind in g["negatives"]:
            target_bucket.append(
                {
                    "group_id": g["group_id"],
                    "query": g["query"],
                    "passage": _format_passage(neg_def),
                    "label": 0.0,
                    "neg_kind": neg_kind,
                    "symbol": g["symbol"],
                    "caller_file": g["caller_file"],
                    "target_file": g["target_file"],
                    "target_module": g["target_module"],
                    "passage_file": neg_def.rel_path,
                }
            )

    # Mandatory zero-overlap anti-contamination check
    audit_report = registry.audit_rag_records([*train_rows, *val_rows], raise_on_leak=True)

    def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> str:
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        path.write_text(text, encoding="utf-8")
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    hashes = {
        "rag_reranker_train.jsonl": _write_jsonl(out_dir / "rag_reranker_train.jsonl", train_rows),
        "rag_reranker_val.jsonl": _write_jsonl(out_dir / "rag_reranker_val.jsonl", val_rows),
    }

    (out_dir / "leakage_audit_rag.json").write_text(
        json.dumps(audit_report.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    neg_counts = Counter(r["neg_kind"] for r in [*train_rows, *val_rows])
    manifest = {
        "seed": seed,
        "scanned_files": scanned_files,
        "excluded_heldout_files": excluded_files,
        "groups": len(groups),
        "counts": {
            "train_pairs": len(train_rows),
            "val_pairs": len(val_rows),
            "total_pairs": len(train_rows) + len(val_rows),
        },
        "label_breakdown": dict(sorted(neg_counts.items())),
        "sha256": hashes,
        "leakage_audit": audit_report.to_dict(),
    }
    (out_dir / "rag_dataset_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate decontaminated AST hard-negative RAG reranker dataset")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--max-groups", type=int, default=1200)
    parser.add_argument("--max-negatives", type=int, default=4)
    parser.add_argument("--seed", type=int, default=20261201)
    args = parser.parse_args()
    manifest = generate_rag_datasets(
        out_dir=args.out_dir,
        max_groups=args.max_groups,
        max_negatives=args.max_negatives,
        seed=args.seed,
    )
    print(json.dumps({"counts": manifest["counts"], "label_breakdown": manifest["label_breakdown"], "overlap": manifest["leakage_audit"]["overlap_count"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
