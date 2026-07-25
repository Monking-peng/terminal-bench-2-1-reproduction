#!/usr/bin/env python3
"""Build an exact Oracle remediation config from sealed control evidence."""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SUMMARY_SCRIPT = PROJECT_ROOT / "tools" / "build_control_summary.py"
REMEDIATION_SCRIPT = PROJECT_ROOT / "tools" / "build_control_remediation.py"
SAFE_ORACLE_JOB = re.compile(r"^full-oracle-89-[A-Za-z0-9._-]+$")
SAFE_TASK_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load required validator: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SUMMARY = load_module(
    "_tb21_control_summary_for_remediation_config",
    SUMMARY_SCRIPT,
)
REMEDIATION = load_module(
    "_tb21_control_remediation_for_config",
    REMEDIATION_SCRIPT,
)


class RemediationConfigError(ValueError):
    """Raised when sealed evidence cannot support a safe targeted rerun."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RemediationConfigError(message)


def validated_exception_task_names(
    *,
    control_dir: Path,
    report_path: Path,
    manifest_path: Path = SUMMARY.DEFAULT_MANIFEST,
    upstream_lock_path: Path = SUMMARY.DEFAULT_UPSTREAM_LOCK,
    registry_resolution_path: Path = SUMMARY.DEFAULT_REGISTRY_RESOLUTION,
) -> list[str]:
    """Return every sealed final exception task in deterministic order."""

    control_dir = control_dir.resolve()
    report_path = report_path.resolve()
    require(
        control_dir.is_dir(),
        f"exported Oracle control is missing: {control_dir}",
    )
    require(
        SAFE_ORACLE_JOB.fullmatch(control_dir.name) is not None
        and not control_dir.name.startswith(
            "full-oracle-89-remediation-",
        ),
        (
            "control directory must be one exact full-oracle-89-* "
            f"primary Job: {control_dir.name}"
        ),
    )
    require(
        report_path.is_file(),
        f"strict Oracle report is missing: {report_path}",
    )
    require(
        report_path.name == f"{control_dir.name}-status.json",
        "strict report filename does not match the exported Oracle Job",
    )

    try:
        source_truth = SUMMARY.load_source_truth(
            manifest_path,
            upstream_lock_path,
            registry_resolution_path,
        )
        summary, cases, _ = REMEDIATION.primary_anomalies(
            control_dir=control_dir,
            report_path=report_path,
            source_truth=source_truth,
        )
    except (
        SUMMARY.ControlSummaryError,
        REMEDIATION.RemediationAttestationError,
        OSError,
    ) as error:
        raise RemediationConfigError(
            f"sealed Oracle control validation failed: {error}"
        ) from error

    require(
        summary.get("job_name") == control_dir.name,
        "validated control summary changed the Oracle Job identity",
    )
    task_names = sorted(cases)
    require(
        len(task_names) == summary.get("exceptions"),
        "validated exception task set disagrees with the control summary",
    )
    require(
        len(task_names) == len(set(task_names))
        and all(
            name in source_truth["tasks"]
            and SAFE_TASK_NAME.fullmatch(name) is not None
            for name in task_names
        ),
        "validated exception task set contains an unsafe task identity",
    )
    return task_names


def render_config(task_names: list[str]) -> str:
    """Render a minimal deterministic Harbor YAML config with LF endings."""

    require(task_names, "an empty remediation config is never runnable")
    require(
        task_names == sorted(set(task_names))
        and all(SAFE_TASK_NAME.fullmatch(name) for name in task_names),
        "remediation task names must be unique, safe, and sorted",
    )
    lines = [
        "# Generated from sealed Oracle control evidence.",
        "# Do not add tasks manually or use this file for a full 89-task run.",
        "job_name: full-oracle-89-remediation",
        "jobs_dir: /opt/tb21/jobs",
        "n_attempts: 1",
        "n_concurrent_trials: 1",
        "quiet: false",
        "",
        "retry:",
        "  max_retries: 0",
        "",
        "environment:",
        "  type: docker",
        "",
        "agents:",
        "  - name: oracle",
        "",
        "datasets:",
        "  - path: /opt/tb21/datasets/terminal-bench-2-1",
        "    task_names:",
        *(f"      - {name}" for name in task_names),
    ]
    return "\n".join(lines) + "\n"


def build_config(
    *,
    control_dir: Path,
    report_path: Path,
    manifest_path: Path = SUMMARY.DEFAULT_MANIFEST,
    upstream_lock_path: Path = SUMMARY.DEFAULT_UPSTREAM_LOCK,
    registry_resolution_path: Path = SUMMARY.DEFAULT_REGISTRY_RESOLUTION,
) -> tuple[list[str], str | None]:
    """Validate the primary control and return its exact targeted config."""

    task_names = validated_exception_task_names(
        control_dir=control_dir,
        report_path=report_path,
        manifest_path=manifest_path,
        upstream_lock_path=upstream_lock_path,
        registry_resolution_path=registry_resolution_path,
    )
    if not task_names:
        return [], None
    return task_names, render_config(task_names)


def write_config(config_text: str, output_path: Path) -> None:
    """Atomically publish a new config while refusing every overwrite."""

    output_path = output_path.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(output_path):
        raise RemediationConfigError(
            f"output already exists; refusing overwrite: {output_path}"
        )

    file_descriptor, temporary_name = tempfile.mkstemp(
        dir=output_path.parent,
        prefix=f".{output_path.name}.",
        suffix=".tmp",
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(file_descriptor, "wb") as stream:
            stream.write(config_text.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        try:
            if os.name == "nt":
                os.rename(temporary_path, output_path)
            else:
                os.link(temporary_path, output_path)
        except OSError as error:
            if os.path.lexists(output_path):
                raise RemediationConfigError(
                    f"output already exists; refusing overwrite: {output_path}"
                ) from error
            raise
    finally:
        temporary_path.unlink(missing_ok=True)


def check_config(config_text: str, config_path: Path) -> None:
    """Check that an existing config exactly matches validated generation."""

    try:
        observed = config_path.read_bytes()
    except OSError as error:
        raise RemediationConfigError(
            f"cannot read config for --check: {config_path}"
        ) from error
    if observed != config_text.encode("utf-8"):
        raise RemediationConfigError(
            f"existing config does not match validated generation: {config_path}"
        )


def generate_config(
    *,
    control_dir: Path,
    report_path: Path,
    output_path: Path,
    manifest_path: Path = SUMMARY.DEFAULT_MANIFEST,
    upstream_lock_path: Path = SUMMARY.DEFAULT_UPSTREAM_LOCK,
    registry_resolution_path: Path = SUMMARY.DEFAULT_REGISTRY_RESOLUTION,
) -> list[str]:
    """Generate a file for non-empty exceptions; zero exceptions are a no-op."""

    task_names, config_text = build_config(
        control_dir=control_dir,
        report_path=report_path,
        manifest_path=manifest_path,
        upstream_lock_path=upstream_lock_path,
        registry_resolution_path=registry_resolution_path,
    )
    if config_text is None:
        return []
    write_config(config_text, output_path)
    return task_names


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control-dir", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=SUMMARY.DEFAULT_MANIFEST,
    )
    parser.add_argument(
        "--upstream-lock",
        type=Path,
        default=SUMMARY.DEFAULT_UPSTREAM_LOCK,
    )
    parser.add_argument(
        "--registry-resolution",
        type=Path,
        default=SUMMARY.DEFAULT_REGISTRY_RESOLUTION,
    )
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output", type=Path)
    destination.add_argument("--stdout", action="store_true")
    destination.add_argument("--check", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    task_names, config_text = build_config(
        control_dir=args.control_dir,
        report_path=args.report,
        manifest_path=args.manifest,
        upstream_lock_path=args.upstream_lock,
        registry_resolution_path=args.registry_resolution,
    )
    if config_text is None:
        print(
            "No final Oracle exceptions; remediation is not required.",
            file=sys.stderr,
        )
        return 0

    if args.stdout:
        sys.stdout.write(config_text)
    elif args.check is not None:
        check_config(config_text, args.check)
        print(
            f"remediation config matches sealed evidence: tasks={len(task_names)}",
            file=sys.stderr,
        )
    else:
        write_config(config_text, args.output)
        print(
            "remediation config generated from sealed evidence: "
            f"tasks={len(task_names)}, output={args.output}",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RemediationConfigError, OSError, RuntimeError) as error:
        raise SystemExit(f"remediation config failed: {error}") from error
