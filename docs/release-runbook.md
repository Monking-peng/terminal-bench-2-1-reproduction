# 全链本地封存手册

这条流程只在本机生成公开发布候选，不创建 Git remote，不上传文件，也不调用
GitHub、模型或任何网络服务。开始前必须已经完成三个不可覆盖导出：

- 一个终态 `full-oracle-89-*` 目录及与它精确对应的 strict schema-v2 报告；
- 一个终态 `full-nop-89-*` 目录及与它精确对应的 strict schema-v2 报告；
- 一个定向 `full-oracle-89-remediation-*` 目录及与它精确对应的 strict
  schema-v2 报告。

不要使用通配符或“最新文件”推断输入。下面每个变量都要指向一个精确路径。
`assets` 与 `staging` 必须位于私有源码仓库之外，并且尚不存在或为空。

## PowerShell 命令

从私有工作仓库根目录运行：

```powershell
Set-Location (git rev-parse --show-toplevel)

$OracleDir = (Resolve-Path '.\runs\full\full-oracle-89-YYYYMMDD-HHMMSS').Path
$OracleReport = (Resolve-Path '.\reports\generated\full-oracle-89-YYYYMMDD-HHMMSS-status.json').Path
$NopDir = (Resolve-Path '.\runs\full\full-nop-89-YYYYMMDD-HHMMSS').Path
$NopReport = (Resolve-Path '.\reports\generated\full-nop-89-YYYYMMDD-HHMMSS-status.json').Path
$RemediationDir = (Resolve-Path '.\runs\full\full-oracle-89-remediation-YYYYMMDD-HHMMSS').Path
$RemediationReport = (Resolve-Path '.\reports\generated\full-oracle-89-remediation-YYYYMMDD-HHMMSS-status.json').Path

$Version = 'v1.0.0'
$SealRoot = Join-Path (Resolve-Path '..').Path 'tb21-sealed-v1.0.0'
$AssetsDir = Join-Path $SealRoot 'assets'
$StagingDir = Join-Path $SealRoot 'repository'

py -3 tools\seal_public_release.py `
  --oracle-dir $OracleDir `
  --oracle-report $OracleReport `
  --nop-dir $NopDir `
  --nop-report $NopReport `
  --remediation-dir $RemediationDir `
  --remediation-report $RemediationReport `
  --version $Version `
  --assets-dir $AssetsDir `
  --staging-dir $StagingDir `
  --git-name 'Release Author' `
  --git-email 'release-author@example.invalid'
```

把示例时间戳、姓名和邮箱替换为本次封存的真实值。版本只允许字母、数字、
点、下划线和连字符；不能包含路径片段。

## 封存门

单一命令按顺序完成并校验以下工作：

1. 先按公开白名单把私有工作仓库冻结到隔离临时快照，并在复制后重新扫描源文件；
   两次清单不一致就停止。后续生成过程只改临时快照，不改私有工作仓库。
2. 在隔离快照中，从 Oracle/Nop 的精确输入重建
   `evidence/public/controls/control-summary.json`。
3. 从首次 Oracle 异常和定向重跑重建 schema-v2
   `control-remediation-attestation.json`。
4. 生成最终 README、研究报告、站点 JSON 和 HTML fallback，随后立即以
   `finalize_public_release.py --check` 等价门复核。
5. 用 release allowlist 从同一隔离快照构建全新公开 staging。
6. 直接从该 staging 冻结公开证据与支持文件，强制生成恰好三份 ZIP，以及
   `release-manifest.json` 和 `SHA256SUMS`；缺少 remediation 时整条命令
   失败，不会退化成两份资产。公开 ZIP 的成员和字节必须与 staging 再次逐项
   对齐。
7. 在 staging 中初始化仅有 `main` 的全新 Git 仓库，使用隔离后的 Git 环境和
   命令行显式 identity，执行一次 `git add` 和一个根提交，并核对 author 与
   committer。
8. 从 staging 内运行
   `verify_public_release.py --strict-git --release`，并额外确认只有一个
   `main` 分支、一个根提交、无 tag、无 remote、无 unreachable object，
   且工作树干净；最后再核对一次 ZIP 与 staging。

源快照、资产和 staging 都先在输出目标同级的临时目录中完成；全部门通过后，
只有资产和 staging 会改名到最终路径。任何失败都不会改写私有工作仓库，也不
会打印成功结果；临时目录会尽力清理，错误会列出本次涉及的位置。

## 三个发布归档

`$AssetsDir` 成功后恰好包含三份不可变归档：

1. `tb21-public-evidence-1.0.0.zip`
2. `tb21-full-control-results-1.0.0.zip`
3. `tb21-control-remediation-1.0.0.zip`

同目录的 `release-manifest.json` 描述三份归档，
`SHA256SUMS` 记录三份归档和 manifest 的 SHA-256。`$StagingDir` 是与这些
资产匹配的单提交本地公开仓库候选；封存命令不会替你推送或发布它。
