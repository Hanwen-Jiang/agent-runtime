# 工作区冷启动与会话复制 · 2026-12-13

## 结论

线上一次会话复制的 Activity 首次尝试在读取源清单时遇到 `object_store_unavailable`。失败清理还要列举对象，清理失败后留下一个没有快照、文件和 HEAD 的活动占位。下一次尝试按独占创建检查，返回 `workspace_exists`。同一目标只有一条创建操作记录。第二次用户提交也出现相同现象。未把既有的工作区当成可复用结果。

先将 workspace Worker 调度到能读取现有存储的节点，再发布应用修复。数据库的 default 策略 v6 已经是 `firecracker-node2`，回退顺序为 `firecracker`、`cloudflare`，要求 microVM。没有改后端、隔离级别、网络、凭据、传输实现或存档格式。

## 线上分段

[脱敏观测记录](production.json) 来自一个隔离测试租户。调度修正后，旧版和新版各执行一次。通过部署的 Worker 调用工作区操作，经过现有 Sandbox Service、Firecracker、PostgreSQL 和对象存储。输入为两个小文件，不使用真实用户仓库或模型。时间包括 Worker 工作，未计入浏览器、登录、Git 平台或 Temporal 排队。两个版本均校验复制的 HEAD、文件数和 demo.py 内容。两轮共创建 6 个工作区，结束时均已清理，活动沙箱为 0。

| 操作 | 旧 Worker af645329 | 新 Worker a644190f |
|---|---:|---:|
| 两个文件初始化 Git 工作区 | 68.216 s | 36.398 s |
| 从基线复制会话 | 12.472 s | 6.605 s |
| 读取副本文件 | 7.820 s | 5.801 s |
| 创建空 multi | 5.181 s | 0.173 s |
| 根快照的文件数 / 字节数 | 28 / 24,836 | 13 / 1,010 |
| 整轮借用环境数 | 5 | 3 |

每臂只有一个观测点，有缓存、网络、调度和时序差异。不能把这组对比当成生产 P50、P95 或全体新账号的提速保证。创建两个文件仍需约 36 秒，首个真实远程仓库的克隆耗时未测。

### 36 秒花在哪里

回查同两次操作的 Tempo `runtime.workspace_op` 和 PostgreSQL 记录，没有新增运行。[原始分段](production.json)中的 `create_root_trace_ms` 是 Worker 内部计时，`ms.create_root` 是外部调用计时。测试输入是 README.md 与 demo.py，和网页 CI 示例同走写入初始文件的路径，内容不同。

| Worker 阶段 | 旧版 | 新版 |
|---|---:|---:|
| 借环境 | 0.869 s | 1.260 s |
| 写文件与 Git 命令 | 0.187 s | 0.272 s |
| 归还环境 | 67.046 s | 34.392 s |
| 其他 | 0.111 s | 0.471 s |
| 总计 | 68.212 s | 36.395 s |

各阶段单独取整到毫秒。新版归还占 94.5%。[Worker](../../../../services/py-worker/src/agentruntime_worker/workspace/operations.py) 在返回创建结果前等待 Release。[Sandbox Service](../../../../services/go-sandbox-service/internal/broker/archive_lease.go) 对一次性可写环境先保存快照，再销毁。首次快照由 27 个新数据块减到 12 个。即使内容很小，也有块存在性检查、写入、核验、发布清单和清理工作。部分请求并行，不能按块数乘以一次请求时间。

按数据库的 `tenant_id`、`workspace_id`、`env_ref` 对齐可写环境与快照。新版从环境就绪到取快照时间戳为 29.441 秒，从该时间戳到销毁为 4.991 秒。[快照代码](../../../../services/go-sandbox-service/internal/archive/archive.go) 在处理块之后、写清单之前取时间戳。前段也含命令，后段也含写清单、记账和清理。该追踪没有细分的子 span，不能将 34.392 秒全部计为上传或 VM 销毁。这两段和 Worker 分段重叠，不可相加。

## 本地对照

同一台 macOS arm64 机器，Go 1.26.1、Python 3.13.14、PostgreSQL 17.10、Temporal CLI 1.9.1、Rust sandbox-agent、local + archive，模型 mock、决策 stub。每个版本独立启动整套服务，每次使用 10 个新租户。一个本地单文件裸仓，每次建 multi、列空仓、挂仓、列仓、复制、建单文件 root、复制和回读。独立检验仓库记录、HEAD 和文件。各段是同步 Workspace API 请求用时中位数，单位 ms。

| 版本与原始数据 | 新建 multi | 列空仓 | 挂仓 | 列已挂仓 | 复制 multi | 复制 root | 借环境总次数 |
|---|---:|---:|---:|---:|---:|---:|---:|
| [6542dc05 基线](baseline.json) | 137.00 | 99.69 | 151.62 | 93.37 | 149.94 | 99.97 | 50 |
| [956ded1c 直查元数据](read-only.json) | 139.59 | 0.64 | 148.95 | 0.58 | 91.99 | 98.50 | 50 |
| [6cd32c9a 清理与按需借用](leases.json) | 83.93 | 0.62 | 148.12 | 0.57 | 99.78 | 99.28 | 20 |
| [a644190f 精简 Git 初始化](candidate.json) | 84.59 | 0.60 | 147.27 | 0.61 | 100.30 | 99.94 | 20 |

40/40 组均保留仓库记录、提交和文件。首批列表免走 Temporal 是可单独观察的变化。后两组同时包含多处修改。local 模式下复制 root 几乎不变，不能用本机复制时间推测真实 VM 的冷启动开销。没有更改 Git 历史深度、仓库授权、存档校验或 Tenant 过滤。

- `ListRepos` 复用调用方认证和限流，按认证租户绑定存储。单条左连接区分不存在、已删除、root 和空 multi，按 path 排序。只在表或列未迁移时退回原 Worker 路径。
- 空 multi 在 archive 且没有环境配置时只预留元数据。挂卷、含环境配置和有复制源的请求没有走这个分支。已有可写环境时继续核对 busy 并存入未提交改动。
- 新 Git 目录省去系统模板自带的示例钩子，保留 hooks、info 目录。首挂前目录为空可省去一次大小扫描，配置了容量限制时仍校验克隆后的完整目录。
- 先核验源 HEAD 再发布副本快照。失败时按租户、目标 ID、创建时间、状态和空内容条件释放本次预留。已发布的副本仍走完整清理。

## 故障注入和复跑

[旧版](fault-before.json)、[修复后](fault-fixed.json)、[加入按需借用后](fault-fast.json)。对本地真实 Sandbox Service 和 Worker 操作注入清单 GET、Git HEAD 块 GET、目标清单 PUT 短暂失败，同时令清理的 LIST 失败。相同输入重试，恢复成功由 0/3 到 3/3。持续故障三次都保留原错误，不占活动名额。不同创建请求复用已存在 ID 仍被拒绝，源 HEAD 不变。脚本直接重复调用 Activity 的业务入口，没有改变工作流重试规则，也没有覆盖进程硬退出或所有跨存储提交窗口。

在对应版本的 Runtime 根目录使用项目虚拟环境和本地试验库。将下列脚本保存在版本切换之外，设置 `EVIDENCE` 指向脚本目录。使用一次性 PostgreSQL 普通角色，设置 `AR_RELATIONAL_DSN` 后 dev stack 会为当次运行创建独立 schema。不要使用生产库。未设置时使用 SQLite，结果不含环境计数。

```sh
export PATH="$PWD/.venv/bin:$PATH"
export AR_SANDBOX_AGENT_BIN="$PWD/target/release/sandbox-agent"
PYTHONPATH="$PWD/tests/e2e" python "$EVIDENCE/workspace_bench.py" 10
PYTHONPATH="$PWD/services/py-worker" python "$EVIDENCE/copy_fault.py"
python -m pytest -q services/py-worker/tests/test_workspace*.py services/py-worker/tests/test_chunked_workspace_copy.py
go test ./services/go-task-service/internal/workspaceapi ./services/go-task-service/cmd/task-service
```

[测量脚本](workspace_bench.py) · [故障注入脚本](copy_fault.py)。基线采用仅修正 dev stack 停用后端占位地址的提交。此前的 main 无法启动本地 Sandbox Service。Worker 工作区套件 88 项通过，Go 两个相关包及 workspaceapi vet 通过，PostgreSQL 的 `test_workspace_api.py` 通过。开发栈测试使用 SQLite 时 8/8 通过，设置 PostgreSQL 时 7/8，剩余用例显式从 SQLite 读对话。此项不计入工作区 88 项。

## 发布与恢复

- 集群只更新了 workspace Worker、task-service 和相邻应用 coding-web。task-service 为 `main-956ded1c`，与 `a644190f` 的服务源码及依赖相同。workspace Worker 为 `main-a644190f`，三个 Pod 的 Python 源文件摘要一致。
- 三个应用负载调度在 `ar-node-1`。workspace 原先有两个副本位于 `ar-node-2`，用同一无内容测试键各读两次都超时。最终三个副本各两次均得到预期的 NotFound。宿主机 Firecracker 仍在 `ar-node-2` 运行。此次仅修改 Deployment，未重写 Helm 整套配置。整套升级或节点维护时需核对调度和镜像，现状减少了应用层的跨节点容灾能力。
- 需要回退时，先核对 Deployment 历史。workspace 的 revision 13 是同节点上的旧镜像，task-service 旧镜像为 `main-af645329`。回退应用时保留已验证可用的调度条件。恢复跨节点调度前，先从候选节点的 workspace Worker 验证存储可读。
- [镜像构建](https://github.com/Hanwen-Jiang/agent-runtime/actions/runs/49049646631)成功。[整仓 CI](https://github.com/Hanwen-Jiang/agent-runtime/actions/runs/49049646478)仍失败。[前次 main](https://github.com/Hanwen-Jiang/agent-runtime/actions/runs/46703767540)同样有六组失败。能逐项匹配的包括 workflow 静态检查、规划工具目录、模型白名单、评测组件和 K8s sandbox 一致性。当前端到端任务还有超时，不能把整仓标成通过。
