"""Lightweight SFT chat tokenization helpers with no workspace protobuf dependencies."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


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
