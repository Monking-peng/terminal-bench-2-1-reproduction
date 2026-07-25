# 核心 Demo 演示与复跑手册

这份手册有两个目标：

1. 面试时在 8–10 分钟内讲清楚并展示最关键证据；
2. 在当前机器上重新执行 Oracle、Nop、Codex 三组对照，并重新生成摘要。

当前可直接展示的是三组核心对照、一个复杂任务和一次 artifact 固化复跑：

```text
demo-01-oracle-regex-log  -> reward 1
demo-02-nop-regex-log     -> reward 0
demo-03-codex-regex-log   -> reward 1
demo-04-oracle-train-fasttext -> reward 1
demo-oracle-train-fasttext-20260724-174003 -> reward 1 + model.bin
```

## 一、面试演示顺序

### 0:00–1:00：先讲目标和诚实边界

推荐开场：

> 我先复刻最关键的闭环，不是做一个假 UI：官方任务进入隔离容器，真实 Codex CLI 调模型并操作终端，Agent 完成后才注入 tests，Verifier 评分，最后落盘 trajectory、Token、成本和日志。现在单题三对照已经跑通；89 题 × 5 attempts 的全量结果还没有伪装成完成。

打开根目录 README，指给面试官看“已完成与未完成”表。

### 1:00–2:00：展示上游锁

打开 `upstream.lock.json`，讲四个值：

1. Harbor `v0.20.0` 与精确 commit；
2. Terminal-Bench 2.1 精确 commit；
3. 数据集精确 `sha256:` ref；
4. `task_count=89`。

再打开 `configs/demo/03-codex-regex-log.yaml`，指出：

```yaml
name: codex
model_name: openai/gpt-5.5
reasoning_effort: xhigh
version: "0.125.0"
```

这些 Agent 参数与锁定的官方 leaderboard config 相同；本地为了先验证闭环，将 task、attempt 和并发缩到 `regex-log × 1 × 1`。不要把“参数相同”说成“运行规模相同”。

### 2:00–4:00：展示三组对照

启动或打开 Viewer：

```text
http://127.0.0.1:8088/
```

在 Jobs 页面依次指出：

| Job | 应看到的 Reward | 要证明的事 |
|---|---:|---|
| `demo-01-oracle-regex-log` | 1 | 官方解答、环境、Verifier 闭环可用 |
| `demo-02-nop-regex-log` | 0 | 空操作不会被错误放行 |
| `demo-03-codex-regex-log` | 1 | 真实 Agent 链路通过 |

先讲 Oracle 和 Nop 的“上界/下界”，再讲 Codex。这样 Reward=1 不会显得只是碰巧。

如时间允许，再展示 `demo-04-oracle-train-fasttext`：官方 Oracle Reward=1、403.103 秒、2 tests passed。补充 Job `demo-oracle-train-fasttext-20260724-174003` 还把 106,785,163 bytes 的 `/app/model.bin` 固化为 artifact，SHA256 是 `0110122f15532848b51230609b070a177ed4065b4d53bd496e592bf80cc3013f`。它证明较重的 ML 任务也能启动、执行、评分和导出产物；它不是该任务的真实 Agent 成绩。

### 4:00–6:30：深入 Codex Trial

进入：

```text
demo-03-codex-regex-log
└─ regex-log
   └─ regex-log__6wyr9Qy
```

重点展示：

- Agent：Codex `0.125.0`；
- 模型：`openai/gpt-5.5`，`xhigh`；
- Reward：1；
- 总时长：307.768 秒；
- Input / cached / output：123,365 / 104,064 / 6,145；
- Cost：$0.332887；
- `ATIF-v1.7`，10 steps；
- Verifier Logs 中测试通过和 `reward.txt=1`。

在 Trajectory 页面选两步讲 Agent 行为即可：

1. Agent 先读题和检查文件；
2. 创建目标文件并尝试验证；
3. 发现 `python`/`python3` 不存在后，改用 Perl 检验正则；
4. 结束后 Verifier 才运行。

这里展示的是“模型能根据终端反馈纠错”，比只展示最终 Reward 更有产品价值。

### 6:30–8:00：解释 tests 边界

打开 `docs/architecture.md` 的时序图，说明：

1. Agent 阶段先结束；
2. Harbor 同步 Agent 日志/轨迹；
3. shared Verifier 才把 `tests/` 上传到 `/tests`；
4. 执行测试并读取 Reward。

同时主动说清：

> Terminal-Bench 是公开 benchmark，所以这是运行时延迟注入边界，不是密码学私有测试集。默认 shared verifier 还复用 Agent 容器；更强隔离应使用 separate verifier，停止 Agent 环境后只转移声明的 artifacts。

这句话能显示你理解反作弊边界，而不是只会跑命令。

### 8:00–10:00：收尾与下一阶段

展示自动摘要：

```powershell
Get-Content .\reports\generated\demo-summary.md
```

收尾可说：

> 这个检查点已证明框架是真实工作的。89 题资源清单、全 extras 接线、全量运行配置和严格矩阵报告器也已经就绪；下一阶段是 Oracle 89 题体检与有明确预算授权后的 5 次模型重复。当前本地机器不能冒充官方 Daytona 64 并发环境，所以我会把硬件受限、运行失败和模型失败分开报告。

这里的“严格”不是只数 445 个 `result.json`：报告器按完整配置 SHA256 指纹分组，
逐 Trial 校验官方 task digest、WSL 运行时 checksum、Harbor commit、
`result.json` 与 `reward.txt` 一致性，并拒绝 exception 残留 Reward。Oracle/Nop
只作为健康检查和负对照，永不冒充模型 benchmark score。

## 二、只查看已有证据

以下命令不会重新调用模型。

```powershell
Set-Location (git rev-parse --show-toplevel)
py -3 tools\build_demo_report.py
```

预期输出：

```text
Summarized 5 trial(s): ...demo-summary.json and ...demo-summary.md
```

查看机器可读摘要：

```powershell
Get-Content .\reports\generated\demo-summary.json -Raw |
    ConvertFrom-Json |
    Select-Object -ExpandProperty trials |
    Select-Object job_name, trial_name,
        @{Name="agent"; Expression={$_.agent.name}},
        @{Name="model"; Expression={$_.agent.model_name}},
        @{Name="reward"; Expression={$_.score.reward}},
        @{Name="seconds"; Expression={$_.timing.total_seconds}},
        @{Name="cost_usd"; Expression={$_.usage.cost_usd}}
```

启动 Viewer：

```powershell
wsl -d TB21Lab -- /opt/tb21/bin/harbor view /opt/tb21/jobs --port 8088 --host 0.0.0.0 --jobs --no-build
```

这个命令保持前台运行。浏览器访问 `http://127.0.0.1:8088/`，结束时按 `Ctrl+C`。如果 Viewer 已经在运行，直接打开网址，不要重复占用 8088 端口。

## 三、复跑前检查

在 Windows PowerShell 中：

```powershell
$projectWin = (git rev-parse --show-toplevel).Trim()
Set-Location $projectWin
$projectWsl = (wsl -d TB21Lab --cd $projectWin -- pwd).Trim()

wsl -d TB21Lab -- /opt/tb21/bin/harbor --version
wsl -d TB21Lab -- docker version --format "{{.Server.Version}}"
wsl -d TB21Lab -- bash -lc "find /opt/tb21/datasets/terminal-bench-2-1 -mindepth 1 -maxdepth 1 -type d | wc -l"
```

预期关键值：

```text
harbor 0.20.0
Docker Server 29.6.2
89
```

检查数据集 resolution：

```powershell
wsl -d TB21Lab -- test -f /opt/tb21/datasets/terminal-bench-2-1/registry-resolution.json
if ($LASTEXITCODE -ne 0) { throw "Missing registry-resolution.json" }
```

复跑使用带时间戳的新 Job 名，避免覆盖已有证据：

```powershell
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
```

## 四、复跑 Oracle

```powershell
$oracleJob = "rerun-$stamp-oracle-regex-log"
wsl -d TB21Lab -- /opt/tb21/bin/harbor run `
    -c "$projectWsl/configs/demo/01-oracle-regex-log.yaml" `
    --job-name $oracleJob
```

预期最终 Reward 为 1。Oracle 不调用外部模型，但任务镜像首次构建/拉取时仍可能等待网络。

## 五、复跑 Nop

```powershell
$nopJob = "rerun-$stamp-nop-regex-log"
wsl -d TB21Lab -- /opt/tb21/bin/harbor run `
    -c "$projectWsl/configs/demo/02-nop-regex-log.yaml" `
    --job-name $nopJob
```

预期最终 Reward 为 0。

## 六、复跑真实 Codex

这一步会真实调用模型并可能产生成本。认证文件只作为运行时路径传给 Harbor，不复制到工程目录。

```powershell
$authWin = Join-Path $env:USERPROFILE ".codex\auth.json"
if (-not (Test-Path -LiteralPath $authWin)) {
    throw "Codex auth file not found: $authWin"
}

$drive = $authWin.Substring(0, 1).ToLowerInvariant()
$authWsl = "/mnt/$drive/" + $authWin.Substring(3).Replace('\', '/')
$codexJob = "rerun-$stamp-codex-regex-log"

wsl -d TB21Lab -- bash -lc `
    "CODEX_AUTH_JSON_PATH='$authWsl' /opt/tb21/bin/harbor run -c '$projectWsl/configs/demo/03-codex-regex-log.yaml' --job-name '$codexJob'"
```

Agent setup阶段可能接近两分钟，因为任务容器中需要检查或安装 Node/Codex CLI。不要把这段时间误解为模型推理时间；Trial `result.json` 会分别记录 `agent_setup` 和 `agent_execution`。

如果面试时间有限，优先展示已经保存的真实 Trial；不要为了“现场感”让面试官等待五分钟。

## 七、把新结果同步回工程

Harbor 的运行真值在 WSL 的 `/opt/tb21/jobs`。以下命令把三组新 Job 原样复制到 Windows 工程：

```powershell
wsl -d TB21Lab -- rsync -a "/opt/tb21/jobs/$oracleJob/" "$projectWsl/runs/demo/$oracleJob/"
wsl -d TB21Lab -- rsync -a "/opt/tb21/jobs/$nopJob/" "$projectWsl/runs/demo/$nopJob/"
wsl -d TB21Lab -- rsync -a "/opt/tb21/jobs/$codexJob/" "$projectWsl/runs/demo/$codexJob/"
```

然后重新生成摘要：

```powershell
py -3 tools\build_demo_report.py
```

摘要器会自动发现新 Trial；不需要修改 Trial 随机 ID。

全 89 题 Job 不使用上面的宽泛 Demo 复制方式。必须等 Job 完全结束，再用精确名称
做不可覆盖导出：

```powershell
.\demo.ps1 -Action export-full `
    -JobName full-oracle-89-YYYYMMDD-HHMMSS
```

它会：

1. 直接从 `\\wsl.localhost\<Distro>\opt\tb21\jobs\<JobName>` 读取，不调用
   `wsl.exe`，因此 WSL 命令入口暂时不可用时仍能固化已完成证据；
2. 拒绝 `finished_at` 为空、running/pending 非零或 completed/total 不一致的 Job；
3. 对源树做逐文件 SHA256 冻结、流式复制、源端二次复核和发布后复核；
4. 复制到新的 `runs/full/<JobName>/`，目标已存在时拒绝合并或覆盖；
5. 同包保存 `upstream.lock.json`、registry resolution 与 WSL runtime manifest；
6. 生成 `evidence-sha256.json` 的逐文件大小和 SHA256；
7. 自动生成 `<JobName>-status.json/.md` 严格报告。

UNC 层无法可靠复原 Linux 的 owner、mode、ACL、xattr、稀疏布局等元数据，因此导出
只声明文件字节和目录布局相同。报告与发布资产也只依赖路径、文件字节、JSON 字段和
SHA256，不把 UNC 暴露的合成权限元数据当作证据。

Oracle 导出完成后，如严格报告中存在最终 exception，使用同一个精确 Job 名启动定向
remediation：

```powershell
.\demo.ps1 -Action remediate-oracle-exceptions `
    -JobName full-oracle-89-YYYYMMDD-HHMMSS
```

该入口只读取不可覆盖的 `runs/full/<JobName>/` 和
`reports/generated/<JobName>-status.json`。它会重新核验 sealed evidence、Job
manifest、运行时任务清单与报告的一致性，再把全部最终 exception 任务按确定顺序写入
一次性临时配置，并以 `full-oracle-89-remediation-<timestamp>` 运行。缺少导出、
报告不一致或证据被改动时会停止；若最终 exception 为 0，会明确提示无需 remediation，
不会退化成 89 题运行。

Oracle/Nop 使用每题 1 次的控制矩阵；真实 Agent 只有达到每题至少 5 次且所有严格
校验通过，才会得到本地 benchmark score。即便如此，也不会自动标成官方 Harbor
Hub 提交或维护者审查等价。

### 可选：复跑 `train-fasttext` Oracle

这一步不调用模型，但任务比 `regex-log` 更重：

```powershell
$fastTextJob = "rerun-$stamp-oracle-train-fasttext"
wsl -d TB21Lab -- /opt/tb21/bin/harbor run `
    -c "$projectWsl/configs/demo/04-oracle-train-fasttext.yaml" `
    --job-name $fastTextJob

wsl -d TB21Lab -- rsync -a `
    "/opt/tb21/jobs/$fastTextJob/" `
    "$projectWsl/runs/demo/$fastTextJob/"
```

## 八、直接检查原始证据

当前固定 Demo 的关键文件：

```text
runs/demo/demo-03-codex-regex-log/
├─ result.json
└─ regex-log__6wyr9Qy/
   ├─ lock.json
   ├─ result.json
   ├─ agent/
   │  ├─ codex.txt
   │  ├─ trajectory.json
   │  └─ sessions/...jsonl
   └─ verifier/
      ├─ test-stdout.txt
      └─ reward.txt
```

快速检查 Reward：

```powershell
$trial = Get-Content `
    .\runs\demo\demo-03-codex-regex-log\regex-log__6wyr9Qy\result.json `
    -Raw | ConvertFrom-Json

$trial.verifier_result.rewards.reward
$trial.agent_result
$trial.agent_info
```

检查 ATIF：

```powershell
$trajectory = Get-Content `
    .\runs\demo\demo-03-codex-regex-log\regex-log__6wyr9Qy\agent\trajectory.json `
    -Raw | ConvertFrom-Json

$trajectory.schema_version
$trajectory.steps.Count
```

预期分别是 `ATIF-v1.7` 和 `10`。

## 九、常见问题

### 8088 端口已经被占用

先尝试直接打开 `http://127.0.0.1:8088/`。如果已经是 Harbor Viewer，不需要重启。也可以换端口：

```powershell
wsl -d TB21Lab -- /opt/tb21/bin/harbor view /opt/tb21/jobs --port 8089 --host 0.0.0.0 --jobs --no-build
```

### Job 名已存在

不要删除已有证据；使用新的 `--job-name`。本手册的时间戳命名就是为此设计。

### Codex 认证文件不存在

停止真实 Agent 复跑，继续展示已有 Trial。不要把认证内容写入 YAML、README 或版本库。

### 首次网络拉取失败

当前 WSL 已配置 Docker daemon proxy 和 container egress relay。先检查：

```powershell
wsl -d TB21Lab -- systemctl is-active docker
wsl -d TB21Lab -- systemctl is-active tb21-docker-proxy-relay
```

若不是 `active`，这是基础设施故障，不应计作模型失败。

### Viewer 的前端需要重新构建

当前已生成的官方 Viewer 静态文件可以配合 `--no-build` 使用。工程保留了 `infra/06b-build-harbor-viewer-with-node.sh`，它是针对锁定 Harbor 源码的可复现构建路径。不要在演示前临时清理或重建已经可用的静态文件。

## 十、展示时不要越界表述

可以说：

- “官方 89 题已按精确 ref 下载并锁定。”
- “WSL 运行时 89 题另有独立 checksum/tree manifest，不拿 Windows CRLF checkout
  的字节哈希冒充运行时哈希。”
- “核心三对照 Trial 已真实跑通。”
- “Codex 参数与官方 leaderboard config 中这一 Agent 行一致。”
- “shared verifier 的 tests 延迟注入路径已经实测。”
- “Viewer、ATIF、Token、成本和 Verifier 日志均有证据。”

现在还不能说：

- “89 题全部复现通过。”
- “已经得到可比的官方排行榜成绩。”
- “本地 Docker 单并发等价于 Daytona 64 并发。”
- “separate verifier 和全部 Agent/backend 都已逐一实测。”
- “公开 benchmark tests 是绝对不可获取的私有测试集。”
- “`train-fasttext` 的真实 Agent 已跑通”（当前只有 Oracle Trial 已通过）。

## 官方对照

- [Terminal-Bench 2.1 官方排行榜配置](https://github.com/harbor-framework/terminal-bench-2-1/blob/5c8eadf1f393183288fa08b8f73ca9a469cc5e00/configs/leaderboard.yaml)
- [官方 Codex / GPT-5.5 / xhigh submission](https://github.com/harbor-framework/terminal-bench-2-1/blob/5c8eadf1f393183288fa08b8f73ca9a469cc5e00/leaderboard/submissions/2026-05-01-openai-gpt-5-5-xhigh-codex.json)
- [Harbor Evals 与 Viewer](https://www.harborframework.com/docs/run-jobs/run-evals)
- [Harbor Task / Verifier 结构](https://www.harborframework.com/docs/tasks)
