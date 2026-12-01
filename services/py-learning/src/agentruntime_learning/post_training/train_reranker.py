#!/home/hanwen/ml-lab/.venv-train/bin/python
"""Fine-tune BAAI/bge-reranker-v2-m3 on AST homonymous symbol hard negatives.

Must be invoked through /home/hanwen/ml-lab/bin/with-gpu-lock.sh (ML_TRACK=track1-runtime).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

os.environ.setdefault("HF_HOME", "/home/hanwen/ml-lab/hf-cache")
os.environ.setdefault("HUGGINGFACE_HUB_CACHE", "/home/hanwen/ml-lab/hf-cache/hub")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

# Allow importing leakage_guard when launched directly from .venv-train
_SRC_ROOT = str(Path(__file__).resolve().parents[2])
if _SRC_ROOT not in sys.path:
    sys.path.insert(0, _SRC_ROOT)

import subprocess
import torch
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModelForSequenceClassification, AutoTokenizer, get_cosine_schedule_with_warmup

from agentruntime_learning.post_training.leakage_guard import RagForbiddenRegistry, repo_root_from

DEFAULT_DATASET_DIR = Path("/home/hanwen/ml-lab/runs/track1-runtime/datasets")
DEFAULT_OUT_DIR = Path("/home/hanwen/ml-lab/runs/track1-runtime/reranker-bge-v2m3")
DEFAULT_METRICS_PATH = Path("/home/hanwen/ml-lab/runs/track1-runtime/reranker_train_metrics.json")


def _query_nvidia_used_mb() -> int:
    out = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        text=True,
    )
    return int(out.strip().splitlines()[0].strip())


class VramMonitor:
    def __init__(self, interval_s: float = 0.5) -> None:
        self.interval_s = interval_s
        self.samples_mb: list[int] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.samples_mb.append(_query_nvidia_used_mb())
            except Exception:
                pass
            self._stop.wait(self.interval_s)

    def __enter__(self) -> VramMonitor:
        self.samples_mb.append(_query_nvidia_used_mb())
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)

    @property
    def peak_mb(self) -> int:
        return max(self.samples_mb) if self.samples_mb else 0


class PairDataset(Dataset):
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        return self.rows[idx]


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


@torch.inference_mode()
def evaluate_groups(
    model: Any,
    tokenizer: Any,
    val_rows: list[dict[str, Any]],
    *,
    device: str,
    max_length: int,
    batch_size: int = 16,
) -> dict[str, Any]:
    model.eval()
    scores: list[float] = []
    for start in range(0, len(val_rows), batch_size):
        batch = val_rows[start : start + batch_size]
        enc = tokenizer(
            [r["query"] for r in batch],
            [r["passage"] for r in batch],
            padding=True,
            truncation=True,
            max_length=max_length,
            return_tensors="pt",
        )
        enc = {k: v.to(device) for k, v in enc.items()}
        with torch.autocast(device_type="cuda", dtype=torch.bfloat16):
            logits = model(**enc).logits.squeeze(-1).float()
        probs = torch.sigmoid(logits).detach().cpu().tolist()
        if isinstance(probs, float):
            probs = [probs]
        scores.extend(float(p) for p in probs)

    grouped: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for row, score in zip(val_rows, scores, strict=True):
        grouped[str(row["group_id"])].append((score, float(row["label"])))

    top1_hits = 0
    mrr_sum = 0.0
    total_groups = 0
    pair_correct = 0
    pair_total = 0
    for items in grouped.values():
        pos_scores = [s for s, y in items if y >= 0.5]
        neg_scores = [s for s, y in items if y < 0.5]
        if not pos_scores or not neg_scores:
            continue
        total_groups += 1
        ranked = sorted(items, key=lambda pair: -pair[0])
        if ranked[0][1] >= 0.5:
            top1_hits += 1
        for rank_idx, (_, y) in enumerate(ranked, start=1):
            if y >= 0.5:
                mrr_sum += 1.0 / rank_idx
                break
        for ps in pos_scores:
            for ns in neg_scores:
                pair_total += 1
                if ps > ns:
                    pair_correct += 1

    return {
        "groups": total_groups,
        "top1_acc": round(top1_hits / total_groups, 4) if total_groups else 0.0,
        "mrr": round(mrr_sum / total_groups, 4) if total_groups else 0.0,
        "pair_acc": round(pair_correct / pair_total, 4) if pair_total else 0.0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Fine-tune BAAI/bge-reranker-v2-m3 on AST hard negatives")
    parser.add_argument("--base-model", default="BAAI/bge-reranker-v2-m3")
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--metrics-path", type=Path, default=DEFAULT_METRICS_PATH)
    parser.add_argument("--max-length", type=int, default=1024)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--seed", type=int, default=20261201)
    args = parser.parse_args()

    assert torch.cuda.is_available(), "CUDA required for train_reranker.py"
    torch.manual_seed(args.seed)

    train_rows = _load_jsonl(args.dataset_dir / "rag_reranker_train.jsonl")
    val_rows = _load_jsonl(args.dataset_dir / "rag_reranker_val.jsonl")

    # Mandatory pre-training zero-leakage gate
    registry = RagForbiddenRegistry.from_repo(repo_root_from())
    audit = registry.audit_rag_records([*train_rows, *val_rows], raise_on_leak=True)
    assert audit.overlap_count == 0

    args.out_dir.mkdir(parents=True, exist_ok=True)
    args.metrics_path.parent.mkdir(parents=True, exist_ok=True)

    device = "cuda"
    t0 = time.monotonic()
    vram_before_mb = _query_nvidia_used_mb()
    torch.cuda.reset_peak_memory_stats()

    with VramMonitor() as vmon:
        tokenizer = AutoTokenizer.from_pretrained(args.base_model, local_files_only=True)
        model = AutoModelForSequenceClassification.from_pretrained(
            args.base_model,
            local_files_only=True,
            torch_dtype=torch.bfloat16,
        ).to(device)
        if hasattr(model, "gradient_checkpointing_enable"):
            model.gradient_checkpointing_enable()

        val_before = evaluate_groups(model, tokenizer, val_rows, device=device, max_length=args.max_length)

        def collate_fn(batch: list[dict[str, Any]]) -> dict[str, Any]:
            enc = tokenizer(
                [b["query"] for b in batch],
                [b["passage"] for b in batch],
                padding=True,
                truncation=True,
                max_length=args.max_length,
                return_tensors="pt",
            )
            enc["labels"] = torch.tensor([float(b["label"]) for b in batch], dtype=torch.float32)
            return enc

        loader = DataLoader(
            PairDataset(train_rows),
            batch_size=args.batch_size,
            shuffle=True,
            num_workers=2,
            collate_fn=collate_fn,
            pin_memory=True,
        )

        # Upweight positive & homonymous hard negatives slightly for strong disambiguation
        optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
        total_steps = max(1, math.ceil(len(loader) / args.grad_accum) * args.epochs)
        scheduler = get_cosine_schedule_with_warmup(
            optimizer,
            num_warmup_steps=max(1, int(total_steps * 0.1)),
            num_training_steps=total_steps,
        )
        loss_fn = torch.nn.BCEWithLogitsLoss()

        step_losses: list[dict[str, Any]] = []
        global_step = 0
        optimizer.zero_grad(set_to_none=True)
        for epoch in range(1, args.epochs + 1):
            model.train()
            running_loss = 0.0
            micro = 0
            for batch in loader:
                labels = batch.pop("labels").to(device)
                inputs = {k: v.to(device) for k, v in batch.items()}
                with torch.autocast(device_type="cuda", dtype=torch.bfloat16):
                    logits = model(**inputs).logits.squeeze(-1).float()
                    loss = loss_fn(logits, labels) / args.grad_accum
                loss.backward()
                running_loss += float(loss.item()) * args.grad_accum
                micro += 1
                if micro % args.grad_accum == 0 or micro == len(loader):
                    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                    optimizer.step()
                    scheduler.step()
                    optimizer.zero_grad(set_to_none=True)
                    global_step += 1
                    if global_step % 25 == 0 or micro == len(loader):
                        avg = running_loss / micro
                        step_losses.append({"epoch": epoch, "step": global_step, "loss": round(avg, 5)})
                        print(f"[reranker] epoch={epoch} step={global_step}/{total_steps} loss={avg:.4f}", flush=True)

        val_after = evaluate_groups(model, tokenizer, val_rows, device=device, max_length=args.max_length)
        model.save_pretrained(str(args.out_dir))
        tokenizer.save_pretrained(str(args.out_dir))

    elapsed_s = round(time.monotonic() - t0, 2)
    metrics = {
        "base_model": args.base_model,
        "output_dir": str(args.out_dir),
        "device_name": torch.cuda.get_device_name(0),
        "train_pairs": len(train_rows),
        "val_pairs": len(val_rows),
        "epochs": args.epochs,
        "global_steps": global_step,
        "val_before": val_before,
        "val_after": val_after,
        "step_losses": step_losses,
        "peak_allocated_gib": round(torch.cuda.max_memory_allocated() / (1024**3), 3),
        "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / (1024**3), 3),
        "vram_before_mb": vram_before_mb,
        "vram_peak_total_mb": vmon.peak_mb,
        "elapsed_seconds": elapsed_s,
        "leakage_audit": audit.to_dict(),
    }
    args.metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
