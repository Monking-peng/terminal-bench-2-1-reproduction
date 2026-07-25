#!/usr/bin/env python3
"""Audit Harbor results against the Terminal-Bench 2.1 89-task matrix.

The script is intentionally standard-library only.  It discovers Harbor Job
and Trial ``result.json`` files, groups trials by agent/model/task, derives a
stable attempt ordinal for each task, and reports every missing cell in the
official 89 x N matrix.

An incomplete collection is a valid input and produces a successful report
whose status is explicitly ``incomplete``.  Missing trials are never treated
as zero-reward trials, and demo trials are never presented as a full run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_JOBS_ROOT = PROJECT_ROOT / "runs" / "demo"
DEFAULT_MANIFEST = (
    PROJECT_ROOT
    / "manifests"
    / "terminal-bench-2-1-runtime-tasks.json"
)
DEFAULT_UPSTREAM_LOCK = PROJECT_ROOT / "upstream.lock.json"
DEFAULT_REGISTRY_RESOLUTION = (
    PROJECT_ROOT / "manifests" / "registry-resolution.json"
)
DEFAULT_JSON_REPORT = PROJECT_ROOT / "reports" / "generated" / "full-matrix-status.json"
DEFAULT_MARKDOWN_REPORT = (
    PROJECT_ROOT / "reports" / "generated" / "full-matrix-status.md"
)
OFFICIAL_TASK_COUNT = 89
OFFICIAL_TASK_SOURCE = "terminal-bench-2-1"
MIN_LEADERBOARD_ATTEMPTS = 5
BASELINE_AGENTS = frozenset({"oracle", "nop"})

AGENT_CONFIG_DEFAULTS: dict[str, Any] = {
    "name": None,
    "import_path": None,
    "model_name": None,
    "n_concurrent": None,
    "concurrency_group": None,
    "skills": [],
    "override_timeout_sec": None,
    "override_setup_timeout_sec": None,
    "max_timeout_sec": None,
    "resume_trajectory": False,
    "load_trajectory": None,
    "extra_allowed_hosts": [],
    "kwargs": {},
    "mcp_servers": [],
}

TRIAL_CONFIG_DEFAULTS: dict[str, Any] = {
    "install_only": False,
    "timeout_multiplier": 1.0,
    "agent_timeout_multiplier": None,
    "verifier_timeout_multiplier": None,
    "agent_setup_timeout_multiplier": None,
    "environment_build_timeout_multiplier": None,
    "environment": {},
    "verifier": {},
    "artifacts": [],
    "extra_instruction_paths": [],
}


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def configuration_fingerprint(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def normalized_agent_config(agent: Any) -> dict[str, Any]:
    source = agent if isinstance(agent, dict) else {}
    normalized: dict[str, Any] = {}
    for key, default in AGENT_CONFIG_DEFAULTS.items():
        value = source.get(key, default)
        if value is None and isinstance(default, (list, dict)):
            value = default
        normalized[key] = value
    return normalized


def normalized_evaluation_config(config: Any) -> dict[str, Any]:
    source = config if isinstance(config, dict) else {}
    normalized = {
        key: source.get(key, default)
        for key, default in TRIAL_CONFIG_DEFAULTS.items()
    }
    normalized["agent"] = normalized_agent_config(source.get("agent"))
    return normalized


def relative_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.resolve().as_posix()


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    temporary.replace(path)


def finite_number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    return value


def parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def duration_seconds(started_at: Any, finished_at: Any) -> float | None:
    started = parse_timestamp(started_at)
    finished = parse_timestamp(finished_at)
    if started is None or finished is None:
        return None
    if (started.tzinfo is None) != (finished.tzinfo is None):
        return None
    seconds = (finished - started).total_seconds()
    if seconds < 0:
        return None
    return round(seconds, 6)


def normalize_agent_model(
    config_agent: dict[str, Any],
    agent_info: dict[str, Any],
) -> tuple[str, str | None]:
    agent_name = config_agent.get("name") or agent_info.get("name")
    if not isinstance(agent_name, str) or not agent_name.strip():
        import_path = config_agent.get("import_path")
        agent_name = import_path if isinstance(import_path, str) else "unknown"
    agent_name = agent_name.strip()

    model_name = config_agent.get("model_name")
    if not isinstance(model_name, str) or not model_name.strip():
        model_info = agent_info.get("model_info")
        if isinstance(model_info, dict):
            provider = model_info.get("provider")
            bare_name = model_info.get("name")
            if isinstance(provider, str) and isinstance(bare_name, str):
                model_name = f"{provider}/{bare_name}"
            elif isinstance(bare_name, str):
                model_name = bare_name
            else:
                model_name = None
        else:
            model_name = None
    if isinstance(model_name, str):
        model_name = model_name.strip() or None
    return agent_name, model_name


def system_id(
    agent_name: str,
    model_name: str | None,
    config_fingerprint: str,
) -> str:
    return (
        f"{agent_name}::{model_name or '<no-model>'}::"
        f"{config_fingerprint[:16]}"
    )


def primary_reward(result: dict[str, Any], trial_dir: Path) -> tuple[Any, dict[str, Any]]:
    verifier_result = result.get("verifier_result")
    rewards = verifier_result.get("rewards") if isinstance(verifier_result, dict) else {}
    numeric_rewards: dict[str, int | float] = {}
    if isinstance(rewards, dict):
        for name, value in rewards.items():
            number = finite_number(value)
            if number is not None:
                numeric_rewards[str(name)] = number

    if "reward" in numeric_rewards:
        return numeric_rewards["reward"], numeric_rewards
    if len(numeric_rewards) == 1:
        return next(iter(numeric_rewards.values())), numeric_rewards

    reward_file = trial_dir / "verifier" / "reward.txt"
    try:
        fallback = float(reward_file.read_text(encoding="utf-8").strip())
        if math.isfinite(fallback):
            numeric_rewards.setdefault("reward", fallback)
            return fallback, numeric_rewards
    except (OSError, UnicodeDecodeError, ValueError):
        pass
    return None, numeric_rewards


def reward_evidence(
    result: dict[str, Any],
    trial_dir: Path,
    reward: int | float | None,
) -> dict[str, Any]:
    issues: list[str] = []
    verifier_result = result.get("verifier_result")
    result_rewards = (
        verifier_result.get("rewards")
        if isinstance(verifier_result, dict)
        else None
    )
    if not isinstance(result_rewards, dict) or not any(
        finite_number(value) is not None for value in result_rewards.values()
    ):
        issues.append("result.verifier_result has no numeric reward")

    reward_path = trial_dir / "verifier" / "reward.txt"
    reward_file_value: float | None = None
    try:
        reward_file_value = float(
            reward_path.read_text(encoding="utf-8").strip()
        )
        if not math.isfinite(reward_file_value):
            issues.append("verifier/reward.txt is not finite")
            reward_file_value = None
    except FileNotFoundError:
        issues.append("verifier/reward.txt is missing")
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        issues.append(
            f"verifier/reward.txt is unreadable: {type(exc).__name__}: {exc}"
        )

    numeric_reward = finite_number(reward)
    if numeric_reward is None:
        issues.append("primary reward is not a finite number")
    elif (
        reward_file_value is not None
        and not math.isclose(
            float(numeric_reward),
            reward_file_value,
            rel_tol=0.0,
            abs_tol=1e-12,
        )
    ):
        issues.append(
            "result reward and verifier/reward.txt disagree: "
            f"{numeric_reward!r} != {reward_file_value!r}"
        )

    return {
        "valid": not issues,
        "issues": issues,
        "reward_file_value": reward_file_value,
    }


def exception_summary(value: Any) -> dict[str, Any] | None:
    if value in (None, {}, [], ""):
        return None
    if not isinstance(value, dict):
        text = str(value)
        return {
            "kind": type(value).__name__,
            "message": text[:1000],
        }

    kind = None
    for key in ("exception_type", "type", "name", "exception_name"):
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate:
            kind = candidate
            break
    message = None
    for key in ("exception_message", "message", "detail", "error"):
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate:
            message = candidate
            break
    if kind is None:
        kind = "unknown_exception"
    summary: dict[str, Any] = {"kind": kind}
    if message is not None:
        summary["message"] = message[:1000]
    return summary


def classify_status(
    result: dict[str, Any],
    reward: int | float | None,
    exception: dict[str, Any] | None,
) -> str:
    if exception is not None:
        return "errored"
    if result.get("finished_at"):
        return "completed_scored" if reward is not None else "completed_unscored"
    return "incomplete"


def trial_usage(
    result: dict[str, Any],
    job_result: dict[str, Any],
) -> dict[str, int | float | None]:
    agent_result = result.get("agent_result")
    if not isinstance(agent_result, dict):
        agent_result = {}
    job_stats = job_result.get("stats")
    if not isinstance(job_stats, dict):
        job_stats = {}
    may_use_job_fallback = job_result.get("n_total_trials") == 1

    def metric(name: str) -> int | float | None:
        value = finite_number(agent_result.get(name))
        if value is not None:
            return value
        if may_use_job_fallback:
            return finite_number(job_stats.get(name))
        return None

    input_tokens = metric("n_input_tokens")
    cached_tokens = metric("n_cache_tokens")
    output_tokens = metric("n_output_tokens")
    uncached_tokens: int | float | None = None
    if input_tokens is not None and cached_tokens is not None:
        uncached_tokens = max(0, input_tokens - cached_tokens)
    return {
        "input_tokens": input_tokens,
        "cached_input_tokens": cached_tokens,
        "uncached_input_tokens": uncached_tokens,
        "output_tokens": output_tokens,
        "cost_usd": metric("cost_usd"),
    }


def load_manifest(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    raw = read_json(path)
    if not isinstance(raw, dict):
        raise ValueError("manifest root must be a JSON object")
    raw_tasks = raw.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        raise ValueError("manifest must contain a non-empty 'tasks' list")

    tasks: list[dict[str, Any]] = []
    warnings: list[str] = []
    names_seen: set[str] = set()
    for index, item in enumerate(raw_tasks):
        if not isinstance(item, dict):
            raise ValueError(f"manifest task #{index + 1} is not an object")
        name = item.get("directory_name")
        if not isinstance(name, str) or not name.strip():
            qualified = item.get("task_name")
            if isinstance(qualified, str) and qualified.strip():
                name = qualified.rstrip("/").rsplit("/", 1)[-1]
            else:
                raise ValueError(f"manifest task #{index + 1} has no usable name")
        name = name.strip()
        if name in names_seen:
            raise ValueError(f"manifest contains duplicate task name: {name}")
        names_seen.add(name)
        official_registry_ref = item.get("official_registry_ref")
        if (
            not isinstance(official_registry_ref, str)
            or not official_registry_ref.startswith("sha256:")
            or len(official_registry_ref) != 71
        ):
            warnings.append(
                f"manifest task {name} has no valid sha256 official_registry_ref"
            )
        harbor_task_checksum = item.get("harbor_task_checksum")
        if (
            not isinstance(harbor_task_checksum, str)
            or len(harbor_task_checksum) != 64
            or any(
                character not in "0123456789abcdef"
                for character in harbor_task_checksum.lower()
            )
        ):
            warnings.append(
                f"manifest task {name} has no valid Harbor runtime checksum"
            )
        tasks.append(
            {
                "name": name,
                "qualified_name": item.get("task_name"),
                "difficulty": item.get("difficulty"),
                "category": item.get("category"),
                "official_registry_ref": official_registry_ref,
                "harbor_task_checksum": harbor_task_checksum,
            }
        )

    declared = raw.get("declared_task_count")
    observed = raw.get("observed_task_count")
    if finite_number(declared) is not None and int(declared) != len(tasks):
        warnings.append(
            f"manifest declared_task_count={declared}, but tasks contains {len(tasks)} rows"
        )
    if finite_number(observed) is not None and int(observed) != len(tasks):
        warnings.append(
            f"manifest observed_task_count={observed}, but tasks contains {len(tasks)} rows"
        )
    if len(tasks) != OFFICIAL_TASK_COUNT:
        warnings.append(
            f"Terminal-Bench 2.1 requires {OFFICIAL_TASK_COUNT} tasks; "
            f"this manifest contains {len(tasks)}"
        )
    integrity = raw.get("integrity")
    if isinstance(integrity, dict):
        for key, value in integrity.items():
            if isinstance(value, list) and value:
                warnings.append(f"manifest integrity field {key} is non-empty")
    return raw, tasks, warnings


def task_aliases(tasks: Iterable[dict[str, Any]]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for task in tasks:
        name = task["name"]
        aliases[name] = name
        qualified = task.get("qualified_name")
        if isinstance(qualified, str) and qualified:
            aliases[qualified] = name
            aliases[qualified.rstrip("/").rsplit("/", 1)[-1]] = name
    return aliases


def resolve_task_name(
    result: dict[str, Any],
    aliases: dict[str, str],
) -> tuple[str | None, str | None]:
    candidates: list[str] = []
    task_name = result.get("task_name")
    if isinstance(task_name, str) and task_name:
        candidates.extend([task_name, task_name.rstrip("/").rsplit("/", 1)[-1]])
    task_id = result.get("task_id")
    if isinstance(task_id, dict):
        task_path = task_id.get("path")
        if isinstance(task_path, str) and task_path:
            candidates.append(task_path.rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1])
    config = result.get("config")
    if isinstance(config, dict):
        task = config.get("task")
        if isinstance(task, dict):
            path = task.get("path")
            if isinstance(path, str) and path:
                candidates.append(path.rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1])
            configured_name = task.get("name")
            if isinstance(configured_name, str) and configured_name:
                candidates.extend(
                    [configured_name, configured_name.rstrip("/").rsplit("/", 1)[-1]]
                )
    for candidate in candidates:
        if candidate in aliases:
            return aliases[candidate], task_name if isinstance(task_name, str) else candidate
    return None, task_name if isinstance(task_name, str) else (candidates[0] if candidates else None)


def trial_integrity(
    *,
    result: dict[str, Any],
    trial_dir: Path,
    canonical_task: str | None,
    manifest_task: dict[str, Any] | None,
    evaluation_config: dict[str, Any],
) -> dict[str, Any]:
    issues: list[str] = []
    lock_path = trial_dir / "lock.json"
    lock: dict[str, Any] = {}
    try:
        value = read_json(lock_path)
        if isinstance(value, dict):
            lock = value
        else:
            issues.append("lock.json root is not an object")
    except FileNotFoundError:
        issues.append("lock.json is missing")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        issues.append(f"lock.json is unreadable: {type(exc).__name__}: {exc}")

    if canonical_task is None or manifest_task is None:
        issues.append("trial cannot be mapped to the official 89-task manifest")

    lock_task = lock.get("task")
    if not isinstance(lock_task, dict):
        issues.append("lock.json has no task object")
        lock_task = {}

    lock_task_name = lock_task.get("name")
    if (
        canonical_task is not None
        and lock_task_name != canonical_task
    ):
        issues.append(
            f"lock task name mismatch: expected {canonical_task!r}, "
            f"observed {lock_task_name!r}"
        )

    expected_digest = (
        manifest_task.get("official_registry_ref")
        if isinstance(manifest_task, dict)
        else None
    )
    observed_digest = lock_task.get("digest")
    if expected_digest is not None and observed_digest != expected_digest:
        issues.append(
            f"lock task digest mismatch: expected {expected_digest!r}, "
            f"observed {observed_digest!r}"
        )

    observed_sources = {
        "result.source": result.get("source"),
        "lock.task.source": lock_task.get("source"),
    }
    config = result.get("config")
    config_task = config.get("task") if isinstance(config, dict) else None
    if isinstance(config_task, dict):
        observed_sources["result.config.task.source"] = config_task.get("source")
    for field, observed in observed_sources.items():
        if observed != OFFICIAL_TASK_SOURCE:
            issues.append(
                f"{field} mismatch: expected {OFFICIAL_TASK_SOURCE!r}, "
                f"observed {observed!r}"
            )

    task_checksum = result.get("task_checksum")
    if (
        not isinstance(task_checksum, str)
        or len(task_checksum) != 64
        or any(character not in "0123456789abcdef" for character in task_checksum.lower())
    ):
        issues.append("result.task_checksum is not a 64-character SHA-256 digest")
    expected_task_checksum = (
        manifest_task.get("harbor_task_checksum")
        if isinstance(manifest_task, dict)
        else None
    )
    if (
        isinstance(expected_task_checksum, str)
        and task_checksum != expected_task_checksum
    ):
        issues.append(
            "result.task_checksum mismatch: "
            f"expected {expected_task_checksum!r}, observed {task_checksum!r}"
        )

    lock_agent = lock.get("agent")
    if not isinstance(lock_agent, dict):
        issues.append("lock.json has no agent object")
    elif normalized_agent_config(lock_agent) != evaluation_config["agent"]:
        issues.append("lock agent configuration does not match result configuration")

    return {
        "valid": not issues,
        "issues": issues,
        "expected_task_digest": expected_digest,
        "observed_task_digest": observed_digest,
        "task_checksum": task_checksum,
        "expected_task_checksum": expected_task_checksum,
        "source": result.get("source"),
        "lock_schema_version": lock.get("schema_version"),
    }


def job_lock_integrity(
    job_dir: Path,
    expected_harbor_commit: str | None,
) -> dict[str, Any]:
    issues: list[str] = []
    lock_path = job_dir / "lock.json"
    lock: dict[str, Any] = {}
    try:
        value = read_json(lock_path)
        if isinstance(value, dict):
            lock = value
        else:
            issues.append("job lock.json root is not an object")
    except FileNotFoundError:
        issues.append("job lock.json is missing")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        issues.append(
            f"job lock.json is unreadable: {type(exc).__name__}: {exc}"
        )

    harbor = lock.get("harbor")
    if not isinstance(harbor, dict):
        issues.append("job lock.json has no harbor object")
        harbor = {}
    observed_commit = harbor.get("git_commit_hash")
    if expected_harbor_commit and observed_commit != expected_harbor_commit:
        issues.append(
            f"Harbor commit mismatch: expected {expected_harbor_commit!r}, "
            f"observed {observed_commit!r}"
        )

    retry = lock.get("retry")
    if not isinstance(retry, dict):
        retry = {}
    retry_profile = dict(retry)
    excluded = retry_profile.get("exclude_exceptions")
    if isinstance(excluded, list):
        retry_profile["exclude_exceptions"] = sorted(map(str, excluded))
    run_profile = {
        "n_concurrent_trials": lock.get("n_concurrent_trials"),
        "retry": retry_profile,
    }

    return {
        "valid": not issues,
        "issues": issues,
        "harbor_version": harbor.get("version"),
        "harbor_git_commit": observed_commit,
        "lock_schema_version": lock.get("schema_version"),
        "run_profile": run_profile,
        "run_profile_fingerprint": configuration_fingerprint(run_profile),
    }


def discover_job_dirs(jobs_root: Path, job_prefix: str | None) -> set[Path]:
    job_dirs: set[Path] = set()
    for config_path in jobs_root.rglob("config.json"):
        try:
            config = read_json(config_path)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(config, dict) or not isinstance(config.get("agents"), list):
            continue
        job_dir = config_path.parent
        if job_prefix is None or job_dir.name.startswith(job_prefix):
            job_dirs.add(job_dir)
    return job_dirs


def discover_trials(
    jobs_root: Path,
    job_prefix: str | None,
    aliases: dict[str, str],
    manifest_by_name: dict[str, dict[str, Any]],
    job_dirs: set[Path],
    expected_harbor_commit: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], set[Path]]:
    trials: list[dict[str, Any]] = []
    unreadable_results: list[dict[str, str]] = []
    job_result_cache: dict[Path, dict[str, Any]] = {}
    job_integrity_cache: dict[Path, dict[str, Any]] = {}

    for result_path in sorted(jobs_root.rglob("result.json")):
        if job_prefix is not None:
            possible_job_names = {result_path.parent.name}
            if result_path.parent != jobs_root:
                possible_job_names.add(result_path.parent.parent.name)
            if not any(name.startswith(job_prefix) for name in possible_job_names):
                continue
        try:
            result = read_json(result_path)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            unreadable_results.append(
                {
                    "path": relative_path(result_path, jobs_root),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue
        if not isinstance(result, dict) or not isinstance(result.get("trial_name"), str):
            continue

        trial_dir = result_path.parent
        job_dir = trial_dir.parent
        if job_prefix is not None and not job_dir.name.startswith(job_prefix):
            continue
        job_dirs.add(job_dir)

        config = result.get("config")
        config_agent = config.get("agent") if isinstance(config, dict) else {}
        if not isinstance(config_agent, dict):
            config_agent = {}
        agent_info = result.get("agent_info")
        if not isinstance(agent_info, dict):
            agent_info = {}
        agent_name, model_name = normalize_agent_model(config_agent, agent_info)
        evaluation_config = normalized_evaluation_config(config)

        if job_dir not in job_result_cache:
            try:
                candidate = read_json(job_dir / "result.json")
                job_result_cache[job_dir] = candidate if isinstance(candidate, dict) else {}
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                job_result_cache[job_dir] = {}
        if job_dir not in job_integrity_cache:
            job_integrity_cache[job_dir] = job_lock_integrity(
                job_dir,
                expected_harbor_commit,
            )

        reward, reward_map = primary_reward(result, trial_dir)
        exception = exception_summary(result.get("exception_info"))
        status = classify_status(result, reward, exception)
        reward_provenance = reward_evidence(result, trial_dir, reward)
        canonical_task, raw_task = resolve_task_name(result, aliases)
        manifest_task = (
            manifest_by_name.get(canonical_task)
            if canonical_task is not None
            else None
        )
        task_provenance = trial_integrity(
            result=result,
            trial_dir=trial_dir,
            canonical_task=canonical_task,
            manifest_task=manifest_task,
            evaluation_config=evaluation_config,
        )
        job_provenance = job_integrity_cache[job_dir]
        run_profile = job_provenance["run_profile"]
        evaluation_fingerprint = configuration_fingerprint(
            {
                "trial_evaluation_config": evaluation_config,
                "job_run_profile": run_profile,
            }
        )
        provenance_issues = [
            *task_provenance["issues"],
            *job_provenance["issues"],
        ]
        versions: list[str] = []
        for value in (
            agent_info.get("version"),
            config_agent.get("kwargs", {}).get("version")
            if isinstance(config_agent.get("kwargs"), dict)
            else None,
        ):
            if isinstance(value, str) and value and value not in versions:
                versions.append(value)

        trials.append(
            {
                "trial_id": result.get("id"),
                "trial_name": result.get("trial_name"),
                "job_name": job_dir.name,
                "system_id": system_id(
                    agent_name,
                    model_name,
                    evaluation_fingerprint,
                ),
                "agent_name": agent_name,
                "agent_versions": versions,
                "model_name": model_name,
                "evaluation_config": evaluation_config,
                "job_run_profile": run_profile,
                "configuration_fingerprint": evaluation_fingerprint,
                "task_name": canonical_task,
                "raw_task_name": raw_task,
                "status": status,
                "reward": reward,
                "reward_map": reward_map,
                "reward_evidence": reward_provenance,
                "valid_scored_result": (
                    status == "completed_scored"
                    and reward_provenance["valid"]
                    and not provenance_issues
                ),
                "exception": exception,
                "started_at": result.get("started_at"),
                "finished_at": result.get("finished_at"),
                "duration_seconds": duration_seconds(
                    result.get("started_at"), result.get("finished_at")
                ),
                "usage": trial_usage(result, job_result_cache[job_dir]),
                "provenance": {
                    "valid": not provenance_issues,
                    "issues": provenance_issues,
                    "task": task_provenance,
                    "job": job_provenance,
                },
                "result_path": relative_path(result_path, jobs_root),
                "_sort_timestamp": parse_timestamp(result.get("started_at")),
            }
        )
    return trials, unreadable_results, job_dirs


def stable_trial_sort_key(trial: dict[str, Any]) -> tuple[str, str, str, str]:
    timestamp = trial.get("_sort_timestamp")
    if isinstance(timestamp, datetime):
        if timestamp.tzinfo is None:
            timestamp_text = f"0:{timestamp.isoformat()}"
        else:
            timestamp_text = f"1:{timestamp.astimezone(timezone.utc).isoformat()}"
    else:
        timestamp_text = "2:"
    return (
        timestamp_text,
        str(trial.get("job_name") or ""),
        str(trial.get("trial_name") or ""),
        str(trial.get("result_path") or ""),
    )


def sum_known(values: Iterable[Any]) -> tuple[int | float | None, int]:
    numbers = [
        number
        for value in values
        if (number := finite_number(value)) is not None
    ]
    return (sum(numbers), len(numbers)) if numbers else (None, 0)


def aggregate_trials(trials: list[dict[str, Any]]) -> dict[str, Any]:
    statuses = Counter(str(trial.get("status")) for trial in trials)
    rewards = [
        number
        for trial in trials
        if (number := finite_number(trial.get("reward"))) is not None
    ]
    durations = [
        number
        for trial in trials
        if (number := finite_number(trial.get("duration_seconds"))) is not None
    ]
    exception_kinds = Counter(
        str(exception.get("kind"))
        for trial in trials
        if isinstance((exception := trial.get("exception")), dict)
    )

    usage_summary: dict[str, Any] = {}
    for field in (
        "input_tokens",
        "cached_input_tokens",
        "uncached_input_tokens",
        "output_tokens",
        "cost_usd",
    ):
        total, known_count = sum_known(
            trial.get("usage", {}).get(field)
            if isinstance(trial.get("usage"), dict)
            else None
            for trial in trials
        )
        usage_summary[field] = {
            "total": total,
            "known_trial_count": known_count,
            "missing_trial_count": len(trials) - known_count,
        }

    return {
        "trial_count": len(trials),
        "status_counts": dict(sorted(statuses.items())),
        "scored_trial_count": len(rewards),
        "mean_reward_over_scored_trials": (
            round(statistics.fmean(rewards), 12) if rewards else None
        ),
        "reward_sum_over_scored_trials": sum(rewards) if rewards else None,
        "duration": {
            "known_trial_count": len(durations),
            "total_seconds": sum(durations) if durations else None,
            "mean_seconds": (
                round(statistics.fmean(durations), 6) if durations else None
            ),
            "median_seconds": (
                round(statistics.median(durations), 6) if durations else None
            ),
        },
        "usage": usage_summary,
        "exception_kind_counts": dict(sorted(exception_kinds.items())),
    }


def public_trial(trial: dict[str, Any], attempt_index: int | None = None) -> dict[str, Any]:
    item = {key: value for key, value in trial.items() if not key.startswith("_")}
    if attempt_index is not None:
        item = {
            "attempt": attempt_index,
            "is_expected_attempt": None,
            **item,
        }
    return item


def job_summaries(job_dirs: Iterable[Path], jobs_root: Path) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for job_dir in sorted(job_dirs):
        config: dict[str, Any] = {}
        result: dict[str, Any] = {}
        try:
            value = read_json(job_dir / "config.json")
            if isinstance(value, dict):
                config = value
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
        try:
            value = read_json(job_dir / "result.json")
            if isinstance(value, dict):
                result = value
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
        stats = result.get("stats") if isinstance(result.get("stats"), dict) else {}
        summaries.append(
            {
                "job_name": job_dir.name,
                "path": relative_path(job_dir, jobs_root),
                "started_at": result.get("started_at"),
                "finished_at": result.get("finished_at"),
                "declared_total_trials": result.get("n_total_trials"),
                "result_counts": {
                    key: stats.get(key)
                    for key in (
                        "n_completed_trials",
                        "n_errored_trials",
                        "n_running_trials",
                        "n_pending_trials",
                        "n_cancelled_trials",
                        "n_retries",
                    )
                    if key in stats
                },
                "configured_agents": config.get("agents")
                if isinstance(config.get("agents"), list)
                else [],
                "configured_datasets": config.get("datasets")
                if isinstance(config.get("datasets"), list)
                else [],
            }
        )
    return summaries


def build_system_report(
    configured: dict[str, Any],
    system_trials: list[dict[str, Any]],
    manifest_tasks: list[dict[str, Any]],
    expected_attempts: int,
    manifest_is_official: bool,
) -> dict[str, Any]:
    by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    out_of_manifest: list[dict[str, Any]] = []
    invalid_provenance: list[dict[str, Any]] = []
    for trial in system_trials:
        task_name = trial.get("task_name")
        provenance = trial.get("provenance")
        provenance_valid = (
            isinstance(provenance, dict)
            and provenance.get("valid") is True
        )
        if isinstance(task_name, str) and provenance_valid:
            by_task[task_name].append(trial)
        elif isinstance(task_name, str):
            invalid_provenance.append(trial)
        else:
            out_of_manifest.append(trial)
    for trials in by_task.values():
        trials.sort(key=stable_trial_sort_key)

    task_rows: list[dict[str, Any]] = []
    expected_slot_trials: list[dict[str, Any]] = []
    excess_trials: list[dict[str, Any]] = []
    filled_cells = 0
    task_checksum_mismatches: list[str] = []
    for task in manifest_tasks:
        trials = by_task.get(task["name"], [])
        task_checksums = {
            trial.get("provenance", {}).get("task", {}).get("task_checksum")
            for trial in trials
            if isinstance(trial.get("provenance"), dict)
        }
        task_checksums.discard(None)
        task_checksum_consistent = len(task_checksums) <= 1
        if not task_checksum_consistent:
            task_checksum_mismatches.append(task["name"])
        filled_for_task = min(len(trials), expected_attempts)
        filled_cells += filled_for_task
        expected_slot_trials.extend(trials[:expected_attempts])
        excess_trials.extend(trials[expected_attempts:])
        attempts: list[dict[str, Any]] = []
        for index, trial in enumerate(trials, start=1):
            attempt = public_trial(trial, index)
            attempt["is_expected_attempt"] = index <= expected_attempts
            attempts.append(attempt)
        task_rows.append(
            {
                **task,
                "expected_attempts": expected_attempts,
                "observed_attempts": len(trials),
                "filled_expected_attempts": filled_for_task,
                "missing_attempts": list(
                    range(filled_for_task + 1, expected_attempts + 1)
                ),
                "excess_attempts": max(0, len(trials) - expected_attempts),
                "task_checksum_consistent": task_checksum_consistent,
                "task_checksums_observed": sorted(map(str, task_checksums)),
                "attempts": attempts,
            }
        )

    official_expected_cells = OFFICIAL_TASK_COUNT * expected_attempts
    manifest_expected_cells = len(manifest_tasks) * expected_attempts
    missing_cells = max(0, official_expected_cells - filled_cells)
    tasks_fully_covered = sum(
        1 for row in task_rows if row["filled_expected_attempts"] == expected_attempts
    )
    tasks_partially_covered = sum(
        1 for row in task_rows if 0 < row["filled_expected_attempts"] < expected_attempts
    )
    tasks_not_covered = sum(
        1 for row in task_rows if row["filled_expected_attempts"] == 0
    )

    matrix_shape_complete = (
        manifest_is_official
        and filled_cells == official_expected_cells
    )
    expected_status_counts = Counter(
        str(trial.get("status")) for trial in expected_slot_trials
    )
    expected_slots_terminal = (
        matrix_shape_complete
        and expected_status_counts.get("incomplete", 0) == 0
    )
    expected_slots_valid_scored = (
        matrix_shape_complete
        and len(expected_slot_trials) == official_expected_cells
        and all(
            trial.get("valid_scored_result") is True
            for trial in expected_slot_trials
        )
    )

    versions = sorted(
        {
            version
            for trial in system_trials
            for version in trial.get("agent_versions", [])
            if isinstance(version, str)
        }
    )
    evaluation_config = configured.get("evaluation_config")
    if not isinstance(evaluation_config, dict):
        evaluation_config = {}
    configured_kwargs = evaluation_config.get("agent", {}).get("kwargs")
    if not isinstance(configured_kwargs, dict):
        configured_kwargs = {}
    declared_version = configured_kwargs.get("version")
    version_consistent = len(versions) <= 1 and (
        not isinstance(declared_version, str)
        or not versions
        or versions == [declared_version]
    )
    trial_ids = [
        str(trial.get("trial_id"))
        for trial in system_trials
        if trial.get("trial_id")
    ]
    duplicate_trial_ids = sorted(
        trial_id
        for trial_id, count in Counter(trial_ids).items()
        if count > 1
    )
    configuration_consistent = (
        version_consistent
        and not duplicate_trial_ids
        and len(
            {
                str(trial.get("configuration_fingerprint"))
                for trial in system_trials
            }
        )
        <= 1
    )
    matrix_complete = (
        matrix_shape_complete
        and expected_slots_terminal
        and expected_slots_valid_scored
        and not task_checksum_mismatches
        and configuration_consistent
    )

    if not matrix_shape_complete:
        status = "incomplete"
    elif not matrix_complete:
        status = "invalid_complete_shape"
    elif out_of_manifest or invalid_provenance or excess_trials:
        status = "complete_with_anomalies"
    else:
        status = "complete"

    agent_name = configured["agent_name"]
    model_name = configured["model_name"]
    is_baseline = agent_name.lower() in BASELINE_AGENTS
    if agent_name.lower() == "oracle":
        run_role = "oracle-health-check"
    elif agent_name.lower() == "nop":
        run_role = "nop-negative-control"
    elif expected_attempts >= MIN_LEADERBOARD_ATTEMPTS:
        run_role = "local-agent-evaluation"
    else:
        run_role = "partial-agent-evaluation"
    qualifies_as_full_agent_benchmark = (
        matrix_complete
        and not is_baseline
        and model_name is not None
        and expected_attempts >= MIN_LEADERBOARD_ATTEMPTS
    )
    expected_stats = aggregate_trials(expected_slot_trials)
    benchmark_score = (
        expected_stats["mean_reward_over_scored_trials"]
        if qualifies_as_full_agent_benchmark
        else None
    )
    return {
        "system_id": system_id(
            agent_name,
            model_name,
            configured["configuration_fingerprint"],
        ),
        "agent": {
            "name": agent_name,
            "versions_observed": versions,
            "declared_version": declared_version,
        },
        "model": model_name,
        "run_role": run_role,
        "configuration_fingerprint": configured["configuration_fingerprint"],
        "evaluation_config": evaluation_config,
        "job_run_profile": configured.get("job_run_profile", {}),
        "configuration_consistent": configuration_consistent,
        "duplicate_trial_ids": duplicate_trial_ids,
        "configured_jobs": sorted(configured.get("configured_jobs", set())),
        "observed_jobs": sorted(
            {
                str(trial.get("job_name"))
                for trial in system_trials
                if trial.get("job_name")
            }
        ),
        "status": status,
        "matrix": {
            "official_task_count": OFFICIAL_TASK_COUNT,
            "manifest_task_count": len(manifest_tasks),
            "expected_attempts_per_task": expected_attempts,
            "official_expected_cells": official_expected_cells,
            "manifest_expected_cells": manifest_expected_cells,
            "filled_expected_cells": filled_cells,
            "missing_cells": missing_cells,
            "coverage_percent": round(
                100.0 * filled_cells / official_expected_cells, 6
            ),
            "tasks_fully_covered": tasks_fully_covered,
            "tasks_partially_covered": tasks_partially_covered,
            "tasks_not_covered": tasks_not_covered,
            "unresolved_manifest_task_slots": max(
                0, OFFICIAL_TASK_COUNT - len(manifest_tasks)
            )
            * expected_attempts,
            "matrix_shape_complete": matrix_shape_complete,
            "matrix_complete": matrix_complete,
            "expected_slots_terminal": expected_slots_terminal,
            "expected_slots_valid_scored": expected_slots_valid_scored,
            "task_checksum_mismatches": task_checksum_mismatches,
            "excess_trial_count": len(excess_trials),
            "out_of_manifest_trial_count": len(out_of_manifest),
            "invalid_provenance_trial_count": len(invalid_provenance),
        },
        "benchmark_score": {
            "mean_reward": benchmark_score,
            "available": benchmark_score is not None,
            "reason_if_unavailable": (
                None
                if benchmark_score is not None
                else (
                    "A benchmark score is withheld for Oracle/Nop controls, "
                    "for fewer than five attempts per task, or until all "
                    "official task digests and scored results pass strict "
                    "integrity checks."
                )
            ),
        },
        "reproduction": {
            "qualifies_as_full_agent_benchmark": (
                qualifies_as_full_agent_benchmark
            ),
            "official_leaderboard_reproduction_complete": False,
            "official_leaderboard_reason": (
                "Local evidence is not automatically equivalent to an official "
                "public Harbor Hub submission reviewed by benchmark maintainers."
            ),
        },
        "control_metrics": {
            "is_baseline": is_baseline,
            "completed_trial_count": expected_stats["status_counts"].get(
                "completed_scored",
                0,
            ),
            "reward_mean_descriptive_only": expected_stats[
                "mean_reward_over_scored_trials"
            ],
        },
        "expected_slot_statistics": expected_stats,
        "all_observed_official_trial_statistics": aggregate_trials(
            [trial for trials in by_task.values() for trial in trials]
        ),
        "out_of_manifest_trials": [
            public_trial(trial) for trial in sorted(out_of_manifest, key=stable_trial_sort_key)
        ],
        "invalid_provenance_trials": [
            public_trial(trial)
            for trial in sorted(
                invalid_provenance,
                key=stable_trial_sort_key,
            )
        ],
        "tasks": task_rows,
    }


def build_report(
    jobs_root: Path,
    manifest_path: Path,
    upstream_lock_path: Path,
    registry_resolution_path: Path,
    expected_attempts: int,
    job_prefix: str | None,
) -> dict[str, Any]:
    manifest_raw, manifest_tasks, manifest_warnings = load_manifest(manifest_path)
    upstream_lock = read_json(upstream_lock_path)
    registry_resolution = read_json(registry_resolution_path)
    if not isinstance(upstream_lock, dict):
        raise ValueError("upstream lock root must be a JSON object")
    if not isinstance(registry_resolution, dict):
        raise ValueError("registry resolution root must be a JSON object")

    harbor_lock = upstream_lock.get("harbor")
    benchmark_lock = upstream_lock.get("terminal_bench_2_1")
    if not isinstance(harbor_lock, dict):
        raise ValueError("upstream lock has no harbor object")
    if not isinstance(benchmark_lock, dict):
        raise ValueError("upstream lock has no terminal_bench_2_1 object")
    expected_harbor_commit = harbor_lock.get("commit")
    expected_dataset_ref = benchmark_lock.get("harbor_dataset_ref")
    global_integrity_warnings = list(manifest_warnings)
    expected_registry_sha256 = benchmark_lock.get(
        "registry_resolution_sha256"
    )
    expected_manifest_sha256 = benchmark_lock.get(
        "runtime_task_manifest_sha256"
    )
    actual_registry_sha256 = sha256_file(registry_resolution_path)
    actual_manifest_sha256 = sha256_file(manifest_path)
    if actual_registry_sha256 != expected_registry_sha256:
        global_integrity_warnings.append(
            "registry-resolution SHA-256 mismatch: "
            f"expected {expected_registry_sha256!r}, "
            f"observed {actual_registry_sha256!r}"
        )
    if actual_manifest_sha256 != expected_manifest_sha256:
        global_integrity_warnings.append(
            "runtime task manifest SHA-256 mismatch: "
            f"expected {expected_manifest_sha256!r}, "
            f"observed {actual_manifest_sha256!r}"
        )
    for label, observed in (
        ("manifest dataset_ref", manifest_raw.get("dataset_ref")),
        ("registry-resolution dataset_ref", registry_resolution.get("dataset_ref")),
    ):
        if observed != expected_dataset_ref:
            global_integrity_warnings.append(
                f"{label} mismatch: expected {expected_dataset_ref!r}, "
                f"observed {observed!r}"
            )
    if registry_resolution.get("task_count") != OFFICIAL_TASK_COUNT:
        global_integrity_warnings.append(
            "registry-resolution task_count is not 89"
        )
    registry_refs = {
        item.get("name"): item.get("ref")
        for item in registry_resolution.get("tasks", [])
        if isinstance(item, dict)
    }
    for task in manifest_tasks:
        observed_ref = registry_refs.get(task["name"])
        if observed_ref != task.get("official_registry_ref"):
            global_integrity_warnings.append(
                f"registry ref mismatch for {task['name']}: "
                f"{observed_ref!r} != {task.get('official_registry_ref')!r}"
            )

    aliases = task_aliases(manifest_tasks)
    manifest_by_name = {
        task["name"]: task
        for task in manifest_tasks
    }
    job_dirs = discover_job_dirs(jobs_root, job_prefix)
    trials, unreadable_results, job_dirs = discover_trials(
        jobs_root,
        job_prefix,
        aliases,
        manifest_by_name,
        job_dirs,
        expected_harbor_commit
        if isinstance(expected_harbor_commit, str)
        else None,
    )

    configured: dict[str, dict[str, Any]] = {}
    for trial in trials:
        key = trial["system_id"]
        entry = configured.setdefault(
            key,
            {
                "agent_name": trial["agent_name"],
                "model_name": trial["model_name"],
                "configuration_fingerprint": trial[
                    "configuration_fingerprint"
                ],
                "evaluation_config": trial["evaluation_config"],
                "job_run_profile": trial["job_run_profile"],
                "configured_jobs": set(),
            },
        )
        entry["configured_jobs"].add(trial["job_name"])

    trials_by_system: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trial in trials:
        trials_by_system[trial["system_id"]].append(trial)

    manifest_is_official = (
        len(manifest_tasks) == OFFICIAL_TASK_COUNT
        and not global_integrity_warnings
    )
    systems = [
        build_system_report(
            configured[key],
            trials_by_system.get(key, []),
            manifest_tasks,
            expected_attempts,
            manifest_is_official,
        )
        for key in sorted(configured)
    ]
    complete_statuses = {"complete", "complete_with_anomalies"}
    complete_matrix_count = sum(
        1 for system in systems if system["matrix"]["matrix_complete"]
    )
    if (
        systems
        and all(system["status"] == "complete" for system in systems)
        and not unreadable_results
        and manifest_is_official
    ):
        report_status = "complete"
    elif (
        systems
        and all(system["status"] in complete_statuses for system in systems)
        and not unreadable_results
        and manifest_is_official
    ):
        report_status = "complete_with_anomalies"
    else:
        report_status = "incomplete"

    duplicate_trial_ids = sorted(
        trial_id
        for trial_id, count in Counter(
            str(trial.get("trial_id"))
            for trial in trials
            if trial.get("trial_id")
        ).items()
        if count > 1
    )
    if duplicate_trial_ids:
        report_status = "incomplete"
    full_agent_systems = [
        system
        for system in systems
        if system.get("reproduction", {}).get(
            "qualifies_as_full_agent_benchmark"
        )
    ]
    is_full_benchmark_reproduction = (
        bool(full_agent_systems)
        and manifest_is_official
        and not unreadable_results
        and not duplicate_trial_ids
    )
    all_stats = aggregate_trials(trials)
    return {
        "schema_version": 2,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scope": {
            "benchmark": "Terminal-Bench 2.1",
            "jobs_root": relative_path(jobs_root, PROJECT_ROOT),
            "manifest": relative_path(manifest_path, PROJECT_ROOT),
            "manifest_sha256": sha256_file(manifest_path),
            "upstream_lock": relative_path(
                upstream_lock_path,
                PROJECT_ROOT,
            ),
            "upstream_lock_sha256": sha256_file(upstream_lock_path),
            "registry_resolution": relative_path(
                registry_resolution_path,
                PROJECT_ROOT,
            ),
            "registry_resolution_sha256": sha256_file(
                registry_resolution_path
            ),
            "job_prefix": job_prefix,
            "expected_attempts_per_task": expected_attempts,
            "official_task_count": OFFICIAL_TASK_COUNT,
            "official_expected_cells_per_system": (
                OFFICIAL_TASK_COUNT * expected_attempts
            ),
            "attempt_assignment": (
                "Harbor trial names do not encode an attempt number. For each "
                "exact evaluation-configuration fingerprint and task, attempts "
                "are assigned 1..N by started_at, then job/trial/path as "
                "deterministic tie-breakers."
            ),
            "score_policy": (
                "Missing trials and missing rewards are not converted to zero. "
                "Oracle/Nop never receive benchmark scores. A model benchmark "
                "mean is emitted only for at least five attempts per task and "
                "a complete matrix whose official task digests, Harbor commit, "
                "reward evidence, exceptions, and configuration identity all "
                "pass strict checks."
            ),
        },
        "status": report_status,
        "is_full_benchmark_reproduction": is_full_benchmark_reproduction,
        "is_official_leaderboard_reproduction": False,
        "official_leaderboard_reproduction_reason": (
            "This local audit does not certify a public Harbor Hub submission "
            "or maintainer trajectory review."
        ),
        "summary": {
            "system_count": len(systems),
            "complete_matrix_count": complete_matrix_count,
            "has_any_complete_matrix": complete_matrix_count > 0,
            "full_agent_benchmark_count": len(full_agent_systems),
            "observed_job_count": len(job_dirs),
            "observed_trial_count": len(trials),
            "unreadable_result_count": len(unreadable_results),
            **all_stats,
        },
        "integrity": {
            "manifest_format": manifest_raw.get("format"),
            "manifest_dataset": manifest_raw.get("dataset"),
            "manifest_dataset_ref": manifest_raw.get("dataset_ref"),
            "manifest_is_official_89_task_shape": manifest_is_official,
            "expected_dataset_ref": expected_dataset_ref,
            "expected_harbor_commit": expected_harbor_commit,
            "warnings": global_integrity_warnings,
            "unreadable_result_files": unreadable_results,
            "duplicate_trial_ids": duplicate_trial_ids,
        },
        "jobs": job_summaries(job_dirs, jobs_root),
        "systems": systems,
    }


def md_escape(value: Any) -> str:
    if value is None:
        return "—"
    return str(value).replace("|", r"\|").replace("\n", " ")


def fmt_number(value: Any, digits: int = 2) -> str:
    number = finite_number(value)
    if number is None:
        return "—"
    if float(number).is_integer():
        return f"{int(number):,}"
    return f"{float(number):,.{digits}f}"


def fmt_duration(seconds: Any) -> str:
    number = finite_number(seconds)
    if number is None:
        return "—"
    total = float(number)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours >= 1:
        return f"{int(hours)}h {int(minutes)}m {secs:.1f}s"
    if minutes >= 1:
        return f"{int(minutes)}m {secs:.1f}s"
    return f"{secs:.1f}s"


def render_markdown(report: dict[str, Any]) -> str:
    status = str(report.get("status", "incomplete"))
    summary = report.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    scope = report.get("scope")
    if not isinstance(scope, dict):
        scope = {}
    integrity = report.get("integrity")
    if not isinstance(integrity, dict):
        integrity = {}
    systems = report.get("systems")
    if not isinstance(systems, list):
        systems = []

    full_reproduction = report.get("is_full_benchmark_reproduction") is True
    if status == "complete" and full_reproduction:
        verdict = (
            "COMPLETE：至少一个真实模型系统通过严格的本地 89×5 "
            "完整性审计。"
        )
    elif status == "complete":
        verdict = (
            "COMPLETE MATRIX：扫描矩阵完整，但它可能只是 Oracle/Nop "
            "健康检查，不等于模型 benchmark 复现。"
        )
    elif status == "complete_with_anomalies":
        verdict = (
            "COMPLETE WITH ANOMALIES：严格矩阵齐全，但另有额外或被拒绝的证据。"
        )
    else:
        verdict = "INCOMPLETE：当前证据不得作为 89 题全量榜单结果。"

    lines = [
        "# Terminal-Bench 2.1 全量矩阵审计",
        "",
        f"> **结论：{verdict}**",
        "",
        f"- 生成时间（UTC）：`{md_escape(report.get('generated_at'))}`",
        f"- 扫描根目录：`{md_escape(scope.get('jobs_root'))}`",
        f"- Job 前缀过滤：`{md_escape(scope.get('job_prefix'))}`",
        f"- 官方分母：`{scope.get('official_task_count', OFFICIAL_TASK_COUNT)} 题 × "
        f"{scope.get('expected_attempts_per_task')} 次 = "
        f"{scope.get('official_expected_cells_per_system')} cells / Agent+模型`",
        f"- 发现：`{summary.get('observed_job_count', 0)}` Jobs，"
        f"`{summary.get('observed_trial_count', 0)}` Trials，"
        f"`{summary.get('system_count', 0)}` 个 Agent+模型系统",
        f"- 完整矩阵：`{summary.get('complete_matrix_count', 0)}`",
        f"- 本地完整 Agent benchmark：`{str(full_reproduction).lower()}`",
        "- 官方排行榜等价复现：`false`（未认证 Harbor Hub 公开提交与维护者轨迹审查）",
        "",
        "缺失 Trial 不按 0 分处理。只有非 Oracle/Nop 的真实模型、每题至少 5 次、"
        "官方 task digest、Harbor commit、配置指纹、异常状态和 reward.txt "
        "全部通过，脚本才会给出 benchmark score。",
        "",
        "## 系统矩阵",
        "",
        "| Agent | 模型 | 角色 | 状态 | 已填/应有 | 覆盖率 | 完整/部分/未覆盖题 | "
        "异常 | 已评分描述均值 | 耗时（已知） | Tokens in/out | Cost |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for system in systems:
        matrix = system.get("matrix", {})
        stats = system.get("expected_slot_statistics", {})
        usage = stats.get("usage", {}) if isinstance(stats, dict) else {}
        duration = stats.get("duration", {}) if isinstance(stats, dict) else {}
        input_usage = usage.get("input_tokens", {}) if isinstance(usage, dict) else {}
        output_usage = usage.get("output_tokens", {}) if isinstance(usage, dict) else {}
        cost_usage = usage.get("cost_usd", {}) if isinstance(usage, dict) else {}
        anomaly_count = (
            stats.get("status_counts", {}).get("errored", 0)
            + stats.get("status_counts", {}).get("completed_unscored", 0)
            + stats.get("status_counts", {}).get("incomplete", 0)
            + matrix.get("invalid_provenance_trial_count", 0)
            + matrix.get("out_of_manifest_trial_count", 0)
        )
        lines.append(
            "| "
            + " | ".join(
                [
                    md_escape(system.get("agent", {}).get("name")),
                    md_escape(system.get("model")),
                    md_escape(system.get("run_role")),
                    md_escape(system.get("status")),
                    f"{matrix.get('filled_expected_cells', 0)}/"
                    f"{matrix.get('official_expected_cells', 0)}",
                    f"{matrix.get('coverage_percent', 0):.3f}%",
                    f"{matrix.get('tasks_fully_covered', 0)}/"
                    f"{matrix.get('tasks_partially_covered', 0)}/"
                    f"{matrix.get('tasks_not_covered', 0)}",
                    str(anomaly_count),
                    fmt_number(stats.get("mean_reward_over_scored_trials"), 6),
                    fmt_duration(duration.get("total_seconds")),
                    f"{fmt_number(input_usage.get('total'))}/"
                    f"{fmt_number(output_usage.get('total'))}",
                    (
                        f"${fmt_number(cost_usage.get('total'), 6)}"
                        if finite_number(cost_usage.get("total")) is not None
                        else "—"
                    ),
                ]
            )
            + " |"
        )
    if not systems:
        lines.append(
            "| — | — | — | incomplete | 0/— | 0% | 0/0/89 | "
            "0 | — | — | — | — |"
        )

    lines.extend(
        [
            "",
            "## 缺口明细",
            "",
            "Attempt 编号不是从随机 Trial 名猜测的；同一完整配置指纹+题目内按开始时间排序，"
            "再用 Job/Trial/路径稳定打破并列，依次编号 1…N。第 N+1 次起标为 excess。",
            "",
        ]
    )
    for system in systems:
        agent = system.get("agent", {}).get("name")
        model = system.get("model") or "无模型"
        matrix = system.get("matrix", {})
        lines.extend(
            [
                f"### `{md_escape(agent)}` / `{md_escape(model)}`",
                "",
                f"- 角色：`{md_escape(system.get('run_role'))}`；配置指纹："
                f"`{md_escape(system.get('configuration_fingerprint'))}`。",
                f"- 缺少 `{matrix.get('missing_cells', 0)}` / "
                f"`{matrix.get('official_expected_cells', 0)}` 个预期格。",
                f"- 额外重跑 `{matrix.get('excess_trial_count', 0)}` 条；"
                f"清单外/无法归题 `{matrix.get('out_of_manifest_trial_count', 0)}` 条；"
                f"provenance 拒绝 `{matrix.get('invalid_provenance_trial_count', 0)}` 条。",
                f"- 形状完整：`{matrix.get('matrix_shape_complete')}`；"
                f"严格完整：`{matrix.get('matrix_complete')}`；"
                f"所有预期格有效评分：`{matrix.get('expected_slots_valid_scored')}`。",
            ]
        )
        task_rows = system.get("tasks")
        if not isinstance(task_rows, list):
            task_rows = []
        partial = [
            row
            for row in task_rows
            if 0 < row.get("filled_expected_attempts", 0)
            < row.get("expected_attempts", 0)
        ]
        missing_all = [
            row.get("name")
            for row in task_rows
            if row.get("filled_expected_attempts", 0) == 0
        ]
        if partial:
            lines.extend(
                [
                    "",
                    "| 部分覆盖题 | 已有 attempts | 缺少 attempts |",
                    "|---|---:|---|",
                ]
            )
            for row in partial:
                present = [
                    attempt.get("attempt")
                    for attempt in row.get("attempts", [])
                    if attempt.get("is_expected_attempt")
                ]
                lines.append(
                    f"| `{md_escape(row.get('name'))}` | "
                    f"{', '.join(map(str, present)) or '—'} | "
                    f"{', '.join(map(str, row.get('missing_attempts', []))) or '—'} |"
                )
        if missing_all:
            lines.extend(
                [
                    "",
                    f"- 完全未覆盖题（{len(missing_all)}）："
                    + "、".join(f"`{md_escape(name)}`" for name in missing_all),
                ]
            )
        if matrix.get("missing_cells", 0) == 0:
            lines.append("- 无矩阵缺口。")
        lines.append("")

    lines.extend(["## 数据完整性", ""])
    warnings = integrity.get("warnings")
    if isinstance(warnings, list) and warnings:
        for warning in warnings:
            lines.append(f"- 警告：{md_escape(warning)}")
    else:
        lines.append(
            "- Manifest、registry resolution 与 upstream lock 的 "
            "dataset ref 一致。"
        )
    unreadable = integrity.get("unreadable_result_files")
    if isinstance(unreadable, list) and unreadable:
        for item in unreadable:
            lines.append(
                f"- 无法读取：`{md_escape(item.get('path'))}` — "
                f"{md_escape(item.get('error'))}"
            )
    else:
        lines.append("- 未发现不可解析的 Trial result.json。")
    duplicates = integrity.get("duplicate_trial_ids")
    if isinstance(duplicates, list) and duplicates:
        lines.append(
            "- 重复 Trial ID：" + "、".join(f"`{md_escape(item)}`" for item in duplicates)
        )
    else:
        lines.append("- 未发现重复 Trial ID。")

    lines.extend(
        [
            "",
            "## 解释边界",
            "",
            "- 本报告按完整评测配置 SHA256 指纹分组；不同版本、reasoning、工具、环境、超时、并发或 retry 不会拼接。",
            "- 每个 Trial 的 lock.task.digest 必须匹配官方逐题 registry ref，Job Harbor commit 也必须匹配版本锁。",
            "- Oracle 与 Nop 只输出健康检查/负对照指标，永不输出 benchmark score。",
            "- `mean_reward_over_scored_trials` 只是已评分样本的描述统计，矩阵未齐时不能当榜单分数。",
            "- 本地 89×5 完整 Agent 结果仍不自动等价于官方公开提交和维护者轨迹审查。",
            "- token/cost 只汇总结果文件中实际存在的值；缺失值不按 0 假装已知。",
            "- 每个 Trial 的 reward、异常、耗时、token/cost 和证据路径均保存在配套 JSON 的 "
            "`systems[].tasks[].attempts[]`。",
            "",
            "_本文件由 `tools/build_full_matrix_report.py` 生成，请勿手工维护数值。_",
            "",
        ]
    )
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Scan Harbor Job/Trial results and audit each agent/model against "
            "the Terminal-Bench 2.1 89-task attempt matrix."
        )
    )
    parser.add_argument(
        "--jobs-root",
        type=Path,
        default=DEFAULT_JOBS_ROOT,
        help=f"Harbor jobs/runs root (default: {DEFAULT_JOBS_ROOT})",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help=f"Official task manifest (default: {DEFAULT_MANIFEST})",
    )
    parser.add_argument(
        "--upstream-lock",
        type=Path,
        default=DEFAULT_UPSTREAM_LOCK,
        help=f"Pinned upstream lock (default: {DEFAULT_UPSTREAM_LOCK})",
    )
    parser.add_argument(
        "--registry-resolution",
        type=Path,
        default=DEFAULT_REGISTRY_RESOLUTION,
        help=(
            "Pinned Harbor registry resolution "
            f"(default: {DEFAULT_REGISTRY_RESOLUTION})"
        ),
    )
    parser.add_argument(
        "--json-report",
        type=Path,
        default=DEFAULT_JSON_REPORT,
        help=f"JSON output (default: {DEFAULT_JSON_REPORT})",
    )
    parser.add_argument(
        "--markdown-report",
        type=Path,
        default=DEFAULT_MARKDOWN_REPORT,
        help=f"Chinese Markdown output (default: {DEFAULT_MARKDOWN_REPORT})",
    )
    parser.add_argument(
        "--expected-attempts",
        type=int,
        default=5,
        help="Expected attempts for every official task (default: 5)",
    )
    parser.add_argument(
        "--job-prefix",
        default=None,
        help="Only include Harbor job directory names beginning with this prefix",
    )
    args = parser.parse_args()
    if args.expected_attempts < 1:
        parser.error("--expected-attempts must be at least 1")
    if args.job_prefix == "":
        args.job_prefix = None
    return args


def main() -> int:
    args = parse_args()
    jobs_root = args.jobs_root.resolve()
    manifest = args.manifest.resolve()
    upstream_lock = args.upstream_lock.resolve()
    registry_resolution = args.registry_resolution.resolve()
    if not jobs_root.is_dir():
        print(f"error: jobs root is not a directory: {jobs_root}", file=sys.stderr)
        return 2
    if not manifest.is_file():
        print(f"error: manifest does not exist: {manifest}", file=sys.stderr)
        return 2
    if not upstream_lock.is_file():
        print(
            f"error: upstream lock does not exist: {upstream_lock}",
            file=sys.stderr,
        )
        return 2
    if not registry_resolution.is_file():
        print(
            "error: registry resolution does not exist: "
            f"{registry_resolution}",
            file=sys.stderr,
        )
        return 2
    try:
        report = build_report(
            jobs_root=jobs_root,
            manifest_path=manifest,
            upstream_lock_path=upstream_lock,
            registry_resolution_path=registry_resolution,
            expected_attempts=args.expected_attempts,
            job_prefix=args.job_prefix,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    json_report = args.json_report.resolve()
    markdown_report = args.markdown_report.resolve()
    write_text(
        json_report,
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
    )
    write_text(markdown_report, render_markdown(report))
    print(
        f"status={report['status']} "
        f"systems={report['summary']['system_count']} "
        f"trials={report['summary']['observed_trial_count']} "
        f"complete_matrices={report['summary']['complete_matrix_count']}"
    )
    print(f"json={json_report}")
    print(f"markdown={markdown_report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
