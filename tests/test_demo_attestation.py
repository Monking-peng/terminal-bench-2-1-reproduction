from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "tools" / "build_demo_attestation.py"
SPEC = importlib.util.spec_from_file_location("build_demo_attestation", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
ATTEST = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ATTEST)


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def make_job(
    root: Path,
    *,
    task: str,
    agent: str,
    reward: float,
    artifact: bytes | None = None,
) -> Path:
    job = root / f"{agent}-{task}"
    trial = job / "trial"
    trial.mkdir(parents=True)
    write_json(
        trial / "result.json",
        {
            "task_name": f"terminal-bench/{task}",
            "task_checksum": "b" * 64,
            "agent_info": {"name": agent},
            "verifier_result": {"rewards": {"reward": reward}},
            "exception_info": None,
            "started_at": "2026-01-01T00:00:00Z",
            "finished_at": "2026-01-01T00:00:01.2344Z",
        },
    )
    write_json(
        trial / "lock.json",
        {
            "task": {
                "name": task,
                "source": "terminal-bench-2-1",
                "digest": f"sha256:{'a' * 64}",
            },
            "agent": {"name": agent},
        },
    )
    reward_path = trial / "verifier" / "reward.txt"
    reward_path.parent.mkdir()
    reward_path.write_text(f"{reward:g}\n", encoding="utf-8", newline="\n")
    if artifact is not None:
        artifact_path = trial / "artifacts" / "model.bin"
        artifact_path.parent.mkdir()
        artifact_path.write_bytes(artifact)
        write_json(
            trial / "artifacts" / "manifest.json",
            [
                {
                    "destination": "artifacts/model.bin",
                    "status": "ok",
                    "type": "file",
                }
            ],
        )
    return job


def make_manifest(root: Path) -> Path:
    names = ["regex-log", "train-fasttext"] + [
        f"fixture-task-{index:02d}" for index in range(87)
    ]
    path = root / "runtime-tasks.json"
    write_json(
        path,
        {
            "dataset": "terminal-bench/terminal-bench-2-1",
            "dataset_ref": f"sha256:{'c' * 64}",
            "declared_task_count": 89,
            "observed_task_count": 89,
            "tasks": [
                {
                    "directory_name": name,
                    "official_registry_ref": f"sha256:{'a' * 64}",
                    "harbor_task_checksum": "b" * 64,
                }
                for name in names
            ],
        },
    )
    return path


class DemoAttestationTests(unittest.TestCase):
    def test_synthetic_attestation_is_deterministic_and_excludes_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            oracle = make_job(
                root,
                task="regex-log",
                agent="oracle",
                reward=1.0,
            )
            nop = make_job(
                root,
                task="regex-log",
                agent="nop",
                reward=0.0,
            )
            artifact = make_job(
                root,
                task="train-fasttext",
                agent="oracle",
                reward=1.0,
                artifact=b"model-bytes",
            )
            manifest = make_manifest(root)
            first = ATTEST.build_attestation(
                oracle,
                nop,
                artifact,
                manifest_path=manifest,
            )
            second = ATTEST.build_attestation(
                oracle,
                nop,
                artifact,
                manifest_path=manifest,
            )
            self.assertEqual(first, second)
            self.assertEqual(first["controls"]["oracle"]["reward"], 1.0)
            self.assertEqual(first["controls"]["nop"]["reward"], 0.0)
            self.assertEqual(
                first["artifact_demo"]["artifact"]["size_bytes"],
                len(b"model-bytes"),
            )
            self.assertFalse(
                first["artifact_demo"]["artifact"]["distributed"]
            )
            self.assertEqual(
                first["source_binding"]["runtime_manifest_sha256"],
                ATTEST.sha256_file(manifest),
            )
            serialized = json.dumps(first, sort_keys=True)
            self.assertNotIn(str(root), serialized)
            self.assertNotIn("model-bytes", serialized)

    def test_manifest_task_identity_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            oracle = make_job(
                root,
                task="regex-log",
                agent="oracle",
                reward=1.0,
            )
            nop = make_job(
                root,
                task="regex-log",
                agent="nop",
                reward=0.0,
            )
            artifact = make_job(
                root,
                task="train-fasttext",
                agent="oracle",
                reward=1.0,
                artifact=b"model-bytes",
            )
            manifest = make_manifest(root)
            value = json.loads(manifest.read_text(encoding="utf-8"))
            value["tasks"][0]["harbor_task_checksum"] = "d" * 64
            write_json(manifest, value)
            with self.assertRaisesRegex(
                ATTEST.AttestationError,
                "runtime manifest",
            ):
                ATTEST.build_attestation(
                    oracle,
                    nop,
                    artifact,
                    manifest_path=manifest,
                )

    def test_reward_disagreement_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            job = make_job(
                root,
                task="regex-log",
                agent="oracle",
                reward=1.0,
            )
            reward_path = job / "trial" / "verifier" / "reward.txt"
            reward_path.write_text("0\n", encoding="utf-8", newline="\n")
            with self.assertRaisesRegex(
                ATTEST.AttestationError,
                "disagree",
            ):
                ATTEST.trial_claim(
                    job,
                    expected_task="regex-log",
                    expected_agent="oracle",
                    expected_reward=1.0,
                )

    def test_real_sources_match_committed_public_attestation(self):
        required = (
            ATTEST.DEFAULT_ORACLE_JOB,
            ATTEST.DEFAULT_NOP_JOB,
            ATTEST.DEFAULT_ARTIFACT_JOB,
        )
        if not all(path.is_dir() for path in required):
            self.skipTest("private demo sources are not available")
        actual = ATTEST.build_attestation(*required)
        committed = json.loads(
            ATTEST.DEFAULT_OUTPUT.read_text(encoding="utf-8")
        )
        self.assertEqual(actual, committed)


if __name__ == "__main__":
    unittest.main()
