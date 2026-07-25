from __future__ import annotations

import copy
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from tests.test_control_summary import (
    SUMMARY,
    make_control,
    seal_control,
    write_json,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "tools" / "build_control_remediation.py"
SPEC = importlib.util.spec_from_file_location(
    "build_control_remediation",
    SCRIPT,
)
assert SPEC is not None and SPEC.loader is not None
REMEDIATION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REMEDIATION)

VERIFY_SCRIPT = PROJECT_ROOT / "tools" / "verify_public_release.py"
VERIFY_SPEC = importlib.util.spec_from_file_location(
    "verify_public_release_for_remediation",
    VERIFY_SCRIPT,
)
assert VERIFY_SPEC is not None and VERIFY_SPEC.loader is not None
VERIFY = importlib.util.module_from_spec(VERIFY_SPEC)
VERIFY_SPEC.loader.exec_module(VERIFY)

REPORT_SCRIPT = PROJECT_ROOT / "tools" / "build_full_matrix_report.py"
REPORT_SPEC = importlib.util.spec_from_file_location(
    "build_full_matrix_report_for_remediation",
    REPORT_SCRIPT,
)
assert REPORT_SPEC is not None and REPORT_SPEC.loader is not None
REPORT = importlib.util.module_from_spec(REPORT_SPEC)
REPORT_SPEC.loader.exec_module(REPORT)


def configuration_fingerprint(
    evaluation_config: dict,
    job_run_profile: dict,
) -> str:
    return REPORT.configuration_fingerprint(
        {
            "trial_evaluation_config": evaluation_config,
            "job_run_profile": job_run_profile,
        }
    )


def build_fixture(root: Path) -> dict[str, Path]:
    truth = SUMMARY.load_source_truth()
    oracle_report, oracle = make_control(
        root,
        "oracle",
        exception=True,
    )
    nop_report, nop = make_control(root, "nop")
    enriched_oracle_report = json.loads(
        oracle_report.read_text(encoding="utf-8")
    )
    for row in enriched_oracle_report["systems"][0]["tasks"]:
        attempt = row["attempts"][0]
        evaluation_config = {
            "agent": {"name": "oracle"},
            "environment": {"type": "docker"},
            "verifier": {
                "import_path": None,
                "override_timeout_sec": None,
            },
        }
        job_run_profile = {
            "n_concurrent_trials": 1,
            "retry": {"max_retries": 3},
        }
        attempt.update(
            {
                "duration_seconds": 600.0,
                "configuration_fingerprint": (
                    configuration_fingerprint(
                        evaluation_config,
                        job_run_profile,
                    )
                ),
                "evaluation_config": evaluation_config,
                "job_run_profile": job_run_profile,
            }
        )
    write_json(oracle_report, enriched_oracle_report)
    control_summary = SUMMARY.build_summary(
        [oracle_report, nop_report],
        [oracle, nop],
    )
    control_summary_path = root / "control-summary.json"
    write_json(control_summary_path, control_summary)

    primary_report = json.loads(
        oracle_report.read_text(encoding="utf-8")
    )
    primary_tasks = primary_report["systems"][0]["tasks"]
    primary_task = next(
        row for row in primary_tasks if row["attempts"][0]["exception"]
    )
    task_name = primary_task["name"]
    primary_attempt = primary_task["attempts"][0]
    primary_trial = oracle / primary_attempt["trial_name"]

    job_name = "full-oracle-89-remediation-test"
    job_id = "job-oracle-remediation"
    trial_name = f"{task_name}__remediation"
    remediation = root / job_name
    remediation.mkdir()
    write_json(
        remediation / "config.json",
        {
            "job_name": job_name,
            "agents": [{"name": "oracle"}],
            "datasets": [
                {
                    "path": "/opt/tb21/datasets/terminal-bench-2-1",
                    "task_names": [task_name],
                }
            ],
        },
    )
    trial_lock = json.loads(
        (primary_trial / "lock.json").read_text(encoding="utf-8")
    )
    write_json(
        remediation / "lock.json",
        {
            "schema_version": 2,
            "harbor": {
                "version": "0.20.0",
                "git_commit_hash": truth["harbor_commit"],
            },
            "trials": [trial_lock],
        },
    )
    raw_result = json.loads(
        (primary_trial / "result.json").read_text(encoding="utf-8")
    )
    raw_result.update(
        {
            "id": "trial-oracle-remediation",
            "trial_name": trial_name,
            "config": {
                "agent": {"name": "oracle"},
                "job_id": job_id,
            },
            "verifier_result": {"rewards": {"reward": 1}},
            "exception_info": None,
            "started_at": "2026-07-24T01:00:00Z",
            "finished_at": "2026-07-24T01:01:00Z",
        }
    )
    trial = remediation / trial_name
    trial.mkdir()
    write_json(trial / "config.json", raw_result["config"])
    write_json(trial / "lock.json", trial_lock)
    write_json(trial / "result.json", raw_result)
    reward_path = trial / "verifier" / "reward.txt"
    reward_path.parent.mkdir()
    reward_path.write_text("1\n", encoding="utf-8", newline="\n")

    finished_at = "2026-07-24T01:01:00Z"
    write_json(
        remediation / "result.json",
        {
            "id": job_id,
            "finished_at": finished_at,
            "n_total_trials": 1,
            "stats": {
                "n_completed_trials": 1,
                "n_errored_trials": 0,
                "n_running_trials": 0,
                "n_pending_trials": 0,
                "n_cancelled_trials": 0,
                "n_retries": 0,
            },
        },
    )
    provenance = remediation / "provenance"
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
    seal_control(remediation)

    report = copy.deepcopy(primary_report)
    report["status"] = "incomplete"
    report["summary"].update(
        {
            "observed_job_count": 1,
            "observed_trial_count": 1,
            "unreadable_result_count": 0,
        }
    )
    report["jobs"] = [
        {
            "job_name": job_name,
            "declared_total_trials": 1,
            "finished_at": finished_at,
            "result_counts": {
                "n_completed_trials": 1,
                "n_errored_trials": 0,
                "n_running_trials": 0,
                "n_pending_trials": 0,
            },
        }
    ]
    system = report["systems"][0]
    system["matrix"].update(
        {
            "filled_expected_cells": 1,
            "matrix_shape_complete": False,
            "matrix_complete": False,
            "expected_slots_terminal": False,
            "expected_slots_valid_scored": False,
        }
    )
    for row in system["tasks"]:
        if row["name"] != task_name:
            row.update(
                {
                    "observed_attempts": 0,
                    "filled_expected_attempts": 0,
                    "missing_attempts": [1],
                    "attempts": [],
                }
            )
            continue
        attempt = row["attempts"][0]
        remediation_job_run_profile = {
            "n_concurrent_trials": 1,
            "retry": {"max_retries": 0},
        }
        attempt.update(
            {
                "trial_id": raw_result["id"],
                "trial_name": trial_name,
                "job_name": job_name,
                "status": "completed_scored",
                "reward": 1,
                "reward_map": {"reward": 1},
                "reward_evidence": {
                    "valid": True,
                    "issues": [],
                    "reward_file_value": 1,
                },
                "valid_scored_result": True,
                "exception": None,
                "started_at": raw_result["started_at"],
                "finished_at": raw_result["finished_at"],
                "duration_seconds": 60.0,
                "job_run_profile": remediation_job_run_profile,
                "configuration_fingerprint": configuration_fingerprint(
                    attempt["evaluation_config"],
                    remediation_job_run_profile,
                ),
                "result_path": f"{job_name}/{trial_name}/result.json",
            }
        )
    remediation_report = root / f"{job_name}-status.json"
    write_json(remediation_report, report)
    return {
        "oracle": oracle,
        "oracle_report": oracle_report,
        "nop": nop,
        "nop_report": nop_report,
        "control_summary": control_summary_path,
        "remediation": remediation,
        "remediation_report": remediation_report,
        "task_name": Path(task_name),
    }


def build_attestation(fixture: dict[str, Path]):
    return REMEDIATION.build_attestation(
        primary_control_dir=fixture["oracle"],
        primary_report_path=fixture["oracle_report"],
        control_summary_path=fixture["control_summary"],
        remediation_dir=fixture["remediation"],
        remediation_report_path=fixture["remediation_report"],
    )


def set_remediation_reward(
    fixture: dict[str, Path],
    reward: int | float,
) -> None:
    remediation = fixture["remediation"]
    trial = next(path.parent for path in remediation.glob("*/result.json"))
    raw = json.loads((trial / "result.json").read_text(encoding="utf-8"))
    raw["verifier_result"] = {"rewards": {"reward": reward}}
    write_json(trial / "result.json", raw)
    (trial / "verifier" / "reward.txt").write_text(
        f"{reward}\n",
        encoding="utf-8",
        newline="\n",
    )

    report = json.loads(
        fixture["remediation_report"].read_text(encoding="utf-8")
    )
    attempt = next(
        row["attempts"][0]
        for row in report["systems"][0]["tasks"]
        if row["attempts"]
    )
    attempt["reward"] = reward
    attempt["reward_map"] = {"reward": reward}
    attempt["reward_evidence"]["reward_file_value"] = reward
    write_json(fixture["remediation_report"], report)
    seal_control(remediation)


class ControlRemediationTests(unittest.TestCase):
    def test_composite_fingerprint_matches_full_matrix_report_definition(self):
        evaluation_config = {
            "agent": {"name": "oracle"},
            "environment": {"type": "docker"},
        }
        job_run_profile = {
            "n_concurrent_trials": 1,
            "retry": {"max_retries": 3},
        }
        self.assertEqual(
            REMEDIATION.configuration_fingerprint(
                evaluation_config,
                job_run_profile,
            ),
            REPORT.configuration_fingerprint(
                {
                    "trial_evaluation_config": evaluation_config,
                    "job_run_profile": job_run_profile,
                }
            ),
        )

    def test_standard_entrypoint_emits_the_attested_job_name_prefix(self):
        config = (
            PROJECT_ROOT
            / "configs"
            / "full"
            / "05-oracle-first-run-exception-remediation.yaml"
        ).read_text(encoding="utf-8")
        demo = (PROJECT_ROOT / "demo.ps1").read_text(encoding="utf-8")
        self.assertIn(
            "job_name: full-oracle-89-remediation",
            config,
        )
        self.assertIn('"remediate-oracle-exceptions"', demo)
        self.assertIn(
            '-JobPrefix "full-oracle-89-remediation"',
            demo,
        )

    def test_builds_separate_source_bound_resolved_attestation(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = build_fixture(Path(temporary))
            first = build_attestation(fixture)
            second = build_attestation(fixture)
            self.assertEqual(first, second)
            self.assertEqual(
                first["artifact_kind"],
                "control-remediation-attestation",
            )
            self.assertEqual(first["schema_version"], 2)
            self.assertEqual(first["coverage"]["targeted_case_count"], 1)
            self.assertEqual(first["coverage"]["resolved_case_count"], 1)
            self.assertEqual(first["remediation_job"]["reward_one"], 1)
            self.assertEqual(first["remediation_job"]["reward_zero"], 0)
            self.assertTrue(
                first["policy"]["original_results_preserved"]
            )
            self.assertFalse(
                first["policy"]["affects_primary_control_summary"]
            )
            case = first["cases"][0]
            self.assertEqual(case["outcome"], "resolved")
            self.assertFalse(case["supersedes_original"])
            self.assertNotEqual(
                case["original"]["configuration_fingerprint"],
                case["remediation"]["configuration_fingerprint"],
            )
            self.assertEqual(
                case["original"]["evaluation_config"],
                case["remediation"]["evaluation_config"],
            )
            self.assertEqual(
                case["original"]["job_run_profile"]["retry"]["max_retries"],
                3,
            )
            self.assertEqual(
                case["remediation"]["job_run_profile"]["retry"][
                    "max_retries"
                ],
                0,
            )
            differences = case["remediation"][
                "intentional_configuration_differences"
            ]
            self.assertTrue(differences["evaluation_config_equal"])
            self.assertFalse(differences["configuration_fingerprint_equal"])
            self.assertEqual(
                differences["changed_paths"],
                ["job_run_profile.retry.max_retries"],
            )
            self.assertNotIn("synthetic timeout", json.dumps(first))

    def test_public_remediation_finish_time_comes_from_verified_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = build_fixture(Path(temporary))
            report = json.loads(
                fixture["remediation_report"].read_text(encoding="utf-8")
            )
            report["jobs"][0]["finished_at"] = "2026-07-24T02:00:00Z"
            attempt = next(
                row["attempts"][0]
                for row in report["systems"][0]["tasks"]
                if row["attempts"]
            )
            attempt["finished_at"] = "2026-07-24T09:30:00+08:00"
            write_json(fixture["remediation_report"], report)

            remediation = fixture["remediation"]
            raw_job_path = remediation / "result.json"
            raw_job = json.loads(raw_job_path.read_text(encoding="utf-8"))
            raw_job["finished_at"] = "2026-07-24T02:00:00Z"
            write_json(raw_job_path, raw_job)
            raw_trial_path = remediation / attempt["trial_name"] / "result.json"
            raw_trial = json.loads(
                raw_trial_path.read_text(encoding="utf-8")
            )
            raw_trial["finished_at"] = attempt["finished_at"]
            write_json(raw_trial_path, raw_trial)
            seal_control(remediation)

            document = build_attestation(fixture)
            self.assertEqual(
                document["remediation_job"]["finished_at"],
                "2026-07-24T09:30:00+08:00",
            )
            self.assertNotEqual(
                document["remediation_job"]["finished_at"],
                report["jobs"][0]["finished_at"],
            )

    def test_rejects_naive_remediation_attempt_finish_time(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = build_fixture(Path(temporary))
            report = json.loads(
                fixture["remediation_report"].read_text(encoding="utf-8")
            )
            attempt = next(
                row["attempts"][0]
                for row in report["systems"][0]["tasks"]
                if row["attempts"]
            )
            attempt["finished_at"] = "2026-07-24T01:01:00"
            write_json(fixture["remediation_report"], report)
            raw_trial_path = (
                fixture["remediation"]
                / attempt["trial_name"]
                / "result.json"
            )
            raw_trial = json.loads(
                raw_trial_path.read_text(encoding="utf-8")
            )
            raw_trial["finished_at"] = attempt["finished_at"]
            write_json(raw_trial_path, raw_trial)
            seal_control(fixture["remediation"])

            with self.assertRaisesRegex(
                REMEDIATION.RemediationAttestationError,
                "offset-aware",
            ):
                build_attestation(fixture)

    def test_accepts_reward_zero_as_unresolved_scored_remediation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixture = build_fixture(root)
            set_remediation_reward(fixture, 0)

            document = build_attestation(fixture)
            self.assertEqual(document["coverage"]["resolved_case_count"], 0)
            self.assertEqual(document["coverage"]["unresolved_case_count"], 1)
            self.assertEqual(document["remediation_job"]["reward_one"], 0)
            self.assertEqual(document["remediation_job"]["reward_zero"], 1)
            self.assertEqual(document["cases"][0]["outcome"], "unresolved")

            attestation_path = root / "attestation.json"
            REMEDIATION.write_attestation(document, attestation_path)
            original_attestation = VERIFY.CONTROL_REMEDIATION_ATTESTATION
            original_summary = VERIFY.PUBLIC_CONTROL_SUMMARY
            try:
                VERIFY.CONTROL_REMEDIATION_ATTESTATION = attestation_path
                VERIFY.PUBLIC_CONTROL_SUMMARY = fixture["control_summary"]
                facts = VERIFY.verified_control_remediation()
                self.assertEqual(facts["resolved_cases"], 0)
                self.assertEqual(facts["unresolved_cases"], 1)
                self.assertEqual(facts["reward_one"], 0)
                self.assertEqual(facts["reward_zero"], 1)
            finally:
                VERIFY.CONTROL_REMEDIATION_ATTESTATION = original_attestation
                VERIFY.PUBLIC_CONTROL_SUMMARY = original_summary

    def test_builder_rejects_non_binary_scored_remediation_reward(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = build_fixture(Path(temporary))
            set_remediation_reward(fixture, 0.5)
            with self.assertRaisesRegex(
                REMEDIATION.RemediationAttestationError,
                "binary",
            ):
                build_attestation(fixture)

    def test_rejects_extra_or_missing_remediation_task(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = build_fixture(Path(temporary))
            report = json.loads(
                fixture["remediation_report"].read_text(encoding="utf-8")
            )
            extra = next(
                row
                for row in report["systems"][0]["tasks"]
                if not row["attempts"]
            )
            extra.update(
                {
                    "observed_attempts": 1,
                    "filled_expected_attempts": 1,
                    "missing_attempts": [],
                    "attempts": [
                        copy.deepcopy(
                            next(
                                row
                                for row in report["systems"][0]["tasks"]
                                if row["attempts"]
                            )["attempts"][0]
                        )
                    ],
                }
            )
            report["systems"][0]["matrix"]["filled_expected_cells"] = 2
            write_json(fixture["remediation_report"], report)
            with self.assertRaises(
                REMEDIATION.RemediationAttestationError
            ):
                build_attestation(fixture)

    def test_preserves_an_unresolved_terminal_remediation_exception(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = build_fixture(Path(temporary))
            remediation = fixture["remediation"]
            trial = next(
                path.parent
                for path in remediation.glob("*/result.json")
            )
            raw = json.loads(
                (trial / "result.json").read_text(encoding="utf-8")
            )
            raw["verifier_result"] = None
            raw["exception_info"] = {
                "exception_type": "VerifierTimeoutError",
                "exception_message": "synthetic remediation timeout",
            }
            write_json(trial / "result.json", raw)
            (trial / "verifier" / "reward.txt").unlink()

            job = json.loads(
                (remediation / "result.json").read_text(encoding="utf-8")
            )
            job["stats"]["n_errored_trials"] = 1
            write_json(remediation / "result.json", job)

            report = json.loads(
                fixture["remediation_report"].read_text(encoding="utf-8")
            )
            report["jobs"][0]["result_counts"]["n_errored_trials"] = 1
            attempt = next(
                row["attempts"][0]
                for row in report["systems"][0]["tasks"]
                if row["attempts"]
            )
            attempt.update(
                {
                    "status": "errored",
                    "reward": None,
                    "reward_map": {},
                    "reward_evidence": {
                        "valid": False,
                        "issues": [
                            "result.verifier_result has no numeric reward"
                        ],
                        "reward_file_value": None,
                    },
                    "valid_scored_result": False,
                    "exception": {
                        "kind": "VerifierTimeoutError",
                        "message": "synthetic remediation timeout",
                    },
                }
            )
            write_json(fixture["remediation_report"], report)
            seal_control(remediation)

            document = build_attestation(fixture)
            self.assertEqual(document["coverage"]["resolved_case_count"], 0)
            self.assertEqual(
                document["coverage"]["unresolved_case_count"],
                1,
            )
            self.assertEqual(document["remediation_job"]["exceptions"], 1)
            self.assertEqual(document["remediation_job"]["reward_one"], 0)
            self.assertEqual(document["remediation_job"]["reward_zero"], 0)

    def test_rejects_tampered_task_digest_or_raw_result(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = build_fixture(Path(temporary))
            report = json.loads(
                fixture["remediation_report"].read_text(encoding="utf-8")
            )
            selected = next(
                row
                for row in report["systems"][0]["tasks"]
                if row["attempts"]
            )
            selected["official_registry_ref"] = f"sha256:{'0' * 64}"
            write_json(fixture["remediation_report"], report)
            with self.assertRaisesRegex(
                REMEDIATION.RemediationAttestationError,
                "task provenance",
            ):
                build_attestation(fixture)

    def test_rejects_wrong_agent_or_reward(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = build_fixture(Path(temporary))
            report = json.loads(
                fixture["remediation_report"].read_text(encoding="utf-8")
            )
            selected = next(
                row
                for row in report["systems"][0]["tasks"]
                if row["attempts"]
            )
            selected["attempts"][0]["agent_name"] = "nop"
            write_json(fixture["remediation_report"], report)
            with self.assertRaisesRegex(
                REMEDIATION.RemediationAttestationError,
                "control role",
            ):
                build_attestation(fixture)

    def test_rejects_a_changed_remediation_verifier(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = build_fixture(Path(temporary))
            report = json.loads(
                fixture["remediation_report"].read_text(encoding="utf-8")
            )
            attempt = next(
                row["attempts"][0]
                for row in report["systems"][0]["tasks"]
                if row["attempts"]
            )
            attempt["evaluation_config"]["verifier"]["import_path"] = (
                "custom:AlwaysPassVerifier"
            )
            attempt["configuration_fingerprint"] = (
                configuration_fingerprint(
                    attempt["evaluation_config"],
                    attempt["job_run_profile"],
                )
            )
            write_json(fixture["remediation_report"], report)
            with self.assertRaisesRegex(
                REMEDIATION.RemediationAttestationError,
                "preserve the exact",
            ):
                build_attestation(fixture)

    def test_rejects_published_primary_summary_tampering(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = build_fixture(Path(temporary))
            summary = json.loads(
                fixture["control_summary"].read_text(encoding="utf-8")
            )
            summary["controls"]["oracle"]["exceptions"] = 0
            write_json(fixture["control_summary"], summary)
            with self.assertRaisesRegex(
                REMEDIATION.RemediationAttestationError,
                "differs from sealed",
            ):
                build_attestation(fixture)

    def test_public_verifier_recomputes_counts_policy_and_source_binding(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixture = build_fixture(root)
            document = build_attestation(fixture)
            attestation_path = root / "attestation.json"
            REMEDIATION.write_attestation(document, attestation_path)
            original_attestation = VERIFY.CONTROL_REMEDIATION_ATTESTATION
            original_summary = VERIFY.PUBLIC_CONTROL_SUMMARY
            try:
                VERIFY.CONTROL_REMEDIATION_ATTESTATION = attestation_path
                VERIFY.PUBLIC_CONTROL_SUMMARY = fixture["control_summary"]
                facts = VERIFY.verified_control_remediation()
                self.assertEqual(facts["targeted_cases"], 1)
                self.assertEqual(facts["resolved_cases"], 1)
                self.assertEqual(facts["reward_zero"], 0)

                tampered = copy.deepcopy(document)
                tampered["schema_version"] = 1
                REMEDIATION.write_attestation(tampered, attestation_path)
                with self.assertRaisesRegex(
                    VERIFY.ReleaseVerificationError,
                    "integer 2",
                ):
                    VERIFY.verified_control_remediation()

                tampered = copy.deepcopy(document)
                tampered["cases"][0]["remediation"]["reward"] = 0.5
                REMEDIATION.write_attestation(tampered, attestation_path)
                with self.assertRaisesRegex(
                    VERIFY.ReleaseVerificationError,
                    "binary",
                ):
                    VERIFY.verified_control_remediation()

                tampered = copy.deepcopy(document)
                tampered["cases"][0]["remediation"]["job_run_profile"][
                    "retry"
                ]["max_retries"] = 1
                REMEDIATION.write_attestation(tampered, attestation_path)
                with self.assertRaisesRegex(
                    VERIFY.ReleaseVerificationError,
                    "fingerprint",
                ):
                    VERIFY.verified_control_remediation()

                document["policy"]["affects_primary_control_summary"] = 0
                REMEDIATION.write_attestation(document, attestation_path)
                with self.assertRaisesRegex(
                    VERIFY.ReleaseVerificationError,
                    "policy",
                ):
                    VERIFY.verified_control_remediation()
            finally:
                VERIFY.CONTROL_REMEDIATION_ATTESTATION = original_attestation
                VERIFY.PUBLIC_CONTROL_SUMMARY = original_summary


if __name__ == "__main__":
    unittest.main()
