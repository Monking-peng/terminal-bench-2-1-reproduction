#!/usr/bin/env python3
"""Build a deterministic Terminal-Bench task/resource inventory."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import tomllib
from collections import Counter
from pathlib import Path
from typing import Any


try:
    from dirhash import dirhash
except ImportError:  # The runtime inventory is generated inside Harbor's venv.
    dirhash = None

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks-dir", required=True, type=Path)
    parser.add_argument("--registry-resolution", type=Path)
    parser.add_argument("--output-json", required=True, type=Path)
    parser.add_argument("--output-csv", required=True, type=Path)
    return parser.parse_args()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def tree_sha256(root: Path) -> str:
    """Hash relative paths, sizes, and content without depending on mtimes."""

    digest = hashlib.sha256()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        size = path.stat().st_size
        digest.update(relative)
        digest.update(b"\0")
        digest.update(str(size).encode("ascii"))
        digest.update(b"\0")
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


def count_files(path: Path) -> int:
    if not path.is_dir():
        return 0
    return sum(1 for item in path.rglob("*") if item.is_file())


def nested(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    current: Any = data
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current


def registry_info(path: Path | None) -> tuple[dict[str, Any], dict[str, str]]:
    if path is None:
        return {}, {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    refs = {
        item["name"]: item["ref"]
        for item in payload.get("tasks", [])
        if isinstance(item, dict) and item.get("name") and item.get("ref")
    }
    header = {
        "dataset": payload.get("dataset"),
        "dataset_ref": payload.get("dataset_ref"),
        "declared_task_count": payload.get("task_count"),
    }
    return header, refs


def load_task(task_dir: Path, official_ref: str | None) -> dict[str, Any]:
    config_path = task_dir / "task.toml"
    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    task = config.get("task", {})
    metadata = config.get("metadata", {})
    environment = config.get("environment", {})
    agent = config.get("agent", {})
    verifier = config.get("verifier", {})

    all_files = [item for item in task_dir.rglob("*") if item.is_file()]
    return {
        "directory_name": task_dir.name,
        "task_name": task.get("name"),
        "schema_version": config.get("schema_version"),
        "official_registry_ref": official_ref,
        "harbor_task_checksum": (
            dirhash(task_dir, "sha256")
            if dirhash is not None
            else None
        ),
        "task_toml_sha256": file_sha256(config_path),
        "tree_sha256": tree_sha256(task_dir),
        "file_count": len(all_files),
        "package_size_bytes": sum(item.stat().st_size for item in all_files),
        "difficulty": metadata.get("difficulty"),
        "category": metadata.get("category"),
        "tags": metadata.get("tags", task.get("keywords", [])),
        "expert_time_estimate_min": metadata.get("expert_time_estimate_min"),
        "junior_time_estimate_min": metadata.get("junior_time_estimate_min"),
        "agent_timeout_sec": agent.get("timeout_sec"),
        "verifier_timeout_sec": verifier.get("timeout_sec"),
        "docker_image": environment.get("docker_image"),
        "cpus": environment.get("cpus"),
        "memory_mb": environment.get("memory_mb"),
        "storage_mb": environment.get("storage_mb"),
        "gpus": environment.get("gpus"),
        "allow_internet": environment.get("allow_internet"),
        "mcp_server_count": len(environment.get("mcp_servers", [])),
        "test_file_count": count_files(task_dir / "tests"),
        "solution_file_count": count_files(task_dir / "solution"),
    }


def counter_dict(values: list[Any]) -> dict[str, int]:
    return {
        str(key): value
        for key, value in sorted(Counter(values).items(), key=lambda item: str(item[0]))
    }


def portable_source_path(path: Path) -> str:
    try:
        return path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def main() -> int:
    args = parse_args()
    tasks_dir = args.tasks_dir.resolve()
    if not tasks_dir.is_dir():
        raise SystemExit(f"Task directory does not exist: {tasks_dir}")

    registry_header, official_refs = registry_info(args.registry_resolution)
    task_dirs = sorted(
        item
        for item in tasks_dir.iterdir()
        if item.is_dir() and (item / "task.toml").is_file()
    )
    tasks = [load_task(item, official_refs.get(item.name)) for item in task_dirs]
    missing_refs = sorted(item["directory_name"] for item in tasks if not item["official_registry_ref"])
    extra_refs = sorted(set(official_refs) - {item["directory_name"] for item in tasks})

    payload = {
        "format": "tb21-local-task-inventory-v1",
        "source_tasks_dir": portable_source_path(tasks_dir),
        **registry_header,
        "observed_task_count": len(tasks),
        "integrity": {
            "tasks_missing_official_ref": missing_refs,
            "official_refs_missing_task": extra_refs,
        },
        "resource_summary": {
            "cpu_counts": counter_dict([item["cpus"] for item in tasks]),
            "memory_mb_counts": counter_dict([item["memory_mb"] for item in tasks]),
            "storage_mb_counts": counter_dict([item["storage_mb"] for item in tasks]),
            "gpu_counts": counter_dict([item["gpus"] for item in tasks]),
            "allow_internet_counts": counter_dict([item["allow_internet"] for item in tasks]),
            "difficulty_counts": counter_dict([item["difficulty"] for item in tasks]),
            "category_counts": counter_dict([item["category"] for item in tasks]),
            "tasks_with_tests": sum(item["test_file_count"] > 0 for item in tasks),
            "tasks_with_solutions": sum(item["solution_file_count"] > 0 for item in tasks),
        },
        "tasks": tasks,
    }

    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    fieldnames = list(tasks[0]) if tasks else []
    with args.output_csv.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=fieldnames,
            lineterminator="\n",
        )
        writer.writeheader()
        for task in tasks:
            row = dict(task)
            row["tags"] = "|".join(str(tag) for tag in row["tags"])
            writer.writerow(row)

    print(
        json.dumps(
            {
                "tasks": len(tasks),
                "missing_refs": missing_refs,
                "extra_refs": extra_refs,
                "json": os.fspath(args.output_json),
                "csv": os.fspath(args.output_csv),
            },
            ensure_ascii=False,
        )
    )
    return 0 if not missing_refs and not extra_refs else 2


if __name__ == "__main__":
    raise SystemExit(main())
