#!/usr/bin/env python3
"""Build a source-bound attestation for isolated Oracle remediation reruns.

The remediation record is deliberately separate from the 89-task Oracle/Nop
control summary. A successful targeted rerun never replaces or edits the
primary control result that motivated it.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import re
from pathlib import Path, PurePosixPath
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = (
    PROJECT_ROOT
    / "evidence"
    / "public"
    / "controls"
    / "control-remediation-attestation.json"
)
PURPOSE = (
    "bind isolated remediation reruns to preserved primary control anomalies"
)


def load_control_summary_module() -> Any:
    path = PROJECT_ROOT / "tools" / "build_control_summary.py"
    spec = importlib.util.spec_from_file_location(
        "_tb21_control_summary_for_remediation",
        path,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load strict control validator: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CONTROL = load_control_summary_module()


class RemediationAttestationError(ValueError):
    """Raised when a remediation claim is not supported by sealed evidence."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RemediationAttestationError(message)


def read_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RemediationAttestationError(f"invalid {label}: {path}") from error
    require(isinstance(value, dict), f"{label} is not a JSON object")
    return value


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256_text(payload)


def configuration_fingerprint(
    evaluation_config: dict[str, Any],
    job_run_profile: dict[str, Any],
) -> str:
    """Match build_full_matrix_report's composite configuration identity."""

    return canonical_sha256(
        {
            "trial_evaluation_config": evaluation_config,
            "job_run_profile": job_run_profile,
        }
    )


def finite_number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    return value


def safe_exception_message_sha256(exception_info: Any) -> str | None:
    if exception_info in (None, {}, [], ""):
        return None
    if isinstance(exception_info, dict):
        for key in ("exception_message", "message", "detail", "error"):
            value = exception_info.get(key)
            if isinstance(value, str) and value:
                return sha256_text(value)
    return canonical_sha256(exception_info)


def classify_exception(kind: str) -> str:
    if kind == "VerifierTimeoutError":
        return "verifier-timeout"
    if kind in {"RuntimeError", "EnvironmentStartError"}:
        return "environment-startup"
    return "other"


def changed_paths(left: Any, right: Any, prefix: str = "") -> list[str]:
    """Return deterministic leaf paths whose JSON-compatible values differ."""

    if type(left) is not type(right):
        return [prefix or "$"]
    if isinstance(left, dict):
        paths: list[str] = []
        keys = sorted(set(left) | set(right))
        for key in keys:
            child = f"{prefix}.{key}" if prefix else str(key)
            if key not in left or key not in right:
                paths.append(child)
            else:
                paths.extend(changed_paths(left[key], right[key], child))
        return paths
    if isinstance(left, list):
        paths = []
        for index in range(max(len(left), len(right))):
            child = f"{prefix}[{index}]"
            if index >= len(left) or index >= len(right):
                paths.append(child)
            else:
                paths.extend(
                    changed_paths(left[index], right[index], child)
                )
        return paths
    return [] if left == right else [prefix or "$"]


def source_hashes(
    *,
    normalized_result_path: str,
    inventory: dict[str, Path],
    include_reward: bool,
) -> dict[str, str]:
    trial_dir = PurePosixPath(normalized_result_path).parent.as_posix()
    names = ["lock.json", "result.json"]
    if include_reward:
        names.append("verifier/reward.txt")
    hashes: dict[str, str] = {}
    for name in names:
        relative = f"{trial_dir}/{name}"
        require(
            relative in inventory,
            f"sealed remediation evidence is missing {relative}",
        )
        hashes[name] = sha256_file(inventory[relative])
    return hashes


def validate_report_source(
    report: dict[str, Any],
    source_truth: dict[str, Any],
) -> None:
    require(
        type(report.get("schema_version")) is int
        and report["schema_version"] == 2,
        "strict report must use integer schema version 2",
    )
    scope = report.get("scope")
    require(isinstance(scope, dict), "strict report has no scope")
    require(
        scope.get("official_task_count") == 89
        and scope.get("official_expected_cells_per_system") == 89
        and scope.get("expected_attempts_per_task") == 1,
        "strict report has the wrong official scope",
    )
    for field in (
        "manifest_sha256",
        "upstream_lock_sha256",
        "registry_resolution_sha256",
    ):
        require(
            scope.get(field) == source_truth[field],
            f"strict report {field} differs from locked source",
        )
    integrity = report.get("integrity")
    require(
        isinstance(integrity, dict)
        and integrity.get("manifest_is_official_89_task_shape") is True
        and integrity.get("manifest_dataset_ref")
        == source_truth["dataset_ref"]
        and integrity.get("expected_dataset_ref")
        == source_truth["dataset_ref"]
        and integrity.get("expected_harbor_commit")
        == source_truth["harbor_commit"]
        and integrity.get("warnings") == []
        and integrity.get("unreadable_result_files") == []
        and integrity.get("duplicate_trial_ids") == [],
        "strict report source integrity is not clean",
    )


def report_system(report: dict[str, Any]) -> dict[str, Any]:
    systems = report.get("systems")
    require(
        isinstance(systems, list) and len(systems) == 1,
        "strict report must contain one system",
    )
    system = systems[0]
    require(isinstance(system, dict), "strict report system is invalid")
    agent = system.get("agent")
    require(
        isinstance(agent, dict)
        and agent.get("name") == "oracle"
        and system.get("configuration_consistent") is True
        and system.get("duplicate_trial_ids") == []
        and system.get("out_of_manifest_trials") == []
        and system.get("invalid_provenance_trials") == [],
        "remediation report is not a clean Oracle system",
    )
    return system


def report_attempt_map(
    system: dict[str, Any],
    source_truth: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    rows = system.get("tasks")
    official = source_truth["tasks"]
    require(
        isinstance(rows, list) and len(rows) == 89,
        "remediation report is not 89-task shaped",
    )
    attempts: dict[str, dict[str, Any]] = {}
    observed: set[str] = set()
    for row in rows:
        require(isinstance(row, dict), "remediation task row is invalid")
        name = row.get("name")
        require(
            isinstance(name, str)
            and name in official
            and name not in observed,
            f"remediation report task identity is invalid: {name}",
        )
        observed.add(name)
        truth = official[name]
        require(
            row.get("qualified_name") == truth["qualified_name"]
            and row.get("official_registry_ref")
            == truth["official_registry_ref"]
            and row.get("harbor_task_checksum")
            == truth["harbor_task_checksum"]
            and row.get("expected_attempts") == 1
            and row.get("excess_attempts") == 0
            and row.get("task_checksum_consistent") is True,
            f"remediation report task provenance is invalid: {name}",
        )
        task_attempts = row.get("attempts")
        require(
            isinstance(task_attempts, list) and len(task_attempts) <= 1,
            f"remediation task has multiple attempts: {name}",
        )
        if not task_attempts:
            require(
                row.get("observed_attempts") == 0
                and row.get("filled_expected_attempts") == 0
                and row.get("missing_attempts") == [1],
                f"unselected remediation task has inconsistent coverage: {name}",
            )
            continue
        attempt = task_attempts[0]
        require(
            isinstance(attempt, dict)
            and attempt.get("attempt") == 1
            and attempt.get("is_expected_attempt") is True
            and row.get("observed_attempts") == 1
            and row.get("filled_expected_attempts") == 1
            and row.get("missing_attempts") == [],
            f"selected remediation task has invalid coverage: {name}",
        )
        attempts[name] = attempt
    require(observed == set(official), "remediation report task set changed")
    return attempts


def primary_anomalies(
    *,
    control_dir: Path,
    report_path: Path,
    source_truth: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], Path]:
    try:
        role, summary = CONTROL.summarize_control(
            report_path,
            control_dir,
            manifest_path=source_truth["paths"]["manifest"],
            upstream_lock_path=source_truth["paths"]["upstream_lock"],
            registry_resolution_path=source_truth["paths"][
                "registry_resolution"
            ],
        )
    except CONTROL.ControlSummaryError as error:
        raise RemediationAttestationError(
            f"primary Oracle control validation failed: {error}"
        ) from error
    require(role == "oracle", "primary control must be Oracle")
    evidence_manifest, inventory = CONTROL.verify_evidence_inventory(
        control_dir.resolve(),
        source_truth,
    )
    report = read_json_object(report_path, "primary strict report")
    system = report_system(report)
    attempts = CONTROL.expected_attempt_rows(
        system,
        source_truth["tasks"],
    )
    raw_job = read_json_object(control_dir / "result.json", "primary Job result")
    job_id = raw_job.get("id")
    require(isinstance(job_id, str) and job_id, "primary Job has no ID")
    cases: dict[str, dict[str, Any]] = {}
    for task_name, attempt in attempts:
        if attempt.get("exception") is None:
            continue
        normalized, result_path = CONTROL.resolve_inventory_result_path(
            attempt.get("result_path"),
            control_dir.resolve(),
            inventory,
        )
        status, reward, exception = CONTROL.validate_attempt(
            task_name=task_name,
            attempt=attempt,
            role="oracle",
            job_name=control_dir.name,
            job_id=job_id,
            official=source_truth["tasks"][task_name],
            control_dir=control_dir.resolve(),
            inventory=inventory,
        )
        require(
            status == "errored"
            and reward is None
            and isinstance(exception, dict),
            f"primary anomaly is not an unscored exception: {task_name}",
        )
        raw_result = read_json_object(
            result_path,
            f"primary result for {task_name}",
        )
        cases[task_name] = {
            "attempt": attempt,
            "normalized_result_path": normalized,
            "raw_result": raw_result,
            "exception": exception,
            "source_file_sha256": source_hashes(
                normalized_result_path=normalized,
                inventory=inventory,
                include_reward=False,
            ),
        }
    require(
        len(cases) == summary["exceptions"],
        "primary exception cases disagree with the control summary",
    )
    return summary, cases, evidence_manifest


def remediation_attempts(
    *,
    remediation_dir: Path,
    report_path: Path,
    source_truth: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, Any], Path]:
    remediation_dir = remediation_dir.resolve()
    require(
        remediation_dir.is_dir()
        and remediation_dir.name.startswith("full-oracle-89-remediation-"),
        "remediation directory name must be full-oracle-89-remediation-*",
    )
    evidence_manifest, inventory = CONTROL.verify_evidence_inventory(
        remediation_dir,
        source_truth,
    )
    report = read_json_object(report_path, "remediation strict report")
    validate_report_source(report, source_truth)
    system = report_system(report)
    attempts = report_attempt_map(system, source_truth)
    require(attempts, "remediation report has no attempted tasks")
    require(
        report.get("status") == "incomplete",
        "targeted remediation report must remain an incomplete 89-task matrix",
    )

    job_lock = read_json_object(
        remediation_dir / "lock.json",
        "remediation Job lock",
    )
    lock_harbor = job_lock.get("harbor")
    lock_trials = job_lock.get("trials")
    require(
        type(job_lock.get("schema_version")) is int
        and job_lock["schema_version"] == 2
        and isinstance(lock_harbor, dict)
        and lock_harbor.get("git_commit_hash")
        == source_truth["harbor_commit"]
        and isinstance(lock_trials, list)
        and len(lock_trials) == len(attempts),
        "remediation Job lock identity/count is invalid",
    )
    locked_tasks: set[str] = set()
    for row in lock_trials:
        require(
            isinstance(row, dict)
            and isinstance(row.get("task"), dict)
            and isinstance(row.get("agent"), dict),
            "remediation Job lock trial is invalid",
        )
        task = row["task"]
        name = task.get("name")
        require(
            isinstance(name, str)
            and name in attempts
            and name not in locked_tasks
            and task.get("source") == "terminal-bench-2-1"
            and task.get("digest")
            == source_truth["tasks"][name]["official_registry_ref"]
            and row["agent"].get("name") == "oracle",
            f"remediation Job lock provenance is invalid: {name}",
        )
        locked_tasks.add(name)
    require(
        locked_tasks == set(attempts),
        "remediation Job lock task set differs from the report",
    )
    job_config = read_json_object(
        remediation_dir / "config.json",
        "remediation Job config",
    )
    configured_agents = job_config.get("agents")
    configured_datasets = job_config.get("datasets")
    agents_valid = configured_agents is None or (
        isinstance(configured_agents, list)
        and len(configured_agents) == 1
        and isinstance(configured_agents[0], dict)
        and configured_agents[0].get("name") == "oracle"
    )
    require(
        agents_valid
        and isinstance(configured_datasets, list)
        and len(configured_datasets) == 1
        and isinstance(configured_datasets[0], dict)
        and set(configured_datasets[0].get("task_names", []))
        == set(attempts),
        "remediation Job config does not select the exact Oracle task set",
    )

    jobs = report.get("jobs")
    require(
        isinstance(jobs, list) and len(jobs) == 1,
        "remediation report must contain one Job",
    )
    job = jobs[0]
    require(
        isinstance(job, dict)
        and job.get("job_name") == remediation_dir.name
        and job.get("declared_total_trials") == len(attempts)
        and isinstance(job.get("finished_at"), str)
        and job["finished_at"],
        "remediation report Job identity/count is invalid",
    )
    raw_job = read_json_object(
        remediation_dir / "result.json",
        "remediation Job result",
    )
    job_id = raw_job.get("id")
    stats = raw_job.get("stats")
    require(
        isinstance(job_id, str)
        and job_id
        and raw_job.get("finished_at") == job["finished_at"]
        and raw_job.get("n_total_trials") == len(attempts)
        and isinstance(stats, dict),
        "remediation raw Job identity/count is invalid",
    )
    completed = stats.get("n_completed_trials")
    errored = stats.get("n_errored_trials")
    report_counts = job.get("result_counts")
    require(
        isinstance(completed, int)
        and isinstance(errored, int)
        and completed == len(attempts)
        and 0 <= errored <= completed
        and stats.get("n_running_trials", 0) == 0
        and stats.get("n_pending_trials", 0) == 0,
        "remediation Job is not terminal",
    )
    require(
        isinstance(report_counts, dict)
        and all(
            report_counts.get(field) == stats.get(field)
            for field in (
                "n_completed_trials",
                "n_errored_trials",
                "n_running_trials",
                "n_pending_trials",
            )
        ),
        "remediation report and raw Job counts differ",
    )
    summary = report.get("summary")
    require(
        isinstance(summary, dict)
        and summary.get("observed_job_count") == 1
        and summary.get("observed_trial_count") == len(attempts)
        and summary.get("unreadable_result_count") == 0,
        "remediation report observed counts are invalid",
    )
    matrix = system.get("matrix")
    require(
        isinstance(matrix, dict)
        and matrix.get("official_task_count") == 89
        and matrix.get("manifest_task_count") == 89
        and matrix.get("expected_attempts_per_task") == 1
        and matrix.get("filled_expected_cells") == len(attempts)
        and matrix.get("task_checksum_mismatches") == []
        and matrix.get("excess_trial_count") == 0
        and matrix.get("out_of_manifest_trial_count") == 0
        and matrix.get("invalid_provenance_trial_count") == 0,
        "remediation report matrix is inconsistent",
    )

    validated: dict[str, dict[str, Any]] = {}
    for task_name, attempt in attempts.items():
        normalized, result_path = CONTROL.resolve_inventory_result_path(
            attempt.get("result_path"),
            remediation_dir,
            inventory,
        )
        try:
            status, reward, exception = CONTROL.validate_attempt(
                task_name=task_name,
                attempt=attempt,
                role="oracle",
                job_name=remediation_dir.name,
                job_id=job_id,
                official=source_truth["tasks"][task_name],
                control_dir=remediation_dir,
                inventory=inventory,
            )
        except CONTROL.ControlSummaryError as error:
            raise RemediationAttestationError(
                f"remediation attempt validation failed: {error}"
            ) from error
        require(
            status in {"completed_scored", "completed_unscored", "errored"},
            f"remediation attempt is not terminal: {task_name}",
        )
        raw_result = read_json_object(
            result_path,
            f"remediation result for {task_name}",
        )
        validated[task_name] = {
            "attempt": attempt,
            "normalized_result_path": normalized,
            "raw_result": raw_result,
            "status": status,
            "reward": reward,
            "exception": exception,
            "source_file_sha256": source_hashes(
                normalized_result_path=normalized,
                inventory=inventory,
                include_reward=reward is not None,
            ),
        }
    try:
        public_finished_at = CONTROL.latest_attempt_finished_at(
            list(attempts.items())
        )
    except CONTROL.ControlSummaryError as error:
        raise RemediationAttestationError(
            f"remediation attempt finish time is invalid: {error}"
        ) from error
    return (
        validated,
        {
            "job": job,
            "stats": stats,
            "public_finished_at": public_finished_at,
        },
        evidence_manifest,
    )


def build_attestation(
    *,
    primary_control_dir: Path,
    primary_report_path: Path,
    control_summary_path: Path,
    remediation_dir: Path,
    remediation_report_path: Path,
    manifest_path: Path = CONTROL.DEFAULT_MANIFEST,
    upstream_lock_path: Path = CONTROL.DEFAULT_UPSTREAM_LOCK,
    registry_resolution_path: Path = CONTROL.DEFAULT_REGISTRY_RESOLUTION,
) -> dict[str, Any]:
    try:
        source_truth = CONTROL.load_source_truth(
            manifest_path,
            upstream_lock_path,
            registry_resolution_path,
        )
    except CONTROL.ControlSummaryError as error:
        raise RemediationAttestationError(
            f"locked source validation failed: {error}"
        ) from error
    published = read_json_object(control_summary_path, "control summary")
    expected_binding = {
        "dataset_ref": source_truth["dataset_ref"],
        "manifest_sha256": source_truth["manifest_sha256"],
        "upstream_lock_sha256": source_truth["upstream_lock_sha256"],
        "registry_resolution_sha256": source_truth[
            "registry_resolution_sha256"
        ],
        "official_task_set_sha256": source_truth["task_set_sha256"],
    }
    require(
        type(published.get("schema_version")) is int
        and published["schema_version"] == 1
        and published.get("source_binding") == expected_binding,
        "published control summary is not bound to the locked source",
    )

    primary_summary, originals, primary_inventory_path = primary_anomalies(
        control_dir=primary_control_dir.resolve(),
        report_path=primary_report_path.resolve(),
        source_truth=source_truth,
    )
    controls = published.get("controls")
    require(
        isinstance(controls, dict)
        and controls.get("oracle") == primary_summary,
        "published Oracle summary differs from sealed primary evidence",
    )
    remediation, remediation_job, remediation_inventory_path = (
        remediation_attempts(
            remediation_dir=remediation_dir.resolve(),
            report_path=remediation_report_path.resolve(),
            source_truth=source_truth,
        )
    )
    require(
        set(remediation) == set(originals),
        "remediation task set must exactly equal primary Oracle exceptions",
    )

    cases: list[dict[str, Any]] = []
    resolved = 0
    for task_name in sorted(originals):
        original = originals[task_name]
        rerun = remediation[task_name]
        original_attempt = original["attempt"]
        rerun_attempt = rerun["attempt"]
        rerun_reward = finite_number(rerun["reward"])
        if rerun["status"] == "completed_scored":
            require(
                rerun_reward is not None
                and float(rerun_reward) in {0.0, 1.0}
                and rerun["exception"] is None,
                (
                    "completed_scored remediation must have a binary reward "
                    f"and no exception: {task_name}"
                ),
            )
        elif rerun["status"] == "completed_unscored":
            require(
                rerun["reward"] is None and rerun["exception"] is None,
                (
                    "completed_unscored remediation must have no reward or "
                    f"exception: {task_name}"
                ),
            )
        else:
            require(
                rerun["reward"] is None
                and isinstance(rerun["exception"], dict),
                (
                    "errored remediation must have an exception and no "
                    f"reward: {task_name}"
                ),
            )
        for label, attempt in (
            ("original", original_attempt),
            ("remediation", rerun_attempt),
        ):
            evaluation_config = attempt.get("evaluation_config")
            job_run_profile = attempt.get("job_run_profile")
            require(
                isinstance(attempt.get("trial_name"), str)
                and attempt["trial_name"]
                and isinstance(evaluation_config, dict)
                and isinstance(job_run_profile, dict)
                and isinstance(
                    attempt.get("configuration_fingerprint"),
                    str,
                )
                and re.fullmatch(
                    r"[0-9a-f]{64}",
                    attempt["configuration_fingerprint"],
                )
                is not None
                and finite_number(attempt.get("duration_seconds"))
                is not None
                and float(attempt["duration_seconds"]) >= 0,
                f"{label} attempt metadata is incomplete: {task_name}",
            )
            require(
                configuration_fingerprint(
                    evaluation_config,
                    job_run_profile,
                )
                == attempt["configuration_fingerprint"],
                f"{label} configuration fingerprint is invalid: {task_name}",
            )
        require(
            isinstance(rerun_attempt.get("finished_at"), str)
            and rerun_attempt["finished_at"],
            f"remediation attempt has no finish time: {task_name}",
        )
        require(
            original_attempt["evaluation_config"]
            == rerun_attempt["evaluation_config"],
            (
                "remediation must preserve the exact Agent, environment, "
                f"timeout, and Verifier configuration: {task_name}"
            ),
        )
        original_retry = original_attempt["job_run_profile"].get("retry")
        rerun_retry = rerun_attempt["job_run_profile"].get("retry")
        require(
            isinstance(original_retry, dict)
            and isinstance(rerun_retry, dict)
            and type(original_retry.get("max_retries")) is int
            and original_retry["max_retries"] == 3
            and type(rerun_retry.get("max_retries")) is int
            and rerun_retry["max_retries"] == 0,
            (
                "remediation retry profile must change max_retries from "
                f"3 to 0: {task_name}"
            ),
        )
        require(
            original_attempt["configuration_fingerprint"]
            != rerun_attempt["configuration_fingerprint"],
            (
                "remediation composite configuration fingerprints must "
                f"differ: {task_name}"
            ),
        )
        exception_kind = str(original["exception"].get("kind") or "unknown")
        outcome = (
            "resolved"
            if rerun["status"] == "completed_scored"
            and rerun_reward is not None
            and float(rerun_reward) == 1.0
            and rerun["exception"] is None
            else "unresolved"
        )
        if outcome == "resolved":
            resolved += 1
        comparison_left = {
            "evaluation_config": original_attempt.get("evaluation_config"),
            "job_run_profile": original_attempt.get("job_run_profile"),
        }
        comparison_right = {
            "evaluation_config": rerun_attempt.get("evaluation_config"),
            "job_run_profile": rerun_attempt.get("job_run_profile"),
        }
        configuration_changes = changed_paths(
            comparison_left,
            comparison_right,
        )
        require(
            configuration_changes
            == ["job_run_profile.retry.max_retries"],
            (
                "remediation has an unapproved configuration difference: "
                f"{task_name}: {configuration_changes}"
            ),
        )
        truth = source_truth["tasks"][task_name]
        cases.append(
            {
                "task": task_name,
                "task_package_digest": truth["official_registry_ref"],
                "task_checksum": truth["harbor_task_checksum"],
                "classification": classify_exception(exception_kind),
                "original": {
                    "trial_name": original_attempt.get("trial_name"),
                    "status": "errored",
                    "reward": None,
                    "exception_kind": exception_kind,
                    "exception_message_sha256": (
                        safe_exception_message_sha256(
                            original["raw_result"].get("exception_info")
                        )
                    ),
                    "duration_seconds": original_attempt.get(
                        "duration_seconds"
                    ),
                    "configuration_fingerprint": original_attempt.get(
                        "configuration_fingerprint"
                    ),
                    "evaluation_config": original_attempt.get(
                        "evaluation_config"
                    ),
                    "job_run_profile": original_attempt.get(
                        "job_run_profile"
                    ),
                    "source_file_sha256": original["source_file_sha256"],
                },
                "remediation": {
                    "job_name": remediation_dir.name,
                    "trial_name": rerun_attempt.get("trial_name"),
                    "status": rerun["status"],
                    "reward": rerun["reward"],
                    "exception_kind": (
                        rerun["exception"].get("kind")
                        if isinstance(rerun["exception"], dict)
                        else None
                    ),
                    "duration_seconds": rerun_attempt.get(
                        "duration_seconds"
                    ),
                    "finished_at": rerun_attempt.get("finished_at"),
                    "configuration_fingerprint": rerun_attempt.get(
                        "configuration_fingerprint"
                    ),
                    "evaluation_config": rerun_attempt.get(
                        "evaluation_config"
                    ),
                    "job_run_profile": rerun_attempt.get(
                        "job_run_profile"
                    ),
                    "intentional_configuration_differences": {
                        "evaluation_config_equal": (
                            original_attempt.get("evaluation_config")
                            == rerun_attempt.get("evaluation_config")
                        ),
                        "configuration_fingerprint_equal": (
                            original_attempt.get("configuration_fingerprint")
                            == rerun_attempt.get("configuration_fingerprint")
                        ),
                        "changed_paths": changed_paths(
                            comparison_left,
                            comparison_right,
                        ),
                    },
                    "source_file_sha256": rerun["source_file_sha256"],
                },
                "outcome": outcome,
                "supersedes_original": False,
            }
        )

    targeted = len(cases)
    exception_kinds: dict[str, int] = {}
    reward_one = 0
    reward_zero = 0
    remediation_exceptions = 0
    for case in cases:
        kind = case["original"]["exception_kind"]
        exception_kinds[kind] = exception_kinds.get(kind, 0) + 1
        reward = finite_number(case["remediation"]["reward"])
        if reward is not None and float(reward) == 1.0:
            reward_one += 1
        elif reward is not None and float(reward) == 0.0:
            reward_zero += 1
        if case["remediation"]["exception_kind"] is not None:
            remediation_exceptions += 1

    return {
        "schema_version": 2,
        "artifact_kind": "control-remediation-attestation",
        "purpose": PURPOSE,
        "source_binding": {
            **expected_binding,
            "control_summary_sha256": sha256_file(control_summary_path),
        },
        "primary_control": {
            "role": "oracle",
            "job_name": primary_summary["job_name"],
            "report_sha256": primary_summary["report_sha256"],
            "evidence_manifest_sha256": sha256_file(
                primary_inventory_path
            ),
            "exceptions": primary_summary["exceptions"],
            "exception_kinds": primary_summary["exception_kinds"],
        },
        "remediation_job": {
            "job_name": remediation_dir.name,
            "terminal_cases": targeted,
            "reward_one": reward_one,
            "reward_zero": reward_zero,
            "exceptions": remediation_exceptions,
            "finished_at": remediation_job["public_finished_at"],
            "report_sha256": sha256_file(remediation_report_path),
            "evidence_manifest_sha256": sha256_file(
                remediation_inventory_path
            ),
        },
        "policy": {
            "original_results_preserved": True,
            "affects_primary_control_summary": False,
            "benchmark_score_claimed": False,
        },
        "coverage": {
            "targeted_case_count": targeted,
            "terminal_case_count": targeted,
            "resolved_case_count": resolved,
            "unresolved_case_count": targeted - resolved,
        },
        "cases": cases,
    }


def write_attestation(document: dict[str, Any], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(f"{output.suffix}.tmp")
    temporary.write_text(
        json.dumps(
            document,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    temporary.replace(output)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--primary-control-dir", required=True, type=Path)
    parser.add_argument("--primary-report", required=True, type=Path)
    parser.add_argument("--control-summary", required=True, type=Path)
    parser.add_argument("--remediation-dir", required=True, type=Path)
    parser.add_argument("--remediation-report", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    document = build_attestation(
        primary_control_dir=args.primary_control_dir,
        primary_report_path=args.primary_report,
        control_summary_path=args.control_summary,
        remediation_dir=args.remediation_dir,
        remediation_report_path=args.remediation_report,
    )
    write_attestation(document, args.output)
    print(
        "control remediation attestation built: "
        f"cases={document['coverage']['targeted_case_count']}, "
        f"resolved={document['coverage']['resolved_case_count']}, "
        f"output={args.output}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RemediationAttestationError, OSError) as error:
        raise SystemExit(
            f"control remediation attestation failed: {error}"
        ) from error
