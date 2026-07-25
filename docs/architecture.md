# 架构：模型大脑 + Agent 手脚 + 可验证考场

## 一句话理解

模型本身只负责“下一步该做什么”；Agent 把模型输出变成终端操作；Harbor 负责搭考场、控制生命周期、隔离测试、计时计费、收集轨迹并评分。

在本工程已经跑通的 Codex Demo 中：

- **模型大脑**：`openai/gpt-5.5`，`reasoning_effort=xhigh`；
- **Agent 手脚**：容器内安装的 Codex CLI `0.125.0`；
- **考场和裁判系统**：Harbor `0.20.0` + Docker + Terminal-Bench 2.1 task + Verifier；
- **监控录像**：Codex 原生 session + 标准化 `ATIF-v1.7` trajectory；
- **成绩单**：Trial/Job `result.json`、Verifier stdout、Reward、Token、成本和阶段耗时。

## 系统分层

```mermaid
flowchart TB
    U["操作者 / 面试演示"] --> CLI["Harbor CLI / JobConfig"]
    CLI --> DS["锁定的 TB 2.1 数据集<br/>89 tasks + registry ref"]
    CLI --> Q["Job 展开与 TrialQueue"]
    Q --> ENV["Docker 任务环境"]
    Q --> ADAPTER["Agent Adapter"]
    ADAPTER --> BRAIN["模型大脑<br/>GPT-5.5"]
    ADAPTER --> HANDS["Agent 手脚<br/>Codex CLI 0.125.0"]
    HANDS <--> ENV
    ENV --> WORK["/app 工作区"]
    Q --> VERIFY["Verifier"]
    VERIFY --> TESTS["/tests 测试"]
    VERIFY --> SCORE["reward.json / reward.txt"]
    ADAPTER --> TRACE["原生日志 + ATIF 轨迹"]
    SCORE --> RESULT["Job / Trial 结果"]
    TRACE --> RESULT
    RESULT --> VIEWER["Harbor Viewer"]
```

这不是“给模型一个 shell，然后看它回一句成功”这么简单。真正的 benchmark 系统必须让任务、环境、Agent、测试、评分和证据形成一条可以重放和审计的链。

## 本地部署边界

```text
Windows 主机
└─ 独立 WSL2 发行版：TB21Lab
   ├─ /opt/tb21/sources/harbor-v0.20.0
   ├─ /opt/tb21/datasets/terminal-bench-2-1
   ├─ /opt/tb21/venvs/harbor-v0.20.0
   ├─ /opt/tb21/jobs
   └─ Docker Engine
      └─ 每个 Trial 的 task container / compose services
```

独立 WSL 发行版把 benchmark 与其他本地工作负载分开；Docker 再把每个任务的工作区和依赖分开。Windows 工程目录保存配置、版本锁和导出的演示证据，Linux `/opt/tb21` 保存实际运行时和完整任务包。

## 一次 Trial 的真实调用链

以下顺序来自本工程锁定的 Harbor commit，而不是概念图推测。

```mermaid
sequenceDiagram
    autonumber
    participant O as 操作者
    participant H as Harbor Job
    participant Q as TrialQueue
    participant E as Task Environment
    participant A as Agent Adapter
    participant M as Model
    participant V as Verifier
    participant R as Result Store

    O->>H: harbor run -c config.yaml
    H->>H: 解析数据集 ref / task / attempts / agents
    H->>Q: 展开 Trial 并按并发上限排队
    Q->>E: 构建或拉取镜像，启动隔离环境
    Q->>A: 安装并配置指定版本 Agent
    A->>E: 写入 instruction，进入 /app
    loop Agent 自主工作
        A->>M: 当前上下文 / 工具结果
        M-->>A: 推理与下一步动作
        A->>E: 执行终端命令
        E-->>A: stdout / stderr / exit code
    end
    A-->>R: 原生日志、session、ATIF、Token、成本
    Note over E,V: Agent 阶段结束后才开始验证阶段
    V->>E: shared 模式上传 /tests，或启动 separate verifier
    V->>E: 执行 test.sh / test.bat
    E-->>V: verifier logs + reward
    V-->>R: rewards / timing / exception
    H->>E: stop / delete
    H-->>O: Job 汇总与 Viewer 数据
```

更具体地说：

1. `harbor run` 把 YAML/CLI 参数解析成 `JobConfig`。
2. 数据集 resolver 按锁定 ref 解析 89 个任务包；任务名过滤在这里生效。
3. Job 将 `tasks × agents × n_attempts` 展开为 Trials；`n_concurrent_trials` 限制整个 Trial 生命周期的并发。
4. Trial 创建环境、做健康检查、准备工作区，再安装 Agent。
5. Agent 获得 instruction，但普通 Agent 不获得 `solution/`。
6. Agent 完成后，Harbor 下载原生日志并由适配器整理为 ATIF。
7. 只有这时才进入 Verifier 阶段；shared 和 separate 两种模式的隔离强度不同。
8. Verifier 将 `/logs/verifier/reward.json` 或 `reward.txt` 解析为结构化 rewards。
9. Harbor 写入 Trial 和 Job 的 config、lock、result，停止并按配置删除环境。

锁定源码证据：

- [`SingleStepTrial` 的执行顺序](https://github.com/harbor-framework/harbor/blob/459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc/src/harbor/trial/single_step.py)
- [Verifier 在 `verify()` 阶段上传测试并执行](https://github.com/harbor-framework/harbor/blob/459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc/src/harbor/verifier/verifier.py)
- [Trial 的 shared / separate verifier 实现](https://github.com/harbor-framework/harbor/blob/459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc/src/harbor/trial/trial.py)

## “模型大脑 + Agent 手脚”有两种主要形态

### 形态 A：已安装的 CLI Agent

本 Demo 使用这一形态。

Harbor 的 Codex adapter 会在任务环境中：

1. 检查目标 Codex CLI 版本；
2. 如有需要，安装 Node 与指定版本 Codex CLI；
3. 为 CLI 设置模型、推理强度、instruction 与认证上下文；
4. 以非交互方式执行 Codex；
5. 收集 CLI session 和输出；
6. 解析为 Harbor 的统一 ATIF trajectory；
7. 汇总 Token 与成本字段。

这里 Codex CLI 本身同时承担了“循环控制器”和“工具执行器”：它向模型请求下一步，调用 shell，再把结果送回模型，直到结束。

对应官方实现：[Harbor Codex adapter](https://github.com/harbor-framework/harbor/blob/459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc/src/harbor/agents/installed/codex.py)。

### 形态 B：Harbor 自带控制器 Agent

以 Terminus-2 为例，控制循环主要在 Harbor 侧：

1. 控制器通过模型网关调用指定模型；
2. 模型产生命令或结构化动作；
3. Terminus-2 通过 tmux 将命令送入任务环境；
4. capture pane 获取终端输出；
5. 输出回填上下文，继续下一轮。

这种形态能让同一套 Agent 控制逻辑横向比较不同模型；CLI Agent 形态则更接近真实用户使用特定编码 Agent 的产品体验。本阶段只验证了 Codex CLI 路径，**不宣称 Terminus-2 已在本地完成实跑**。

官方说明：[Terminus-2](https://www.harborframework.com/docs/agents/terminus-2)。

## Oracle、Nop 与真实 Agent

三者走同一套任务环境和 Verifier，但 Agent 阶段不同：

| Agent | Agent 阶段做什么 | 用途 |
|---|---|---|
| Oracle | 仅 Oracle adapter 将 `solution/` 上传到 `/solution`，执行 `solve.sh` | 验证任务上界、环境和评分器 |
| Nop | 不修改工作区 | 验证评分器不会无条件放行 |
| Codex | 安装指定 CLI，模型自主读题、操作 `/app` | 真实被测系统 |

`solution/` 不是环境镜像的普通组成部分，也不会发给 Codex。Oracle 专用上传逻辑见 [Harbor Oracle agent](https://github.com/harbor-framework/harbor/blob/459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc/src/harbor/agents/oracle.py)。

## 测试延迟注入：它保护了什么

对默认 shared verifier：

1. Agent 先在任务容器中完成工作；
2. Harbor 同步 Agent 输出和轨迹；
3. Verifier 开始时，才把任务的 `tests/` 上传到容器 `/tests`；
4. 从任务工作目录执行测试脚本；
5. 下载 Verifier 输出并读取 Reward。

因此 Agent 在正常执行阶段不能直接读取容器内的 `/tests`。这正是“延迟注入”的核心边界。

但需要准确描述它的安全强度：

- Terminal-Bench 2.1 本身是公开 benchmark，本地主机上的任务包和官方仓库中包含测试；它们不是密码学意义的秘密数据。
- delayed injection 保护的是**运行时容器边界**，不是“互联网上永远找不到测试”。
- 如果允许 Agent 任意联网，公开测试仍可能通过外部渠道取得；正式评测需要配合网络策略。
- shared verifier 复用 Agent 容器、工作区和环境状态。理论上，Agent 遗留进程可能在验证阶段继续活动，所以 shared 不是最强隔离。

面试中最准确的说法是：

> 我们复刻了测试在 Agent 结束后才进入验证环境的运行时隔离；没有把公开 benchmark 测试误称为不可获取的私有隐藏集。

## Shared 与 Separate Verifier

| 维度 | Shared（默认） | Separate |
|---|---|---|
| Verifier 在哪里跑 | Agent 的同一环境 | 新建的独立 Verifier 环境 |
| 测试如何进入 | 验证阶段上传到 `/tests` | `tests/` 是 Verifier 镜像 build context；镜像自行提供 `/tests/test.sh` 或 `.bat` |
| Agent 工作区 | 原地保留，可直接评分 | 不自动复制整个工作区 |
| 传给 Verifier 的证据 | 同一环境中直接可见 | `/logs/artifacts/` 与显式声明的 artifacts 在相同路径重建 |
| Agent 环境何时停止 | Verifier 之后 | Verifier 之前 |
| 隔离强度 | 较低，速度快、兼容性高 | 更强，适合专有评分代码、不同 OS、干净依赖 |
| 典型代价 | 状态污染与残留进程风险 | 构建/启动开销更高，必须设计 artifact 契约 |

Separate 模式还会在收集 sidecar 证据前停止 main service，减少残留 Agent 进程干扰。详细规则见 Harbor 官方的 [Task Structure：Verifier environment](https://www.harborframework.com/docs/tasks) 与 [Artifact Collection](https://www.harborframework.com/docs/run-jobs/results-and-artifacts)。

本次 `regex-log` Demo 使用官方任务的默认 shared verifier 路径。我们已经复刻并解释了 separate 能力，但不能把“代码路径存在”写成“该 Demo 已实测 separate”。

## 结果证据如何落盘

```text
jobs/<job-name>/
├─ config.json                   # Job 实际配置
├─ lock.json                     # Job 级锁
├─ result.json                   # Job 汇总
└─ <task>__<random-id>/
   ├─ config.json               # Trial 实际配置
   ├─ lock.json                 # task digest / agent / model / env
   ├─ result.json               # reward / timing / token / cost / exception
   ├─ agent/
   │  ├─ codex.txt              # Agent 原生日志
   │  ├─ sessions/...jsonl      # Codex 原生 session
   │  └─ trajectory.json        # ATIF 标准轨迹
   ├─ artifacts/manifest.json
   └─ verifier/
      ├─ test-stdout.txt
      ├─ reward.txt
      └─ ctrf.json
```

当前三组 Demo 已复制到 `runs/demo/`，摘要器从 Trial `result.json` 发现数据，再关联
trajectory 和 verifier 文件。Viewer 读取同一类结构，因此命令行证据、自动报告和
UI 展示使用的是同一份事实来源。

全量报告另加一层认证，避免“文件数够了”造成假阳性：

```text
runtime manifest / registry resolution / upstream lock
                    │
                    ▼
Trial lock.task.digest ── official per-task ref
Trial task_checksum  ──── WSL runtime checksum
Job lock.harbor      ──── pinned Harbor commit
evaluation config    ──── canonical JSON → SHA256 fingerprint
result reward        ──── verifier/reward.txt cross-check
exception/status     ──── only completed_scored is eligible
                    │
                    ▼
        strict 89 × N matrix, or explicit INCOMPLETE/INVALID
```

不同 Agent 版本、reasoning、工具、环境或超时配置会落入不同指纹，不能互相补格。
Oracle/Nop 的完整矩阵只形成 health-check/negative-control 结论，不产生模型
benchmark score。完成的本地 89×5 也不自动等价于官方 Harbor Hub 公开提交和维护者
trajectory 审查。

## 并发、重复实验与官方规模

- `n_attempts` 是每个“任务 × Agent”的独立重复次数，用于 pass@k 和不稳定性分析。
- `n_concurrent_trials` 限制完整 Trial 生命周期的并发，不只是模型请求并发。
- Agent 还可以有自己的 agent-phase 并发上限。

官方锁定配置为：

```text
89 tasks × 5 attempts = 445 Trials / Agent
n_concurrent_trials = 64
environment = Daytona
```

本地核心 Demo 为：

```text
1 task × 1 attempt × 3 controls
n_concurrent_trials = 1
environment = Docker
```

后者的目的只是先验证完整链路，不能拿三次结果计算或宣称官方排行榜复现完成。官方参数证据见 [Terminal-Bench 2.1 leaderboard.yaml](https://github.com/harbor-framework/terminal-bench-2-1/blob/5c8eadf1f393183288fa08b8f73ca9a469cc5e00/configs/leaderboard.yaml)。

## 当前已验证事实与设计能力的边界

| 项目 | 已经实测 | 只完成代码/设计审计 |
|---|---:|---:|
| Docker task environment | ✅ | |
| Oracle / Nop / Codex 三对照 | ✅ | |
| `train-fasttext` Oracle | ✅ | |
| tests 延迟注入 shared 路径 | ✅ | |
| Reward、Token、成本、ATIF 落盘 | ✅ | |
| Harbor Viewer | ✅ | |
| 全部公开 extras 依赖与 factory/CLI 接线 | ✅ | |
| Separate verifier | | ✅ |
| Terminus-2 | | ✅ |
| Daytona / 64 并发真实云生命周期 | | ✅ |
| 89 题 × 5 attempts | | 尚未完成 |

这张表是交付可信度的一部分：架构理解、代码复刻和实际运行证据是三种不同层级，不能混写。

## 官方来源

- [Harbor v0.20.0 锁定源码](https://github.com/harbor-framework/harbor/tree/459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc)
- [Harbor Tasks / shared 与 separate verifier](https://www.harborframework.com/docs/tasks)
- [Harbor Evals / Viewer](https://www.harborframework.com/docs/run-jobs/run-evals)
- [Harbor Results and Artifacts](https://www.harborframework.com/docs/run-jobs/results-and-artifacts)
- [Harbor Trajectory Format](https://www.harborframework.com/docs/agents/trajectory-format)
- [Terminal-Bench 2.1 发布说明](https://www.tbench.ai/news/terminal-bench-2-1)
- [Terminal-Bench 2.1 锁定源码](https://github.com/harbor-framework/terminal-bench-2-1/tree/5c8eadf1f393183288fa08b8f73ca9a469cc5e00)
