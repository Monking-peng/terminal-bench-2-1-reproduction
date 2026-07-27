# Terminal-Bench 2.1 评测系统复现工程

这是一个**锁版本、可审计、可重复运行**的 Terminal-Bench 2.1 复现工程。当前已经在本地真实跑通最关键的核心闭环：

> 官方任务 → Docker 隔离环境 → Agent 安装与推理 → 终端操作 → 测试延迟注入 → Verifier 评分 → Token/成本/轨迹落盘 → Harbor Viewer 展示

当前成果包括完整的 Oracle 89 题首轮控制、5 题定向 remediation，以及已经结束的
Nop 89 题负对照。**这些实验验证的是评测系统，不是模型排行榜；真实模型的官方规模
实验尚未执行，因此本项目不声称复现了官方分数。**

面试官可直接从
[GitHub Pages 一页案例](https://monking-peng.github.io/terminal-bench-2-1-reproduction/)
进入；源码、报告和证据仍以本仓库为唯一事实源。阅读路径与可直接发送的话术见
[`docs/interviewer-delivery.md`](docs/interviewer-delivery.md)。

## 当前结论

截至 2026-07-25，批量系统控制的真实状态如下。三行的统计口径不同，不能拼成一个
benchmark score：

| 批次 | 真实覆盖 | 客观结果 | 证据状态 |
|---|---:|---|---|
| Oracle 首轮控制 | **89/89 终态** | Reward=1：79；Reward=0：5；未评分异常：5 | 已本地封存并生成 SHA256 清单 |
| Oracle 定向 remediation | **5/5 终态** | 3 个异常恢复为 Reward=1；2 个 Verifier timeout 再次超时 | 独立封存，不替换首轮结果 |
| Nop 全量负对照 | **89/89 终态** | Reward=1：0；Reward=0：86；未评分异常：3 | 真实运行已结束；严格报告保持 `incomplete` |

> Nop Job `full-nop-89-20260725-113039` 的 89 个 Trial 都已结束，且没有发生重试。
> 其中 86 题得到 Reward 0，3 题发生 `VerifierTimeoutError`，因此没有 Reward。
> 严格报告把这 3 题保留为未评分异常，不会为了凑出“89 题全零”而把异常改写成 Reward 0。

单题关键 Demo 于 2026-07-24 完成。官方 `regex-log` 任务的三组对照实验如下：

| 对照 | Agent / 模型 | Reward | 总时长 | Token | 成本 |
|---|---|---:|---:|---|---:|
| 正向上界 | Oracle | **1** | 119.504 秒 | 不适用 | 不适用 |
| 负向下界 | Nop | **0** | 123.672 秒 | 不适用 | 不适用 |
| 真实 Agent | Codex `0.125.0` + `openai/gpt-5.5` + `xhigh` | **1** | 307.768 秒 | 123,365 input / 104,064 cached / 6,145 output | **$0.332887** |

Codex Trial 还有这些可审计信息：

- 未缓存输入：19,301 tokens（`input - cached`）。
- Agent 安装阶段：118.869 秒；Agent 执行阶段：149.405 秒；Verifier：23.756 秒。
- 原始轨迹格式：`ATIF-v1.7`，共 10 steps；公开脱敏轨迹保留 8 steps，移除了系统指令和运行环境上下文。
- 官方任务校验和：`31dc6115c061b96539a5287090ce41a7a89d3201c291b9b843bd70e416f35c39`。
- `$0.332887` 是适配器写入结果的成本估算，不等同于账单结算金额。

此外，第二个更重的官方任务 `train-fasttext` 已完成 Oracle Trial：**Reward=1**，总时长 **403.103 秒**，Verifier 的 `test_accuracy` 与 `test_model_size` 共 **2 tests passed**。首轮 Trial 未采集最终 `model.bin`，因此补充执行了 artifact 固化 Trial `train-fasttext__CFJzXoH`：**Reward=1**、241.438 秒，成功保存 106,785,163 bytes 的 `model.bin`，SHA256 为 `0110122f15532848b51230609b070a177ed4065b4d53bd496e592bf80cc3013f`。这证明本地链路不只适用于轻量文本任务，但尚未运行该任务的真实模型 Agent。

公开脱敏证据见
[`evidence/public/demo/codex-regex-log/manifest.json`](evidence/public/demo/codex-regex-log/manifest.json)；
它由私有运行产物按白名单确定性生成，并用 `SHA256SUMS` 覆盖每个公开文件。完整原生日志只留在
本地私有证据层。

单题 Oracle/Nop 与 `train-fasttext` 产物事实另由
[`system-control-artifact-attestation.json`](evidence/public/demo/system-control-artifact-attestation.json)
绑定到私有源文件哈希；它只公开 reward、时间、字节数与 SHA256，不分发官方任务数据、原始
session 或模型二进制。

### 三组结果分别证明什么

- **Oracle=1**：官方解答、任务环境和评分器可以闭环，避免把环境故障误判成模型失败。
- **Nop=0**：什么都不做无法通过，避免评分器“无条件给分”。
- **Codex=1**：真实的“模型大脑 + Agent 手脚”路径能完成任务，并产生可回放轨迹、Token 与成本记录。

这三组实验能证明**单题核心系统有效**，但不能推出 89 题总体准确率。

## 复现锁

[`upstream.lock.json`](upstream.lock.json) 是来源真值；关键锁如下：

| 对象 | 锁定值 |
|---|---|
| Harbor | `v0.20.0`，commit `459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc` |
| Harbor tag object | `f75477f2ad0b04fad199b0cb80689cc23a06c72d` |
| Terminal-Bench 2.1 repo | commit `5c8eadf1f393183288fa08b8f73ca9a469cc5e00` |
| 官方数据集 | `terminal-bench/terminal-bench-2-1` |
| 数据集 ref | `sha256:7d7bdc1cbedad549fc1140404bd4dc45e5fd0ea7c4186773687d177ad3a0699a` |
| 任务数 | **89** |
| Codex 参数 | CLI `0.125.0`，`openai/gpt-5.5`，`reasoning_effort=xhigh` |

本地数据集目录中的 89 个任务由官方 registry resolution 下载。运行时真值是直接在 WSL
`/opt/tb21/datasets/terminal-bench-2-1` 上生成的
[`manifests/terminal-bench-2-1-runtime-tasks.json`](manifests/terminal-bench-2-1-runtime-tasks.json)
及对应 CSV；它为每题保留官方 package digest、Harbor 运行时 checksum 和原始字节 tree
hash。另一个 `manifests/terminal-bench-2-1-tasks.json`
是 Windows 上游源码 checkout 的私有开发库存，因 CRLF/LF 差异不能冒充运行时字节哈希，
也不会进入公开仓库。两个库存
declared/observed 均为 89，官方 ref 无缺失；[`manifests/registry-resolution.json`](manifests/registry-resolution.json)
保留完整 resolution。官方仓库中额外出现的 `analysis-task-template/task.toml` 是排行榜分析
模板，不是第 90 道 benchmark 任务。

## 已完成与未完成

| 模块 | 状态 | 说明 |
|---|---|---|
| 独立本地运行底座 | ✅ 已完成 | 独立 `TB21Lab` WSL2、Ubuntu 24.04、Docker、Python/uv；与其他本地工作负载隔离 |
| Harbor 核心 | ✅ 已完成 | 从锁定 commit 构建并验证 CLI |
| 官方数据集 | ✅ 已完成 | 89 题、精确 registry ref、逐任务 resolution |
| 核心三对照 Demo | ✅ 已完成 | `regex-log` 的 Oracle=1、Nop=0、Codex=1 |
| 真实 Agent 证据 | ✅ 已完成 | 公开层含脱敏 ATIF、Token、成本与 Verifier；原生日志只在私有层 |
| Harbor Viewer | ✅ 已完成 | 官方 Viewer 源码构建，本地 Jobs/Trial/Trajectory 页面可用 |
| `train-fasttext` 第二复杂样例 | ✅ Oracle 与 artifact 已完成 | 首轮 2 tests passed；补充 Trial 固化 106.8 MB `model.bin`；真实 Agent 尚未运行 |
| 89 题 Oracle 首轮控制 | ✅ 已完成并封存 | 89/89 终态；Reward=1/0 为 79/5；另有 5 个未评分异常 |
| Oracle 异常 remediation | ✅ 已完成并独立封存 | 精确重跑 5 个首轮异常；3 个恢复，2 个 Verifier timeout 仍未解决 |
| 89 题 Nop 负对照 | ✅ 真实运行已结束 | 89/89 终态；Reward=1/0 为 0/86；另有 3 个未评分 Verifier 超时；retries=0 |
| 正式 Agent 全量实验 | ⏳ 未完成 | 尚未执行官方规模的 89 题 × 5 attempts |
| 公开后端的依赖与接线检查 | ✅ 接口级验证已完成 | 29 个锁定发行包、28 个公开 import、22 个公开环境 factory、23 个环境 CLI config、2 个 Agent factory 均验证；未创建需要私有账号的真实云资源，SkyPilot 私有 EA API 除外 |
| 官方与本地全量配置 | ✅ 已完成 | 官方 Daytona/64 并发原始配置，以及 Oracle/Nop 89 题、Codex 89×5、五个 Agent/模型系统 89×5 本地 Docker 配置 |
| 排行榜统计与失败分类 | ✅ 严格引擎完成 / ⏳ 数据未齐 | 按完整配置指纹分组，核验逐题 digest、运行时 checksum、Harbor commit、reward.txt 与异常；当前诚实输出 `incomplete` |
| Frontier Finance | ⏳ 未在本工程完成 | 本仓库当前只承载 Terminal-Bench 2.1 |

官方配置是 89 题、5 attempts、64 并发、Daytona 环境；仅 Codex 一行即为 **445 Trials**。
当前真实批量证据是 Oracle 89 题首轮、5 个首轮异常的独立 remediation，以及 Nop
89 题全量运行。它们是系统控制，不是模型成绩，不能与官方排行榜分数直接比较。

Oracle 首轮的 5 个 Reward=0 是已评分任务失败；另有 5 个 Trial 因 3 个环境启动异常和
2 个 `VerifierTimeoutError` 保持未评分。定向 remediation 只把这 5 个异常另行重跑：
3 个环境启动异常恢复为 Reward=1，2 个 Verifier timeout 再次超时。首轮统计始终保留，
没有被重跑结果覆盖。Nop 的 89 个 Trial 均已结束：86 个 Reward=0，0 个 Reward=1，
`torch-tensor-parallelism`、`pytorch-model-recovery` 和 `torch-pipeline-parallelism` 发生
`VerifierTimeoutError`，3 题保持未评分。也就是说，真实结论是“86 个明确的 0，加 3 个
裁判超时”，不是“89 个 Reward 0”。

Harbor 的 `--all-extras` 已完整安装，venv 约 8.1GB。无凭据验证报告见
[`reports/generated/harbor-extras-validation.json`](reports/generated/harbor-extras-validation.json)。
易读版见
[`reports/generated/harbor-extras-validation.md`](reports/generated/harbor-extras-validation.md)。
它证明依赖、SDK API surface、Harbor factory 和 CLI 配置接线，不等于已创建
Daytona/E2B/GKE/EC2 等真实云资源。SkyPilot 上游明确标为 private early
access：发行包已锁定安装，但 `sky.sandbox` 不公开，因此单独记为边界而不是
伪装全绿。

全量矩阵审计器可从本地私有 Trial 重新生成工作报告；该临时报告不进入干净公开历史。
Oracle 首轮、remediation 和 Nop 全量运行均已完成审计。Nop 严格报告仍显示
`status=incomplete`，原因是 3 个 Verifier 超时保持 unscored，而不是运行仍未结束；这些
控制实验永不输出 benchmark score。脚本也不会合并不同版本、reasoning、工具、环境、超时、
并发或 retry 配置。只有真实模型的 89×5 全部通过 provenance、异常与 Reward
交叉校验后，才会输出本地 benchmark score；它仍不会自动标成官方排行榜等价复现。

## 快速查看

克隆公开仓库后，先做不需要凭据、模型调用或私有证据的完整验收：

```powershell
Set-Location (git rev-parse --show-toplevel)
py -3 -m unittest discover -s tests -p "test_*.py"
py -3 tools\verify_public_release.py --strict-git
```

当前公开页面只展示已核验事实，不会把 Nop 的 3 个未评分异常改写成 Reward 0。Nop、
Oracle 与 remediation 三套证据全部完成最终 Release 封装后，再运行
`finalize_public_release.py --check` 和
`verify_public_release.py --strict-git --release`。

完成 [`docs/demo-runbook.md`](docs/demo-runbook.md) 的本地安装和真实复跑后，可以启动
Harbor Viewer 查看本机私有 Job：

```powershell
wsl -d TB21Lab -- /opt/tb21/bin/harbor view /opt/tb21/jobs --port 8088 --host 0.0.0.0 --jobs --no-build
```

然后打开 `http://127.0.0.1:8088/`。公开仓库不含 `runs/` 私有证据，摘要和 Viewer 必须基于
自己复跑生成的 Job；未来发布结论必须来自届时封存并校验通过的公开证据和控制汇总。

全 89 题的无模型对照入口：

```powershell
.\demo.ps1 -Action oracle-89
.\demo.ps1 -Action nop-89
```

全量 Job 完成后用精确 Job 名做不可覆盖导出和严格报告：

```powershell
.\demo.ps1 -Action export-full -JobName full-oracle-89-YYYYMMDD-HHMMSS
```

导出器直接通过只读 UNC 文件入口取证，不调用 `wsl.exe`。它会拒绝
`finished_at` 为空、running/pending 非零或 completed/total 不一致的 Job；对源树做
逐文件 SHA256 冻结、流式复制、源端复核与发布后复核；同包保存三个 provenance
锁，并拒绝链接、特殊文件、路径碰撞、合并和覆盖已有证据。导出只承诺文件字节与目录
布局一致，不宣称保留 Linux owner、mode、ACL、xattr 或稀疏布局。

Oracle、Nop 和定向 remediation 三组精确导出及报告齐备后，用单一命令做
全链本地封存；完整变量定义和验收说明见
[`docs/release-runbook.md`](docs/release-runbook.md)：

```powershell
py -3 tools\seal_public_release.py `
  --oracle-dir $OracleDir --oracle-report $OracleReport `
  --nop-dir $NopDir --nop-report $NopReport `
  --remediation-dir $RemediationDir --remediation-report $RemediationReport `
  --version $Version --assets-dir $AssetsDir --staging-dir $StagingDir `
  --git-name $GitName --git-email $GitEmail
```

该命令强制三份 ZIP、manifest、SHA256SUMS 和一个只有 `main`/单根提交的
strict-verified staging；所有最终文档先在隔离快照中生成，私有工作仓库保持
只读。它只做本地封存，不创建 remote，也不上传或发布。

付费全量入口保留，但需要显式成本开关：

```powershell
.\demo.ps1 -Action codex-89x5 -AllowLargePaidRun
.\demo.ps1 -Action matrix-89x5 -AllowLargePaidRun
```

后者分别会创建 445 和 2,225 个模型 Trials；脚本不会默认误触。

## 工程结构

```text
terminal-bench-2-1-lab/
├─ configs/demo/                 # Oracle / Nop / Codex / 第二复杂样例配置
├─ configs/full/                 # 89 题 Oracle/Nop、Codex 与五个 Agent/模型系统配置
├─ configs/official/             # 锁定上游的 Daytona/64 并发排行榜原始配置
├─ datasets/synthetic-terminal-bench/
│  └─ ...                        # 仅用于管线健康检查，不计入正式 benchmark
├─ docs/
│  ├─ architecture.md            # “模型大脑 + Agent 手脚”真实调用链
│  └─ demo-runbook.md            # 演示与复跑手册
├─ infra/                        # WSL、Docker、代理、Harbor、Viewer 安装脚本与版本锁
├─ manifests/                    # 上游源码库存 + WSL 运行时库存 + registry resolution
├─ evidence/public/              # 可公开的脱敏证据、控制摘要与 SHA256
├─ reports/generated/            # 经审批的公开派生摘要
├─ runs/demo/                    # 本地私有原始 Harbor 证据（Git/公开仓库不含）
├─ runs/full/                    # 本地私有、不可覆盖的全量证据（Git/公开仓库不含）
├─ tests/                        # 报告器防假阳性测试
├─ tools/
│  ├─ build_demo_report.py       # 零第三方依赖的取证摘要器
│  ├─ build_full_matrix_report.py # 89×N provenance/配置/异常/Reward 严格审计
│  ├─ build_evidence_manifest.py # 导出证据的逐文件 SHA256 清单
│  ├─ export_full_job.py         # 不依赖 wsl.exe 的 UNC 冻结与原子导出器
│  └─ download_official_dataset.py
└─ upstream.lock.json            # 上游版本、commit、数据集 ref
```

`datasets/synthetic-terminal-bench/` 只用于基础健康检查，**不会混入正式 Terminal-Bench 2.1 成绩**。

## 为什么这套材料可审计

私有证据层为每个 Trial 保留：

- `config.json`：实际解析后的运行配置；
- `lock.json`：任务 digest、Agent、模型和环境锁；
- `result.json`：Reward、时间、Token、成本与异常；
- `agent/trajectory.json`：标准化 ATIF 轨迹；
- `agent/*.txt` 与 `agent/sessions/`：Agent 原生日志；
- `verifier/test-stdout.txt` 与 `reward.txt`：测试输出和最终得分。

公开层不复制原生 session、Codex 日志、系统步骤或环境上下文，只发布经过白名单筛选的
config、lock、result、Verifier 输出和脱敏轨迹，并明确记录原始 10 步到公开 8 步的删除口径。

摘要脚本递归发现 Trial，不依赖随机 Trial ID，并对缺失可选字段和失败 Trial 做容错。
全量报告器还要求 Trial lock 的官方 digest、Job Harbor commit、运行时 task checksum、
配置指纹和 `reward.txt` 全部一致；异常 Trial 即使残留数字 Reward 也不能进入分数。
106.8MB 的 `model.bin` 保留在本机并用大小/SHA256 审计，Git 默认忽略该可重建二进制，
避免超过 GitHub 单文件限制。原始结果始终是事实来源，Markdown 只是派生视图。

## 官方来源

- [Terminal-Bench 2.1 发布说明：89 个任务、修复其中 28 个任务](https://www.tbench.ai/news/terminal-bench-2-1)
- [Terminal-Bench 2.1 官方数据集仓库（锁定 commit）](https://github.com/harbor-framework/terminal-bench-2-1/tree/5c8eadf1f393183288fa08b8f73ca9a469cc5e00)
- [官方排行榜运行配置（5 attempts、64 并发、Agent 参数、数据集 ref）](https://github.com/harbor-framework/terminal-bench-2-1/blob/5c8eadf1f393183288fa08b8f73ca9a469cc5e00/configs/leaderboard.yaml)
- [官方 Codex / GPT-5.5 / xhigh 提交元数据](https://github.com/harbor-framework/terminal-bench-2-1/blob/5c8eadf1f393183288fa08b8f73ca9a469cc5e00/leaderboard/submissions/2026-05-01-openai-gpt-5-5-xhigh-codex.json)
- [Harbor v0.20.0 源码](https://github.com/harbor-framework/harbor/tree/459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc)
- [Harbor：运行 Evals 与结果 Viewer](https://www.harborframework.com/docs/run-jobs/run-evals)
- [Harbor：任务结构与 shared/separate verifier](https://www.harborframework.com/docs/tasks)
- [Harbor：Agent trajectory 格式](https://www.harborframework.com/docs/agents/trajectory-format)
