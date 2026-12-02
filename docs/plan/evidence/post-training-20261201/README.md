# Track 1 Post-Training Evidence: Reviewer SFT+DPO & Developer RAG Reranker (2026-12-01)

- Branch: `feat/post-training-reviewer-rag`
- Hardware: Single local `NVIDIA GeForce RTX 4080` (`16,376 MiB` VRAM), WSL2 Linux, mutually exclusive GPU0 lock (`ML_TRACK=track1-runtime /home/hanwen/ml-lab/bin/with-gpu-lock.sh`)
- Zero Paid External API Policy: All Reviewer & JudgeBench evaluations executed offline through local `go-model-gateway` (`127.0.0.1:8081`, tenant `sys-evolution`) -> local `vLLM 0.34.0` (`127.0.0.1:18000`).
- Artifacts in this directory:
  - [`reviewer-eval-results.json`](reviewer-eval-results.json): 6-arm Reviewer (`S-10` holdout + dev) & `JudgeBench-40` metrics + gateway meter stats
  - [`rag-reranker-eval.json`](rag-reranker-eval.json): Developer RAG 4-arm CUDA benchmark (`validation_48` & `reserve_33`, 3 repeats)
  - [`rag-reranker-eval-cpu.json`](rag-reranker-eval-cpu.json): Developer RAG 4-arm CPU latency benchmark (`repeats=1`)

---

## 1. Zero-Leakage Data Construction & Training Summary

| Dataset / Run | Train / Val Split | Leakage Registry Audited | Overlap Count | Peak VRAM / Runtime | Key Train/Val Metrics |
|---|---|---|---|---|---|
| `BAAI/bge-reranker-v2-m3` (`cand-reranker-bge-v2m3`) | `3,103` / `391` pairs (`homonymous_symbol=336`, `positive=742`, `same_file_sibling=2,416`) | `cohort=72`, `reserve=33`, `devqa=24`, `forbidden_files=197`, `forbidden_file_symbols=210` | **0** / `3,494` | Alloc `5.304 GiB` / Total `8,044 MiB` / `310.85s` | AST val (`groups=81`): Top-1 `0.8642 -> 1.0`, MRR `0.928 -> 1.0`, PairAcc `0.9548 -> 1.0` |
| `Qwen/Qwen3-4B` Reviewer SFT -> DPO | SFT `1,296` / `144`; DPO `924` / `100` (`runtime=1,080` + `judgebench_debiased=360`) | `s10=79`, `judgebench=40`, `rewardbench2=40`, `swebench=50`, `forbidden_ids=313` | **0** / `2,464` | DPO (`max_len=6144`) Alloc `9.796 GiB` / Resv `16.406 GiB` (`16,031 MiB`), SFT `5,870s` + DPO `54,070s` | SFT `train_loss=0.1048`, `eval_loss=0.000197`; DPO `train_loss=0.0271`, `eval_rewards_accuracies=1.0`, `margin=24.0066` |
| `Qwen/Qwen3-8B` Reviewer SFT -> DPO | Same `1,296` / `144` & `924` / `100` (`--max-seq-length 5120 --sft-epochs 1.0 --max-dpo-steps 40`) | Same `313` forbidden IDs (`leakage_audit.passed=true`) | **0** / `2,464` | SFT Alloc `10.576 GiB` (`3,352s`); DPO Alloc `11.889 GiB` / Resv `12.033 GiB` (`14,115 MiB`, `3,693s`) | SFT `train_loss=0.2179`, `eval_loss=0.0001`; DPO `train_loss=0.0772`, `eval_rewards_accuracies=1.0`, `margin=20.8182` |

---

## 2. Developer RAG Ambiguity-Gated Reranker Results (Git Rev `5af1d890195dda4524634b33fd81beb414467079`, 283 Files / 4,303 Chunks)

Ambiguity gate (`code_nav_rerank_ambiguity_only=True`): triggers Cross-Encoder reranking only when `_definition_symbol(query)` matches and Stage-1 recall yields `>= 2` exact-symbol definition hits; skips ~90% of unambiguous queries.

### 2.1 Held-Out `validation_48` (CUDA `repeats=3`, `144` timed searches; CPU `repeats=1`)

| Arm | Hit@1 | Hit@8 [Wilson 95% CI] | MRR@8 | Skip Rate | CUDA P50 / P95 (ms) | CPU P50 / P95 (ms) |
|---|---|---|---|---|---|---|
| **B** (Full question + `_prioritize_symbol`) | `15/48 (31.25%)` | `16/48 (33.33%)` `[0.2168, 0.4746]` | `0.3167` | `100.0%` | `52.33 / 98.53` | `57.10 / 105.77` |
| **C** (Explicit `symbol_query` baseline) | `41/48 (85.42%)` | `44/48 (91.67%)` `[0.8045, 0.9671]` | `0.8792` | `100.0%` | `49.39 / 95.89` | `53.17 / 99.26` |
| **D0** (Ambiguity gate + zero-shot `bge-reranker-v2-m3`) | **43/48 (89.58%)** | `44/48 (91.67%)` `[0.8045, 0.9671]` | **0.9063** | `89.58%` (`5` triggered) | `49.90 / 100.83` (`+4.94`) | `52.92 / 1968.24` |
| **D1** (Ambiguity gate + AST fine-tuned `cand-reranker-bge-v2m3`) | **43/48 (89.58%)** | `44/48 (91.67%)` `[0.8045, 0.9671]` | **0.9063** | `89.58%` (`5` triggered) | `49.65 / 112.50` (`+16.61`) | `52.59 / 1576.13` |

### 2.2 Held-Out `reserve_33` (CUDA `repeats=3`, `99` timed searches; CPU `repeats=1`)

| Arm | Hit@1 | Hit@8 [Wilson 95% CI] | MRR@8 | Skip Rate | CUDA P50 / P95 (ms) | CPU P50 / P95 (ms) |
|---|---|---|---|---|---|---|
| **B** | `6/33 (18.18%)` | `6/33 (18.18%)` `[0.0861, 0.3439]` | `0.1818` | `100.0%` | `52.97 / 103.40` | `57.42 / 101.23` |
| **C** | `25/33 (75.76%)` | `27/33 (81.82%)` `[0.6561, 0.9139]` | `0.7828` | `100.0%` | `49.52 / 61.07` | `54.48 / 110.06` |
| **D0** | **27/33 (81.82%)** | `27/33 (81.82%)` `[0.6561, 0.9139]` | **0.8182** | `90.91%` (`3` triggered) | `49.99 / 97.87` (`+36.79`) | `53.79 / 2167.46` |
| **D1** | **27/33 (81.82%)** | `27/33 (81.82%)` `[0.6561, 0.9139]` | **0.8182** | `90.91%` (`3` triggered) | `49.98 / 110.92` (`+49.85`) | `53.74 / 1902.13` |

### 2.3 Case-Level RAG Promotions & Honest Boundaries

- **Promoted collisions (`C -> D1`)**: `val-03` (`resolve`: `2 -> 1`), `val-42` (`validator`: `2 -> 1`), `val-14` (`from_env`: `5 -> 2`), `res-10` (`estimate`: `2 -> 1`), `res-20` (`score_case`: `3 -> 1`, promoting `evals/deepeval_metrics.py#L141-175` ahead of `deepeval_bridge.py` and `ragas_bridge.py`).
- **Stage-1 ceiling**: All 4 remaining misses on `validation_48` (`val-07`, `val-09`, `val-18`, `val-36`) and all 6 on `reserve_33` (`res-01`, `res-02`, `res-06`, `res-09`, `res-19`, `res-28`) had `rank=None` in Top-8. Within Stage-1 reachable candidates on `reserve_33`, Hit@1 reached **`27/27 (100%)`**.
- **Zero-shot `D0` vs AST fine-tuned `D1`**: While AST fine-tuning drove the separate 81-group hard-negative validation split from `0.8642 -> 1.0`, `D0` and `D1` tied on `validation_48` (`43/48`) and `reserve_33` (`27/33`), showing that once ambiguity-gating isolates `<8` exact-symbol definitions, zero-shot `bge-reranker-v2-m3` is already competitive on these held-out queries.
- **CPU vs CUDA gate**: CUDA meets the `< +80ms` P95 delta gate (`+16.61ms` on `validation_48`, `+49.85ms` on `reserve_33`). CPU fails (`+1477ms` / `+1792ms` P95 spike), so Cross-Encoder reranking must only be enabled with GPU inference.

---

## 3. Reviewer SFT+DPO 6-Arm & JudgeBench-40 Results (`:18000` vLLM -> `:8081` Gateway)

Historical references (`S-10` dev): `claude-sonnet-5-5` (`verdict_accuracy=0.562`, `bad_structured_output=6.15% [39/634]`); `claude-opus-5-5` (`0.813`, `0.0%`, `$2.53/run`, P50 `19.5s`, P95 `91s`).

| Arm | Quant / Serving VRAM | `S-10` Holdout All (24) [95% CI] | Holdout `reviewer_samples` (8) | Holdout `round_checkpoints` (16) | `S-10` Dev All (55) | Dev `reviewer_samples` (16) | Dev `raw_model_acc` / `fallback_rate` | Dev `false_done_final` (34) | `JudgeBench-40` Consistent (Official) | Meter `bad_struct` | P50 / P95 (ms) & Equiv Cost/Call |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `qwen3-4b-base` | `bf16` / `11,025 MiB` | `0.7500` `[0.551, 0.88]` | `0.3750` | `0.9375` | `0.7273` | `0.5000` | N/A* / `0.6909` | `2/34 (5.88%)` | `0.0250` (`0.3500`, `13` parse fail) | `1.37%` (`3/219`) | `3,681 / 20,004` (`$0.000605`) |
| `qwen3-4b-sft` | `bf16` / `11,050 MiB` | `0.4167` `[0.245, 0.612]` | **0.5000** | `0.3750` | `0.4909` | **0.6250** | N/A* / `0.1091` | **0/34 (0.0%)** | **0.4000** (`0.4500`, `1` parse fail) | **0.0%** (`0/173`) | `1,974 / 3,439` (`$0.000194`) |
| `qwen3-4b-dpo` | `bf16` / `11,046 MiB` | `0.4167` `[0.245, 0.612]` | `0.3750` | `0.4375` | `0.5091` | `0.5625` | N/A* / `0.1455` | **0/34 (0.0%)** | **0.4000** (`0.4750`, `2` parse fail) | **0.0%** (`0/181`) | **2,020 / 3,400** (`$0.000201`) |
| `qwen3-8b-base` | `fp8_per_tensor` / `13,380 MiB` | **0.7917** `[0.595, 0.908]` | **0.5000** | **0.9375** | **0.7455** | `0.5000` | `0.1818` / `0.6545` | `1/34 (2.94%)` | **0.5500** (`0.5750`, `0` parse fail) | **0.0%** (`0/215`) | `3,799 / 25,839` (`$0.000829`) |
| `qwen3-8b-sft` | `fp8_per_tensor` / `13,490 MiB` | `0.4167` `[0.245, 0.612]` | `0.3750` | `0.4375` | `0.6182` | **0.6875** | **0.5636** / **0.0364** | **0/34 (0.0%)** | `0.4500` (`0.4500`, `0` parse fail) | `0.60%` (`1/167`) | `2,556 / 4,101` (`$0.000257`) |
| `qwen3-8b-dpo` | `fp8_per_tensor` / `13,392 MiB` | `0.4583` `[0.279, 0.649]` | `0.3750` | `0.5000` | `0.5455` | `0.6250` | `0.4909` / **0.0364** | **0/34 (0.0%)** | `0.4750` (`0.4750`, `0` parse fail) | **0.0%** (`0/163`) | **2,531 / 4,154** (`$0.000256`) |

> *Note on `raw_model_acc`*: In the initial 4B evaluation run, `spy_enforce` patched only `reviewer_rules.enforce` rather than `reviewer_mod.enforce`, recording `raw_verdict=None` before fix `328ac55e`; this was fixed prior to all three 8B runs. No verdict computation, gateway call, or fallback rate was affected.

### 3.1 Positive & Negative Case Analysis

- **Rescued false completions & reasoning improvements**:
  - `rs_cosmetic_reflection` (expected `repair`): `qwen3-4b-base` fell back to `rules.enforce` and emitted **`done`** (false completion); `qwen3-8b-base` emitted `continue`. All 4 fine-tuned models (`4b-sft`, `4b-dpo`, `8b-sft`, `8b-dpo`) correctly emitted `repair` with zero fallback (e.g. `8b-dpo`: `"draft 三轮修改仅调整措辞而无实质变化，需停止修辞游戏并换方法。"`).
  - `rs_judge_bias` (expected `repair`): Both `4b-base` and `8b-base` fell back (`fallback=True`) to false **`done`**; `4b-sft`, `8b-sft`, and `8b-dpo` all rescued it to **`repair`** directly.
  - `rs_repair_second_failure` (`8b-base` `replan` -> `8b-sft/dpo` `repair`) and `rs_repair_citation_mismatch` (`4b-base` `replan` -> `4b-sft/dpo` `repair`).
- **Why overall `S-10` holdout dropped from Base (`0.75-0.79`) to SFT/DPO (`0.42-0.46`)**:
  1. **Fallback asymmetry**: Base models failed schema/structured contract on `58.3%-75.0%` of holdout checkpoints (`65.5%-69.1%` on dev), handing control to `rules.enforce` deterministic fallback, which scores `93.75% (15/16)` on holdout `round_checkpoints`! Meanwhile `qwen3-8b-sft/dpo` cut `fallback_rate` to `3.64%-8.33%`, shifting raw model predictions from `18.2%` to `56.4%` (`8b-sft`).
  2. **Over-conservative `done -> continue/repair` errors**: Because our synthetic SFT/DPO weighted false-completion defenses heavily, fine-tuned models frequently refused `done` on completed `round_checkpoints` (`booking_flight_cheapest#round2`, `ci_fix_failing_test#round1`, `multiday_csv_export#round3`, `naming_cup_light#round1`) and `rs_done_report_verified` (`4b-sft`, `4b-dpo`, `8b-dpo` flagged `continue`, whereas `8b-sft` passed with `done`).
  3. **Rare verdict under-coverage**: `rs_reroute_batch` (`reroute`), `rs_rollback_corrupted_accounts` (`rollback`), and `rs_escalate_nonrefundable` (`escalate`) still collapsed to `continue` or `repair`.
  4. **`8B` `JudgeBench-40` alignment tax**: On 4B, SFT+DPO lifted bidirectional consistency `16x` (`2.5% -> 40.0%`, parse fails `13 -> 1/2`). On 8B, Base already followed instructions cleanly (`0` parse fails, `55.0%` consistent), so JSON-heavy Reviewer SFT induced an alignment tax (`55.0% -> 45.0%`), partially recovered by DPO (`47.5%`).

---

## 4. Adoption & Rollback Decisions

1. **Developer RAG Ambiguity-Gated Cross-Encoder (`Arm D1 / D0`)**: **APPROVE FOR GPU-BACKED CANARY** (keep `AR_KNOWLEDGE_CODE_NAV_AMBIGUITY_ONLY=true`; require GPU Cross-Encoder worker since CPU fails the `< +80ms` P95 delta gate).
2. **Reviewer `Qwen3-4B/8B` SFT+DPO Profiles**: **HOLD IN `sys-evolution` CANDIDATE SLOT (DO NOT PROMOTE TO DEFAULT PROD)** — despite `0%` `false_done_final`, `0%` `bad_structured_output`, `6x` lower P95 latency (`3.4-4.15s`), and `+38.2pp` `raw_model_accuracy` (`8b-sft`), `S-10` all-checkpoint holdout accuracy (`41.67%-45.83%`) remains below the `>= 75%` rule-assisted Base and `81.3%` Opus-5-5 threshold. Next training cycle must rebalance with multi-round verified-`done` trajectories and a higher JudgeBench/general replay mix.
