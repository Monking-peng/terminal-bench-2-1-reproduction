#!/usr/bin/env python3
"""Build a deterministic public attestation for local demo controls/artifacts.

The attestation publishes facts and source-file digests only. It never copies
the official task data, raw logs, agent sessions, or the generated model.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ORACLE_JOB = (
    PROJECT_ROOT / "runs" / "demo" / "demo-01-oracle-regex-log"
)
DEFAULT_NOP_JOB = PROJECT_ROOT / "runs" / "demo" / "demo-02-nop-regex-log"
DEFAULT_ARTIFACT_JOB = (
    PROJECT_ROOT
    / "runs"
    / "demo"
    / "demo-oracle-train-fasttext-20260724-174003"
)
DEFAULT_OUTPUT = (
    PROJECT_ROOT
    / "evidence"
    / "public"
    / "demo"
    / "system-control-artifact-attestation.json"
)
DEFAULT_RUNTIME_MANIFEST = (
    PROJECT_ROOT
    / "manifests"
    / "terminal-bench-2-1-runtime-tasks.json"
)


class AttestationError(ValueError):
    """Raised when a private source cannot support the public claim."""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oracle-job", type=Path, default=DEFAULT_ORACLE_JOB)
    parser.add_argument("--nop-job", type=Path, default=DEFAULT_NOP_JOB)
    parser.add_argument(
        "--artifact-job",
        type=Path,
        default=DEFAULT_ARTIFACT_JOB,
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--runtime-manifest",
        type=Path,
        default=DEFAULT_RUNTIME_MANIFEST,
    )
    return parser.parse_args()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AttestationError(f"cannot read JSON source: {path.name}") from error


def one_trial(job_root: Path) -> Path:
    if job_root.is_symlink() or not job_root.is_dir():
        raise AttestationError(f"job source is not a regular directory: {job_root}")
    trials = sorted(
        path
        for path in job_root.iterdir()
        if path.is_dir() and (path / "result.json").is_file()
    )
    if len(trials) != 1:
        raise AttestationError(
            f"expected exactly one trial in {job_root.name}, found {len(trials)}"
        )
    if trials[0].is_symlink():
        raise AttestationError("trial source must not be a symlink")
    return trials[0]


def parse_timestamp(value: object, label: str) -> datetime:
    if not isinstance(value, str):
        raise AttestationError(f"{label} is not an ISO timestamp")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise AttestationError(f"{label} is not an ISO timestamp") from error


def source_hashes(trial: Path, include_artifact_manifest: bool) -> dict[str, str]:
    names = ["lock.json", "result.json", "verifier/reward.txt"]
    if include_artifact_manifest:
        names.append("artifacts/manifest.json")
    hashes: dict[str, str] = {}
    for name in names:
        path = trial / name
        if path.is_symlink() or not path.is_file():
            raise AttestationError(f"missing regular source file: {name}")
        hashes[name] = sha256_file(path)
    return hashes


def official_task_truth(manifest_path: Path) -> dict[str, object]:
    manifest = read_json(manifest_path)
    if not isinstance(manifest, dict):
        raise AttestationError("runtime task manifest is not an object")
    rows = manifest.get("tasks")
    if (
        manifest.get("dataset") != "terminal-bench/terminal-bench-2-1"
        or not isinstance(manifest.get("dataset_ref"), str)
        or manifest.get("declared_task_count") != 89
        or manifest.get("observed_task_count") != 89
        or not isinstance(rows, list)
        or len(rows) != 89
    ):
        raise AttestationError("runtime task manifest identity is invalid")

    tasks: dict[str, dict[str, str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise AttestationError("runtime task manifest row is not an object")
        name = row.get("directory_name")
        package_digest = row.get("official_registry_ref")
        checksum = row.get("harbor_task_checksum")
        if (
            not isinstance(name, str)
            or name in tasks
            or not isinstance(package_digest, str)
            or not package_digest.startswith("sha256:")
            or len(package_digest) != 71
            or not isinstance(checksum, str)
            or len(checksum) != 64
        ):
            raise AttestationError("runtime task manifest row is malformed")
        tasks[name] = {
            "task_package_digest": package_digest,
            "task_checksum": checksum,
        }
    return {
        "dataset_ref": manifest["dataset_ref"],
        "manifest_sha256": sha256_file(manifest_path),
        "tasks": tasks,
    }


def trial_claim(
    job_root: Path,
    *,
    expected_task: str,
    expected_agent: str,
    expected_reward: float,
    expected_task_package_digest: str | None = None,
    expected_task_checksum: str | None = None,
    artifact_name: str | None = None,
) -> dict[str, object]:
    trial = one_trial(job_root)
    result = read_json(trial / "result.json")
    lock = read_json(trial / "lock.json")

    if not isinstance(result, dict) or not isinstance(lock, dict):
        raise AttestationError("trial result and lock must be JSON objects")
    task_name = str(result.get("task_name", "")).split("/")[-1]
    result_agent = result.get("agent_info", {}).get("name")
    lock_task = lock.get("task", {})
    lock_agent = lock.get("agent", {})
    reward = result.get("verifier_result", {}).get("rewards", {}).get("reward")
    exception = result.get("exception_info")

    checks = (
        (task_name == expected_task, "unexpected result task"),
        (lock_task.get("name") == expected_task, "unexpected lock task"),
        (
            lock_task.get("source") == "terminal-bench-2-1",
            "unexpected task source",
        ),
        (result_agent == expected_agent, "unexpected result agent"),
        (lock_agent.get("name") == expected_agent, "unexpected lock agent"),
        (exception is None, "attested trial has an exception"),
        (reward == expected_reward, "unexpected result reward"),
    )
    for condition, message in checks:
        if not condition:
            raise AttestationError(message)

    reward_text = (trial / "verifier" / "reward.txt").read_text(
        encoding="utf-8"
    ).strip()
    try:
        verifier_reward = float(reward_text)
    except ValueError as error:
        raise AttestationError("reward.txt is not numeric") from error
    if verifier_reward != expected_reward:
        raise AttestationError("result reward and reward.txt disagree")

    started = parse_timestamp(result.get("started_at"), "started_at")
    finished = parse_timestamp(result.get("finished_at"), "finished_at")
    duration_seconds = round((finished - started).total_seconds(), 3)
    if duration_seconds < 0:
        raise AttestationError("trial duration is negative")

    task_digest = lock_task.get("digest")
    task_checksum = result.get("task_checksum")
    if (
        not isinstance(task_digest, str)
        or not task_digest.startswith("sha256:")
        or len(task_digest) != 71
        or not isinstance(task_checksum, str)
        or len(task_checksum) != 64
    ):
        raise AttestationError("task digest/checksum is malformed")
    if (
        expected_task_package_digest is not None
        and task_digest != expected_task_package_digest
    ):
        raise AttestationError("trial package digest differs from runtime manifest")
    if (
        expected_task_checksum is not None
        and task_checksum != expected_task_checksum
    ):
        raise AttestationError("trial checksum differs from runtime manifest")

    claim: dict[str, object] = {
        "task": expected_task,
        "agent": expected_agent,
        "reward": expected_reward,
        "exception": None,
        "duration_seconds": duration_seconds,
        "task_package_digest": task_digest,
        "task_checksum": task_checksum,
        "source_file_sha256": source_hashes(
            trial,
            include_artifact_manifest=artifact_name is not None,
        ),
    }

    if artifact_name is not None:
        artifact = trial / "artifacts" / artifact_name
        if artifact.is_symlink() or not artifact.is_file():
            raise AttestationError("declared artifact is missing or not regular")
        manifest = read_json(trial / "artifacts" / "manifest.json")
        if not isinstance(manifest, list):
            raise AttestationError("artifact manifest is not a list")
        expected_destination = f"artifacts/{artifact_name}"
        if not any(
            isinstance(item, dict)
            and item.get("destination") == expected_destination
            and item.get("type") == "file"
            and item.get("status") == "ok"
            for item in manifest
        ):
            raise AttestationError("artifact manifest does not attest the file")
        claim["artifact"] = {
            "name": artifact_name,
            "size_bytes": artifact.stat().st_size,
            "sha256": sha256_file(artifact),
            "distributed": False,
        }
    return claim


def build_attestation(
    oracle_job: Path,
    nop_job: Path,
    artifact_job: Path,
    *,
    manifest_path: Path = DEFAULT_RUNTIME_MANIFEST,
) -> dict[str, object]:
    official = official_task_truth(manifest_path)
    tasks = official["tasks"]
    if not isinstance(tasks, dict):
        raise AttestationError("runtime task truth is malformed")
    try:
        regex_truth = tasks["regex-log"]
        artifact_truth = tasks["train-fasttext"]
    except KeyError as error:
        raise AttestationError("runtime manifest is missing a demo task") from error
    return {
        "schema_version": 1,
        "artifact_kind": "public-fact-attestation",
        "purpose": (
            "bind public demo claims to sealed local results without "
            "redistributing official task data, raw sessions, or model binaries"
        ),
        "source_binding": {
            "dataset_ref": official["dataset_ref"],
            "runtime_manifest_sha256": official["manifest_sha256"],
        },
        "controls": {
            "oracle": trial_claim(
                oracle_job,
                expected_task="regex-log",
                expected_agent="oracle",
                expected_reward=1.0,
                expected_task_package_digest=regex_truth[
                    "task_package_digest"
                ],
                expected_task_checksum=regex_truth["task_checksum"],
            ),
            "nop": trial_claim(
                nop_job,
                expected_task="regex-log",
                expected_agent="nop",
                expected_reward=0.0,
                expected_task_package_digest=regex_truth[
                    "task_package_digest"
                ],
                expected_task_checksum=regex_truth["task_checksum"],
            ),
        },
        "artifact_demo": trial_claim(
            artifact_job,
            expected_task="train-fasttext",
            expected_agent="oracle",
            expected_reward=1.0,
            expected_task_package_digest=artifact_truth[
                "task_package_digest"
            ],
            expected_task_checksum=artifact_truth["task_checksum"],
            artifact_name="model.bin",
        ),
    }


def write_attestation(document: dict[str, object], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> int:
    args = parse_args()
    document = build_attestation(
        args.oracle_job,
        args.nop_job,
        args.artifact_job,
        manifest_path=args.runtime_manifest,
    )
    write_attestation(document, args.output)
    print(
        "public demo attestation built: "
        f"controls={len(document['controls'])}, output={args.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
