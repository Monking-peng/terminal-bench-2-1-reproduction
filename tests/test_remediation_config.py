from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from tests.test_control_summary import make_control, seal_control, write_json


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "tools" / "build_remediation_config.py"
SPEC = importlib.util.spec_from_file_location(
    "build_remediation_config",
    SCRIPT,
)
assert SPEC is not None and SPEC.loader is not None
GENERATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GENERATOR)


def make_oracle_control(
    root: Path,
    exception_count: int,
) -> tuple[Path, Path, list[str]]:
    report_path, control_dir = make_control(root, "oracle")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    task_rows = report["systems"][0]["tasks"]
    exception_names = [row["name"] for row in task_rows[:exception_count]]

    for row in task_rows[:exception_count]:
        attempt = row["attempts"][0]
        relative_result = Path(attempt["result_path"])
        result_path = control_dir.joinpath(*relative_result.parts[1:])
        raw_result = json.loads(result_path.read_text(encoding="utf-8"))
        raw_result["verifier_result"] = None
        raw_result["exception_info"] = {
            "exception_type": "VerifierTimeoutError",
            "exception_message": f"synthetic timeout for {row['name']}",
        }
        write_json(result_path, raw_result)
        reward_path = result_path.parent / "verifier" / "reward.txt"
        reward_path.unlink()

        attempt.update(
            {
                "status": "errored",
                "reward": None,
                "reward_map": {},
                "reward_evidence": {
                    "valid": False,
                    "issues": [
                        "result.verifier_result has no numeric reward",
                    ],
                    "reward_file_value": None,
                },
                "valid_scored_result": False,
                "exception": {
                    "kind": "VerifierTimeoutError",
                    "message": f"synthetic timeout for {row['name']}",
                },
            }
        )

    raw_job_path = control_dir / "result.json"
    raw_job = json.loads(raw_job_path.read_text(encoding="utf-8"))
    raw_job["stats"]["n_errored_trials"] = exception_count
    write_json(raw_job_path, raw_job)

    report["status"] = "incomplete" if exception_count else "complete"
    report["jobs"][0]["result_counts"]["n_errored_trials"] = exception_count
    matrix = report["systems"][0]["matrix"]
    matrix["matrix_complete"] = exception_count == 0
    matrix["expected_slots_valid_scored"] = exception_count == 0
    write_json(report_path, report)
    seal_control(control_dir)
    return report_path, control_dir, exception_names


def selected_tasks(config_text: str) -> list[str]:
    return [
        line.removeprefix("      - ")
        for line in config_text.splitlines()
        if line.startswith("      - ")
    ]


class RemediationConfigTests(unittest.TestCase):
    def test_all_final_exceptions_are_selected_even_when_more_than_four(self):
        with tempfile.TemporaryDirectory() as temporary:
            report, control, expected = make_oracle_control(
                Path(temporary),
                exception_count=6,
            )
            tasks, config = GENERATOR.build_config(
                control_dir=control,
                report_path=report,
            )

            self.assertEqual(tasks, sorted(expected))
            self.assertIsNotNone(config)
            assert config is not None
            self.assertEqual(selected_tasks(config), sorted(expected))
            self.assertEqual(len(selected_tasks(config)), 6)

    def test_output_is_deterministic_exact_and_safely_configured(self):
        with tempfile.TemporaryDirectory() as temporary:
            report, control, expected = make_oracle_control(
                Path(temporary),
                exception_count=5,
            )
            first_tasks, first = GENERATOR.build_config(
                control_dir=control,
                report_path=report,
            )
            second_tasks, second = GENERATOR.build_config(
                control_dir=control,
                report_path=report,
            )

            self.assertEqual(first_tasks, second_tasks)
            self.assertEqual(first, second)
            assert first is not None
            self.assertTrue(first.endswith("\n"))
            self.assertNotIn("\r", first)
            self.assertIn("job_name: full-oracle-89-remediation\n", first)
            self.assertIn("n_attempts: 1\n", first)
            self.assertIn("n_concurrent_trials: 1\n", first)
            self.assertIn("retry:\n  max_retries: 0\n", first)
            self.assertIn("environment:\n  type: docker\n", first)
            self.assertIn("agents:\n  - name: oracle\n", first)
            self.assertEqual(selected_tasks(first), sorted(expected))

    def test_tampered_or_missing_report_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            report_path, control, _ = make_oracle_control(
                Path(temporary),
                exception_count=2,
            )
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report["systems"][0]["tasks"][0]["attempts"][0]["exception"] = None
            write_json(report_path, report)
            with self.assertRaisesRegex(
                GENERATOR.RemediationConfigError,
                "validation failed|differ",
            ):
                GENERATOR.build_config(
                    control_dir=control,
                    report_path=report_path,
                )

            report_path.unlink()
            with self.assertRaisesRegex(
                GENERATOR.RemediationConfigError,
                "missing|invalid",
            ):
                GENERATOR.build_config(
                    control_dir=control,
                    report_path=report_path,
                )

    def test_zero_exceptions_is_a_noop_and_never_writes_a_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report, control, _ = make_oracle_control(root, exception_count=0)
            output = root / "must-not-exist.yaml"

            tasks = GENERATOR.generate_config(
                control_dir=control,
                report_path=report,
                output_path=output,
            )

            self.assertEqual(tasks, [])
            self.assertFalse(output.exists())

    def test_atomic_writer_refuses_overwrite_and_check_detects_drift(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report, control, _ = make_oracle_control(root, exception_count=1)
            tasks, config = GENERATOR.build_config(
                control_dir=control,
                report_path=report,
            )
            self.assertEqual(len(tasks), 1)
            assert config is not None
            output = root / "remediation.yaml"
            GENERATOR.write_config(config, output)
            self.assertEqual(output.read_bytes(), config.encode("utf-8"))
            GENERATOR.check_config(config, output)

            with self.assertRaisesRegex(
                GENERATOR.RemediationConfigError,
                "already exists",
            ):
                GENERATOR.write_config(config, output)

            output.write_text("drift\n", encoding="utf-8")
            with self.assertRaisesRegex(
                GENERATOR.RemediationConfigError,
                "does not match",
            ):
                GENERATOR.check_config(config, output)

    def test_standard_entrypoint_is_dynamic_and_static_template_is_inert(self):
        demo = (PROJECT_ROOT / "demo.ps1").read_text(encoding="utf-8")
        template = (
            PROJECT_ROOT
            / "configs"
            / "full"
            / "05-oracle-first-run-exception-remediation.yaml"
        ).read_text(encoding="utf-8")
        runbook = (
            PROJECT_ROOT / "docs" / "demo-runbook.md"
        ).read_text(encoding="utf-8")

        self.assertIn(
            "remediate-oracle-exceptions requires -JobName",
            demo,
        )
        self.assertIn("tools\\build_remediation_config.py", demo)
        self.assertIn("--control-dir", demo)
        self.assertIn("--report", demo)
        self.assertIn("finally", demo)
        self.assertNotIn(
            "05-oracle-first-run-exception-remediation.yaml",
            demo,
        )
        self.assertIn(
            "      - __GENERATED_ONLY_DO_NOT_RUN__",
            template,
        )
        self.assertNotIn("task_names: []", template)
        self.assertIn(
            ".\\demo.ps1 -Action remediate-oracle-exceptions `\n"
            "    -JobName full-oracle-89-YYYYMMDD-HHMMSS",
            runbook.replace("\r\n", "\n"),
        )


if __name__ == "__main__":
    unittest.main()
