#!/usr/bin/env python3
"""Build a public, source-bound summary of terminal Oracle and Nop controls."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = (
    PROJECT_ROOT / "manifests" / "terminal-bench-2-1-runtime-tasks.json"
)
DEFAULT_UPSTREAM_LOCK = PROJECT_ROOT / "upstream.lock.json"
DEFAULT_REGISTRY_RESOLUTION = (
    PROJECT_ROOT / "manifests" / "registry-resolution.json"
)
OFFICIAL_TASK_COUNT = 89
CONTROL_ROLES = ("oracle", "nop")
TERMINAL_STATUSES = frozenset(
    {"completed_scored", "completed_unscored", "errored"}
)
REQUIRED_EVIDENCE_FILES = frozenset(
    {
        "config.json",
        "lock.json",
        "result.json",
        "provenance/upstream.lock.json",
        "provenance/registry-resolution.json",
        "provenance/runtime-task-manifest.json",
    }
)


class ControlSummaryError(ValueError):
    """Raised when a control report cannot support a public summary."""


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ControlSummaryError(f"invalid JSON: {path}") from error


def read_json_object(path: Path, label: str) -> dict[str, Any]:
    value = read_json(path)
    require(isinstance(value, dict), f"{label} is not an object")
    return value


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ControlSummaryError(message)


def finite_number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    return value


def numbers_equal(left: Any, right: Any) -> bool:
    left_number = finite_number(left)
    right_number = finite_number(right)
    if left_number is None or right_number is None:
        return left is None and right is None
    return math.isclose(
        float(left_number),
        float(right_number),
        rel_tol=0.0,
        abs_tol=1e-12,
    )


def latest_attempt_finished_at(
    attempt_rows: list[tuple[str, dict[str, Any]]],
) -> str:
    """Return the raw, offset-aware finish time of the latest attempt."""
    require(attempt_rows, "no verified attempts have finish times")
    parsed: list[tuple[datetime, str, str]] = []
    for task_name, attempt in attempt_rows:
        value = attempt.get("finished_at")
        require(
            isinstance(value, str) and value and value == value.strip(),
            f"attempt has no valid finish time: {task_name}",
        )
        try:
            timestamp = datetime.fromisoformat(value)
        except ValueError as error:
            raise ControlSummaryError(
                f"attempt finish time is not valid ISO 8601: {task_name}"
            ) from error
        require(
            timestamp.tzinfo is not None
            and timestamp.utcoffset() is not None,
            f"attempt finish time is not offset-aware: {task_name}",
        )
        parsed.append((timestamp, value, task_name))

    # The first tuple member compares aware datetimes by absolute time. The
    # raw string is a stable tie-breaker and is returned without normalization.
    return max(parsed, key=lambda row: (row[0], row[1], row[2]))[1]


def control_role_from_name(name: str) -> str:
    matches = [
        role
        for role in CONTROL_ROLES
        if name.startswith(f"full-{role}-89-")
    ]
    require(len(matches) == 1, f"unrecognized control name: {name}")
    return matches[0]


def canonical_task_set_sha256(tasks: dict[str, dict[str, str]]) -> str:
    rows = [
        {
            "name": name,
            "qualified_name": task["qualified_name"],
            "official_registry_ref": task["official_registry_ref"],
            "harbor_task_checksum": task["harbor_task_checksum"],
        }
        for name, task in sorted(tasks.items())
    ]
    payload = json.dumps(
        rows,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_source_truth(
    manifest_path: Path = DEFAULT_MANIFEST,
    upstream_lock_path: Path = DEFAULT_UPSTREAM_LOCK,
    registry_resolution_path: Path = DEFAULT_REGISTRY_RESOLUTION,
) -> dict[str, Any]:
    manifest_path = manifest_path.resolve()
    upstream_lock_path = upstream_lock_path.resolve()
    registry_resolution_path = registry_resolution_path.resolve()
    manifest = read_json_object(manifest_path, "runtime task manifest")
    upstream = read_json_object(upstream_lock_path, "upstream lock")
    registry = read_json_object(
        registry_resolution_path,
        "registry resolution",
    )

    rows = manifest.get("tasks")
    require(isinstance(rows, list), "runtime task manifest has no tasks")
    require(
        len(rows) == OFFICIAL_TASK_COUNT,
        "runtime task manifest is not exactly 89 rows",
    )
    require(
        manifest.get("declared_task_count") == OFFICIAL_TASK_COUNT
        and manifest.get("observed_task_count") == OFFICIAL_TASK_COUNT,
        "runtime task manifest count metadata is not 89",
    )
    integrity = manifest.get("integrity")
    require(
        isinstance(integrity, dict)
        and all(not value for value in integrity.values()),
        "runtime task manifest reports integrity failures",
    )

    tasks: dict[str, dict[str, str]] = {}
    qualified_names: set[str] = set()
    for index, row in enumerate(rows, start=1):
        require(isinstance(row, dict), f"manifest task #{index} is not an object")
        name = row.get("directory_name")
        qualified_name = row.get("task_name")
        official_ref = row.get("official_registry_ref")
        checksum = row.get("harbor_task_checksum")
        require(
            isinstance(name, str) and name,
            f"manifest task #{index} has no directory name",
        )
        require(
            isinstance(qualified_name, str)
            and qualified_name == f"terminal-bench/{name}",
            f"manifest task {name} has an invalid qualified name",
        )
        require(
            isinstance(official_ref, str)
            and len(official_ref) == 71
            and official_ref.startswith("sha256:")
            and all(
                character in "0123456789abcdef"
                for character in official_ref.removeprefix("sha256:").lower()
            ),
            f"manifest task {name} has an invalid registry ref",
        )
        require(
            isinstance(checksum, str)
            and len(checksum) == 64
            and all(
                character in "0123456789abcdef"
                for character in checksum.lower()
            ),
            f"manifest task {name} has an invalid Harbor checksum",
        )
        require(name not in tasks, f"duplicate official task: {name}")
        require(
            qualified_name not in qualified_names,
            f"duplicate official qualified task: {qualified_name}",
        )
        qualified_names.add(qualified_name)
        tasks[name] = {
            "qualified_name": qualified_name,
            "official_registry_ref": official_ref,
            "harbor_task_checksum": checksum,
        }

    benchmark_lock = upstream.get("terminal_bench_2_1")
    harbor_lock = upstream.get("harbor")
    require(
        isinstance(benchmark_lock, dict),
        "upstream lock has no Terminal-Bench object",
    )
    require(isinstance(harbor_lock, dict), "upstream lock has no Harbor object")
    manifest_sha256 = sha256_file(manifest_path)
    registry_sha256 = sha256_file(registry_resolution_path)
    require(
        benchmark_lock.get("runtime_task_manifest_sha256") == manifest_sha256,
        "upstream lock runtime manifest SHA mismatch",
    )
    require(
        benchmark_lock.get("registry_resolution_sha256") == registry_sha256,
        "upstream lock registry resolution SHA mismatch",
    )
    require(
        benchmark_lock.get("task_count") == OFFICIAL_TASK_COUNT,
        "upstream lock task count is not 89",
    )
    dataset_ref = benchmark_lock.get("harbor_dataset_ref")
    require(
        isinstance(dataset_ref, str)
        and manifest.get("dataset_ref") == dataset_ref
        and registry.get("dataset_ref") == dataset_ref,
        "dataset registry ref is inconsistent",
    )
    require(
        registry.get("task_count") == OFFICIAL_TASK_COUNT,
        "registry resolution task count is not 89",
    )
    harbor_commit = harbor_lock.get("commit")
    require(
        isinstance(harbor_commit, str) and len(harbor_commit) == 40,
        "upstream lock Harbor commit is invalid",
    )

    registry_rows = registry.get("tasks")
    require(
        isinstance(registry_rows, list)
        and len(registry_rows) == OFFICIAL_TASK_COUNT,
        "registry resolution is not exactly 89 rows",
    )
    registry_refs: dict[str, str] = {}
    for index, row in enumerate(registry_rows, start=1):
        require(
            isinstance(row, dict),
            f"registry task #{index} is not an object",
        )
        name = row.get("name")
        ref = row.get("ref")
        require(
            isinstance(name, str) and isinstance(ref, str),
            f"registry task #{index} is incomplete",
        )
        require(name not in registry_refs, f"duplicate registry task: {name}")
        registry_refs[name] = ref
    require(
        set(registry_refs) == set(tasks),
        "registry and runtime manifest task sets differ",
    )
    for name, task in tasks.items():
        require(
            registry_refs[name] == task["official_registry_ref"],
            f"registry ref mismatch for official task: {name}",
        )

    return {
        "tasks": tasks,
        "dataset_ref": dataset_ref,
        "harbor_commit": harbor_commit,
        "manifest_sha256": manifest_sha256,
        "upstream_lock_sha256": sha256_file(upstream_lock_path),
        "registry_resolution_sha256": registry_sha256,
        "task_set_sha256": canonical_task_set_sha256(tasks),
        "paths": {
            "manifest": manifest_path,
            "upstream_lock": upstream_lock_path,
            "registry_resolution": registry_resolution_path,
        },
    }


def evidence_files(control_dir: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    for path in sorted(control_dir.rglob("*")):
        require(not path.is_symlink(), f"symlink in control evidence: {path}")
        if not path.is_file():
            continue
        resolved = path.resolve()
        require(
            control_dir in resolved.parents,
            f"control evidence path escaped its root: {path}",
        )
        relative = path.relative_to(control_dir).as_posix()
        files[relative] = path
    return files


def verify_evidence_inventory(
    control_dir: Path,
    source_truth: dict[str, Any],
) -> tuple[Path, dict[str, Path]]:
    manifest_path = control_dir / "evidence-sha256.json"
    manifest = read_json_object(manifest_path, "evidence inventory")
    require(
        manifest.get("schema_version") == 1,
        "unsupported evidence inventory schema",
    )
    rows = manifest.get("files")
    require(isinstance(rows, list) and rows, "evidence inventory has no files")

    expected: dict[str, tuple[int, str]] = {}
    for row in rows:
        require(isinstance(row, dict), "evidence inventory row is not an object")
        relative = row.get("path")
        size = row.get("size_bytes")
        digest = row.get("sha256")
        require(isinstance(relative, str) and relative, "invalid inventory path")
        relative_path = Path(relative)
        require(
            not relative_path.is_absolute()
            and ".." not in relative_path.parts
            and "\\" not in relative,
            f"unsafe inventory path: {relative}",
        )
        require(relative not in expected, f"duplicate inventory path: {relative}")
        require(
            isinstance(size, int) and size >= 0,
            f"invalid inventory size: {relative}",
        )
        require(
            isinstance(digest, str)
            and len(digest) == 64
            and all(
                character in "0123456789abcdef"
                for character in digest.lower()
            ),
            f"invalid inventory hash: {relative}",
        )
        expected[relative] = (size, digest)

    actual = evidence_files(control_dir)
    actual.pop("evidence-sha256.json", None)
    require(
        set(actual) == set(expected),
        "evidence inventory coverage mismatch",
    )
    for relative, path in actual.items():
        size, digest = expected[relative]
        require(
            path.stat().st_size == size,
            f"inventory size mismatch: {relative}",
        )
        require(
            sha256_file(path) == digest,
            f"inventory hash mismatch: {relative}",
        )
    require(
        REQUIRED_EVIDENCE_FILES <= set(actual),
        "evidence inventory omits required control provenance",
    )
    require(
        manifest.get("file_count") == len(actual),
        "evidence inventory file count mismatch",
    )
    require(
        manifest.get("total_size_bytes")
        == sum(path.stat().st_size for path in actual.values()),
        "evidence inventory total size mismatch",
    )

    provenance_pairs = (
        (
            "provenance/runtime-task-manifest.json",
            source_truth["paths"]["manifest"],
        ),
        (
            "provenance/upstream.lock.json",
            source_truth["paths"]["upstream_lock"],
        ),
        (
            "provenance/registry-resolution.json",
            source_truth["paths"]["registry_resolution"],
        ),
    )
    for relative, trusted_path in provenance_pairs:
        require(
            sha256_file(actual[relative]) == sha256_file(trusted_path),
            f"sealed provenance differs from trusted source: {relative}",
        )
    return manifest_path, actual


def report_job_name(report_path: Path) -> str:
    report = read_json_object(report_path, "control report")
    jobs = report.get("jobs")
    require(
        isinstance(jobs, list) and len(jobs) == 1,
        "control report must contain one job",
    )
    job = jobs[0]
    require(isinstance(job, dict), "control job row is not an object")
    name = job.get("job_name")
    require(isinstance(name, str) and name, "control report has no job name")
    return name


def expected_attempt_rows(
    system: dict[str, Any],
    official_tasks: dict[str, dict[str, str]],
) -> list[tuple[str, dict[str, Any]]]:
    tasks = system.get("tasks")
    require(isinstance(tasks, list), "control system has no task rows")
    require(
        len(tasks) == OFFICIAL_TASK_COUNT,
        "control report is not 89-task shaped",
    )
    observed_names: set[str] = set()
    rows: list[tuple[str, dict[str, Any]]] = []
    for task in tasks:
        require(isinstance(task, dict), "control task row is not an object")
        name = task.get("name")
        require(
            isinstance(name, str) and name in official_tasks,
            f"report contains a non-official task: {name}",
        )
        require(name not in observed_names, f"duplicate report task: {name}")
        observed_names.add(name)
        official = official_tasks[name]
        require(
            task.get("qualified_name") == official["qualified_name"],
            f"report qualified task mismatch: {name}",
        )
        require(
            task.get("official_registry_ref")
            == official["official_registry_ref"],
            f"report registry ref mismatch: {name}",
        )
        require(
            task.get("harbor_task_checksum")
            == official["harbor_task_checksum"],
            f"report Harbor checksum mismatch: {name}",
        )
        require(
            task.get("expected_attempts") == 1
            and task.get("observed_attempts") == 1
            and task.get("filled_expected_attempts") == 1
            and task.get("missing_attempts") == []
            and task.get("excess_attempts") == 0
            and task.get("task_checksum_consistent") is True,
            f"report attempt coverage mismatch: {name}",
        )
        attempts = task.get("attempts")
        require(
            isinstance(attempts, list) and len(attempts) == 1,
            f"task must have exactly one attempt: {name}",
        )
        attempt = attempts[0]
        require(
            isinstance(attempt, dict)
            and attempt.get("is_expected_attempt") is True
            and attempt.get("attempt") == 1,
            f"task has no unique expected attempt: {name}",
        )
        rows.append((name, attempt))
    require(
        observed_names == set(official_tasks),
        "report task set differs from official 89-task set",
    )
    return rows


def primary_reward(result: dict[str, Any]) -> tuple[int | float | None, dict[str, int | float]]:
    verifier_result = result.get("verifier_result")
    rewards = (
        verifier_result.get("rewards")
        if isinstance(verifier_result, dict)
        else None
    )
    numeric: dict[str, int | float] = {}
    if isinstance(rewards, dict):
        for name, value in rewards.items():
            number = finite_number(value)
            if number is not None:
                numeric[str(name)] = number
    if "reward" in numeric:
        return numeric["reward"], numeric
    if len(numeric) == 1:
        return next(iter(numeric.values())), numeric
    return None, numeric


def exception_summary(value: Any) -> dict[str, Any] | None:
    if value in (None, {}, [], ""):
        return None
    if not isinstance(value, dict):
        return {
            "kind": type(value).__name__,
            "message": str(value)[:1000],
        }
    kind = next(
        (
            value[key]
            for key in ("exception_type", "type", "name", "exception_name")
            if isinstance(value.get(key), str) and value[key]
        ),
        "unknown_exception",
    )
    message = next(
        (
            value[key]
            for key in ("exception_message", "message", "detail", "error")
            if isinstance(value.get(key), str) and value[key]
        ),
        None,
    )
    summary: dict[str, Any] = {"kind": kind}
    if message is not None:
        summary["message"] = message[:1000]
    return summary


def resolve_inventory_result_path(
    value: Any,
    control_dir: Path,
    inventory: dict[str, Path],
) -> tuple[str, Path]:
    require(isinstance(value, str) and value, "attempt has no result_path")
    require("\\" not in value, f"unsafe attempt result_path: {value}")
    relative = Path(value)
    require(
        not relative.is_absolute() and ".." not in relative.parts,
        f"unsafe attempt result_path: {value}",
    )
    parts = list(relative.parts)
    if parts and parts[0] == control_dir.name:
        parts = parts[1:]
    normalized = Path(*parts).as_posix()
    require(
        normalized.endswith("/result.json"),
        f"attempt result_path is not a trial result: {value}",
    )
    require(
        normalized in inventory,
        f"attempt result_path is absent from evidence inventory: {value}",
    )
    return normalized, inventory[normalized]


def validate_trial_lock(
    path: Path,
    task_name: str,
    role: str,
    official: dict[str, str],
) -> None:
    lock = read_json_object(path, f"trial lock for {task_name}")
    task = lock.get("task")
    agent = lock.get("agent")
    require(isinstance(task, dict), f"trial lock has no task: {task_name}")
    require(
        task.get("name") == task_name
        and task.get("digest") == official["official_registry_ref"]
        and task.get("source") == "terminal-bench-2-1",
        f"trial lock task provenance mismatch: {task_name}",
    )
    require(
        isinstance(agent, dict) and agent.get("name") == role,
        f"trial lock control role mismatch: {task_name}",
    )


def validate_attempt(
    *,
    task_name: str,
    attempt: dict[str, Any],
    role: str,
    job_name: str,
    job_id: str,
    official: dict[str, str],
    control_dir: Path,
    inventory: dict[str, Path],
) -> tuple[str, int | float | None, dict[str, Any] | None]:
    normalized, result_path = resolve_inventory_result_path(
        attempt.get("result_path"),
        control_dir,
        inventory,
    )
    result = read_json_object(result_path, f"raw trial result for {task_name}")
    require(
        attempt.get("task_name") == task_name
        and attempt.get("raw_task_name") == official["qualified_name"],
        f"report attempt task mismatch: {task_name}",
    )
    require(
        attempt.get("job_name") == job_name,
        f"report attempt Job mismatch: {task_name}",
    )
    require(
        attempt.get("agent_name") == role,
        f"report attempt control role mismatch: {task_name}",
    )
    require(
        attempt.get("trial_id") == result.get("id")
        and attempt.get("trial_name") == result.get("trial_name"),
        f"report and raw trial identity differ: {task_name}",
    )
    require(
        result.get("task_name")
        in {task_name, official["qualified_name"]},
        f"raw trial task mismatch: {task_name}",
    )
    require(
        result.get("task_checksum") == official["harbor_task_checksum"],
        f"raw trial Harbor checksum mismatch: {task_name}",
    )
    config = result.get("config")
    require(isinstance(config, dict), f"raw trial has no config: {task_name}")
    config_agent = config.get("agent")
    require(
        isinstance(config_agent, dict)
        and config_agent.get("name") == role,
        f"raw trial control role mismatch: {task_name}",
    )
    require(
        config.get("job_id") == job_id,
        f"raw trial Job ID mismatch: {task_name}",
    )
    agent_info = result.get("agent_info")
    if isinstance(agent_info, dict) and agent_info.get("name") is not None:
        require(
            agent_info.get("name") == role,
            f"raw trial agent info mismatch: {task_name}",
        )

    trial_dir_relative = Path(normalized).parent.as_posix()
    lock_relative = f"{trial_dir_relative}/lock.json"
    require(
        lock_relative in inventory,
        f"trial lock is absent from evidence inventory: {task_name}",
    )
    validate_trial_lock(
        inventory[lock_relative],
        task_name,
        role,
        official,
    )

    raw_reward, raw_reward_map = primary_reward(result)
    report_reward = finite_number(attempt.get("reward"))
    require(
        numbers_equal(attempt.get("reward"), raw_reward),
        f"report and raw reward differ: {task_name}",
    )
    require(
        attempt.get("reward_map") == raw_reward_map,
        f"report and raw reward map differ: {task_name}",
    )
    raw_exception = exception_summary(result.get("exception_info"))
    require(
        attempt.get("exception") == raw_exception,
        f"report and raw exception differ: {task_name}",
    )
    if raw_exception is not None:
        raw_status = "errored"
    elif result.get("finished_at"):
        raw_status = (
            "completed_scored"
            if raw_reward is not None
            else "completed_unscored"
        )
    else:
        raw_status = "incomplete"
    require(
        attempt.get("status") == raw_status,
        f"report and raw terminal status differ: {task_name}",
    )
    require(
        attempt.get("started_at") == result.get("started_at")
        and attempt.get("finished_at") == result.get("finished_at"),
        f"report and raw timestamps differ: {task_name}",
    )

    provenance = attempt.get("provenance")
    require(
        isinstance(provenance, dict) and provenance.get("valid") is True,
        f"control attempt has invalid provenance: {task_name}",
    )
    task_provenance = provenance.get("task")
    require(
        isinstance(task_provenance, dict)
        and task_provenance.get("valid") is True
        and task_provenance.get("expected_task_digest")
        == official["official_registry_ref"]
        and task_provenance.get("observed_task_digest")
        == official["official_registry_ref"]
        and task_provenance.get("task_checksum")
        == official["harbor_task_checksum"]
        and task_provenance.get("expected_task_checksum")
        == official["harbor_task_checksum"]
        and task_provenance.get("source") == "terminal-bench-2-1",
        f"report task provenance mismatch: {task_name}",
    )

    if raw_exception is not None:
        require(
            report_reward is None
            and raw_reward is None
            and attempt.get("valid_scored_result") is False,
            f"exception must remain unscored: {task_name}",
        )
    elif report_reward is not None:
        require(
            math.isclose(
                float(report_reward),
                0.0,
                rel_tol=0.0,
                abs_tol=1e-12,
            )
            or math.isclose(
                float(report_reward),
                1.0,
                rel_tol=0.0,
                abs_tol=1e-12,
            ),
            f"{role} control has a non-binary reward: {task_name}",
        )
        reward_evidence = attempt.get("reward_evidence")
        require(
            isinstance(reward_evidence, dict)
            and reward_evidence.get("valid") is True
            and attempt.get("valid_scored_result") is True,
            f"scored control attempt has invalid reward evidence: {task_name}",
        )
        reward_relative = f"{trial_dir_relative}/verifier/reward.txt"
        require(
            reward_relative in inventory,
            f"scored trial reward file is absent from inventory: {task_name}",
        )
        try:
            reward_file_value = float(
                inventory[reward_relative].read_text(encoding="utf-8").strip()
            )
        except (OSError, UnicodeDecodeError, ValueError) as error:
            raise ControlSummaryError(
                f"invalid reward file for task: {task_name}"
            ) from error
        require(
            math.isfinite(reward_file_value)
            and numbers_equal(report_reward, reward_file_value)
            and numbers_equal(
                reward_evidence.get("reward_file_value"),
                reward_file_value,
            ),
            f"reward evidence differs from sealed reward file: {task_name}",
        )
    else:
        require(
            attempt.get("valid_scored_result") is False,
            f"unscored attempt is marked valid-scored: {task_name}",
        )
    return raw_status, report_reward, raw_exception


def validate_job_lock(
    *,
    control_dir: Path,
    role: str,
    source_truth: dict[str, Any],
) -> None:
    lock = read_json_object(control_dir / "lock.json", "control Job lock")
    require(lock.get("schema_version") == 2, "unsupported Job lock schema")
    harbor = lock.get("harbor")
    require(
        isinstance(harbor, dict)
        and harbor.get("git_commit_hash") == source_truth["harbor_commit"],
        "control Job Harbor commit mismatch",
    )
    rows = lock.get("trials")
    require(
        isinstance(rows, list) and len(rows) == OFFICIAL_TASK_COUNT,
        "control Job lock is not exactly 89 trials",
    )
    observed: set[str] = set()
    official_tasks = source_truth["tasks"]
    for row in rows:
        require(isinstance(row, dict), "Job lock trial is not an object")
        task = row.get("task")
        agent = row.get("agent")
        require(isinstance(task, dict), "Job lock trial has no task")
        name = task.get("name")
        require(
            isinstance(name, str) and name in official_tasks,
            f"Job lock has a non-official task: {name}",
        )
        require(name not in observed, f"duplicate Job lock task: {name}")
        observed.add(name)
        require(
            task.get("digest")
            == official_tasks[name]["official_registry_ref"]
            and task.get("source") == "terminal-bench-2-1",
            f"Job lock task provenance mismatch: {name}",
        )
        require(
            isinstance(agent, dict) and agent.get("name") == role,
            f"Job lock control role mismatch: {name}",
        )
    require(
        observed == set(official_tasks),
        "Job lock task set differs from official 89-task set",
    )


def summarize_control(
    report_path: Path,
    control_dir: Path,
    *,
    manifest_path: Path = DEFAULT_MANIFEST,
    upstream_lock_path: Path = DEFAULT_UPSTREAM_LOCK,
    registry_resolution_path: Path = DEFAULT_REGISTRY_RESOLUTION,
) -> tuple[str, dict[str, Any]]:
    control_dir = control_dir.resolve()
    report_path = report_path.resolve()
    require(control_dir.is_dir(), f"control directory is missing: {control_dir}")
    role = control_role_from_name(control_dir.name)
    source_truth = load_source_truth(
        manifest_path,
        upstream_lock_path,
        registry_resolution_path,
    )
    evidence_manifest_path, inventory = verify_evidence_inventory(
        control_dir,
        source_truth,
    )

    report = read_json_object(report_path, "control report")
    require(report.get("schema_version") == 2, "unsupported control report schema")
    scope = report.get("scope")
    require(isinstance(scope, dict), "control report has no scope")
    require(
        scope.get("official_task_count") == OFFICIAL_TASK_COUNT
        and scope.get("official_expected_cells_per_system")
        == OFFICIAL_TASK_COUNT,
        "control report has the wrong official task scope",
    )
    require(
        scope.get("expected_attempts_per_task") == 1,
        "control report must use one attempt per task",
    )
    for field in (
        "manifest_sha256",
        "upstream_lock_sha256",
        "registry_resolution_sha256",
    ):
        require(
            scope.get(field) == source_truth[field],
            f"control report scope {field} mismatch",
        )

    integrity = report.get("integrity")
    require(isinstance(integrity, dict), "control report has no integrity section")
    require(
        integrity.get("manifest_is_official_89_task_shape") is True
        and integrity.get("manifest_dataset_ref") == source_truth["dataset_ref"]
        and integrity.get("expected_dataset_ref") == source_truth["dataset_ref"]
        and integrity.get("expected_harbor_commit")
        == source_truth["harbor_commit"]
        and integrity.get("warnings") == []
        and integrity.get("unreadable_result_files") == []
        and integrity.get("duplicate_trial_ids") == [],
        "control report source integrity is not clean",
    )

    jobs = report.get("jobs")
    require(
        isinstance(jobs, list) and len(jobs) == 1,
        "control report must contain one job",
    )
    job = jobs[0]
    require(isinstance(job, dict), "control job row is not an object")
    require(
        job.get("job_name") == control_dir.name,
        "report and evidence job names differ",
    )
    require(
        job.get("declared_total_trials") == OFFICIAL_TASK_COUNT,
        "job does not declare 89 trials",
    )
    require(
        isinstance(job.get("finished_at"), str) and job["finished_at"],
        "control job is not finished",
    )

    raw_job = read_json_object(control_dir / "result.json", "raw Job result")
    job_id = raw_job.get("id")
    require(isinstance(job_id, str) and job_id, "raw Job result has no ID")
    require(
        raw_job.get("finished_at") == job.get("finished_at"),
        "report and raw Job finish time differ",
    )
    require(
        raw_job.get("n_total_trials") == OFFICIAL_TASK_COUNT,
        "raw Job result does not contain 89 trials",
    )
    raw_counts = raw_job.get("stats")
    report_counts = job.get("result_counts")
    require(isinstance(raw_counts, dict), "raw Job result has no stats")
    require(isinstance(report_counts, dict), "control report has no result counts")
    required_count_fields = (
        "n_completed_trials",
        "n_errored_trials",
        "n_running_trials",
        "n_pending_trials",
    )
    for field in required_count_fields:
        require(
            isinstance(raw_counts.get(field), int)
            and report_counts.get(field) == raw_counts[field],
            f"report and raw Job count differ: {field}",
        )
    require(
        raw_counts["n_running_trials"] == 0
        and raw_counts["n_pending_trials"] == 0,
        "control Job is not terminal",
    )
    require(
        raw_counts["n_completed_trials"] == OFFICIAL_TASK_COUNT
        and 0
        <= raw_counts["n_errored_trials"]
        <= raw_counts["n_completed_trials"],
        "raw Job completed/error counts do not match Harbor semantics",
    )
    validate_job_lock(
        control_dir=control_dir,
        role=role,
        source_truth=source_truth,
    )

    summary_section = report.get("summary")
    require(
        isinstance(summary_section, dict)
        and summary_section.get("observed_job_count") == 1
        and summary_section.get("observed_trial_count") == OFFICIAL_TASK_COUNT
        and summary_section.get("unreadable_result_count") == 0,
        "control report observed-result summary is inconsistent",
    )
    require(
        report.get("status")
        in {"complete", "complete_with_anomalies", "incomplete"},
        "control report has an invalid status",
    )

    systems = report.get("systems")
    require(
        isinstance(systems, list) and len(systems) == 1,
        "control report must contain one system",
    )
    system = systems[0]
    require(isinstance(system, dict), "control system row is not an object")
    agent = system.get("agent")
    require(
        isinstance(agent, dict) and agent.get("name") == role,
        "control role mismatch",
    )
    require(
        system.get("control_metrics", {}).get("is_baseline") is True,
        "system is not classified as a baseline",
    )
    require(
        system.get("configuration_consistent") is True,
        "control configuration is inconsistent",
    )
    require(
        system.get("duplicate_trial_ids") == [],
        "control system has duplicate trial IDs",
    )
    require(
        system.get("out_of_manifest_trials") == []
        and system.get("invalid_provenance_trials") == [],
        "control system contains invalid or out-of-manifest trials",
    )

    matrix = system.get("matrix")
    require(isinstance(matrix, dict), "control system has no matrix")
    require(
        matrix.get("official_task_count") == OFFICIAL_TASK_COUNT
        and matrix.get("manifest_task_count") == OFFICIAL_TASK_COUNT
        and matrix.get("expected_attempts_per_task") == 1
        and matrix.get("filled_expected_cells") == OFFICIAL_TASK_COUNT
        and matrix.get("matrix_shape_complete") is True
        and matrix.get("expected_slots_terminal") is True
        and matrix.get("task_checksum_mismatches") == []
        and matrix.get("excess_trial_count") == 0
        and matrix.get("out_of_manifest_trial_count") == 0
        and matrix.get("invalid_provenance_trial_count") == 0,
        "control matrix is not an exact terminal 89-task matrix",
    )

    attempt_rows = expected_attempt_rows(system, source_truth["tasks"])
    statuses: Counter[str] = Counter()
    rewards: Counter[str] = Counter()
    exception_kinds: Counter[str] = Counter()
    observed_result_paths: set[str] = set()
    for task_name, attempt in attempt_rows:
        normalized, _ = resolve_inventory_result_path(
            attempt.get("result_path"),
            control_dir,
            inventory,
        )
        require(
            normalized not in observed_result_paths,
            f"duplicate attempt result_path: {normalized}",
        )
        observed_result_paths.add(normalized)
        status, reward, exception = validate_attempt(
            task_name=task_name,
            attempt=attempt,
            role=role,
            job_name=control_dir.name,
            job_id=job_id,
            official=source_truth["tasks"][task_name],
            control_dir=control_dir,
            inventory=inventory,
        )
        require(status in TERMINAL_STATUSES, f"non-terminal attempt: {task_name}")
        statuses[status] += 1
        if reward is not None:
            if math.isclose(float(reward), 1.0, rel_tol=0.0, abs_tol=1e-12):
                rewards["one"] += 1
            elif math.isclose(
                float(reward),
                0.0,
                rel_tol=0.0,
                abs_tol=1e-12,
            ):
                rewards["zero"] += 1
            else:
                rewards["other"] += 1
        if exception is not None:
            exception_kinds[str(exception.get("kind") or "unknown_exception")] += 1

    require(
        len(observed_result_paths) == OFFICIAL_TASK_COUNT,
        "control attempts do not map to 89 unique evidence results",
    )
    require(
        statuses["completed_scored"]
        + statuses["completed_unscored"]
        + statuses["errored"]
        == raw_counts["n_completed_trials"]
        and statuses["errored"] == raw_counts["n_errored_trials"],
        "report attempt statuses disagree with raw Job counts",
    )
    public_finished_at = latest_attempt_finished_at(attempt_rows)

    statistics = system.get("expected_slot_statistics")
    require(isinstance(statistics, dict), "control report has no statistics")
    duration = statistics.get("duration")
    require(
        isinstance(duration, dict),
        "control report has no duration statistics",
    )
    job_provenance = attempt_rows[0][1]["provenance"].get("job")
    require(
        isinstance(job_provenance, dict)
        and job_provenance.get("valid") is True
        and job_provenance.get("harbor_git_commit")
        == source_truth["harbor_commit"],
        "report Job provenance mismatch",
    )

    summary = {
        "job_name": control_dir.name,
        "terminal_trials": len(attempt_rows),
        "completed_scored": statuses.get("completed_scored", 0),
        "completed_unscored": statuses.get("completed_unscored", 0),
        "errored": statuses.get("errored", 0),
        "reward_one": rewards.get("one", 0),
        "reward_zero": rewards.get("zero", 0),
        "other_scored_rewards": rewards.get("other", 0),
        "exceptions": sum(exception_kinds.values()),
        "exception_kinds": dict(sorted(exception_kinds.items())),
        "duration_seconds": {
            "total": duration.get("total_seconds"),
            "mean": duration.get("mean_seconds"),
            "median": duration.get("median_seconds"),
        },
        "finished_at": public_finished_at,
        "report_sha256": sha256_file(report_path),
        "evidence_manifest_sha256": sha256_file(evidence_manifest_path),
    }
    require(
        summary["completed_scored"]
        + summary["completed_unscored"]
        + summary["errored"]
        == OFFICIAL_TASK_COUNT,
        "terminal status counts do not add up to 89",
    )
    require(
        summary["other_scored_rewards"] == 0,
        f"{role} control contains non-binary rewards",
    )
    return role, summary


def build_summary(
    report_paths: list[Path],
    control_dirs: list[Path],
    *,
    manifest_path: Path = DEFAULT_MANIFEST,
    upstream_lock_path: Path = DEFAULT_UPSTREAM_LOCK,
    registry_resolution_path: Path = DEFAULT_REGISTRY_RESOLUTION,
) -> dict[str, Any]:
    require(len(report_paths) == 2, "exactly two control reports are required")
    require(len(control_dirs) == 2, "exactly two control directories are required")
    source_truth = load_source_truth(
        manifest_path,
        upstream_lock_path,
        registry_resolution_path,
    )

    reports_by_job: dict[str, Path] = {}
    for path in report_paths:
        resolved = path.resolve()
        job_name = report_job_name(resolved)
        require(job_name not in reports_by_job, f"duplicate report Job: {job_name}")
        reports_by_job[job_name] = resolved

    controls: dict[str, dict[str, Any]] = {}
    observed_jobs: set[str] = set()
    for control_dir in control_dirs:
        resolved_control = control_dir.resolve()
        role = control_role_from_name(resolved_control.name)
        require(role not in controls, f"duplicate {role} control directory")
        require(
            resolved_control.name in reports_by_job,
            f"missing report for control Job: {resolved_control.name}",
        )
        observed_role, summary = summarize_control(
            reports_by_job[resolved_control.name],
            resolved_control,
            manifest_path=manifest_path,
            upstream_lock_path=upstream_lock_path,
            registry_resolution_path=registry_resolution_path,
        )
        require(observed_role == role, "control role changed during validation")
        controls[role] = summary
        observed_jobs.add(resolved_control.name)

    require(
        observed_jobs == set(reports_by_job),
        "a control report is not paired with an evidence Job",
    )
    require(set(controls) == set(CONTROL_ROLES), "Oracle/Nop pair is incomplete")
    return {
        "schema_version": 1,
        "benchmark": "Terminal-Bench 2.1",
        "purpose": "terminal system controls; not a model benchmark score",
        "official_task_count": OFFICIAL_TASK_COUNT,
        "source_binding": {
            "dataset_ref": source_truth["dataset_ref"],
            "manifest_sha256": source_truth["manifest_sha256"],
            "upstream_lock_sha256": source_truth["upstream_lock_sha256"],
            "registry_resolution_sha256": source_truth[
                "registry_resolution_sha256"
            ],
            "official_task_set_sha256": source_truth["task_set_sha256"],
        },
        "controls": controls,
    }


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    temporary.replace(path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="append", required=True, type=Path)
    parser.add_argument("--control-dir", action="append", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    summary = build_summary(args.report, args.control_dir)
    write_json(args.output, summary)
    print(f"control summary written: {args.output}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ControlSummaryError, OSError) as error:
        raise SystemExit(f"control summary failed: {error}") from error
