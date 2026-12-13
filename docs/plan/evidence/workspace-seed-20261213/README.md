# CI 示例工作区的首份快照 · 2026-12-13

## 问题与决策

[上一轮追踪](../workspace-latency-20261213/README.md#36-秒花在哪里)里，两个小文件的创建耗时 36.4 秒，其中 94.5% 用于归还可写沙箱。这次改用 coding-agent 实际内置的 `ci_rounding`，即 `pricing.py` 与 `test_pricing.py` 共 1,588 字节。旧的 36.4 秒只用于解释动机。本轮单独重测旧版本以对齐输入。

采用条件为新租户第一次创建即可命中，创建时不借可写沙箱，成功返回前具备可恢复快照，副本文件、作者、提交与 Git 工作树正确，普通仓库和隔离策略不变。未预热用户账号，未调用模型，未更改传输实现、隧道、网络、后端选路、存档格式、协议或 Temporal 命令序列。

## 线上实测

[脱敏分段和工作流逐次结果](production.json)。使用新建的独立测试租户，给每次操作生成不同 ID。服务端在 ar-node-1，实际文件回读仍走原有 firecracker-node2 后端。以下直接调用 Worker 业务入口，包含数据库、策略和对象存储调用，不包含浏览器或队列。每行是单次观测。

| 代码 | 创建基线 | 其中归还沙箱 | 其中直接写初始快照 | 复制会话 |
|---|---:|---:|---:|---:|
| a644190f，原路径 | 32.312 s | 30.955 s | — | 3.023 s |
| a4b64817，隔离进程预验 | 1.808 s | — | 1.683 s | 3.020 s |
| 0a296378，发布后 | 2.227 s | — | 2.066 s | 3.535 s |

同输入的 Worker 观测耗时下降 93.1%。三次基线都生成 13 个文件和 12 个不同块，优化来自省掉新建可写环境再完整归档的过程。每次复制后核对 main、HEAD、作者、独立快照、空 diff 和两个文件的内容。单次数据受存储往返波动影响。副本时间没有相同幅度的改善，旧版和新版仍然读取源清单与 Git 引用。读取、编辑和执行没有改用模板。

另用正式 Temporal workspace 队列，在三个新租户上顺序执行 `WorkspaceOperationWorkflow`。从提交工作流到取得结果分别为 2.671、2.723、2.771 秒，中位数 2.723 秒。对应 Worker span 分别为 1.956、2.165、1.874 秒，均有 `workspace.initialization=seed`，均未产生可写环境。复制会话中位数 4.215 秒。3/3 组核验了副本的 Git 日志和文件，初始六组线上对照合计 12 个工作区全部已清理。这里没有计量第三方登录、浏览器往返、弹窗绘制或首个模型任务，不代表线上 P95。测试租户的存储操作有真实资源开销，未单独计费。

正式镜像到位后，用同一提交和输入另跑一次 Temporal 验收。创建 2.893 秒，其中 Worker 2.023 秒，写快照 1.882 秒。复制会话 3.505 秒，日志和两个文件均正确。前面三个租户使用临时构建的同提交镜像，本次使用流水线发布的镜像，四次带队列的创建中位数合计 2.747 秒，复制中位数 4.142 秒。最终 14 个测试工作区均为 deleted，活动测试沙箱为 0。

## 实现边界

- [离线构建](../../../../scripts/prepare_workspace_seed.py)读取可信公开文件，用 Git 生成索引与树标识。部署数据只有文件名、SHA-256、树标识和不含作者的 Git 索引。应用不向 Runtime 提交预制仓库地址。
- [模板匹配](../../../../services/py-worker/src/agentruntime_worker/workspace/seed.py)验证文件集合、内容、Git 索引版本、校验和及对象树。只允许小型、平铺、普通文件。仅 archive 模式的 root 初始文件可匹配。环境配置、远端、复制来源、凭据、分支、作者不适配、内容变化、模板不合法或缺失一律沿用沙箱路径。
- [创建入口](../../../../services/py-worker/src/agentruntime_worker/workspace/operations.py)按原有租户和配额预留。Worker 不在宿主机运行用户代码或 Git。新提交使用当前作者和预留时间。所有块通过绑定到目标租户的 ObjectStore 写入目标工作区，未共享用户数据或跨租户引用。Git 兼容性使用 SHA-1，模板匹配、存档块和恢复校验继续使用 SHA-256。
- [存档逻辑](../../../../services/py-worker/src/agentruntime_worker/workspace/archive.py)最多并行写 12 个块，等待所有写入结束才发布清单。已有块只在字节一致时复用。新工作区的 HEAD、快照记录与异步操作成功结果在同一次数据库事务中发布。Activity 重试复用已提交结果。失败时只释放本次未发布的预留，不清除旧副本依赖的块。跨存储操作没有全局事务，进程在预留后被强杀或清理期间存储持续失效仍可能留下需对账的对象。

## 本地对照与复跑

macOS arm64、Python 3.13.14、Go 1.26.1、PostgreSQL 17.10、Temporal CLI 1.9.1、Rust sandbox-agent、local + archive。

- [10 对交替运行](worker-pairs.json)使用同一套真实 Sandbox Service 和一次性 PostgreSQL schema，按轮交替开关模板的先后顺序，每臂使用独立租户。创建中位数 76.90 → 5.70 ms，借可写环境 10 → 0 次，20 组都能复制并读回相同文件。[重复运行](worker-repeat.json)为 82.415 → 6.165 ms。此组只量 Worker，不含工作流。
- [最早的并发结果](first-concurrency.json)出现过 `unique_violation`。修复后 6 路同名并发创建和删除后同名重建，两组均只有 1 个成功、5 个 `workspace_exists`、1 份活动快照。注入事务提交前失败，未发布快照或成功结果。注入提交成功后响应丢失，重试直接读取结果，未再次执行创建。
- [关闭](web-without.json)和[开启](web-enabled.json)模板时，分别运行相邻仓库 `docs/evidence/workspace-latency-20261213/web_e2e.py`，使用真实 coding-web、临时数据库和本地 Temporal。每臂 5 个新租户、同键重复提交、模拟浏览器轮询。示例创建中位数 580.43 → 279.74 ms，开会话 273.71 → 277.35 ms。两臂所有文件逐字节一致，跨租户读均返回 404。这一对照未测真实浏览器时间。
- [本地生命周期记录](local-lifecycle.txt)包括 `git fsck --strict`、`git write-tree`、干净状态、编辑、提交、重新存档、删除后重新使用名字、容量不足、修改文件与挂卷回退。练习原有 5 个单测里仍有 3 个预期失败。未改变题目。
- 首次整组回归遇到本机磁盘不足，先恢复可用空间再从新临时目录完整复跑。初次独立 PostgreSQL 组件运行缺少 task-service 的 tasks 表，脚本在临时 schema 补了空查找表，真实全栈验证仍使用 task-service 的正式迁移。上述两次中断不计入成功样本。
- 最终 Worker 工作区、配置、回放和分块复制合计 123 项通过，Helm 相关 12 项通过。Workspace API 的 PostgreSQL 端到端、Go workspaceapi、task-service 命令包、Sandbox Service archive 包和 workspaceapi vet 通过。

在 Runtime 根目录使用本地虚拟环境与可丢弃的 PostgreSQL 数据库，连接串通过环境变量 `AR_RELATIONAL_DSN` 提供。对照脚本会创建和清理独立 schema。确保 PATH 上有 git、go、psql、temporal，已构建 Rust sandbox-agent，两个仓库并排检出。

```sh
export PATH="$PWD/.venv/bin:$PATH"
export AR_SANDBOX_AGENT_BIN="$PWD/target/release/sandbox-agent"
export PYTHONPATH="$PWD/services/py-worker:$PWD/tests/e2e"
evidence=docs/plan/evidence/workspace-seed-20261213
sample=../coding-agent/internal/samples/ci_rounding
export AR_WORKSPACE_SEED="$(python scripts/prepare_workspace_seed.py "$sample")"
python "$evidence/compare.py" "$sample"
AR_WORKSPACE_SEED="" python ../coding-agent/docs/evidence/workspace-latency-20261213/web_e2e.py ../coding-agent
python ../coding-agent/docs/evidence/workspace-latency-20261213/web_e2e.py ../coding-agent
```

[组件测量脚本](compare.py) · [本轮模板描述](ci-rounding.seed.json)。线上使用同一组输入，通过隔离测试租户调用 WorkspaceOperations 和 workspace 队列。按顺序建基线、复制、在副本读日志和两个文件、删除副本再删除基线。不要把真实租户标识或认证信息写入证据。

## 部署和回退

只在 workspace 池启用 `AR_WORKSPACE_SEED`。Helm 可用 `--set-file worker.workspaceSeed=ci-rounding.seed.json`。默认空值，其他队列不渲染这个变量。修改示例内容后需重新生成模板，未更新时会继续用普通路径。禁用时仅移除此变量，已创建的标准快照可照常使用。不要回滚已有租户数据。

线上 Deployment 的 revision 14 为旧版本，15 为基于线上旧镜像加入同提交代码的临时版本，16 为[正式镜像](https://github.com/Hanwen-Jiang/agent-runtime/actions/runs/49082672433) `main-0a296378`。三个副本的七个变更源文件、模板和镜像摘要均已核验。保存的模板在 ar-node-1 的 `/opt/ar-cluster/releases/workspace-seed-20261213-0a296378/seed.json`。本次只更新该 Deployment，下次整套 Helm 更新需一并带上模板。Sandbox Service、出口网关、fc-manager-node2、task-service、coding-web 的 Deployment generation 以及后端 ConfigMap 版本都未变化。

[同一提交的 CI](https://github.com/Hanwen-Jiang/agent-runtime/actions/runs/49082672398)的端到端任务成功，整仓未通过。py-worker 有 1,678 项通过、1 项跳过和 4 项失败。与[之前的运行](https://github.com/Hanwen-Jiang/agent-runtime/actions/runs/49049646478)逐项匹配的失败是工作流确定性静态检查、两个规划工具目录用例和人工升级选项用例。其他失败组涉及契约与部署、学习评测组件、K8s 沙箱一致性和 Rust。未将这些任务计为通过。
