from __future__ import annotations

import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "tools" / "build_public_evidence.py"
SPEC = importlib.util.spec_from_file_location("build_public_evidence", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
PUBLIC_EVIDENCE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PUBLIC_EVIDENCE)

SOURCE_ROOT = (
    PROJECT_ROOT / "runs" / "demo" / "demo-03-codex-regex-log"
)
ENVIRONMENT_CONTEXT_TAG = "<environment" "_context>"
PRIVATE_CODEX_HOME = "/tmp/" "codex-home"
SYSTEM_SOURCE = "sys" "tem"
SYNTHETIC_CALL_ID = "call_" "SYNTHETIC123"
SYNTHETIC_API_CALL_ID = "api_call_" "SYNTHETIC"
TOOL_CALL_ID_KEY = "tool_call" "_id"
SOURCE_CALL_ID_KEY = "source_call" "_id"
API_CALL_ID_KEY = "api_call" "_id"
SESSION_ID_KEY = "session" "_id"
CODEX_TURN_ID_KEY = "codex_turn" "_id"
THREAD_ID_KEY = "thread" "_id"
ITEM_ID_KEY = "item" "_id"
FORBIDDEN_VALUE_PATTERNS = (
    re.compile(re.escape(PRIVATE_CODEX_HOME), re.IGNORECASE),
    re.compile(r"\b(?:api_)?call_[A-Za-z0-9_-]+\b"),
    re.compile(r"(?i)\b(?:thread|item)[_-]?id\b"),
)
FORBIDDEN_KEYS = {
    "api_call_id",
    "codex_turn_id",
    "item_id",
    "session_id",
    "source_call_id",
    "thread_id",
    "tool_call_id",
}


def json_objects(root: Path):
    for path in sorted(root.rglob("*.json")):
        yield path, json.loads(path.read_text(encoding="utf-8"))


def walk(value):
    yield value
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item)


def write_fixture_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def make_synthetic_job(root: Path) -> Path:
    """Create a minimal Harbor-shaped job without copying a real prompt."""

    trial = root / "synthetic-task__trial"
    agent_dir = trial / "agent"
    verifier_dir = trial / "verifier"
    artifacts_dir = trial / "artifacts"
    session_dir = agent_dir / "sessions" / "synthetic"

    job_config = {
        "job_name": "synthetic-job",
        "n_concurrent_trials": 1,
        "agents": [{"name": "codex", "model_name": "synthetic/model"}],
        "datasets": [{"path": "/synthetic/tasks"}],
    }
    trial_lock = {
        "schema_version": 1,
        "task": {
            "name": "synthetic-task",
            "source": "synthetic",
            "digest": f"sha256:{'1' * 64}",
        },
        "agent": {
            "name": "codex",
            "model_name": "synthetic/model",
        },
    }
    job_lock = {
        "schema_version": 2,
        "harbor": {
            "version": "0.20.0",
            "git_commit_hash": "synthetic-harbor-commit",
            "is_editable": False,
        },
        "trials": [trial_lock],
    }
    trial_result = {
        "id": "synthetic-trial-id",
        "task_name": "synthetic/synthetic-task",
        "trial_name": trial.name,
        "source": "synthetic",
        "task_checksum": "2" * 64,
        "agent_info": {
            "name": "codex",
            "version": "synthetic-version",
            "model_info": {
                "name": "model",
                "provider": "synthetic",
            },
        },
        "agent_result": {
            "n_input_tokens": 7,
            "n_cache_tokens": 2,
            "n_output_tokens": 3,
            "cost_usd": 0.0125,
        },
        "verifier_result": {"rewards": {"reward": 1.0}},
        "exception_info": None,
    }
    job_result = {
        "id": "synthetic-job-id",
        "n_total_trials": 1,
        "stats": {
            "n_completed_trials": 1,
            "n_errored_trials": 0,
            "n_input_tokens": 7,
            "n_cache_tokens": 2,
            "n_output_tokens": 3,
            "cost_usd": 0.0125,
        },
    }
    trajectory = {
        "schema_version": "ATIF-v1.7",
        SESSION_ID_KEY: "synthetic-private-session",
        "agent": {
            "name": "codex",
            "version": "synthetic-version",
            "model_name": "synthetic/model",
            "extra": {"cwd": "/app", "originator": "synthetic"},
        },
        "steps": [
            {
                "step_id": 1,
                "timestamp": "2026-01-01T00:00:00Z",
                "source": SYSTEM_SOURCE,
                "message": "Synthetic private runtime instruction.",
            },
            {
                "step_id": 2,
                "timestamp": "2026-01-01T00:00:01Z",
                "source": "user",
                "message": (
                    ENVIRONMENT_CONTEXT_TAG
                    + f"<cwd>{PRIVATE_CODEX_HOME}/private</cwd>"
                    + "</environment" "_context>"
                ),
            },
            {
                "step_id": 3,
                "timestamp": "2026-01-01T00:00:02Z",
                "source": "user",
                "message": "SYNTHETIC_TASK: create /app/result.txt",
            },
            {
                "step_id": 4,
                "timestamp": "2026-01-01T00:00:03Z",
                "source": "agent",
                "model_name": "synthetic/model",
                "message": "I will perform the synthetic action.",
                "tool_calls": [
                    {
                        TOOL_CALL_ID_KEY: SYNTHETIC_CALL_ID,
                        "function_name": "exec_command",
                        "arguments": {
                            "cmd": "printf synthetic > /app/result.txt",
                            "workdir": "/app",
                        },
                    }
                ],
                "observation": {
                    "results": [
                        {
                            SOURCE_CALL_ID_KEY: SYNTHETIC_CALL_ID,
                            "content": (
                                "Chunk ID: synthetic-chunk\n"
                                "Process exited with code 0\n"
                                "Output:\nsynthetic observation\n"
                            ),
                        }
                    ]
                },
                "metrics": {
                    "prompt_tokens": 7,
                    "completion_tokens": 3,
                    "cached_tokens": 2,
                    "extra": {
                        "reasoning_output_tokens": 1,
                        "total_tokens": 10,
                    },
                },
                "llm_call_count": 1,
                "extra": {
                    API_CALL_ID_KEY: SYNTHETIC_API_CALL_ID,
                    CODEX_TURN_ID_KEY: "synthetic-turn-id",
                    THREAD_ID_KEY: "synthetic-thread-id",
                    ITEM_ID_KEY: "synthetic-item-id",
                },
            },
        ],
        "final_metrics": {
            "total_prompt_tokens": 7,
            "total_cached_tokens": 2,
            "total_completion_tokens": 3,
            "total_cost_usd": 0.0125,
            "total_steps": 4,
            "extra": {
                "reasoning_output_tokens": 1,
                "total_tokens": 10,
            },
        },
    }

    write_fixture_json(root / "config.json", job_config)
    write_fixture_json(root / "lock.json", job_lock)
    write_fixture_json(root / "result.json", job_result)
    write_fixture_json(trial / "config.json", {"task": "synthetic-task"})
    write_fixture_json(trial / "lock.json", trial_lock)
    write_fixture_json(trial / "result.json", trial_result)
    write_fixture_json(agent_dir / "trajectory.json", trajectory)
    write_fixture_json(
        session_dir / "private.jsonl",
        {"synthetic_private_session_record": True},
    )
    (agent_dir / "codex.txt").write_text(
        "synthetic native agent log\n",
        encoding="utf-8",
        newline="\n",
    )
    write_fixture_json(
        verifier_dir / "ctrf.json",
        {
            "results": {
                "summary": {"tests": 1, "passed": 1, "failed": 0},
                "tests": [{"name": "synthetic-test", "status": "passed"}],
            }
        },
    )
    (verifier_dir / "reward.txt").write_text(
        "1\n",
        encoding="utf-8",
        newline="\n",
    )
    (verifier_dir / "test-stdout.txt").write_text(
        "synthetic verifier passed\n",
        encoding="utf-8",
        newline="\n",
    )
    write_fixture_json(
        artifacts_dir / "manifest.json",
        [
            {
                "source": "/synthetic/artifacts",
                "destination": "artifacts/synthetic",
                "type": "directory",
                "status": "empty",
            }
        ],
    )
    return root


def bundle_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def assert_no_private_identifiers(
    test_case: unittest.TestCase,
    root: Path,
) -> None:
    for _, value in json_objects(root):
        for item in walk(value):
            if isinstance(item, str):
                test_case.assertNotIn(item.lower(), FORBIDDEN_KEYS)
                for pattern in FORBIDDEN_VALUE_PATTERNS:
                    test_case.assertIsNone(pattern.search(item))


@unittest.skipUnless(
    SOURCE_ROOT.is_dir(),
    "private real-demo evidence is absent from this checkout",
)
class RealDemoPublicEvidenceIntegrationTests(unittest.TestCase):
    def build(self, output: Path):
        return PUBLIC_EVIDENCE.build_public_evidence(SOURCE_ROOT, output)

    def test_public_bundle_is_allow_listed_and_deterministic(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            first = temporary_root / "first"
            second = temporary_root / "second"
            self.build(first)
            self.build(second)

            first_files = bundle_bytes(first)
            second_files = bundle_bytes(second)
            self.assertEqual(first_files, second_files)

            expected = {
                "SHA256SUMS",
                "job/config.json",
                "job/lock.json",
                "job/result.json",
                "manifest.json",
                "redaction.json",
                "trial/agent/trajectory.public.json",
                "trial/artifacts/manifest.json",
                "trial/config.json",
                "trial/lock.json",
                "trial/result.json",
                "trial/verifier/ctrf.json",
                "trial/verifier/reward.txt",
                "trial/verifier/test-stdout.txt",
            }
            self.assertEqual(set(first_files), expected)
            self.assertFalse(any("sessions" in path for path in first_files))
            self.assertFalse(any(path.endswith("codex.txt") for path in first_files))

            trial_source = next(
                candidate
                for candidate in SOURCE_ROOT.iterdir()
                if candidate.is_dir()
                and (candidate / "agent" / "trajectory.json").is_file()
            )
            for filename in ("config.json", "lock.json", "result.json"):
                self.assertEqual(
                    (first / "job" / filename).read_bytes(),
                    (SOURCE_ROOT / filename).read_bytes(),
                )
                self.assertEqual(
                    (first / "trial" / filename).read_bytes(),
                    (trial_source / filename).read_bytes(),
                )

    def test_redaction_removes_private_context_and_preserves_results(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "public"
            manifest = self.build(output)
            trajectory = json.loads(
                (
                    output / "trial" / "agent" / "trajectory.public.json"
                ).read_text(encoding="utf-8")
            )

            sources = [step.get("source") for step in trajectory["steps"]]
            self.assertNotIn("system", sources)
            self.assertFalse(
                any(
                    step.get("source") == "user"
                    and str(step.get("message", "")).lstrip().startswith(
                        ENVIRONMENT_CONTEXT_TAG
                    )
                    for step in trajectory["steps"]
                )
            )
            self.assertIn("user", sources)
            self.assertIn("agent", sources)
            self.assertIn(
                "Write a regex expression",
                "\n".join(
                    str(step.get("message", ""))
                    for step in trajectory["steps"]
                ),
            )
            self.assertTrue(
                any(step.get("tool_calls") for step in trajectory["steps"])
            )
            self.assertTrue(
                any(step.get("observation") for step in trajectory["steps"])
            )
            self.assertTrue(
                all("extra" not in step for step in trajectory["steps"])
            )

            assert_no_private_identifiers(self, output)

            result = manifest["result"]
            self.assertEqual(result["reward"], 1.0)
            self.assertEqual(result["n_input_tokens"], 123365)
            self.assertEqual(result["n_cache_tokens"], 104064)
            self.assertEqual(result["n_output_tokens"], 6145)
            self.assertEqual(result["total_steps"], 10)
            self.assertEqual(len(trajectory["steps"]), 8)
            self.assertEqual(
                trajectory["final_metrics"]["total_prompt_tokens"],
                result["n_input_tokens"],
            )
            self.assertEqual(
                trajectory["final_metrics"]["total_cached_tokens"],
                result["n_cache_tokens"],
            )
            self.assertEqual(
                trajectory["final_metrics"]["total_completion_tokens"],
                result["n_output_tokens"],
            )

    def test_checksums_cover_manifest_and_all_payload_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "public"
            manifest = self.build(output)
            checksum_lines = (
                output / "SHA256SUMS"
            ).read_text(encoding="utf-8").splitlines()
            checksums = {
                line.split("  ", 1)[1]: line.split("  ", 1)[0]
                for line in checksum_lines
            }

            self.assertIn("manifest.json", checksums)
            self.assertNotIn("SHA256SUMS", checksums)
            self.assertEqual(
                set(checksums),
                {
                    path.relative_to(output).as_posix()
                    for path in output.rglob("*")
                    if path.is_file() and path.name != "SHA256SUMS"
                },
            )
            for path, digest in checksums.items():
                self.assertEqual(
                    PUBLIC_EVIDENCE.sha256_file(output / path),
                    digest,
                )
            self.assertEqual(
                manifest["file_count"],
                len(manifest["files"]),
            )


class SyntheticPublicEvidenceTests(unittest.TestCase):
    def test_redaction_red_lines_and_evidence_are_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            source = make_synthetic_job(temporary_root / "source")
            output = temporary_root / "public"
            manifest = PUBLIC_EVIDENCE.build_public_evidence(source, output)
            trajectory = json.loads(
                (
                    output / "trial" / "agent" / "trajectory.public.json"
                ).read_text(encoding="utf-8")
            )
            redaction = json.loads(
                (output / "redaction.json").read_text(encoding="utf-8")
            )

            self.assertNotIn("session_id", trajectory)
            self.assertNotIn("extra", trajectory["agent"])
            self.assertEqual(
                [step["source"] for step in trajectory["steps"]],
                ["user", "agent"],
            )
            self.assertEqual(
                trajectory["steps"][0]["message"],
                "SYNTHETIC_TASK: create /app/result.txt",
            )

            agent_step = trajectory["steps"][1]
            self.assertNotIn("extra", agent_step)
            self.assertEqual(
                agent_step["tool_calls"][0]["function_name"],
                "exec_command",
            )
            self.assertEqual(
                agent_step["tool_calls"][0]["arguments"]["cmd"],
                "printf synthetic > /app/result.txt",
            )
            self.assertNotIn("tool_call_id", agent_step["tool_calls"][0])
            observation = agent_step["observation"]["results"][0]
            self.assertNotIn("source_call_id", observation)
            self.assertIn("synthetic observation", observation["content"])
            self.assertIn("Chunk ID: [redacted]", observation["content"])
            self.assertEqual(
                agent_step["metrics"]["extra"]["reasoning_output_tokens"],
                1,
            )

            self.assertEqual(
                redaction["trajectory"]["original_step_count"],
                4,
            )
            self.assertEqual(
                redaction["trajectory"]["public_step_count"],
                2,
            )
            self.assertEqual(
                [row["original_step_id"] for row in redaction["trajectory"]["removed_steps"]],
                [1, 2],
            )
            self.assertEqual(
                trajectory["final_metrics"]["total_steps"],
                4,
            )
            self.assertEqual(
                trajectory["final_metrics"]["total_prompt_tokens"],
                7,
            )
            self.assertEqual(
                trajectory["final_metrics"]["total_cached_tokens"],
                2,
            )
            self.assertEqual(
                trajectory["final_metrics"]["total_completion_tokens"],
                3,
            )
            self.assertEqual(
                manifest["result"],
                {
                    "reward": 1.0,
                    "n_input_tokens": 7,
                    "n_cache_tokens": 2,
                    "n_output_tokens": 3,
                    "cost_usd": 0.0125,
                    "total_steps": 4,
                },
            )
            self.assertFalse(
                any("sessions" in path for path in bundle_bytes(output))
            )
            self.assertFalse(
                any(
                    path.endswith("codex.txt")
                    for path in bundle_bytes(output)
                )
            )
            assert_no_private_identifiers(self, output)

    def test_synthetic_bundle_is_deterministic_and_checksummed(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            source = make_synthetic_job(temporary_root / "source")
            first = temporary_root / "first"
            second = temporary_root / "second"
            first_manifest = PUBLIC_EVIDENCE.build_public_evidence(source, first)
            second_manifest = PUBLIC_EVIDENCE.build_public_evidence(
                source,
                second,
            )

            self.assertEqual(first_manifest, second_manifest)
            self.assertEqual(bundle_bytes(first), bundle_bytes(second))

            checksum_lines = (
                first / "SHA256SUMS"
            ).read_text(encoding="utf-8").splitlines()
            checksums = {
                line.split("  ", 1)[1]: line.split("  ", 1)[0]
                for line in checksum_lines
            }
            self.assertIn("manifest.json", checksums)
            self.assertNotIn("SHA256SUMS", checksums)
            self.assertEqual(
                set(checksums),
                {
                    path.relative_to(first).as_posix()
                    for path in first.rglob("*")
                    if path.is_file() and path.name != "SHA256SUMS"
                },
            )
            for path, digest in checksums.items():
                self.assertEqual(
                    PUBLIC_EVIDENCE.sha256_file(first / path),
                    digest,
                )
            self.assertEqual(
                first_manifest["file_count"],
                len(first_manifest["files"]),
            )


if __name__ == "__main__":
    unittest.main()
