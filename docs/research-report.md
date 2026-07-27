# Terminal-Bench 2.1 复刻研究报告

> 当前状态：核心 Demo、89 题 Oracle 初跑、5 题修复性重跑和 89 题 Nop
> 负对照均已真实运行结束。Nop 结果为 0 个 Reward 1、86 个 Reward 0 和
> 3 个未评分 `VerifierTimeoutError`；异常没有被改写成 Reward 0。

## 结论

**Terminal-Bench 2.1 测的不是“模型会不会写答案”，而是“模型、Agent 和运行环境能不能一起把事做完”。** [Terminal-Bench 2.0 论文](https://arxiv.org/abs/2601.11868)定义了评测方法和 89 个真实终端任务；2.1 是后续维护版本，[发布说明](https://www.tbench.ai/news/terminal-bench-2-1)重点处理外部依赖漂移、资源错配和题目/测试不一致。模型只是“大脑”，Agent 控制器、Shell、文件系统、依赖安装、容器和 Verifier 才是“手脚”。任何一层出错，表面上都可能只是一个 0。

**这次复刻已经跑通真实闭环，并完成 89 题 Oracle 和 Nop 系统体检，但没有把它包装成官方模型榜单复现。** 官方 `regex-log` 上，Oracle=1、Nop=0、Codex 0.125.0 + GPT-5.5 xhigh=1；真实 Agent Trial 用时 307.768 秒，记录 123,365 input（其中 104,064 cached）和 6,145 output tokens，按价格快照估算约 0.333 美元，并非账单金额。另一个重任务 `train-fasttext` 的首轮 Oracle Trial 用时 403.103 秒并通过；为了固化最终产物，我又独立补跑一条 241.438 秒的 Oracle Trial，保存了 106,785,163 bytes 的模型文件。公开仓库只保留结果、大小和 SHA256，不分发模型或 Yelp 运行数据。

## 系统怎么工作

**一条 Trial 是受控实验，不是一次 API 请求。** Harbor 先锁定任务与配置，再启动独立容器；Agent 读取指令并操作 `/app`，但在工作阶段看不到延迟注入的测试；Agent 退出后，Verifier 才执行外部测试并写入 reward；最后系统保存实际配置、上游锁、时间、异常、Token、成本、Verifier 输出和标准化轨迹。模型说“完成了”没有证明力，外部裁判通过才算完成。

**本项目用 Oracle、Nop、真实 Agent 三个锚点完成闭环验收。** Oracle=1 证明官方解法、环境和裁判可以闭环；Nop=0 证明什么都不做不会误过；真实 Agent=1 证明“大脑 + 手脚”真的解决了任务。失败时，三组对照能帮助区分模型不会、环境坏了，还是裁判失效。

## 复刻范围

**公开评测栈已经锁到可复查的具体字节。** 工程固定 Harbor v0.20.0 commit `459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc`、Terminal-Bench 2.1 commit `5c8eadf1f393183288fa08b8f73ca9a469cc5e00`、官方 registry ref `sha256:7d7bdc1cbedad549fc1140404bd4dc45e5fd0ea7c4186773687d177ad3a0699a`，并记录全部 89 题 package digest、运行时 checksum、tree hash 和资源声明。Codex 89×5 与五套 Agent/模型矩阵的可运行配置和预算门禁已完成，但大规模付费矩阵尚未执行。

**证据分成私有原始层和公开脱敏层。** 私有层保留完整 Job/Trial、原生日志和大文件；公开文件由白名单生成并附 SHA256，只保留实际配置、结果、Verifier 输出、8 步脱敏轨迹和删减记录。单题 Oracle/Nop 与大文件产物另用一份小型证明绑定到私有源文件哈希。公开仓库重新生成全新 Git 历史，不复用曾包含本机信息和原始系统上下文的开发历史。

**代码已经接通公开的 Agent 和运行环境后端，但需要私有账号的服务没有实际创建资源。** 依赖、公开接口和 CLI 配置均已验证；这只能证明系统具备调用入口，不能冒充外部服务已经成功运行。

## 实测结果

| 对照 | 任务 | 结果 | 用时 | 证据边界 |
|---|---|---:|---:|---|
| Oracle | `regex-log` | Reward 1 | 119.504 秒 | [结果文件哈希 + reward](../evidence/public/demo/system-control-artifact-attestation.json) |
| Nop | `regex-log` | Reward 0 | 123.672 秒 | [结果文件哈希 + reward](../evidence/public/demo/system-control-artifact-attestation.json) |
| Codex + GPT-5.5 xhigh | `regex-log` | Reward 1 | 307.768 秒 | [result + Verifier + 8 步公开轨迹](../evidence/public/demo/codex-regex-log/manifest.json) |
| Oracle（artifact 固化补跑） | `train-fasttext` | Reward 1 | 241.438 秒 | [106,785,163 bytes 产物哈希](../evidence/public/demo/system-control-artifact-attestation.json) |

## FINAL_BASELINE

**Oracle 初跑已覆盖全部 89 题；最重要的结论不是一个百分比分数，而是本机评测链路能够把已评分失败、裁判超时和镜像网络故障分开。** 初跑 89/89 均达到终态：79 个 Reward 1、5 个 Reward 0、5 个异常，13 次重试；总 Trial 时长 28,710.267 秒。Oracle 是系统健康检查，本项目不把它换算成模型 benchmark score。

| 运行 | 终态覆盖 | Reward 1 | Reward 0 | 异常 | 性质 |
|---|---:|---:|---:|---:|---|
| Oracle 初跑 | 89/89 | 79 | 5 | 5 | 真实、已封存 |
| 异常定向重跑 | 5/5 | 3 | 0 | 2 | 真实、已封存；不替换初跑 |
| Nop 全量负对照 | 89/89 | 0 | 86 | 3 | 真实运行已结束；异常保持未评分 |

**Oracle、remediation 和 Nop 都已完成本地封存并生成 SHA256 清单，页面只展示能被这些证据核对的事实。** Oracle 严格报告 SHA256 为 `fd4c2e991f5adc6f24e6356f093e99950773f5e69553286f6e550c83a156c835`，799 文件证据清单 SHA256 为 `0e21c9e2fe1f66fe0dcc74f0e7f3c35059b2fbe5d35a80740e42cea6a23e4037`；remediation 严格报告 SHA256 为 `199a9d762b391b21ad168f1772f616331257da3ed0bc3d1f81d66bcbbb93d420`，50 文件证据清单 SHA256 为 `0184c7abe4dbfc0abd770bb7785e15a787c47d98fb12f5b94fd566d965394454`；Nop 严格报告 SHA256 为 `bb2a2105a44f12e50dba87a6a45294bd2c4ff98867d6c13450698d8e129b9778`，717 文件证据清单 SHA256 为 `2de71f1f7f5c525e4cae6a47efd17e461c42f524b0e416fd6a0e0b1d6ffa9d7d`。SHA256 不能阻止文件被修改，但能发现内容变化。Nop 严格报告的 `status=incomplete` 不是说 Job 没跑完，而是如实保留了 3 个没有 Reward 的超时异常。

**修复性重跑证明三次 Docker Hub `EOF` 是可恢复的基础设施故障，两次 PyTorch Verifier 900 秒超时则稳定复现。** 初跑中的 `break-filter-js-from-html`、`reshard-c4-data`、`make-mips-interpreter` 在零重试重跑中全部得到 Reward 1；`torch-tensor-parallelism`、`torch-pipeline-parallelism` 仍超时。另有 5 个完成但 Reward 0 的 Oracle 任务，原始结果全部保留，未用重跑改写。

**Nop 已经完整运行，真实结论是“86 个明确的 Reward 0，加 3 个裁判超时”，不是“89 题全零”。** Job `full-nop-89-20260725-113039` 的 89 个 Trial 都到达终态，Reward 1 为 0、Reward 0 为 86、retries=0；`torch-tensor-parallelism`、`pytorch-model-recovery`、`torch-pipeline-parallelism` 发生 `VerifierTimeoutError`，因此保持未评分。这个结果既证明什么都不做没有误过任何已评分任务，也暴露了 Verifier 超时；把 3 个异常直接填成 0 会掩盖系统问题。

## 三个关键发现

**第一，环境异常会进入原始运行结果，但不能直接等同于模型能力。** `torch-tensor-parallelism` 的日志确认发生了数 GB PyTorch/CUDA 依赖下载和 900 秒 Verifier 超时；“冷启动促成超时”是最合理解释，但不是严格因果证明。只报告 0/1 而不区分 Agent 失败、Verifier 超时、镜像拉取和依赖下载，会把基础设施噪声误写成模型能力。

**第二，观察者也可能干扰实验。** 一次并行 WSL 静态检查积压了 36 个客户端进程，同一时间有 3 个 Oracle Trial 在 Docker 环境启动阶段遇到 `HEAD ... EOF`。两件事在时间上重叠，因此被归为本地基础设施干扰，但现有证据不能证明静态检查必然导致 Docker EOF。原始异常没有删除或改写；后续修复性重跑也不能覆盖第一次证据。完整时间线见 [`observer-effect-incident.md`](observer-effect-incident.md)。

**第三，版本锁比网页文案更可信。** 官方材料使用了不同口径：2.1 发布说明称修复 28 题，锁定版本的 README 称修改 26 题；“修复”和“修改”未必是同一集合。本项目不根据数字反推数据身份，而是锁定 Git commit、registry ref 和逐题 digest。我的判断是：Agent benchmark 的“数据集版本”必须是一组可验证哈希，不能只是一个名称。

## 边界

**Oracle/Nop 只回答系统是否健康，本来就不构成官方 Agent 分数。** 本地控制汇总让基础设施异常保持 unscored，以便定位原因；而[官方排行榜规则](https://github.com/harbor-framework/terminal-bench-2-1/blob/5c8eadf1f393183288fa08b8f73ca9a469cc5e00/leaderboard/SUBMIT.md)明确规定，正式模型提交中的 errored Trial 按 reward 0 计。三种概念回答的问题不同，不能混用。

**一套可提交的 Agent 结果还需要每题至少 5 次、公开上传 Harbor Hub、CI 重算和维护者轨迹审查。** 单个 Agent 至少是 89×5=445 Trials；五套 Agent/模型矩阵共 2,225 Trials，是本项目设计的扩展对比实验，不是官方强制要求。本项目保留了这些完整入口，但没有在缺少预算授权时自动发起。Oracle/Nop 控制实验只用于检查系统，不会冒充真实模型成绩或进入正式分数。

## 产品判断

**排行榜只给答案，评测产品还必须解释失败发生在哪一层，并让每个数字都能回到原始 Trial。** 这要求系统同时锁数据与配置、隔离测试、管理并发和预算，并保留可重跑的证据链。

## 资料锚点

- [Terminal-Bench 2.1 发布说明](https://www.tbench.ai/news/terminal-bench-2-1)
- [Terminal-Bench 2.1 官方仓库与提交规则](https://github.com/harbor-framework/terminal-bench-2-1)
- [Terminal-Bench 论文，arXiv:2601.11868](https://arxiv.org/abs/2601.11868)
- [Harbor：运行 Evals 与结果 Viewer](https://www.harborframework.com/docs/run-jobs/run-evals)
- [Harbor：任务、环境与 Verifier 结构](https://www.harborframework.com/docs/tasks)
