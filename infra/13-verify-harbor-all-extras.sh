#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
project_root_input="${TB21_PROJECT_ROOT:-${script_dir}/..}"
project_root="$(cd -- "$project_root_input" && pwd -P)"
# shellcheck source=/dev/null
source "${project_root}/infra/versions.env"

source_dir="/opt/tb21/sources/harbor-v${HARBOR_VERSION}"
venv_dir="/opt/tb21/venvs/harbor-v${HARBOR_VERSION}"
uv_bin="/opt/tb21/bin/uv"
python_bin="${venv_dir}/bin/python"
report_path="${project_root}/reports/generated/harbor-extras-validation.json"
expected_lock_sha="3a2a76d7d000544dfebc91f566187750eee5a452e27899b27e4905cfa6691388"

test "$(git -C "$source_dir" rev-parse HEAD)" = "$HARBOR_COMMIT"
printf '%s  %s\n' "$expected_lock_sha" "${source_dir}/uv.lock" |
  sha256sum --check --status
test -x "$python_bin"

export TB21_EXTRAS_REPORT="$report_path"
export TB21_EXTRAS_SOURCE="$source_dir"
export TB21_EXTRAS_VENV="$venv_dir"
export TB21_EXTRAS_UV="$uv_bin"
export TB21_EXTRAS_CONFIG="${project_root}/configs/demo/01-oracle-regex-log.yaml"

"$python_bin" - <<'PY'
from __future__ import annotations

import importlib
import importlib.metadata
import json
import os
import subprocess
from pathlib import Path
from typing import Any

from harbor.environments.base import BaseEnvironment
from harbor.environments.factory import (
    _ENVIRONMENT_REGISTRY,
    _load_environment_class,
)


EXPECTED_DISTRIBUTIONS = {
    "datasets": "4.5.0",
    "cua-train": "0.1.1",
    "claude-agent-sdk": "0.1.20",
    "harbor-langsmith": "0.3.0",
    "langsmith": "0.8.8",
    "e2b": "2.25.0",
    "dockerfile-parse": "2.0.1",
    "daytona": "0.192.0",
    "islo": "0.3.3",
    "modal": "1.5.1",
    "runloop-api-client": "1.23.2",
    "tensorlake": "0.5.46",
    "kubernetes": "35.0.0",
    "boto3": "1.41.5",
    "novita-sandbox": "2.0.6",
    "cwsandbox": "0.23.3",
    "wandb": "0.27.0",
    "use-computer": "0.0.41",
    "blaxel": "0.2.56",
    "opensandbox": "0.1.12",
    "beam-client": "0.2.197",
    "skypilot-nightly": "1.0.0.dev20250515",
    "openai": "2.24.0",
    "anthropic": "0.109.1",
    "google-genai": "2.8.0",
    "tinker": "0.14.0",
    "tinker-cookbook": "0.1.0",
    "transformers": "5.5.3",
    "dspy": "3.2.1",
}

IMPORT_MODULES = {
    "datasets": "datasets",
    "cua-train": "cua_train",
    "claude-agent-sdk": "claude_agent_sdk",
    "harbor-langsmith": "harbor_langsmith",
    "langsmith": "langsmith.sandbox",
    "e2b": "e2b",
    "dockerfile-parse": "dockerfile_parse",
    "daytona": "daytona",
    "islo": "islo",
    "modal": "modal",
    "runloop-api-client": "runloop_api_client",
    "tensorlake": "tensorlake.sandbox",
    "kubernetes": "kubernetes",
    "boto3": "boto3",
    "novita-sandbox": "novita_sandbox",
    "cwsandbox": "cwsandbox",
    "wandb": "wandb.sandbox",
    "use-computer": "use_computer",
    "blaxel": "blaxel.core",
    "opensandbox": "opensandbox",
    "beam-client": "beam",
    "skypilot-nightly": "sky.sandbox",
    "openai": "openai",
    "anthropic": "anthropic",
    "google-genai": "google.genai",
    "tinker": "tinker",
    "tinker-cookbook": "tinker_cookbook",
    "transformers": "transformers",
    "dspy": "dspy",
}

EXPECTED_ENVIRONMENTS = {
    "apple-container",
    "docker",
    "daytona",
    "e2b",
    "gke",
    "ack",
    "ec2",
    "openshift",
    "islo",
    "modal",
    "runloop",
    "langsmith",
    "novita",
    "singularity",
    "tensorlake",
    "cwsandbox",
    "wandb",
    "use-computer",
    "cua-cloud",
    "blaxel",
    "opensandbox",
    "beam",
    "skypilot",
}

source = Path(os.environ["TB21_EXTRAS_SOURCE"])
venv = Path(os.environ["TB21_EXTRAS_VENV"])
uv = os.environ["TB21_EXTRAS_UV"]
config = os.environ["TB21_EXTRAS_CONFIG"]
report_path = Path(os.environ["TB21_EXTRAS_REPORT"])
unexpected: list[str] = []

distributions: dict[str, dict[str, Any]] = {}
for distribution, expected in EXPECTED_DISTRIBUTIONS.items():
    try:
        observed = importlib.metadata.version(distribution)
        match = observed == expected
        distributions[distribution] = {
            "expected_version": expected,
            "observed_version": observed,
            "match": match,
        }
        if not match:
            unexpected.append(
                f"{distribution} version {observed!r} != {expected!r}"
            )
    except Exception as exc:
        distributions[distribution] = {
            "expected_version": expected,
            "error": f"{type(exc).__name__}: {exc}",
            "match": False,
        }
        unexpected.append(f"{distribution} metadata: {type(exc).__name__}: {exc}")

imports: dict[str, dict[str, Any]] = {}
for distribution, module_name in IMPORT_MODULES.items():
    private_early_access = distribution == "skypilot-nightly"
    try:
        importlib.import_module(module_name)
        imports[distribution] = {
            "module": module_name,
            "ok": True,
            "private_early_access": private_early_access,
        }
    except Exception as exc:
        imports[distribution] = {
            "module": module_name,
            "ok": False,
            "private_early_access": private_early_access,
            "error": f"{type(exc).__name__}: {exc}",
        }
        if not private_early_access:
            unexpected.append(
                f"{distribution} import {module_name}: {type(exc).__name__}: {exc}"
            )

exact_api_checks: dict[str, dict[str, Any]] = {}
api_check_sources = {
    "cua_train.TrainClient": "from cua_train import TrainClient",
    "opensandbox public symbols": (
        "from opensandbox import Sandbox\n"
        "from opensandbox.config import ConnectionConfig\n"
        "from opensandbox.models.execd import RunCommandOpts\n"
        "from opensandbox.models.filesystem import SearchEntry, WriteEntry\n"
        "from opensandbox.models.sandboxes import "
        "NetworkPolicy, SandboxImageAuth, SandboxImageSpec, Volume"
    ),
    "beam SDK": (
        "from harbor.environments.beam import _import_beam_sdk\n"
        "_import_beam_sdk()"
    ),
    "computer-1 providers": (
        "import harbor.agents.computer_1.providers.openai\n"
        "import harbor.agents.computer_1.providers.anthropic\n"
        "import harbor.agents.computer_1.providers.gemini"
    ),
    "dspy RLM": (
        "from harbor.agents.dspy_rlm import _require_dspy\n"
        "_require_dspy()"
    ),
    "Tinker LLM": "import harbor.llms.tinker",
}
for label, source_code in api_check_sources.items():
    try:
        exec(source_code, {})
        exact_api_checks[label] = {"ok": True}
    except Exception as exc:
        exact_api_checks[label] = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
        unexpected.append(f"API check {label}: {type(exc).__name__}: {exc}")

from harbor.agents.factory import AgentFactory
from harbor.models.agent.name import AgentName

agent_factory_checks: dict[str, dict[str, Any]] = {}
for agent_name in (AgentName.COMPUTER_1, AgentName.DSPY_RLM):
    try:
        agent_class = AgentFactory.get_agent_class(agent_name)
        agent_factory_checks[agent_name.value] = {
            "ok": True,
            "class": f"{agent_class.__module__}.{agent_class.__name__}",
        }
    except Exception as exc:
        agent_factory_checks[agent_name.value] = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
        unexpected.append(
            f"AgentFactory {agent_name.value}: {type(exc).__name__}: {exc}"
        )

registry_names = {environment_type.value for environment_type in _ENVIRONMENT_REGISTRY}
if registry_names != EXPECTED_ENVIRONMENTS:
    unexpected.append(
        "environment registry mismatch: "
        f"missing={sorted(EXPECTED_ENVIRONMENTS - registry_names)} "
        f"extra={sorted(registry_names - EXPECTED_ENVIRONMENTS)}"
    )

environment_factory_checks: dict[str, dict[str, Any]] = {}
for environment_type, entry in _ENVIRONMENT_REGISTRY.items():
    name = environment_type.value
    private_early_access = name == "skypilot"
    try:
        module = importlib.import_module(entry.module)
        environment_class = _load_environment_class(environment_type)
        if not issubclass(environment_class, BaseEnvironment):
            raise TypeError(f"{environment_class} is not a BaseEnvironment")
        false_flags = sorted(
            key
            for key, value in vars(module).items()
            if key.startswith("_HAS_") and value is False
        )
        if false_flags:
            raise RuntimeError(f"optional SDK flags false: {false_flags}")
        environment_factory_checks[name] = {
            "ok": True,
            "module": entry.module,
            "class": environment_class.__name__,
            "pip_extra": entry.pip_extra,
            "private_early_access": private_early_access,
        }
    except Exception as exc:
        environment_factory_checks[name] = {
            "ok": False,
            "module": entry.module,
            "pip_extra": entry.pip_extra,
            "private_early_access": private_early_access,
            "error": f"{type(exc).__name__}: {exc}",
        }
        if not private_early_access:
            unexpected.append(
                f"environment {name}: {type(exc).__name__}: {exc}"
            )

cli_environment_checks: dict[str, dict[str, Any]] = {}
for name in sorted(EXPECTED_ENVIRONMENTS):
    command = [
        str(venv / "bin/harbor"),
        "run",
        "--config",
        config,
        "--env",
        name,
        "--print-config",
    ]
    process = subprocess.run(command, capture_output=True, text=True, check=False)
    try:
        parsed = json.loads(process.stdout)
        environment = parsed.get("environment")
        selected = (
            environment.get("type", "docker")
            if isinstance(environment, dict)
            else "docker"
        )
        ok = process.returncode == 0 and selected == name
        cli_environment_checks[name] = {
            "ok": ok,
            "selected_environment": selected,
            "returncode": process.returncode,
        }
        if not ok:
            unexpected.append(
                f"CLI config {name}: returncode={process.returncode}, selected={selected}"
            )
    except Exception as exc:
        cli_environment_checks[name] = {
            "ok": False,
            "returncode": process.returncode,
            "error": f"{type(exc).__name__}: {exc}",
            "stderr_tail": process.stderr[-1000:],
        }
        unexpected.append(f"CLI config {name}: {type(exc).__name__}: {exc}")

cli_agent_checks: dict[str, dict[str, Any]] = {}
for name in ("computer-1", "dspy-rlm"):
    command = [
        str(venv / "bin/harbor"),
        "run",
        "--config",
        config,
        "--agent",
        name,
        "--model",
        "openai/dummy",
        "--print-config",
    ]
    process = subprocess.run(command, capture_output=True, text=True, check=False)
    ok = process.returncode == 0
    cli_agent_checks[name] = {"ok": ok, "returncode": process.returncode}
    if not ok:
        cli_agent_checks[name]["stderr_tail"] = process.stderr[-1000:]
        unexpected.append(f"CLI agent config {name}: returncode={process.returncode}")

adapter_help = subprocess.run(
    [str(venv / "bin/harbor"), "adapter", "review", "--help"],
    capture_output=True,
    text=True,
    check=False,
)
if adapter_help.returncode != 0:
    unexpected.append(
        f"harbor adapter review --help: returncode={adapter_help.returncode}"
    )

pip_check = subprocess.run(
    [uv, "pip", "check", "--python", str(venv / "bin/python")],
    capture_output=True,
    text=True,
    check=False,
)
pip_check_text = (pip_check.stdout + pip_check.stderr).strip()
pip_check_override_only = (
    pip_check.returncode != 0
    and "Found 1 incompatibility" in pip_check_text
    and (
        "The package `tensorlake` requires `websockets>=13.0,<14.0`, "
        "but `15.0.1` is installed"
    )
    in pip_check_text
)
if pip_check.returncode != 0 and not pip_check_override_only:
    unexpected.append(f"unexpected uv pip check result: {pip_check_text}")

report = {
    "format": "harbor-v0.20.0-all-extras-keyless-validation-v1",
    "scope": (
        "locked distributions, import/API surface, Harbor factory wiring, "
        "and CLI config construction only"
    ),
    "not_verified": [
        "credential preflight",
        "cloud API connectivity",
        "billable cloud environment lifecycle",
        "real trial on each cloud backend",
    ],
    "upstream": {
        "commit": "459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc",
        "uv_lock_sha256": (
            "3a2a76d7d000544dfebc91f566187750eee5a452e27899b27e4905cfa6691388"
        ),
        "all_extras_semantics": (
            "uv --all-extras installs all 25 declared extras, including "
            "huggingface and the private-early-access skypilot extra"
        ),
    },
    "distributions": distributions,
    "imports": imports,
    "exact_api_checks": exact_api_checks,
    "agent_factory_checks": agent_factory_checks,
    "environment_factory_checks": environment_factory_checks,
    "cli_environment_checks": cli_environment_checks,
    "cli_agent_checks": cli_agent_checks,
    "adapter_review_help": {"ok": adapter_help.returncode == 0},
    "pip_check": {
        "returncode": pip_check.returncode,
        "output": pip_check_text,
        "upstream_override_only": pip_check_override_only,
        "note": (
            "Harbor intentionally overrides websockets>=15 even though "
            "tensorlake 0.5.46 declares websockets<14."
        ),
    },
    "private_early_access_boundary": {
        "skypilot": (
            "Upstream marks the Sandbox SDK private early access and excludes "
            "it from the cloud/all aggregate extras. Distribution installation "
            "does not prove that sky.sandbox is available."
        )
    },
    "unexpected_failures": unexpected,
    "overall": "pass" if not unexpected else "fail",
}
report_path.parent.mkdir(parents=True, exist_ok=True)
report_path.write_text(
    json.dumps(report, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
markdown_path = report_path.with_suffix(".md")
markdown_lines = [
    "# Harbor v0.20.0 全 extras 无凭据验证",
    "",
    f"> 结论：**{report['overall'].upper()}**",
    "",
    "- 范围：锁定发行包、SDK import/API surface、Harbor factory 接线、"
    "CLI 配置构造。",
    "- 不包含：云凭据 preflight、云 API 连通、计费资源生命周期、"
    "每个云后端的真实 Trial。",
    f"- 发行包：`{len(distributions)}` 个，全部版本与 `uv.lock` 一致。",
    (
        "- 公开模块 import："
        f"`{sum(bool(row['ok']) for row in imports.values())}` / "
        f"`{len(imports)}`；唯一例外是上游标明 private early access 的 "
        "`sky.sandbox`。"
    ),
    (
        "- Environment factory："
        f"`{sum(bool(row['ok']) for row in environment_factory_checks.values())}` "
        f"/ `{len(environment_factory_checks)}`；唯一例外同为 SkyPilot 私有 API。"
    ),
    (
        "- Environment CLI config："
        f"`{sum(bool(row['ok']) for row in cli_environment_checks.values())}` "
        f"/ `{len(cli_environment_checks)}`。"
    ),
    (
        "- Agent factory："
        f"`{sum(bool(row['ok']) for row in agent_factory_checks.values())}` "
        f"/ `{len(agent_factory_checks)}`。"
    ),
    "",
    "## 锁定直接依赖",
    "",
    "| Distribution | 锁定版本 | metadata | import |",
    "|---|---:|---:|---:|",
]
for distribution in EXPECTED_DISTRIBUTIONS:
    dist_row = distributions[distribution]
    import_row = imports[distribution]
    import_text = "OK" if import_row["ok"] else (
        "private EA unavailable"
        if import_row["private_early_access"]
        else "FAIL"
    )
    markdown_lines.append(
        f"| `{distribution}` | `{dist_row.get('observed_version', 'missing')}` | "
        f"{'OK' if dist_row['match'] else 'FAIL'} | {import_text} |"
    )

markdown_lines.extend(
    [
        "",
        "## Environment 接线",
        "",
        "| Environment | Factory/API | CLI config | 边界 |",
        "|---|---:|---:|---|",
    ]
)
for name in sorted(EXPECTED_ENVIRONMENTS):
    factory_row = environment_factory_checks[name]
    cli_row = cli_environment_checks[name]
    boundary = (
        "private early access；发行包存在但 `sky.sandbox` 未公开"
        if factory_row["private_early_access"]
        else "公开接线"
    )
    markdown_lines.append(
        f"| `{name}` | {'OK' if factory_row['ok'] else '不可用'} | "
        f"{'OK' if cli_row['ok'] else 'FAIL'} | {boundary} |"
    )

markdown_lines.extend(
    [
        "",
        "## 已知上游依赖覆盖",
        "",
        "`uv pip check` 会报告一项 metadata 冲突：Tensorlake 0.5.46 声明 "
        "`websockets<14`，而 Harbor 工作区在 `pyproject.toml` 中主动覆盖为 "
        "`websockets>=15` 以满足 LangSmith。验证器只豁免这一条已锁定、"
        "上游明确配置的 override；任何其他冲突都会使报告失败。",
        "",
        "## 解释边界",
        "",
        "这里的 PASS 只表示无凭据可验证的前三层全绿：发行包、import/API "
        "surface、Harbor factory/CLI wiring。真正声称某个云后端跑通，必须在"
        "有凭据时完成 build/start/exec/upload/download/stop/delete 的真实 "
        "Trial 生命周期；本验证没有创建或查询任何云资源。",
        "",
    ]
)
markdown_path.write_text("\n".join(markdown_lines), encoding="utf-8")
print(
    json.dumps(
        {
            "overall": report["overall"],
            "distribution_count": len(distributions),
            "environment_count": len(environment_factory_checks),
            "unexpected_failure_count": len(unexpected),
            "skypilot_import_ok": imports["skypilot-nightly"]["ok"],
            "report": str(report_path),
            "markdown": str(markdown_path),
        },
        ensure_ascii=False,
    )
)
if unexpected:
    raise SystemExit(2)
PY
