from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "tools" / "build_control_summary.py"
SPEC = importlib.util.spec_from_file_location("build_control_summary", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
SUMMARY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SUMMARY)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def seal_control(control: Path) -> None:
    inventory = control / "evidence-sha256.json"
    inventory.unlink(missing_ok=True)
    files = [
        path
        for path in sorted(control.rglob("*"))
        if path.is_file() and path != inventory
    ]
    write_json(
        inventory,
        {
            "schema_version": 1,
            "bundle_name": control.name,
            "file_count": len(files),
            "total_size_bytes": sum(path.stat().st_size for path in files),
            "files": [
                {
                    "path": path.relative_to(control).as_posix(),
                    "size_bytes": path.stat().st_size,
                    "sha256": sha256(path),
                }
                for path in files
            ],
        },
    )


def make_control(
    root: Path,
    role: str,
    *,
    exception: bool = False,
) -> tuple[Path, Path]:
    truth = SUMMARY.load_source_truth()
    job_name = f"full-{role}-89-test"
    job_id = f"job-{role}"
    control = root / job_name
    control.mkdir()
    finished_at = "2026-07-24T00:10:00Z"
    expected_reward = 1 if role == "oracle" else 0
    errored = 1 if exception else 0
    # Harbor counts every terminal Trial as completed; errored is a subset.
    completed = 89

    write_json(
        control / "config.json",
        {
            "job_name": job_name,
            "agents": [{"name": role}],
            "datasets": [
                {
                    "path": "/opt/tb21/datasets/terminal-bench-2-1",
                    "task_names": list(truth["tasks"]),
                }
            ],
        },
    )
    job_lock_trials = []
    report_tasks = []
    for index, (task_name, official) in enumerate(truth["tasks"].items()):
        trial_name = f"{task_name}__trial{index:02d}"
        trial_id = f"trial-{role}-{index:02d}"
        trial = control / trial_name
        trial.mkdir()
        is_exception = exception and index == 0
        reward = None if is_exception else expected_reward
        exception_info = (
            {
                "exception_type": "VerifierTimeoutError",
                "exception_message": "synthetic timeout",
            }
            if is_exception
            else None
        )
        raw_result = {
            "id": trial_id,
            "task_name": official["qualified_name"],
            "trial_name": trial_name,
            "source": "terminal-bench-2-1",
            "task_checksum": official["harbor_task_checksum"],
            "config": {
                "agent": {"name": role},
                "job_id": job_id,
            },
            "agent_info": {"name": role, "version": "1.0.0"},
            "verifier_result": (
                {"rewards": {"reward": reward}}
                if reward is not None
                else None
            ),
            "exception_info": exception_info,
            "started_at": "2026-07-24T00:00:00Z",
            "finished_at": finished_at,
        }
        trial_lock = {
            "schema_version": 1,
            "task": {
                "name": task_name,
                "digest": official["official_registry_ref"],
                "source": "terminal-bench-2-1",
            },
            "agent": {"name": role},
        }
        write_json(trial / "config.json", raw_result["config"])
        write_json(trial / "lock.json", trial_lock)
        write_json(trial / "result.json", raw_result)
        if reward is not None:
            reward_path = trial / "verifier" / "reward.txt"
            reward_path.parent.mkdir()
            reward_path.write_text(f"{reward}\n", encoding="utf-8")

        job_lock_trials.append(trial_lock)
        report_exception = (
            {
                "kind": "VerifierTimeoutError",
                "message": "synthetic timeout",
            }
            if is_exception
            else None
        )
        report_tasks.append(
            {
                "name": task_name,
                "qualified_name": official["qualified_name"],
                "official_registry_ref": official["official_registry_ref"],
                "harbor_task_checksum": official["harbor_task_checksum"],
                "expected_attempts": 1,
                "observed_attempts": 1,
                "filled_expected_attempts": 1,
                "missing_attempts": [],
                "excess_attempts": 0,
                "task_checksum_consistent": True,
                "attempts": [
                    {
                        "attempt": 1,
                        "is_expected_attempt": True,
                        "trial_id": trial_id,
                        "trial_name": trial_name,
                        "job_name": job_name,
                        "agent_name": role,
                        "task_name": task_name,
                        "raw_task_name": official["qualified_name"],
                        "status": (
                            "errored"
                            if is_exception
                            else "completed_scored"
                        ),
                        "reward": reward,
                        "reward_map": (
                            {"reward": reward}
                            if reward is not None
                            else {}
                        ),
                        "reward_evidence": {
                            "valid": not is_exception,
                            "issues": (
                                []
                                if not is_exception
                                else [
                                    "result.verifier_result has no numeric reward"
                                ]
                            ),
                            "reward_file_value": reward,
                        },
                        "valid_scored_result": not is_exception,
                        "exception": report_exception,
                        "started_at": raw_result["started_at"],
                        "finished_at": raw_result["finished_at"],
                        "provenance": {
                            "valid": True,
                            "issues": [],
                            "task": {
                                "valid": True,
                                "issues": [],
                                "expected_task_digest": official[
                                    "official_registry_ref"
                                ],
                                "observed_task_digest": official[
                                    "official_registry_ref"
                                ],
                                "task_checksum": official[
                                    "harbor_task_checksum"
                                ],
                                "expected_task_checksum": official[
                                    "harbor_task_checksum"
                                ],
                                "source": "terminal-bench-2-1",
                            },
                            "job": {
                                "valid": True,
                                "issues": [],
                                "harbor_git_commit": truth["harbor_commit"],
                            },
                        },
                        "result_path": (
                            f"{job_name}/{trial_name}/result.json"
                        ),
                    }
                ],
            }
        )

    write_json(
        control / "lock.json",
        {
            "schema_version": 2,
            "harbor": {
                "version": "0.20.0",
                "git_commit_hash": truth["harbor_commit"],
            },
            "trials": job_lock_trials,
        },
    )
    write_json(
        control / "result.json",
        {
            "id": job_id,
            "finished_at": finished_at,
            "n_total_trials": 89,
            "stats": {
                "n_completed_trials": completed,
                "n_errored_trials": errored,
                "n_running_trials": 0,
                "n_pending_trials": 0,
                "n_cancelled_trials": 0,
                "n_retries": 0,
            },
        },
    )
    provenance = control / "provenance"
    provenance.mkdir()
    for source, destination in (
        (
            SUMMARY.DEFAULT_MANIFEST,
            provenance / "runtime-task-manifest.json",
        ),
        (
            SUMMARY.DEFAULT_UPSTREAM_LOCK,
            provenance / "upstream.lock.json",
        ),
        (
            SUMMARY.DEFAULT_REGISTRY_RESOLUTION,
            provenance / "registry-resolution.json",
        ),
    ):
        destination.write_bytes(source.read_bytes())
    seal_control(control)

    report = {
        "schema_version": 2,
        "scope": {
            "manifest_sha256": truth["manifest_sha256"],
            "upstream_lock_sha256": truth["upstream_lock_sha256"],
            "registry_resolution_sha256": truth[
                "registry_resolution_sha256"
            ],
            "official_task_count": 89,
            "official_expected_cells_per_system": 89,
            "expected_attempts_per_task": 1,
        },
        "status": "incomplete" if exception else "complete",
        "integrity": {
            "manifest_is_official_89_task_shape": True,
            "manifest_dataset_ref": truth["dataset_ref"],
            "expected_dataset_ref": truth["dataset_ref"],
            "expected_harbor_commit": truth["harbor_commit"],
            "warnings": [],
            "unreadable_result_files": [],
            "duplicate_trial_ids": [],
        },
        "summary": {
            "observed_job_count": 1,
            "observed_trial_count": 89,
            "unreadable_result_count": 0,
        },
        "jobs": [
            {
                "job_name": job_name,
                "declared_total_trials": 89,
                "finished_at": finished_at,
                "result_counts": {
                    "n_completed_trials": completed,
                    "n_errored_trials": errored,
                    "n_running_trials": 0,
                    "n_pending_trials": 0,
                },
            }
        ],
        "systems": [
            {
                "agent": {"name": role},
                "configuration_consistent": True,
                "duplicate_trial_ids": [],
                "out_of_manifest_trials": [],
                "invalid_provenance_trials": [],
                "control_metrics": {"is_baseline": True},
                "matrix": {
                    "official_task_count": 89,
                    "manifest_task_count": 89,
                    "expected_attempts_per_task": 1,
                    "filled_expected_cells": 89,
                    "matrix_shape_complete": True,
                    "matrix_complete": not exception,
                    "expected_slots_terminal": True,
                    "expected_slots_valid_scored": not exception,
                    "task_checksum_mismatches": [],
                    "excess_trial_count": 0,
                    "out_of_manifest_trial_count": 0,
                    "invalid_provenance_trial_count": 0,
                },
                "expected_slot_statistics": {
                    "duration": {
                        "total_seconds": 890,
                        "mean_seconds": 10,
                        "median_seconds": 9,
                    }
                },
                "tasks": report_tasks,
            }
        ],
    }
    report_path = root / f"{job_name}-status.json"
    write_json(report_path, report)
    return report_path, control


class ControlSummaryTests(unittest.TestCase):
    def test_latest_attempt_finish_time_is_offset_aware_and_raw(self):
        attempts = [
            ("first", {"finished_at": "2026-07-24T00:10:00Z"}),
            (
                "latest",
                {"finished_at": "2026-07-24T08:20:00+08:00"},
            ),
            ("middle", {"finished_at": "2026-07-24T00:15:00+00:00"}),
        ]
        self.assertEqual(
            SUMMARY.latest_attempt_finished_at(attempts),
            "2026-07-24T08:20:00+08:00",
        )

    def test_latest_attempt_finish_time_rejects_missing_naive_and_invalid(self):
        cases = (
            ({}, "no valid finish time"),
            ({"finished_at": "2026-07-24T00:10:00"}, "offset-aware"),
            ({"finished_at": "not-a-time"}, "valid ISO 8601"),
        )
        for attempt, message in cases:
            with self.subTest(attempt=attempt):
                with self.assertRaisesRegex(
                    SUMMARY.ControlSummaryError,
                    message,
                ):
                    SUMMARY.latest_attempt_finished_at(
                        [("task", attempt)]
                    )

    def test_public_finish_time_comes_from_verified_attempts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_path, control = make_control(root, "oracle")
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report["jobs"][0]["finished_at"] = "2026-07-24T01:00:00Z"
            attempt = report["systems"][0]["tasks"][0]["attempts"][0]
            attempt["finished_at"] = "2026-07-24T08:20:00+08:00"
            write_json(report_path, report)

            raw_job_path = control / "result.json"
            raw_job = json.loads(raw_job_path.read_text(encoding="utf-8"))
            raw_job["finished_at"] = "2026-07-24T01:00:00Z"
            write_json(raw_job_path, raw_job)
            relative = Path(attempt["result_path"])
            raw_trial_path = control / Path(*relative.parts[1:])
            raw_trial = json.loads(
                raw_trial_path.read_text(encoding="utf-8")
            )
            raw_trial["finished_at"] = attempt["finished_at"]
            write_json(raw_trial_path, raw_trial)
            seal_control(control)

            _, summary = SUMMARY.summarize_control(report_path, control)
            self.assertEqual(
                summary["finished_at"],
                "2026-07-24T08:20:00+08:00",
            )
            self.assertNotEqual(
                summary["finished_at"],
                report["jobs"][0]["finished_at"],
            )

    def test_rejects_report_attempt_finish_time_different_from_raw_trial(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_path, control = make_control(root, "oracle")
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report["systems"][0]["tasks"][0]["attempts"][0][
                "finished_at"
            ] = "2026-07-24T00:11:00Z"
            write_json(report_path, report)
            with self.assertRaisesRegex(
                SUMMARY.ControlSummaryError,
                "timestamps differ",
            ):
                SUMMARY.summarize_control(report_path, control)

    def test_rejects_report_job_finish_time_different_from_raw_job(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_path, control = make_control(root, "nop")
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report["jobs"][0]["finished_at"] = "2026-07-24T00:11:00Z"
            write_json(report_path, report)
            with self.assertRaisesRegex(
                SUMMARY.ControlSummaryError,
                "raw Job finish time differ",
            ):
                SUMMARY.summarize_control(report_path, control)

    def test_builds_source_bound_oracle_nop_summary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            oracle_report, oracle = make_control(
                root,
                "oracle",
                exception=True,
            )
            nop_report, nop = make_control(root, "nop")
            result = SUMMARY.build_summary(
                [nop_report, oracle_report],
                [oracle, nop],
            )
            self.assertEqual(result["official_task_count"], 89)
            self.assertRegex(
                result["source_binding"]["official_task_set_sha256"],
                r"^[0-9a-f]{64}$",
            )
            self.assertEqual(
                result["controls"]["oracle"]["terminal_trials"],
                89,
            )
            self.assertEqual(result["controls"]["oracle"]["reward_one"], 88)
            self.assertEqual(result["controls"]["oracle"]["exceptions"], 1)
            self.assertEqual(
                result["controls"]["oracle"]["exception_kinds"],
                {"VerifierTimeoutError": 1},
            )
            self.assertEqual(result["controls"]["nop"]["reward_zero"], 89)

    def test_rejects_duplicate_report_task(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_path, control = make_control(root, "oracle")
            report = json.loads(report_path.read_text(encoding="utf-8"))
            tasks = report["systems"][0]["tasks"]
            tasks[-1] = json.loads(json.dumps(tasks[0]))
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(
                SUMMARY.ControlSummaryError,
                "duplicate report task",
            ):
                SUMMARY.summarize_control(report_path, control)

    def test_preserves_unexpected_binary_control_rewards(self):
        cases = (
            ("oracle", 0, "reward_zero"),
            ("nop", 1, "reward_one"),
        )
        for role, reward, expected_field in cases:
            with self.subTest(role=role):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    report_path, control = make_control(root, role)
                    report = json.loads(
                        report_path.read_text(encoding="utf-8")
                    )
                    attempt = report["systems"][0]["tasks"][0]["attempts"][0]
                    attempt["reward"] = reward
                    attempt["reward_map"] = {"reward": reward}
                    attempt["reward_evidence"]["reward_file_value"] = reward
                    relative = Path(attempt["result_path"])
                    trial = control / Path(*relative.parts[1:]).parent
                    result_path = trial / "result.json"
                    raw = json.loads(result_path.read_text(encoding="utf-8"))
                    raw["verifier_result"]["rewards"]["reward"] = reward
                    write_json(result_path, raw)
                    (trial / "verifier" / "reward.txt").write_text(
                        f"{reward}\n",
                        encoding="utf-8",
                    )
                    seal_control(control)
                    report_path.write_text(
                        json.dumps(report),
                        encoding="utf-8",
                    )
                    _, summary = SUMMARY.summarize_control(
                        report_path,
                        control,
                    )
                    self.assertEqual(summary[expected_field], 1)
                    self.assertEqual(summary["completed_scored"], 89)

    def test_rejects_report_result_path_bound_to_another_trial(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_path, control = make_control(root, "nop")
            report = json.loads(report_path.read_text(encoding="utf-8"))
            tasks = report["systems"][0]["tasks"]
            tasks[0]["attempts"][0]["result_path"] = tasks[1]["attempts"][0][
                "result_path"
            ]
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(
                SUMMARY.ControlSummaryError,
                "identity differ|task mismatch",
            ):
                SUMMARY.summarize_control(report_path, control)

    def test_rejects_report_scope_sha_mismatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_path, control = make_control(root, "oracle")
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report["scope"]["manifest_sha256"] = "0" * 64
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(
                SUMMARY.ControlSummaryError,
                "scope manifest_sha256 mismatch",
            ):
                SUMMARY.summarize_control(report_path, control)

    def test_rejects_tampered_evidence_inventory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_path, control = make_control(root, "oracle")
            (control / "config.json").write_text("tampered\n", encoding="utf-8")
            with self.assertRaisesRegex(
                SUMMARY.ControlSummaryError,
                "size mismatch|hash mismatch",
            ):
                SUMMARY.summarize_control(report_path, control)

    def test_rejects_raw_job_count_disagreement(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_path, control = make_control(root, "nop")
            raw_job_path = control / "result.json"
            raw_job = json.loads(raw_job_path.read_text(encoding="utf-8"))
            raw_job["stats"]["n_completed_trials"] = 88
            raw_job["stats"]["n_errored_trials"] = 1
            write_json(raw_job_path, raw_job)
            seal_control(control)
            with self.assertRaisesRegex(
                SUMMARY.ControlSummaryError,
                "count differ|statuses disagree",
            ):
                SUMMARY.summarize_control(report_path, control)


if __name__ == "__main__":
    unittest.main()
