#!/home/hanwen/ml-lab/.venv-train/bin/python
"""Two-stage QLoRA post-training for Agent Runtime Reviewer (SFT -> Bidirectional Debiased DPO).

Must be invoked through /home/hanwen/ml-lab/bin/with-gpu-lock.sh (ML_TRACK=track1-runtime).
"""

from __future__ import annotations

import argparse
import gc
import inspect
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("HF_HOME", "/home/hanwen/ml-lab/hf-cache")
os.environ.setdefault("HUGGINGFACE_HUB_CACHE", "/home/hanwen/ml-lab/hf-cache/hub")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

# Unsloth MUST be imported before trl/transformers/peft
import unsloth  # noqa: F401
from unsloth import FastLanguageModel

import torch
from datasets import Dataset
from huggingface_hub import snapshot_download
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer
from trl import DPOConfig, DPOTrainer, SFTConfig, SFTTrainer

_SRC_ROOT = str(Path(__file__).resolve().parents[2])
if _SRC_ROOT not in sys.path:
    sys.path.insert(0, _SRC_ROOT)

from agentruntime_learning.post_training.leakage_guard import ReviewerForbiddenRegistry, repo_root_from
from agentruntime_learning.post_training.tokenization import tokenize_sft_with_assistant_mask

DEFAULT_DATASET_DIR = Path("/home/hanwen/ml-lab/runs/track1-runtime/datasets")
DEFAULT_RUN_ROOT = Path("/home/hanwen/ml-lab/runs/track1-runtime")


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


class AssistantMaskCollator:
    """Pad pre-tokenized input_ids, attention_mask, and assistant-only labels (-100)."""

    def __init__(self, pad_token_id: int) -> None:
        self.pad_token_id = int(pad_token_id)

    def __call__(self, features: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
        max_len = max(len(f["input_ids"]) for f in features)
        input_ids: list[list[int]] = []
        attention_mask: list[list[int]] = []
        labels: list[list[int]] = []
        for f in features:
            pad_n = max_len - len(f["input_ids"])
            input_ids.append(list(f["input_ids"]) + [self.pad_token_id] * pad_n)
            attention_mask.append(list(f["attention_mask"]) + [0] * pad_n)
            labels.append(list(f["labels"]) + [-100] * pad_n)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "attention_mask": torch.tensor(attention_mask, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
        }


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def _model_slug(model_name: str) -> str:
    tail = model_name.rstrip("/").split("/")[-1].lower()
    return "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in tail)


def _fix_adapter_base_model(lora_dir: Path, base_model_name: str) -> str | None:
    cfg_path = lora_dir / "adapter_config.json"
    if not cfg_path.is_file():
        return None
    cfg = json.loads(cfg_path.read_text("utf-8"))
    orig = cfg.get("base_model_name_or_path")
    cfg["base_model_name_or_path"] = base_model_name
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return orig


def _filter_kwargs(cls: Any, raw: dict[str, Any]) -> dict[str, Any]:
    sig = inspect.signature(cls.__init__).parameters
    return {k: v for k, v in raw.items() if k in sig}


def _format_chat_prompt(tokenizer: Any, messages: list[dict[str, str]]) -> str:
    try:
        return tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
        )
    except TypeError:
        return tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)


def _resolve_local_model_dir(model_name_or_path: str) -> str:
    candidate = Path(model_name_or_path)
    if candidate.is_dir() and (candidate / "config.json").is_file():
        return str(candidate)
    return snapshot_download(model_name_or_path, local_files_only=True)


def _merge_lora_into_bf16_offline(base_model_dir: str, lora_dir: Path, merged_dir: Path) -> None:
    """Merge a saved PEFT LoRA adapter into local BF16 weights cleanly without HF API calls."""
    merged_dir.mkdir(parents=True, exist_ok=True)
    print(f"[merge-offline] loading BF16 base={base_model_dir} lora={lora_dir}", flush=True)
    base = AutoModelForCausalLM.from_pretrained(
        base_model_dir,
        dtype=torch.bfloat16,
        device_map="cpu",
        local_files_only=True,
    )
    peft_model = PeftModel.from_pretrained(base, str(lora_dir))
    merged = peft_model.merge_and_unload()
    merged.save_pretrained(str(merged_dir), safe_serialization=True, max_shard_size="2GB")
    tokenizer = AutoTokenizer.from_pretrained(str(lora_dir), local_files_only=True)
    tokenizer.save_pretrained(str(merged_dir))
    del merged, peft_model, base, tokenizer
    gc.collect()
    print(f"[merge-offline] saved merged BF16 model -> {merged_dir}", flush=True)


def run_sft_stage(
    *,
    base_model: str,
    slug: str,
    train_rows: list[dict[str, Any]],
    val_rows: list[dict[str, Any]],
    run_dir: Path,
    max_seq_length: int,
    epochs: float,
    lr: float,
    grad_accum: int,
    max_steps: int,
    seed: int,
    resume: bool = False,
) -> dict[str, Any]:
    sft_ckpt_dir = run_dir / f"{slug}-sft-checkpoints"
    sft_lora_dir = run_dir / f"{slug}-sft-lora"
    sft_merged_dir = run_dir / f"{slug}-sft-merged"
    sft_metrics_path = run_dir / f"{slug}_sft_metrics.json"
    tb_dir = run_dir / "tb_logs" / f"{slug}-sft"
    for d in (sft_ckpt_dir, sft_lora_dir, sft_merged_dir, tb_dir):
        d.mkdir(parents=True, exist_ok=True)

    resolved_base_dir = _resolve_local_model_dir(base_model)
    if resume and (sft_merged_dir / "config.json").is_file():
        print(f"[sft:{slug}] resume: merged model already exists at {sft_merged_dir}, skipping SFT", flush=True)
        if sft_metrics_path.is_file():
            return json.loads(sft_metrics_path.read_text("utf-8"))
        return {"stage": "sft", "base_model": base_model, "lora_dir": str(sft_lora_dir), "merged_dir": str(sft_merged_dir)}

    if resume and (sft_lora_dir / "adapter_model.safetensors").is_file():
        print(f"[sft:{slug}] resume: LoRA exists at {sft_lora_dir}; merging offline into {sft_merged_dir}", flush=True)
        _fix_adapter_base_model(sft_lora_dir, resolved_base_dir)
        _merge_lora_into_bf16_offline(resolved_base_dir, sft_lora_dir, sft_merged_dir)
        if sft_metrics_path.is_file():
            return json.loads(sft_metrics_path.read_text("utf-8"))
        return {"stage": "sft", "base_model": base_model, "lora_dir": str(sft_lora_dir), "merged_dir": str(sft_merged_dir)}

    torch.cuda.reset_peak_memory_stats()
    t0 = time.monotonic()

    with VramMonitor() as vmon:
        model, tokenizer = FastLanguageModel.from_pretrained(
            model_name=resolved_base_dir,
            max_seq_length=max_seq_length,
            dtype=torch.bfloat16,
            load_in_4bit=True,
            local_files_only=True,
        )
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token

        model = FastLanguageModel.get_peft_model(
            model,
            r=16,
            lora_alpha=32,
            target_modules=[
                "q_proj",
                "k_proj",
                "v_proj",
                "o_proj",
                "gate_proj",
                "up_proj",
                "down_proj",
            ],
            lora_dropout=0,
            bias="none",
            use_gradient_checkpointing="unsloth",
            random_state=seed,
        )

        train_tok = [
            tokenize_sft_with_assistant_mask(tokenizer, r["messages"], max_seq_length=max_seq_length)
            for r in train_rows
        ]
        val_tok = [
            tokenize_sft_with_assistant_mask(tokenizer, r["messages"], max_seq_length=max_seq_length)
            for r in val_rows
        ]
        max_len_observed = max(len(x["input_ids"]) for x in train_tok)
        print(
            f"[sft:{slug}] tokenized train={len(train_tok)} val={len(val_tok)} max_tokens={max_len_observed}",
            flush=True,
        )

        train_ds = Dataset.from_list(train_tok)
        val_ds = Dataset.from_list(val_tok)

        raw_cfg: dict[str, Any] = {
            "output_dir": str(sft_ckpt_dir),
            "per_device_train_batch_size": 1,
            "per_device_eval_batch_size": 1,
            "gradient_accumulation_steps": grad_accum,
            "num_train_epochs": epochs,
            "learning_rate": lr,
            "warmup_steps": 10,
            "bf16": True,
            "logging_steps": 10,
            "eval_strategy": "epoch",
            "save_strategy": "no",
            "optim": "paged_adamw_8bit",
            "dataloader_num_workers": 2,
            "report_to": "tensorboard",
            "logging_dir": str(tb_dir),
            "seed": seed,
            "max_length": max_seq_length,
            "max_seq_length": max_seq_length,
            "remove_unused_columns": False,
        }
        if max_steps > 0:
            raw_cfg["max_steps"] = max_steps

        sft_args = SFTConfig(**_filter_kwargs(SFTConfig, raw_cfg))
        trainer_kwargs: dict[str, Any] = {
            "model": model,
            "train_dataset": train_ds,
            "eval_dataset": val_ds,
            "args": sft_args,
            "data_collator": AssistantMaskCollator(tokenizer.pad_token_id),
        }
        sig = inspect.signature(SFTTrainer.__init__).parameters
        if "processing_class" in sig:
            trainer_kwargs["processing_class"] = tokenizer
        elif "tokenizer" in sig:
            trainer_kwargs["tokenizer"] = tokenizer

        trainer = SFTTrainer(**trainer_kwargs)
        train_out = trainer.train()
        eval_out = trainer.evaluate()

        model.save_pretrained(str(sft_lora_dir))
        tokenizer.save_pretrained(str(sft_lora_dir))
        resolved_unsloth = _fix_adapter_base_model(sft_lora_dir, resolved_base_dir)

        metrics = {
            "stage": "sft",
            "base_model": base_model,
            "resolved_base_dir": resolved_base_dir,
            "resolved_unsloth_base": resolved_unsloth,
            "lora_dir": str(sft_lora_dir),
            "merged_dir": str(sft_merged_dir),
            "train_examples": len(train_tok),
            "val_examples": len(val_tok),
            "max_tokens_observed": max_len_observed,
            "global_step": trainer.state.global_step,
            "train_loss": round(float(train_out.training_loss), 4),
            "eval_loss": round(float(eval_out.get("eval_loss", 0.0)), 4),
            "log_history": [
                {k: round(v, 5) if isinstance(v, float) else v for k, v in entry.items()}
                for entry in trainer.state.log_history
                if "loss" in entry or "eval_loss" in entry
            ],
            "peak_allocated_gib": round(torch.cuda.max_memory_allocated() / (1024**3), 3),
            "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / (1024**3), 3),
            "vram_peak_total_mb": vmon.peak_mb,
            "elapsed_seconds": round(time.monotonic() - t0, 2),
        }

    del trainer, model
    gc.collect()
    torch.cuda.empty_cache()

    _merge_lora_into_bf16_offline(resolved_base_dir, sft_lora_dir, sft_merged_dir)
    sft_metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return metrics


def run_dpo_stage(
    *,
    sft_merged_dir: Path,
    slug: str,
    train_rows: list[dict[str, Any]],
    val_rows: list[dict[str, Any]],
    run_dir: Path,
    max_length: int,
    epochs: float,
    beta: float,
    lr: float,
    grad_accum: int,
    max_steps: int,
    seed: int,
    resume: bool = False,
) -> dict[str, Any]:
    dpo_ckpt_dir = run_dir / f"{slug}-dpo-checkpoints"
    dpo_lora_dir = run_dir / f"{slug}-dpo-lora"
    dpo_merged_dir = run_dir / f"{slug}-sft-dpo-merged"
    dpo_metrics_path = run_dir / f"{slug}_dpo_metrics.json"
    tb_dir = run_dir / "tb_logs" / f"{slug}-dpo"
    for d in (dpo_ckpt_dir, dpo_lora_dir, dpo_merged_dir, tb_dir):
        d.mkdir(parents=True, exist_ok=True)

    if resume and (dpo_merged_dir / "config.json").is_file():
        print(f"[dpo:{slug}] resume: merged model already exists at {dpo_merged_dir}, skipping DPO", flush=True)
        if dpo_metrics_path.is_file():
            return json.loads(dpo_metrics_path.read_text("utf-8"))
        return {"stage": "dpo", "sft_merged_dir": str(sft_merged_dir), "lora_dir": str(dpo_lora_dir), "merged_dir": str(dpo_merged_dir), "train_loss": 0.0, "eval_rewards_accuracies": 0.0}

    if resume and (dpo_lora_dir / "adapter_model.safetensors").is_file():
        print(f"[dpo:{slug}] resume: LoRA exists at {dpo_lora_dir}; merging offline into {dpo_merged_dir}", flush=True)
        _fix_adapter_base_model(dpo_lora_dir, str(sft_merged_dir))
        _merge_lora_into_bf16_offline(str(sft_merged_dir), dpo_lora_dir, dpo_merged_dir)
        if dpo_metrics_path.is_file():
            return json.loads(dpo_metrics_path.read_text("utf-8"))
        return {"stage": "dpo", "sft_merged_dir": str(sft_merged_dir), "lora_dir": str(dpo_lora_dir), "merged_dir": str(dpo_merged_dir), "train_loss": 0.0, "eval_rewards_accuracies": 0.0}

    torch.cuda.reset_peak_memory_stats()
    t0 = time.monotonic()

    with VramMonitor() as vmon:
        model, tokenizer = FastLanguageModel.from_pretrained(
            model_name=str(sft_merged_dir),
            max_seq_length=max_length,
            dtype=torch.bfloat16,
            load_in_4bit=True,
            local_files_only=True,
        )
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token

        model = FastLanguageModel.get_peft_model(
            model,
            r=16,
            lora_alpha=32,
            target_modules=[
                "q_proj",
                "k_proj",
                "v_proj",
                "o_proj",
                "gate_proj",
                "up_proj",
                "down_proj",
            ],
            lora_dropout=0,
            bias="none",
            use_gradient_checkpointing="unsloth",
            random_state=seed,
        )

        def _prep_dpo(rows: list[dict[str, Any]]) -> Dataset:
            formatted = []
            for r in rows:
                formatted.append(
                    {
                        "prompt": _format_chat_prompt(tokenizer, r["prompt"]),
                        "chosen": str(r["chosen"]),
                        "rejected": str(r["rejected"]),
                    }
                )
            return Dataset.from_list(formatted)

        train_ds = _prep_dpo(train_rows)
        val_ds = _prep_dpo(val_rows)
        print(f"[dpo:{slug}] train={len(train_ds)} val={len(val_ds)} beta={beta}", flush=True)

        raw_cfg: dict[str, Any] = {
            "output_dir": str(dpo_ckpt_dir),
            "per_device_train_batch_size": 1,
            "per_device_eval_batch_size": 1,
            "gradient_accumulation_steps": grad_accum,
            "num_train_epochs": epochs,
            "learning_rate": lr,
            "warmup_steps": 10,
            "beta": beta,
            "bf16": True,
            "logging_steps": 10,
            "eval_strategy": "epoch",
            "save_strategy": "no",
            "optim": "paged_adamw_8bit",
            "dataloader_num_workers": 2,
            "report_to": "tensorboard",
            "logging_dir": str(tb_dir),
            "seed": seed,
            "max_length": max_length,
            "max_prompt_length": max_length - 1024,
        }
        if max_steps > 0:
            raw_cfg["max_steps"] = max_steps

        dpo_args = DPOConfig(**_filter_kwargs(DPOConfig, raw_cfg))
        trainer_kwargs: dict[str, Any] = {
            "model": model,
            "ref_model": None,
            "args": dpo_args,
            "train_dataset": train_ds,
            "eval_dataset": val_ds,
        }
        sig = inspect.signature(DPOTrainer.__init__).parameters
        if "processing_class" in sig:
            trainer_kwargs["processing_class"] = tokenizer
        elif "tokenizer" in sig:
            trainer_kwargs["tokenizer"] = tokenizer

        trainer = DPOTrainer(**trainer_kwargs)
        train_out = trainer.train()
        eval_out = trainer.evaluate()

        model.save_pretrained(str(dpo_lora_dir))
        tokenizer.save_pretrained(str(dpo_lora_dir))
        _fix_adapter_base_model(dpo_lora_dir, str(sft_merged_dir))

        reward_acc = eval_out.get("eval_rewards/accuracies", eval_out.get("eval/rewards/accuracies", 0.0))
        reward_margin = eval_out.get("eval_rewards/margins", eval_out.get("eval/rewards/margins", 0.0))
        metrics = {
            "stage": "dpo",
            "sft_merged_dir": str(sft_merged_dir),
            "lora_dir": str(dpo_lora_dir),
            "merged_dir": str(dpo_merged_dir),
            "train_examples": len(train_ds),
            "val_examples": len(val_ds),
            "beta": beta,
            "global_step": trainer.state.global_step,
            "train_loss": round(float(train_out.training_loss), 4),
            "eval_loss": round(float(eval_out.get("eval_loss", 0.0)), 4),
            "eval_rewards_accuracies": round(float(reward_acc), 4),
            "eval_rewards_margins": round(float(reward_margin), 4),
            "log_history": [
                {k: round(v, 5) if isinstance(v, float) else v for k, v in entry.items()}
                for entry in trainer.state.log_history
                if any(k in entry for k in ("loss", "eval_loss", "rewards/margins", "eval_rewards/accuracies", "eval/rewards/accuracies"))
            ],
            "peak_allocated_gib": round(torch.cuda.max_memory_allocated() / (1024**3), 3),
            "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / (1024**3), 3),
            "vram_peak_total_mb": vmon.peak_mb,
            "elapsed_seconds": round(time.monotonic() - t0, 2),
        }

    del trainer, model
    gc.collect()
    torch.cuda.empty_cache()

    _merge_lora_into_bf16_offline(str(sft_merged_dir), dpo_lora_dir, dpo_merged_dir)
    dpo_metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return metrics


def main() -> int:
    parser = argparse.ArgumentParser(description="Two-stage QLoRA SFT -> DPO training for Reviewer")
    parser.add_argument("--model", default="Qwen/Qwen3-4B")
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_RUN_ROOT / "reviewer-models")
    parser.add_argument("--max-seq-length", type=int, default=6144)
    parser.add_argument("--sft-epochs", type=float, default=2.0)
    parser.add_argument("--dpo-epochs", type=float, default=1.0)
    parser.add_argument("--sft-lr", type=float, default=2e-4)
    parser.add_argument("--dpo-lr", type=float, default=5e-5)
    parser.add_argument("--dpo-beta", type=float, default=0.1)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--max-sft-steps", type=int, default=-1)
    parser.add_argument("--max-dpo-steps", type=int, default=-1)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    assert torch.cuda.is_available(), "CUDA required for train_reviewer_sft_dpo.py"
    torch.manual_seed(args.seed)

    sft_train = _load_jsonl(args.dataset_dir / "reviewer_sft_train.jsonl")
    sft_val = _load_jsonl(args.dataset_dir / "reviewer_sft_val.jsonl")
    dpo_train = _load_jsonl(args.dataset_dir / "reviewer_dpo_train.jsonl")
    dpo_val = _load_jsonl(args.dataset_dir / "reviewer_dpo_val.jsonl")

    # Mandatory pre-training anti-contamination check
    reg = ReviewerForbiddenRegistry.from_repo(repo_root_from())
    audit = reg.audit_reviewer_records([*sft_train, *sft_val, *dpo_train, *dpo_val], raise_on_leak=True)
    assert audit.overlap_count == 0

    slug = _model_slug(args.model)
    args.run_dir.mkdir(parents=True, exist_ok=True)
    vram_before_mb = _query_nvidia_used_mb()
    t0 = time.monotonic()

    sft_metrics = run_sft_stage(
        base_model=args.model,
        slug=slug,
        train_rows=sft_train,
        val_rows=sft_val,
        run_dir=args.run_dir,
        max_seq_length=args.max_seq_length,
        epochs=args.sft_epochs,
        lr=args.sft_lr,
        grad_accum=args.grad_accum,
        max_steps=args.max_sft_steps,
        seed=args.seed,
        resume=args.resume,
    )

    dpo_metrics = run_dpo_stage(
        sft_merged_dir=Path(sft_metrics["merged_dir"]),
        slug=slug,
        train_rows=dpo_train,
        val_rows=dpo_val,
        run_dir=args.run_dir,
        max_length=args.max_seq_length,
        epochs=args.dpo_epochs,
        beta=args.dpo_beta,
        lr=args.dpo_lr,
        grad_accum=args.grad_accum,
        max_steps=args.max_dpo_steps,
        seed=args.seed,
        resume=args.resume,
    )

    summary = {
        "model": args.model,
        "slug": slug,
        "device_name": torch.cuda.get_device_name(0),
        "vram_before_mb": vram_before_mb,
        "total_elapsed_seconds": round(time.monotonic() - t0, 2),
        "leakage_audit": audit.to_dict(),
        "sft": sft_metrics,
        "dpo": dpo_metrics,
    }
    metrics_path = args.run_dir / f"{slug}_train_metrics.json"
    metrics_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"slug": slug, "sft_loss": sft_metrics["train_loss"], "dpo_loss": dpo_metrics["train_loss"], "dpo_acc": dpo_metrics["eval_rewards_accuracies"]}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
