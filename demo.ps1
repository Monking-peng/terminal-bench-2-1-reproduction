[CmdletBinding()]
param(
    [ValidateSet(
        "status",
        "viewer",
        "oracle",
        "nop",
        "codex",
        "ml-oracle",
        "baselines",
        "oracle-89",
        "nop-89",
        "remediate-oracle-exceptions",
        "codex-89x5",
        "matrix-89x5",
        "export",
        "export-full"
    )]
    [string]$Action = "status",

    [string]$Distro = "TB21Lab",

    [string]$CodexAuthPath = "$env:USERPROFILE\.codex\auth.json",

    [int]$ViewerPort = 8088,

    [string]$JobName,

    [switch]$AllowLargePaidRun
)

$ErrorActionPreference = "Stop"
$projectRoot = $PSScriptRoot
$jobsPath = "/opt/tb21/jobs"
$datasetPath = "/opt/tb21/datasets/terminal-bench-2-1"

function Invoke-WslBash {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Command
    )

    & wsl.exe -d $Distro -- bash -lc $Command
    if ($LASTEXITCODE -ne 0) {
        throw "TB21Lab command failed with exit code $LASTEXITCODE."
    }
}

function Convert-ToWslPath {
    param(
        [Parameter(Mandatory = $true)]
        [string]$WindowsPath
    )

    $resolved = (Resolve-Path -LiteralPath $WindowsPath).Path
    if ($resolved -notmatch "^([A-Za-z]):\\(.*)$") {
        throw "Only local Windows drive paths are supported: $resolved"
    }
    if ($resolved.Contains("'") -or
        $resolved.Contains("`r") -or
        $resolved.Contains("`n")) {
        throw "Path cannot be represented safely in the WSL command: $resolved"
    }
    $drive = $Matches[1].ToLowerInvariant()
    $remainder = $Matches[2].Replace("\", "/")
    return "/mnt/$drive/$remainder"
}

function Start-DemoJob {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ConfigName,

        [Parameter(Mandatory = $true)]
        [string]$JobPrefix,

        [switch]$NeedsCodexAuth
    )

    $configPath = Join-Path $projectRoot "configs\demo\$ConfigName"
    $configWsl = Convert-ToWslPath -WindowsPath $configPath
    $jobName = "{0}-{1}" -f $JobPrefix, (Get-Date -Format "yyyyMMdd-HHmmss")
    $command = "/opt/tb21/bin/harbor run -c '$configWsl' --job-name '$jobName'"

    if ($NeedsCodexAuth) {
        if (-not (Test-Path -LiteralPath $CodexAuthPath -PathType Leaf)) {
            throw "Codex auth file not found: $CodexAuthPath"
        }
        $authWsl = Convert-ToWslPath -WindowsPath $CodexAuthPath
        $command = "CODEX_AUTH_JSON_PATH='$authWsl' $command"
    }

    Write-Host "Starting $jobName"
    Invoke-WslBash -Command $command
}

function Start-FullJob {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ConfigName,

        [Parameter(Mandatory = $true)]
        [string]$JobPrefix,

        [switch]$NeedsCodexAuth
    )

    $configPath = Join-Path $projectRoot "configs\full\$ConfigName"
    $configWsl = Convert-ToWslPath -WindowsPath $configPath
    $jobName = "{0}-{1}" -f $JobPrefix, (Get-Date -Format "yyyyMMdd-HHmmss")
    $command = "/opt/tb21/bin/harbor run -c '$configWsl' --job-name '$jobName'"

    if ($NeedsCodexAuth) {
        if (-not (Test-Path -LiteralPath $CodexAuthPath -PathType Leaf)) {
            throw "Codex auth file not found: $CodexAuthPath"
        }
        $authWsl = Convert-ToWslPath -WindowsPath $CodexAuthPath
        $command = "CODEX_AUTH_JSON_PATH='$authWsl' $command"
    }

    Write-Host "Starting full job $jobName"
    Invoke-WslBash -Command $command
}

function Start-FullJobFromConfigPath {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ConfigPath,

        [Parameter(Mandatory = $true)]
        [string]$JobPrefix
    )

    if ($JobPrefix -notmatch "^[A-Za-z0-9._-]+$") {
        throw "JobPrefix contains unsafe characters."
    }
    if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) {
        throw "Generated full-run config does not exist: $ConfigPath"
    }
    $configWsl = Convert-ToWslPath -WindowsPath $ConfigPath
    $jobName = "{0}-{1}" -f $JobPrefix, (Get-Date -Format "yyyyMMdd-HHmmss")
    $command = "/opt/tb21/bin/harbor run -c '$configWsl' --job-name '$jobName'"

    Write-Host "Starting targeted full job $jobName"
    Invoke-WslBash -Command $command
}

function Assert-LargePaidRun {
    if (-not $AllowLargePaidRun) {
        throw "This action can launch hundreds or thousands of paid model Trials. Re-run with -AllowLargePaidRun after confirming credentials, quota, and budget."
    }
}

function Assert-EnvironmentKeys {
    param(
        [Parameter(Mandatory = $true)]
        [string[]]$Names,

        [string[]]$OneOf = @()
    )

    $missing = @($Names | Where-Object {
        [string]::IsNullOrWhiteSpace(
            [Environment]::GetEnvironmentVariable($_)
        )
    })
    if ($missing.Count -gt 0) {
        throw "Missing required API key names: $($missing -join ', '). Values are never printed."
    }
    if ($OneOf.Count -gt 0) {
        $present = @($OneOf | Where-Object {
            -not [string]::IsNullOrWhiteSpace(
                [Environment]::GetEnvironmentVariable($_)
            )
        })
        if ($present.Count -eq 0) {
            throw "One of these API key names is required: $($OneOf -join ', '). Values are never printed."
        }
    }
}

function Show-DemoStatus {
    Invoke-WslBash -Command @"
set -euo pipefail
printf 'Harbor: '
/opt/tb21/bin/harbor --version
printf 'Dataset tasks: '
find '$datasetPath' -mindepth 1 -maxdepth 1 -type d | wc -l
printf 'Viewer: '
if pgrep -f 'harbor view /opt/tb21/jobs' >/dev/null; then
    printf 'running at http://127.0.0.1:$ViewerPort/\n'
else
    printf 'stopped\n'
fi
printf 'Demo job records (an active job may already have result.json):\n'
find '$jobsPath' -mindepth 2 -maxdepth 2 -name result.json -path '*/demo-*/*' -print 2>/dev/null | sort || true
"@
}

function Start-DemoViewer {
    $probe = & wsl.exe -d $Distro -- bash -lc "pgrep -f 'harbor view /opt/tb21/jobs' >/dev/null"
    if ($LASTEXITCODE -eq 0) {
        Write-Host "Viewer is already running at http://127.0.0.1:$ViewerPort/"
        return
    }

    $viewerCommand = @(
        "-d", $Distro,
        "--", "bash", "-lc",
        "exec /opt/tb21/bin/harbor view '$jobsPath' --port $ViewerPort --host 0.0.0.0 --jobs --no-build"
    )
    Start-Process -FilePath "wsl.exe" -ArgumentList $viewerCommand -WindowStyle Hidden

    $deadline = (Get-Date).AddSeconds(20)
    do {
        Start-Sleep -Milliseconds 500
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$ViewerPort/" -TimeoutSec 2
            if ($response.StatusCode -eq 200) {
                Write-Host "Viewer ready: http://127.0.0.1:$ViewerPort/"
                return
            }
        } catch {
            # The process may still be starting.
        }
    } while ((Get-Date) -lt $deadline)

    throw "Viewer did not become ready within 20 seconds."
}

function Export-DemoEvidence {
    $destination = Join-Path $projectRoot "runs\demo"
    New-Item -ItemType Directory -Force -Path $destination | Out-Null
    $destinationWsl = Convert-ToWslPath -WindowsPath $destination
    Invoke-WslBash -Command @"
set -euo pipefail
cp -a '$jobsPath'/demo-* '$destinationWsl/'
"@
    Write-Host "Evidence copied to $destination"
}

function Export-FullEvidence {
    if ([string]::IsNullOrWhiteSpace($JobName)) {
        throw "export-full requires -JobName with one exact Harbor Job name."
    }
    if ($JobName -notmatch "^[A-Za-z0-9._-]+$") {
        throw "JobName may contain only letters, numbers, dot, underscore, and dash."
    }
    if ($Distro -notmatch "^[A-Za-z0-9._-]+$" -or
        $Distro -in @(".", "..")) {
        throw "Distro cannot be represented safely as one UNC share name."
    }

    $fullRoot = [IO.Path]::GetFullPath(
        (Join-Path $projectRoot "runs\full")
    )
    New-Item -ItemType Directory -Force -Path $fullRoot | Out-Null
    $destination = [IO.Path]::GetFullPath(
        (Join-Path $fullRoot $JobName)
    )
    if (-not $destination.StartsWith(
        $fullRoot + [IO.Path]::DirectorySeparatorChar,
        [StringComparison]::OrdinalIgnoreCase
    )) {
        throw "Resolved export destination escaped runs\full."
    }
    if (Test-Path -LiteralPath $destination) {
        throw "Export destination already exists; evidence is never merged or overwritten: $destination"
    }

    $sourceUnc = (
        "\\wsl.localhost\$Distro\opt\tb21\jobs\$JobName"
    )
    $exporter = Join-Path $projectRoot "tools\export_full_job.py"
    $upstreamLock = Join-Path $projectRoot "upstream.lock.json"
    $registryResolution = Join-Path (
        $projectRoot
    ) "manifests\registry-resolution.json"
    $runtimeManifest = Join-Path (
        $projectRoot
    ) "manifests\terminal-bench-2-1-runtime-tasks.json"
    $exportArguments = @(
        "-3",
        $exporter,
        "--source", $sourceUnc,
        "--destination", $destination,
        "--extra-file", "$upstreamLock=provenance/upstream.lock.json",
        "--extra-file", "$registryResolution=provenance/registry-resolution.json",
        "--extra-file", "$runtimeManifest=provenance/runtime-task-manifest.json",
        "--build-evidence-manifest"
    )
    & py @exportArguments
    if ($LASTEXITCODE -ne 0) {
        throw "Strict UNC evidence export failed."
    }

    $expectedAttempts = if ($JobName.StartsWith("full-oracle-89-") -or
        $JobName.StartsWith("full-nop-89-")) { 1 } else { 5 }
    $reportStem = Join-Path $projectRoot "reports\generated\$JobName-status"
    & py -3 (Join-Path $projectRoot "tools\build_full_matrix_report.py") `
        --jobs-root $destination `
        --expected-attempts $expectedAttempts `
        --json-report "$reportStem.json" `
        --markdown-report "$reportStem.md"
    if ($LASTEXITCODE -ne 0) {
        throw "Strict full-matrix report generation failed."
    }
    Write-Host "Immutable full evidence exported to $destination"
    Write-Host "Strict report generated at $reportStem.md"
}

function Start-OracleExceptionRemediation {
    if ([string]::IsNullOrWhiteSpace($JobName)) {
        throw "remediate-oracle-exceptions requires -JobName with one exact exported full-oracle-89 Job."
    }
    if ($JobName -notmatch "^full-oracle-89-[A-Za-z0-9._-]+$" -or
        $JobName.StartsWith("full-oracle-89-remediation")) {
        throw "JobName must identify one primary full-oracle-89-* Job, not a remediation Job."
    }

    $fullRoot = [IO.Path]::GetFullPath(
        (Join-Path $projectRoot "runs\full")
    )
    $controlDir = [IO.Path]::GetFullPath(
        (Join-Path $fullRoot $JobName)
    )
    if (-not $controlDir.StartsWith(
        $fullRoot + [IO.Path]::DirectorySeparatorChar,
        [StringComparison]::OrdinalIgnoreCase
    )) {
        throw "Resolved Oracle control path escaped runs\full."
    }
    if (-not (Test-Path -LiteralPath $controlDir -PathType Container)) {
        throw "Oracle Job has not been immutably exported: $controlDir"
    }

    $reportPath = [IO.Path]::GetFullPath(
        (Join-Path $projectRoot "reports\generated\$JobName-status.json")
    )
    if (-not (Test-Path -LiteralPath $reportPath -PathType Leaf)) {
        throw "Strict Oracle report is missing: $reportPath"
    }

    $temporaryConfig = Join-Path (
        [IO.Path]::GetTempPath()
    ) "tb21-remediation-$([guid]::NewGuid().ToString('N')).yaml"
    try {
        & py -3 (Join-Path $projectRoot "tools\build_remediation_config.py") `
            --control-dir $controlDir `
            --report $reportPath `
            --output $temporaryConfig
        if ($LASTEXITCODE -ne 0) {
            throw "Dynamic remediation config generation failed."
        }
        if (-not (Test-Path -LiteralPath $temporaryConfig -PathType Leaf)) {
            Write-Host "No final Oracle exceptions; remediation is not required."
            return
        }
        Start-FullJobFromConfigPath `
            -ConfigPath $temporaryConfig `
            -JobPrefix "full-oracle-89-remediation"
    } finally {
        if (Test-Path -LiteralPath $temporaryConfig) {
            Remove-Item -LiteralPath $temporaryConfig -Force
        }
    }
}

switch ($Action) {
    "status" {
        Show-DemoStatus
    }
    "viewer" {
        Start-DemoViewer
    }
    "oracle" {
        Start-DemoJob -ConfigName "01-oracle-regex-log.yaml" -JobPrefix "demo-oracle-regex-log"
    }
    "nop" {
        Start-DemoJob -ConfigName "02-nop-regex-log.yaml" -JobPrefix "demo-nop-regex-log"
    }
    "codex" {
        Start-DemoJob -ConfigName "03-codex-regex-log.yaml" -JobPrefix "demo-codex-regex-log" -NeedsCodexAuth
    }
    "ml-oracle" {
        Start-DemoJob -ConfigName "04-oracle-train-fasttext.yaml" -JobPrefix "demo-oracle-train-fasttext"
    }
    "baselines" {
        Start-DemoJob -ConfigName "01-oracle-regex-log.yaml" -JobPrefix "demo-oracle-regex-log"
        Start-DemoJob -ConfigName "02-nop-regex-log.yaml" -JobPrefix "demo-nop-regex-log"
    }
    "oracle-89" {
        Start-FullJob -ConfigName "01-oracle-89.yaml" -JobPrefix "full-oracle-89"
    }
    "nop-89" {
        Start-FullJob -ConfigName "02-nop-89.yaml" -JobPrefix "full-nop-89"
    }
    "remediate-oracle-exceptions" {
        Start-OracleExceptionRemediation
    }
    "codex-89x5" {
        Assert-LargePaidRun
        Start-FullJob -ConfigName "03-codex-89x5-local.yaml" -JobPrefix "full-codex-89x5-local" -NeedsCodexAuth
    }
    "matrix-89x5" {
        Assert-LargePaidRun
        Assert-EnvironmentKeys `
            -Names @("OPENAI_API_KEY", "ANTHROPIC_API_KEY") `
            -OneOf @("GEMINI_API_KEY", "GOOGLE_API_KEY")
        Start-FullJob -ConfigName "04-official-agent-matrix-89x5-local.yaml" -JobPrefix "full-agent-matrix-89x5-local" -NeedsCodexAuth
    }
    "export" {
        Export-DemoEvidence
    }
    "export-full" {
        Export-FullEvidence
    }
}
