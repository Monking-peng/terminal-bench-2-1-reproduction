#!/usr/bin/env python3
"""Build a deterministic, reviewable public bundle from the Codex demo.

Only explicitly allow-listed evidence is copied. Private agent session records
and the native Codex log are never traversed or copied. The ATIF trajectory is
published as a derived artifact after removing private runtime instructions and
provider-specific identifiers.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_ROOT = (
    PROJECT_ROOT / "runs" / "demo" / "demo-03-codex-regex-log"
)
DEFAULT_OUTPUT_ROOT = (
    PROJECT_ROOT / "evidence" / "public" / "demo" / "codex-regex-log"
)

SAFE_JOB_FILES = ("config.json", "lock.json", "result.json")
SAFE_TRIAL_FILES = ("config.json", "lock.json", "result.json")
SAFE_VERIFIER_FILES = ("ctrf.json", "reward.txt", "test-stdout.txt")
INTERNAL_ID_FIELDS = frozenset(
    {
        "api_call_id",
        "codex_turn_id",
        "item_id",
        "session_id",
        "source_call_id",
        "thread_id",
        "tool_call_id",
    }
)
INTERNAL_VALUE_PATTERNS = (
    re.compile(r"\b(?:api_)?call_[A-Za-z0-9_-]+\b"),
    re.compile(r"(?i)\b(?:thread|item)[_-]?id\s*[:=]\s*[^\s,;]+"),
)
CHUNK_ID_PATTERN = re.compile(r"(?m)^Chunk ID:\s*[^\r\n]+$")
ENVIRONMENT_CONTEXT_TAG = "<environment" "_context>"
PRIVATE_CODEX_HOME = "/tmp/" "codex-home"
PRIVATE_RUNTIME_PATTERN = re.compile(
    rf"(?i)(?:{re.escape(PRIVATE_CODEX_HOME)}|"
    r"[A-Z]:[\\/][^\s\"']*codex-home)"
)


class PublicEvidenceError(ValueError):
    """Raised when the source run cannot produce trustworthy public evidence."""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build the redacted Terminal-Bench Codex demo evidence."
    )
    parser.add_argument(
        "--source-root",
        type=Path,
        default=DEFAULT_SOURCE_ROOT,
        help="Harbor job directory containing one completed Codex trial.",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=DEFAULT_OUTPUT_ROOT,
        help="Directory to replace with the deterministic public bundle.",
    )
    return parser.parse_args()


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PublicEvidenceError(f"Cannot read JSON evidence: {path}") from error


def require_json_object(path: Path) -> dict[str, Any]:
    value = read_json(path)
    if not isinstance(value, dict):
        raise PublicEvidenceError(f"Expected a JSON object: {path}")
    return value


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inventory(root: Path, *, excluded_names: set[str] | None = None) -> list[dict]:
    excluded_names = excluded_names or set()
    rows = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        if path.name in excluded_names:
            continue
        rows.append(
            {
                "path": path.relative_to(root).as_posix(),
                "size_bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )
    return rows


def copy_required(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise PublicEvidenceError(f"Required evidence is missing: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def discover_trial(job_root: Path) -> Path:
    trials = sorted(
        candidate
        for candidate in job_root.iterdir()
        if candidate.is_dir()
        and (candidate / "result.json").is_file()
        and (candidate / "agent" / "trajectory.json").is_file()
    )
    if len(trials) != 1:
        raise PublicEvidenceError(
            "Expected exactly one trial with an ATIF trajectory; "
            f"found {len(trials)}"
        )
    return trials[0]


def is_environment_context_step(step: dict[str, Any]) -> bool:
    message = step.get("message")
    return (
        step.get("source") == "user"
        and isinstance(message, str)
        and message.lstrip().startswith(ENVIRONMENT_CONTEXT_TAG)
    )


def sanitize_string(value: str) -> str:
    sanitized = PRIVATE_RUNTIME_PATTERN.sub("[private-runtime]", value)
    sanitized = CHUNK_ID_PATTERN.sub("Chunk ID: [redacted]", sanitized)
    for pattern in INTERNAL_VALUE_PATTERNS:
        sanitized = pattern.sub("[redacted]", sanitized)
    return sanitized


def strip_internal_identifiers(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: strip_internal_identifiers(item)
            for key, item in value.items()
            if key.lower() not in INTERNAL_ID_FIELDS
        }
    if isinstance(value, list):
        return [strip_internal_identifiers(item) for item in value]
    if isinstance(value, str):
        return sanitize_string(value)
    return value


def sanitize_trajectory(
    trajectory: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    raw_steps = trajectory.get("steps")
    if not isinstance(raw_steps, list):
        raise PublicEvidenceError("ATIF trajectory has no steps array")

    public_steps = []
    removed_steps = []
    for raw_step in raw_steps:
        if not isinstance(raw_step, dict):
            raise PublicEvidenceError("ATIF trajectory contains a non-object step")

        if raw_step.get("source") == "system":
            removed_steps.append(
                {
                    "original_step_id": raw_step.get("step_id"),
                    "reason": "private runtime instructions",
                }
            )
            continue
        if is_environment_context_step(raw_step):
            removed_steps.append(
                {
                    "original_step_id": raw_step.get("step_id"),
                    "reason": "private runtime context",
                }
            )
            continue

        public_step = copy.deepcopy(raw_step)
        public_step.pop("extra", None)
        public_steps.append(strip_internal_identifiers(public_step))

    if not any(step.get("source") == "user" for step in public_steps):
        raise PublicEvidenceError("Redaction removed the benchmark task")
    if not any(step.get("source") == "agent" for step in public_steps):
        raise PublicEvidenceError("Redaction removed all agent actions")

    agent = trajectory.get("agent")
    if not isinstance(agent, dict):
        raise PublicEvidenceError("ATIF trajectory has no agent object")
    public_agent = copy.deepcopy(agent)
    public_agent.pop("extra", None)

    public_trajectory = {
        "schema_version": trajectory.get("schema_version"),
        "derivation": {
            "kind": "public-redacted",
            "schema_compatibility": "derived from ATIF; not a raw session export",
        },
        "agent": strip_internal_identifiers(public_agent),
        "steps": public_steps,
        "final_metrics": strip_internal_identifiers(
            copy.deepcopy(trajectory.get("final_metrics"))
        ),
    }

    final_metrics = public_trajectory.get("final_metrics")
    if not isinstance(final_metrics, dict):
        raise PublicEvidenceError("ATIF trajectory has no final metrics")
    original_total_steps = final_metrics.get("total_steps")
    if original_total_steps != len(raw_steps):
        raise PublicEvidenceError(
            "ATIF total_steps does not match the original step array"
        )

    metadata = {
        "schema_version": 1,
        "artifact_kind": "derived-public-evidence",
        "policy": "allow-list copy with deterministic trajectory redaction",
        "excluded_private_inputs": [
            "native agent log",
            "private agent session records",
        ],
        "trajectory": {
            "source_schema_version": trajectory.get("schema_version"),
            "original_step_count": len(raw_steps),
            "public_step_count": len(public_steps),
            "removed_steps": removed_steps,
            "removed_data_classes": [
                "private runtime instructions and context",
                "top-level private run identifier",
                "provider and tool invocation identifiers",
                "per-step provider metadata",
            ],
            "preserved_data_classes": [
                "benchmark task",
                "agent messages and actions",
                "tool arguments and observations",
                "token and cost metrics",
                "original step numbering",
            ],
        },
    }
    return public_trajectory, metadata


def reward_from_result(result: dict[str, Any]) -> int | float:
    verifier = result.get("verifier_result")
    rewards = verifier.get("rewards") if isinstance(verifier, dict) else None
    reward = rewards.get("reward") if isinstance(rewards, dict) else None
    if isinstance(reward, bool) or not isinstance(reward, (int, float)):
        raise PublicEvidenceError("Trial result has no numeric reward")
    return reward


def result_summary(
    *,
    job_result: dict[str, Any],
    trial_result: dict[str, Any],
    trajectory: dict[str, Any],
) -> dict[str, Any]:
    stats = job_result.get("stats")
    agent_result = trial_result.get("agent_result")
    final_metrics = trajectory.get("final_metrics")
    if not isinstance(stats, dict):
        raise PublicEvidenceError("Job result has no stats object")
    if not isinstance(agent_result, dict):
        raise PublicEvidenceError("Trial result has no agent result")
    if not isinstance(final_metrics, dict):
        raise PublicEvidenceError("Public trajectory has no final metrics")

    token_fields = (
        ("n_input_tokens", "total_prompt_tokens"),
        ("n_cache_tokens", "total_cached_tokens"),
        ("n_output_tokens", "total_completion_tokens"),
    )
    token_summary = {}
    for result_key, trajectory_key in token_fields:
        trial_value = agent_result.get(result_key)
        if stats.get(result_key) != trial_value:
            raise PublicEvidenceError(
                f"Job and trial token totals differ for {result_key}"
            )
        if final_metrics.get(trajectory_key) != trial_value:
            raise PublicEvidenceError(
                f"Trial and trajectory token totals differ for {result_key}"
            )
        token_summary[result_key] = trial_value

    cost = agent_result.get("cost_usd")
    if stats.get("cost_usd") != cost:
        raise PublicEvidenceError("Job and trial cost totals differ")
    if final_metrics.get("total_cost_usd") != cost:
        raise PublicEvidenceError("Trial and trajectory cost totals differ")

    return {
        "reward": reward_from_result(trial_result),
        **token_summary,
        "cost_usd": cost,
        "total_steps": final_metrics.get("total_steps"),
    }


def build_staged_bundle(source_root: Path, stage: Path) -> dict[str, Any]:
    trial_root = discover_trial(source_root)

    for filename in SAFE_JOB_FILES:
        copy_required(source_root / filename, stage / "job" / filename)
    for filename in SAFE_TRIAL_FILES:
        copy_required(trial_root / filename, stage / "trial" / filename)
    for filename in SAFE_VERIFIER_FILES:
        copy_required(
            trial_root / "verifier" / filename,
            stage / "trial" / "verifier" / filename,
        )
    copy_required(
        trial_root / "artifacts" / "manifest.json",
        stage / "trial" / "artifacts" / "manifest.json",
    )

    raw_trajectory = require_json_object(
        trial_root / "agent" / "trajectory.json"
    )
    public_trajectory, redaction = sanitize_trajectory(raw_trajectory)
    write_json(
        stage / "trial" / "agent" / "trajectory.public.json",
        public_trajectory,
    )
    write_json(stage / "redaction.json", redaction)

    job_result = require_json_object(source_root / "result.json")
    trial_result = require_json_object(trial_root / "result.json")
    job_lock = require_json_object(source_root / "lock.json")
    trial_agent = trial_result.get("agent_info")
    task = trial_result.get("task_name")

    summary = result_summary(
        job_result=job_result,
        trial_result=trial_result,
        trajectory=public_trajectory,
    )
    payload_files = inventory(stage)
    manifest = {
        "schema_version": 1,
        "bundle": "terminal-bench-2.1-public-demo-evidence",
        "run_role": "single-task-model-demo",
        "source": {
            "job_name": source_root.name,
            "trial_name": trial_result.get("trial_name"),
            "task_name": task,
            "task_checksum": trial_result.get("task_checksum"),
            "harbor": job_lock.get("harbor"),
            "agent": trial_agent,
        },
        "result": summary,
        "file_count": len(payload_files),
        "total_size_bytes": sum(row["size_bytes"] for row in payload_files),
        "files": payload_files,
    }
    write_json(stage / "manifest.json", manifest)

    checksum_rows = inventory(stage)
    checksum_text = "".join(
        f"{row['sha256']}  {row['path']}\n" for row in checksum_rows
    )
    (stage / "SHA256SUMS").write_text(
        checksum_text,
        encoding="utf-8",
        newline="\n",
    )
    return manifest


def replace_directory(stage: Path, output_root: Path) -> None:
    backup = stage.parent / "previous"
    if output_root.exists():
        output_root.replace(backup)
    try:
        stage.replace(output_root)
    except BaseException:
        if backup.exists() and not output_root.exists():
            backup.replace(output_root)
        raise
    if backup.exists():
        shutil.rmtree(backup)


def build_public_evidence(source_root: Path, output_root: Path) -> dict[str, Any]:
    source_root = source_root.resolve()
    output_root = output_root.resolve()
    if not source_root.is_dir():
        raise PublicEvidenceError(f"Source job does not exist: {source_root}")
    if (
        output_root == source_root
        or output_root in source_root.parents
        or source_root in output_root.parents
    ):
        raise PublicEvidenceError(
            "Source and output directories must not contain one another"
        )

    output_root.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(
        tempfile.mkdtemp(
            prefix=f".{output_root.name}.build-",
            dir=output_root.parent,
        )
    )
    stage = temporary / "bundle"
    stage.mkdir()
    try:
        manifest = build_staged_bundle(source_root, stage)
        replace_directory(stage, output_root)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return manifest


def main() -> int:
    args = parse_args()
    manifest = build_public_evidence(args.source_root, args.output_root)
    print(
        f"files={manifest['file_count']} "
        f"bytes={manifest['total_size_bytes']} "
        f"output={args.output_root.resolve()}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
