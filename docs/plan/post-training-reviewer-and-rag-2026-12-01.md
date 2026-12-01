# Track 1 Plan：Agent Runtime Reviewer 后训练（SFT + DPO）与 Developer RAG 重排器微调

> 状态：待执行（2026-12-01 制定，作为 `feat/post-training-reviewer-rag` 分支实施蓝图）
> 并发总纲：[post-training-plan/README.md](../../../post-training-plan/README.md) · 硬件与 GPU 互斥规范：[gpu-lock-and-env-spec.md](../../../post-training-plan/gpu-lock-and-env-spec.md)

---

## 1. 业务问题与实测基线（为什么做这一步）

基于 `docs/plan/eval-observability-and-runtime-fixes.md` 与 `career/8-legged/` 既有评测交账，当前 `agent-runtime` 有两个已经被完整量化、非常适合用轻量闭源替代/后训练解决的瓶颈：

1. **Reviewer（S-10）准确率不达标且延迟/成本倒挂**
   - 规定门槛：`Reviewer Verdict ≥ 85%`，且该升级场景原地重试 `= 0`。
   - 现状（`d059029` 加了 4 条结构化代码底线后）：`claude-sonnet-5-5` 开发集稳定在 **`56.2%`**，仍存在大量无法用简单 if/else 规则穷举的语义误判（修没生效却假完成判 `done`、该 `reroute` 判 `continue`、该升级给人却继续 `repair`），且全量调用中 `bad_structured_output` 占 **`6.2%`**（`39/634`）。
   - `claude-opus-5-5` 虽可升至 **`81.3%`**（`0%` schema 失败），但单轮费用达 `\$2.53/run`，强档带思考 P50 **`19.5s`**、P95 **`91s`**。
   - **目标假设**：Reviewer 的输入高度结构化（Stage 形状、沙箱命令退出码、测试差异、约束边界），用 **4B/8B 开源模型经「拒绝采样 SFT + 双向去偏 DPO」后训练**，接入 `go-model-gateway` 作为 `judge` 专有档位，可以在严格保留 4 条代码底线的前提下，将 S-10 留出集与 `JudgeBench` 准确率拉近或追平强档商用模型，同时把 Schema 失败率压到 `< 1%`、P95 延迟降到秒级、单次调用边际成本趋近于 0。

2. **Developer RAG 同名符号歧义反例（`res-20`）**
   - 在 `docs/plan/tree-sitter-code-retrieval-2026-11-10.md` 与 `2026-11-23` 33 题按文件隔离留出集上，显式符号召回已把首引正确率从 `6/33` 推到 **`25/33`**（Top-8 `27/33`）。
   - 但反例 `res-20` 暴露出核心短板：多模块存在同名符号时，去掉自然语言/调用方上下文会导致正确定义掉到第 3 位。
   - **目标假设**：直接从非留出 Python 文件用 AST 导入关系自动生成「同仓库同名不同模块」的 **Hard Negatives**，微调 `BAAI/bge-reranker-v2-m3`（或 `Qwen3-Reranker-0.6B`），接入 `services/py-memory` 的门控重排分支，检验消歧提升与 P95 时延预算。

---

## 2. 本仓库硬性约束（不可逾越）

1. **锁定文档不改**：`docs/design/agent-runtime-design.md` 已锁定，严禁改动。
2. **工作流确定性不破**：不修改 Temporal workflow 历史命令序列；如确需涉及 workflow 行为必须遵守 `patches.py` / `workflow.patched`。
3. **绝对租户与路由隔离（`MAT-HARNESS-ISO`）**：所有微调后模型 Profile（`cand-reviewer-qwen3-4b`、`cand-reviewer-qwen3-8b`、`cand-reranker-bge-v2m3`）只能注册进隔离租户 **`sys-evolution`** 的 Registry 候选分支，通过 `pinned_model_profile` 在评测时显式指定，**绝不修改默认生产/开发租户 `t1` 路由**。
4. **防数据污染红线（一票否决）**：
   - Reviewer 训练集 **严禁** 出现任何 `S-10` 开发集/留出集题目，以及 `JudgeBench` 评测集样本；
   - RAG Reranker 训练集 **严禁** 包含 `developer-rag` 48 题留出集与 33 题备用集对应的目标源码文件与测试文件（通过文件路径 + AST 符号集合差集强制断言校验）。
5. **环境路径与 Git 规范**：
   - 使用 `UV_PROJECT_ENVIRONMENT=/home/hanwen/ml-lab/.uv-envs/agent-runtime`；训练与 `vLLM` 环境复用 `/home/hanwen/ml-lab/.venv-train` 与 `.venv-vllm`，**禁止把任何大权重/venv 写入 `/mnt/e`**；
   - 所有 GPU 任务必须包裹 `ML_TRACK=track1-runtime /home/hanwen/ml-lab/bin/with-gpu-lock.sh`；
   - 开发在新建分支 `feat/post-training-reviewer-rag` 进行，提交严格遵循 `AGENTS.md`（Author `hanwen-jiang <haven-just@qq.com>` + 11 个指定账号中随机选 1 个 `Co-authored-by`）。

---

## 3. 模块设计与文件落点

在 `services/py-learning/src/agentruntime_learning/post_training/` 下新增轻量训练与评测编排包（不新增 `pyproject.toml` 强绑定重依赖，训练脚本通过标准 Python CLI 在 `/home/hanwen/ml-lab/.venv-train` 下运行，`py-learning` 自身测试保持零 GPU 依赖全绿）：

```text
services/py-learning/
├── src/agentruntime_learning/post_training/
│   ├── __init__.py
│   ├── leakage_guard.py          # 强制去污染审计：校验训练集与 S-10/JudgeBench/RAG48/RAG33 零重叠
│   ├── reviewer_dataset.py       # 构造 Reviewer SFT 与双向去偏 DPO (prompt, chosen, rejected) 数据集
│   ├── train_reviewer_sft_dpo.py # RTX 4080 QLoRA 两阶段训练（SFT -> DPO，输出适配器到 /home/hanwen/ml-lab/runs/）
│   ├── rag_hard_negatives.py     # 基于 AST 导入解析的同名符号 Hard Negative 生成器
│   ├── train_reranker.py         # Cross-Encoder (bge-reranker-v2-m3 / Qwen3-Reranker-0.6B) 微调脚本
│   └── serve_and_eval_gate.py    # 持 GPU 锁拉起 :18000 vLLM -> 经 Gateway :8081 跑留出集 & Wilson 门禁 -> 退出释放
└── tests/
    ├── test_leakage_guard.py
    ├── test_reviewer_dataset.py
    └── test_rag_hard_negatives.py
```

---

## 4. 关键技术细节设计

### 4.1 路线 1A：Reviewer 两阶段后训练（RFT SFT → 双向去偏 DPO）

1. **客观 Ground-Truth 来源（绝不靠“弱模型拍脑袋标注”）**
   - 来源 1：从非评测任务族的 Agent Runtime 离线任务执行记录、开源代码修复轨迹（以及公开偏好基准训练切分）收集阶段快照（Node 产出、diff 摘要、沙箱命令退出码、测试是否实际重跑）。
   - 标签核验：**以沙箱独立重跑测试的真实退出码 + 测试文件哈希未变** 作为客观裁决依据：
     - `chosen`：准确识别出测试未重跑/补丁未生效/死循环同错，且严格符合 `reviewer_verdict` JSON Schema 的裁决输出；
     - `rejected`：漏判假完成（把未过测试判成 `done`）、不遵守升级阶梯继续原地 `repair`、或返回非法 JSON / 缺必填字段的输出。
   - **双向去偏配对（针对对比型裁决）**：沿用你在 `能力矩阵预算与覆盖-20261123.md` 提到的位置偏置防御——对包含 A/B 对比或双证据段的样本同时生成 `(A, B)` 与 `(B, A)`，仅保留逻辑一致样本，防止模型学到“总是选第一个”的捷径。
2. **数据量与切分**：目标构造 **`1,200–2,000` 条** 训练/验证样本（90% train / 10% internal val），完全隔离 S-10 留出集与 `JudgeBench` 评测子集。
3. **本机 `RTX 4080` 两阶段训练配方（峰值显存 `≤ 11.5 GiB`）**：
   - **Stage 1（SFT 格式与推理对齐）**：
     - 基座：`Qwen/Qwen3-4B`（首跑基线，`~7.5 GiB`）与 `Qwen/Qwen3-8B`（进阶对比，`~11.2 GiB`）；
     - 量化与 LoRA：`4-bit NF4` QLoRA（`r=16, lora_alpha=32`, target `q/k/v/o/gate/up/down_proj`）；
     - 序列与优化器：`max_seq_length=4096`, `per_device_train_batch_size=1`, `gradient_accumulation_steps=8`, `lr=2e-4`, `epochs=2`, `bf16=True`, `gradient_checkpointing="unsloth"`, `optim="paged_adamw_8bit"`；
     - **Loss Masking**：仅对 Assistant 输出的推理与 JSON Verdict Token 计算 Loss，Prompt 上下文全设 `-100`。
   - **Stage 2（DPO 决策边界强化，在 Stage 1 Merged/LoRA 基础上跑）**：
     - `TRL DPOTrainer`（`beta=0.1`, `lr=5e-5`, `max_length=4096`, `max_prompt_length=3072`, `epochs=1`, `bs=1, ga=8`），显式拉大「识别假完成 / 正确升级」与「盲目放行 `done`」的对数概率差。
   - 跑完后自动使用 Unsloth 合并成 BF16/FP16 HuggingFace 目录存入 `/home/hanwen/ml-lab/runs/track1-runtime/reviewer-merged/`，供 `:18000` `vLLM` 直接加载。

### 4.2 路线 1B：Developer RAG AST 硬负例重排器微调

1. **零人工标注构造 Hard Negatives（CPU 并行，半小时可造数千条）**：
   - 扫描仓库内**不属于** 48 题和 33 题留出集的 Python/Go 文件及外部开源代码仓，用 Python `ast` + `Tree-sitter` 提取真实 `from pkg.mod import Symbol` 调用关系：
     - Query：`"{caller_module} 里调用的 {Symbol} 定义在哪里？ / Where is {Symbol} imported by {caller_module} defined?"`（含多种自然语言问法模板 + 含上下文/无上下文变体）；
     - Positive：被实际 `import` 指向的目标文件代码块（含文件路径 + 声明行）；
     - Hard Negatives（每条采 `3–5` 个）：同仓库其他文件中**同名但未被当前调用方导入**的 `Symbol` 定义，以及同模块内名称相近的兄弟函数。
2. **本机训练（峰值显存 `~5–7 GiB`，20–40 分钟）**：
   - 基座：`BAAI/bge-reranker-v2-m3`（`sentence-transformers` `CrossEncoder` 或对比 Margin Loss），在 `RTX 4080` 上按 `max_length=1024, bs=4, ga=4, bf16=True` 训练 2 个 Epoch。
3. **服务接入验证**：
   - 将微调后重排模型权重路径挂入 `services/py-memory` 的配置门控（在原有 `40` 候选初召回之后仅针对有歧义或导航类请求触发），直接复测 **48 题与 33 题留出集**（严格对比基线：`25/33` 首引、`res-20` 是否改善、Top-8 是否不退步、P95 搜索耗时增量是否在 `< 80ms` 内）。

---

## 5. 分步并发执行清单与验收标准

### 阶段 1：CPU 侧开发与单测（可与 Track 2 / Track 3 100% 并发）
1. 实现 `leakage_guard.py`，读取 `docs/plan/evidence/resume-exp-20261123/developer-rag/{cohort,reserve}.json` 与 S-10 / JudgeBench 题目 ID 清单，实现自动哈希查重；
2. 实现 `reviewer_dataset.py` 与 `rag_hard_negatives.py`，离线产出格式化 JSONL/Parquet 训练集至 `/home/hanwen/ml-lab/runs/track1-runtime/datasets/`；
3. 在 `go-model-gateway`（仅新增候选配置/测试用 OpenAI-compatible Profile 夹具，不动核心路由逻辑）验证 `:18000` OpenAI 兼容后端注册到 `sys-evolution` 租户；
4. 验收：`pytest services/py-learning/tests/test_*` 全绿，且 `leakage_guard` 报告重叠题数 `= 0`。

### 阶段 2：GPU 训练（通过 `with-gpu-lock.sh` 自动排队执行）
1. `ML_TRACK=track1-runtime /home/hanwen/ml-lab/bin/with-gpu-lock.sh /home/hanwen/ml-lab/.venv-train/bin/python .../train_reranker.py`（~30 min）
2. `ML_TRACK=track1-runtime /home/hanwen/ml-lab/bin/with-gpu-lock.sh /home/hanwen/ml-lab/.venv-train/bin/python .../train_reviewer_sft_dpo.py --model Qwen/Qwen3-4B`（~60–90 min，随后可补跑 `Qwen3-8B` 对照）

### 阶段 3：严格控制变量的网关门禁评测（`serve_and_eval_gate.py`）
固定同一份冻结评测集、同一 4 条结构化代码底线、同一并发设置，依次评测：
- Arm 0：`Zero-shot Qwen3-4B / 8B`（基线开源小模型）
- Arm 1：`SFT-only`
- Arm 2：`SFT + 双向去偏 DPO`
- 参照历史记录：`claude-sonnet-5-5`（56.2%）与 `claude-opus-5-5`（81.3%）

必须同时统计并记录（不隐藏负结果）：
- `S-10 Holdout Verdict 准确率`（分子/分母） & `假完成漏判率`
- `JudgeBench 双向交换一致准确率`（A/B 与 B/A 都对才记分）
- `bad_structured_output` 比例（对比 `sonnet` 的 `6.2%`）
- 网关观测 `chat` span `P50 / P95` 延迟（ms）与等效 GPU 推理成本

### 阶段 4：`8-legged` 归档与分支提交
- 在 `/mnt/e/workspace/career/8-legged/实验复盘/` 新建实测复盘文档，按 `8-legged/AGENTS.md` 记录业务假设、样本隔离证明、对比表、正反样例（至少 1 个救回假完成的反例 + 1 个仍判错的坏例）与「别人怎么做」参考文献（如 SWE-RL / Critic-RM / JudgeBench 论文）；
- 按 `agent-runtime/AGENTS.md` 提交至 `feat/post-training-reviewer-rag`。
