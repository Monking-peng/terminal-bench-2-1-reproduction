from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "build_full_matrix_report.py"
SPEC = importlib.util.spec_from_file_location("build_full_matrix_report", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
REPORT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REPORT)


def evaluation_config(
    *,
    agent: str,
    model: str | None,
    version: str | None = None,
    reasoning: str | None = None,
    environment: str = "docker",
) -> dict:
    kwargs = {}
    if version is not None:
        kwargs["version"] = version
    if reasoning is not None:
        kwargs["reasoning_effort"] = reasoning
    return REPORT.normalized_evaluation_config(
        {
            "agent": {
                "name": agent,
                "model_name": model,
                "kwargs": kwargs,
            },
            "environment": {"type": environment},
            "verifier": {"disable": False},
        }
    )


def manifest_tasks() -> list[dict]:
    return [
        {
            "name": f"task-{index:03d}",
            "qualified_name": f"terminal-bench/task-{index:03d}",
            "difficulty": "medium",
            "category": "test",
            "official_registry_ref": f"sha256:{index:064x}",
            "harbor_task_checksum": f"{index + 1:064x}",
        }
        for index in range(REPORT.OFFICIAL_TASK_COUNT)
    ]


def trial(
    *,
    task_name: str,
    attempt: int,
    config: dict,
    agent: str,
    model: str | None,
    status: str = "completed_scored",
    valid_scored: bool = True,
    provenance_valid: bool = True,
) -> dict:
    fingerprint = REPORT.configuration_fingerprint(config)
    observed_version = config["agent"]["kwargs"].get("version", "1.2.3")
    return {
        "trial_id": f"{task_name}-{attempt}",
        "trial_name": f"{task_name}__{attempt}",
        "job_name": "job",
        "system_id": REPORT.system_id(agent, model, fingerprint),
        "agent_name": agent,
        "agent_versions": [observed_version],
        "model_name": model,
        "evaluation_config": config,
        "configuration_fingerprint": fingerprint,
        "task_name": task_name,
        "raw_task_name": f"terminal-bench/{task_name}",
        "status": status,
        "reward": 1.0,
        "reward_map": {"reward": 1.0},
        "reward_evidence": {"valid": valid_scored, "issues": []},
        "valid_scored_result": valid_scored,
        "exception": None if status == "completed_scored" else {"kind": "Error"},
        "started_at": f"2026-01-01T00:{attempt:02d}:00Z",
        "finished_at": f"2026-01-01T00:{attempt:02d}:01Z",
        "duration_seconds": 1.0,
        "usage": {},
        "provenance": {
            "valid": provenance_valid,
            "issues": [] if provenance_valid else ["tampered"],
            "task": {"task_checksum": f"{int(task_name[-3:]) + 1:064x}"},
            "job": {"valid": True},
        },
        "result_path": f"job/{task_name}__{attempt}/result.json",
        "_sort_timestamp": REPORT.parse_timestamp(
            f"2026-01-01T00:{attempt:02d}:00Z"
        ),
    }


class FullMatrixReportTests(unittest.TestCase):
    def test_configuration_fingerprint_separates_material_settings(self):
        base = evaluation_config(
            agent="codex",
            model="openai/gpt-5.5",
            version="0.125.0",
            reasoning="xhigh",
        )
        lower_reasoning = evaluation_config(
            agent="codex",
            model="openai/gpt-5.5",
            version="0.125.0",
            reasoning="high",
        )
        daytona = evaluation_config(
            agent="codex",
            model="openai/gpt-5.5",
            version="0.125.0",
            reasoning="xhigh",
            environment="daytona",
        )
        self.assertNotEqual(
            REPORT.configuration_fingerprint(base),
            REPORT.configuration_fingerprint(lower_reasoning),
        )
        self.assertNotEqual(
            REPORT.configuration_fingerprint(base),
            REPORT.configuration_fingerprint(daytona),
        )

    def test_trial_integrity_rejects_wrong_official_digest(self):
        config = evaluation_config(agent="oracle", model=None)
        manifest = {
            "name": "regex-log",
            "official_registry_ref": "sha256:" + "a" * 64,
            "harbor_task_checksum": "b" * 64,
        }
        result = {
            "source": REPORT.OFFICIAL_TASK_SOURCE,
            "task_checksum": "b" * 64,
            "config": {
                **config,
                "task": {"source": REPORT.OFFICIAL_TASK_SOURCE},
            },
        }
        lock = {
            "schema_version": 1,
            "task": {
                "name": "regex-log",
                "source": REPORT.OFFICIAL_TASK_SOURCE,
                "digest": "sha256:" + "c" * 64,
            },
            "agent": config["agent"],
        }
        with tempfile.TemporaryDirectory() as temporary:
            trial_dir = Path(temporary)
            (trial_dir / "lock.json").write_text(
                json.dumps(lock),
                encoding="utf-8",
            )
            integrity = REPORT.trial_integrity(
                result=result,
                trial_dir=trial_dir,
                canonical_task="regex-log",
                manifest_task=manifest,
                evaluation_config=config,
            )
        self.assertFalse(integrity["valid"])
        self.assertTrue(
            any("digest mismatch" in issue for issue in integrity["issues"])
        )

    def test_oracle_complete_matrix_is_control_not_benchmark_score(self):
        tasks = manifest_tasks()
        config = evaluation_config(agent="oracle", model=None)
        trials = [
            trial(
                task_name=task["name"],
                attempt=1,
                config=config,
                agent="oracle",
                model=None,
            )
            for task in tasks
        ]
        configured = {
            "agent_name": "oracle",
            "model_name": None,
            "configuration_fingerprint": REPORT.configuration_fingerprint(config),
            "evaluation_config": config,
            "configured_jobs": {"job"},
        }
        system = REPORT.build_system_report(
            configured,
            trials,
            tasks,
            expected_attempts=1,
            manifest_is_official=True,
        )
        self.assertTrue(system["matrix"]["matrix_complete"])
        self.assertEqual(system["run_role"], "oracle-health-check")
        self.assertFalse(system["benchmark_score"]["available"])
        self.assertFalse(
            system["reproduction"]["qualifies_as_full_agent_benchmark"]
        )

    def test_exception_with_numeric_reward_cannot_complete_matrix(self):
        tasks = manifest_tasks()
        config = evaluation_config(
            agent="codex",
            model="openai/gpt-5.5",
            version="0.125.0",
            reasoning="xhigh",
        )
        trials = []
        for task_row in tasks:
            for attempt in range(1, REPORT.MIN_LEADERBOARD_ATTEMPTS + 1):
                kwargs = {}
                if task_row["name"] == "task-000" and attempt == 1:
                    kwargs = {
                        "status": "errored",
                        "valid_scored": False,
                    }
                trials.append(
                    trial(
                        task_name=task_row["name"],
                        attempt=attempt,
                        config=config,
                        agent="codex",
                        model="openai/gpt-5.5",
                        **kwargs,
                    )
                )
        configured = {
            "agent_name": "codex",
            "model_name": "openai/gpt-5.5",
            "configuration_fingerprint": REPORT.configuration_fingerprint(config),
            "evaluation_config": config,
            "configured_jobs": {"job"},
        }
        system = REPORT.build_system_report(
            configured,
            trials,
            tasks,
            expected_attempts=REPORT.MIN_LEADERBOARD_ATTEMPTS,
            manifest_is_official=True,
        )
        self.assertTrue(system["matrix"]["matrix_shape_complete"])
        self.assertFalse(system["matrix"]["matrix_complete"])
        self.assertFalse(system["benchmark_score"]["available"])
        self.assertEqual(system["status"], "invalid_complete_shape")

    def test_strict_five_attempt_model_matrix_gets_local_score_only(self):
        tasks = manifest_tasks()
        config = evaluation_config(
            agent="codex",
            model="openai/gpt-5.5",
            version="0.125.0",
            reasoning="xhigh",
        )
        trials = [
            trial(
                task_name=task_row["name"],
                attempt=attempt,
                config=config,
                agent="codex",
                model="openai/gpt-5.5",
            )
            for task_row in tasks
            for attempt in range(1, REPORT.MIN_LEADERBOARD_ATTEMPTS + 1)
        ]
        configured = {
            "agent_name": "codex",
            "model_name": "openai/gpt-5.5",
            "configuration_fingerprint": REPORT.configuration_fingerprint(config),
            "evaluation_config": config,
            "configured_jobs": {"job"},
        }
        system = REPORT.build_system_report(
            configured,
            trials,
            tasks,
            expected_attempts=REPORT.MIN_LEADERBOARD_ATTEMPTS,
            manifest_is_official=True,
        )
        self.assertTrue(system["matrix"]["matrix_complete"])
        self.assertTrue(system["benchmark_score"]["available"])
        self.assertTrue(
            system["reproduction"]["qualifies_as_full_agent_benchmark"]
        )
        self.assertFalse(
            system["reproduction"][
                "official_leaderboard_reproduction_complete"
            ]
        )


if __name__ == "__main__":
    unittest.main()
