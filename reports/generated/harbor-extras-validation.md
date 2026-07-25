# Harbor v0.20.0 全 extras 无凭据验证

> 结论：**PASS**

- 范围：锁定发行包、SDK import/API surface、Harbor factory 接线、CLI 配置构造。
- 不包含：云凭据 preflight、云 API 连通、计费资源生命周期、每个云后端的真实 Trial。
- 发行包：`29` 个，全部版本与 `uv.lock` 一致。
- 公开模块 import：`28` / `29`；唯一例外是上游标明 private early access 的 `sky.sandbox`。
- Environment factory：`22` / `23`；唯一例外同为 SkyPilot 私有 API。
- Environment CLI config：`23` / `23`。
- Agent factory：`2` / `2`。

## 锁定直接依赖

| Distribution | 锁定版本 | metadata | import |
|---|---:|---:|---:|
| `datasets` | `4.5.0` | OK | OK |
| `cua-train` | `0.1.1` | OK | OK |
| `claude-agent-sdk` | `0.1.20` | OK | OK |
| `harbor-langsmith` | `0.3.0` | OK | OK |
| `langsmith` | `0.8.8` | OK | OK |
| `e2b` | `2.25.0` | OK | OK |
| `dockerfile-parse` | `2.0.1` | OK | OK |
| `daytona` | `0.192.0` | OK | OK |
| `islo` | `0.3.3` | OK | OK |
| `modal` | `1.5.1` | OK | OK |
| `runloop-api-client` | `1.23.2` | OK | OK |
| `tensorlake` | `0.5.46` | OK | OK |
| `kubernetes` | `35.0.0` | OK | OK |
| `boto3` | `1.41.5` | OK | OK |
| `novita-sandbox` | `2.0.6` | OK | OK |
| `cwsandbox` | `0.23.3` | OK | OK |
| `wandb` | `0.27.0` | OK | OK |
| `use-computer` | `0.0.41` | OK | OK |
| `blaxel` | `0.2.56` | OK | OK |
| `opensandbox` | `0.1.12` | OK | OK |
| `beam-client` | `0.2.197` | OK | OK |
| `skypilot-nightly` | `1.0.0.dev20250515` | OK | private EA unavailable |
| `openai` | `2.24.0` | OK | OK |
| `anthropic` | `0.109.1` | OK | OK |
| `google-genai` | `2.8.0` | OK | OK |
| `tinker` | `0.14.0` | OK | OK |
| `tinker-cookbook` | `0.1.0` | OK | OK |
| `transformers` | `5.5.3` | OK | OK |
| `dspy` | `3.2.1` | OK | OK |

## Environment 接线

| Environment | Factory/API | CLI config | 边界 |
|---|---:|---:|---|
| `ack` | OK | OK | 公开接线 |
| `apple-container` | OK | OK | 公开接线 |
| `beam` | OK | OK | 公开接线 |
| `blaxel` | OK | OK | 公开接线 |
| `cua-cloud` | OK | OK | 公开接线 |
| `cwsandbox` | OK | OK | 公开接线 |
| `daytona` | OK | OK | 公开接线 |
| `docker` | OK | OK | 公开接线 |
| `e2b` | OK | OK | 公开接线 |
| `ec2` | OK | OK | 公开接线 |
| `gke` | OK | OK | 公开接线 |
| `islo` | OK | OK | 公开接线 |
| `langsmith` | OK | OK | 公开接线 |
| `modal` | OK | OK | 公开接线 |
| `novita` | OK | OK | 公开接线 |
| `opensandbox` | OK | OK | 公开接线 |
| `openshift` | OK | OK | 公开接线 |
| `runloop` | OK | OK | 公开接线 |
| `singularity` | OK | OK | 公开接线 |
| `skypilot` | 不可用 | OK | private early access；发行包存在但 `sky.sandbox` 未公开 |
| `tensorlake` | OK | OK | 公开接线 |
| `use-computer` | OK | OK | 公开接线 |
| `wandb` | OK | OK | 公开接线 |

## 已知上游依赖覆盖

`uv pip check` 会报告一项 metadata 冲突：Tensorlake 0.5.46 声明 `websockets<14`，而 Harbor 工作区在 `pyproject.toml` 中主动覆盖为 `websockets>=15` 以满足 LangSmith。验证器只豁免这一条已锁定、上游明确配置的 override；任何其他冲突都会使报告失败。

## 解释边界

这里的 PASS 只表示无凭据可验证的前三层全绿：发行包、import/API surface、Harbor factory/CLI wiring。真正声称某个云后端跑通，必须在有凭据时完成 build/start/exec/upload/download/stop/delete 的真实 Trial 生命周期；本验证没有创建或查询任何云资源。
