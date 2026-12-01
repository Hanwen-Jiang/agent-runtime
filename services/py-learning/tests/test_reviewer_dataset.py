"""Unit tests for Reviewer SFT/DPO dataset builder and assistant-only loss masking."""

from __future__ import annotations

import json
from pathlib import Path

from agentruntime_worker.reviewer import prompts

from agentruntime_learning.capability.evals import judgebench
from agentruntime_learning.post_training.reviewer_dataset import (
    generate_reviewer_datasets,
    tokenize_sft_with_assistant_mask,
)


class _DummyChatTokenizer:
    eos_token_id = 2

    def apply_chat_template(
        self,
        messages: list[dict[str, str]],
        *,
        tokenize: bool = False,
        add_generation_prompt: bool = False,
        enable_thinking: bool = False,
    ) -> str:
        assert tokenize is False
        assert enable_thinking is False
        parts = [f"<|{m['role']}|>{m['content']}<|end|>" for m in messages]
        if add_generation_prompt:
            parts.append("<|assistant|>")
        return "".join(parts)

    def encode(self, text: str, *, add_special_tokens: bool = False) -> list[int]:
        _ = add_special_tokens
        return [ord(ch) + 10 for ch in text]


def test_generate_reviewer_datasets_schema_debiased_and_zero_leak(tmp_path: Path) -> None:
    manifest = generate_reviewer_datasets(
        out_dir=tmp_path,
        num_runtime_examples=68,
        judgebench_per_cat=6,
        seed=42,
    )
    assert manifest["leakage_audit"]["overlap_count"] == 0
    assert manifest["counts"]["runtime_total"] == 68
    assert manifest["counts"]["judgebench_debiased_total"] == 36  # 3 * 6 * 2

    sft_rows = [
        json.loads(line)
        for p in (tmp_path / "reviewer_sft_train.jsonl", tmp_path / "reviewer_sft_val.jsonl")
        for line in p.read_text("utf-8").splitlines()
        if line.strip()
    ]
    assert len(sft_rows) == 68 + 36

    # Verify every runtime chosen output passes strict schema validation
    jb_orders_by_base: dict[str, dict[str, str]] = {}
    for row in sft_rows:
        if row["kind"] == "runtime_reviewer":
            obj = json.loads(row["chosen"])
            assert prompts.answer_problems(obj) == []
            assert row["messages"][-1]["role"] == "assistant"
            assert "只输出一个符合下面 JSON Schema 的 JSON 对象" in row["messages"][-2]["content"]
        else:
            decision, retry = judgebench.parse_verdict(row["chosen"])
            assert not retry
            assert decision in ("A>B", "B>A")
            jb_orders_by_base.setdefault(row["base_id"], {})[row["order"]] = decision

    # Verify bidirectional (A,B) and (B,A) symmetry
    assert len(jb_orders_by_base) == 18
    for base_id, orders in jb_orders_by_base.items():
        assert set(orders) == {"AB", "BA"}, base_id
        assert orders["AB"] == "A>B" and orders["BA"] == "B>A"


def test_tokenize_sft_with_assistant_mask_zeroes_prompt_loss() -> None:
    tok = _DummyChatTokenizer()
    msgs = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "USR"},
        {"role": "assistant", "content": '{"verdict":"done"}'},
    ]
    out = tokenize_sft_with_assistant_mask(tok, msgs, max_seq_length=4096)
    prompt_len = len(tok.encode(tok.apply_chat_template(msgs[:-1], tokenize=False, add_generation_prompt=True)))
    assert len(out["input_ids"]) == len(out["labels"]) == len(out["attention_mask"])
    assert all(lbl == -100 for lbl in out["labels"][:prompt_len])
    assert out["labels"][prompt_len:] == out["input_ids"][prompt_len:]
    assert any(lbl != -100 for lbl in out["labels"])
