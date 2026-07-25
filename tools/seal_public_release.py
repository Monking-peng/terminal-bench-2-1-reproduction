#!/usr/bin/env python3
"""Seal one complete public release locally without creating any remote."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONTROL_NAME_PATTERNS = {
    "Oracle": re.compile(r"^full-oracle-89-[A-Za-z0-9._-]+$"),
    "Nop": re.compile(r"^full-nop-89-[A-Za-z0-9._-]+$"),
    "remediation": re.compile(
        r"^full-oracle-89-remediation-[A-Za-z0-9._-]+$"
    ),
}
SAFE_VERSION_PATTERN = re.compile(
    r"v?[0-9A-Za-z][0-9A-Za-z._-]*"
)
CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


class SealPublicReleaseError(ValueError):
    """Raised when a complete local public release cannot be sealed."""


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _is_reparse_point(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    if callable(is_junction) and is_junction():
        return True
    try:
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(
        attributes
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _reject_reparse_ancestors(path: Path, label: str) -> None:
    candidate = path.absolute()
    while True:
        if _is_reparse_point(candidate):
            raise SealPublicReleaseError(
                f"{label} path traverses a symlink, junction, or reparse "
                f"point: {candidate}"
            )
        parent = candidate.parent
        if parent == candidate:
            break
        candidate = parent


def _safe_version(version: str) -> str:
    if (
        version != version.strip()
        or SAFE_VERSION_PATTERN.fullmatch(version) is None
        or ".." in version
    ):
        raise SealPublicReleaseError(
            f"unsafe release version: {version!r}"
        )
    return version


def _safe_identity(value: str, label: str) -> str:
    if (
        not value
        or value != value.strip()
        or len(value) > 320
        or CONTROL_CHARACTERS.search(value)
    ):
        raise SealPublicReleaseError(f"unsafe {label}: {value!r}")
    if label == "Git email" and (
        value.count("@") != 1
        or any(character.isspace() for character in value)
    ):
        raise SealPublicReleaseError(f"unsafe {label}: {value!r}")
    return value


def _existing_path(
    path: Path,
    label: str,
    *,
    directory: bool,
) -> Path:
    candidate = Path(path)
    if candidate.is_symlink():
        raise SealPublicReleaseError(f"{label} must not be a symlink: {candidate}")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as error:
        kind = "directory" if directory else "file"
        raise SealPublicReleaseError(
            f"{label} {kind} is missing: {candidate}"
        ) from error
    valid = resolved.is_dir() if directory else resolved.is_file()
    if not valid:
        kind = "directory" if directory else "file"
        raise SealPublicReleaseError(
            f"{label} is not a regular {kind}: {resolved}"
        )
    return resolved


def _control_directory(path: Path, label: str) -> Path:
    resolved = _existing_path(path, label, directory=True)
    pattern = CONTROL_NAME_PATTERNS[label]
    if pattern.fullmatch(resolved.name) is None:
        raise SealPublicReleaseError(
            f"{label} directory name is not an immutable full export: "
            f"{resolved.name}"
        )
    return resolved


def _output_directory(path: Path, label: str) -> tuple[Path, bool]:
    candidate = Path(path)
    _reject_reparse_ancestors(candidate, f"{label} directory")
    resolved = candidate.resolve(strict=False)
    existed_empty = False
    if candidate.exists():
        if not candidate.is_dir():
            raise SealPublicReleaseError(
                f"{label} output is not a directory: {candidate}"
            )
        try:
            next(candidate.iterdir())
        except StopIteration:
            existed_empty = True
        else:
            raise SealPublicReleaseError(
                f"refusing to overwrite: {label} directory must be new or "
                f"empty: {resolved}"
            )
    return resolved, existed_empty


def _load_tool(project_root: Path, filename: str) -> Any:
    path = project_root / "tools" / filename
    if not path.is_file() or path.is_symlink():
        raise SealPublicReleaseError(f"required release tool is missing: {path}")
    module_name = f"_tb21_seal_{path.stem}_{abs(hash(path))}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise SealPublicReleaseError(f"cannot load release tool: {path}")
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def _run(
    arguments: list[str],
    *,
    cwd: Path,
    label: str,
    environment: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(
            arguments,
            cwd=cwd,
            env=environment,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as error:
        raise SealPublicReleaseError(f"{label} could not start: {error}") from error
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise SealPublicReleaseError(
            f"{label} failed with exit code {completed.returncode}: "
            f"{detail or 'no diagnostic output'}"
        )
    return completed


def _controlled_git_environment(staging_dir: Path) -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("GIT_")
    }
    git_dir = staging_dir / ".git"
    hooks_dir = git_dir / "seal-empty-hooks"
    attributes_file = git_dir / "seal-empty-attributes"
    if git_dir.exists() and (
        _is_reparse_point(git_dir) or not git_dir.is_dir()
    ):
        raise SealPublicReleaseError(
            f"staging .git must be a real local directory: {git_dir}"
        )
    if git_dir.is_dir():
        hooks_dir.mkdir(exist_ok=True)
        attributes_file.touch(exist_ok=True)
    environment.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "core.hooksPath",
            "GIT_CONFIG_VALUE_0": str(hooks_dir.resolve(strict=False)),
            "GIT_CONFIG_KEY_1": "core.attributesFile",
            "GIT_CONFIG_VALUE_1": str(
                attributes_file.resolve(strict=False)
            ),
        }
    )
    return environment


def _git(staging_dir: Path, *arguments: str) -> str:
    completed = _run(
        ["git", *arguments],
        cwd=staging_dir,
        label=f"git {' '.join(arguments)}",
        environment=_controlled_git_environment(staging_dir),
    )
    return completed.stdout.strip()


def _initialize_release_git(
    staging_dir: Path,
    *,
    version: str,
    git_name: str,
    git_email: str,
) -> None:
    _git(staging_dir, "init", "--initial-branch=main")
    _git(staging_dir, "config", "--local", "core.autocrlf", "false")
    _git(staging_dir, "config", "--local", "user.name", git_name)
    _git(staging_dir, "config", "--local", "user.email", git_email)
    if (
        _git(staging_dir, "config", "--local", "--get", "user.name")
        != git_name
        or _git(
            staging_dir,
            "config",
            "--local",
            "--get",
            "user.email",
        )
        != git_email
    ):
        raise SealPublicReleaseError(
            "staging Git identity differs from the explicit caller values"
        )
    _git(staging_dir, "add", "--all")
    _git(
        staging_dir,
        "commit",
        "--no-gpg-sign",
        "-m",
        f"Seal public release {version}",
    )
    identity = _git(
        staging_dir,
        "log",
        "-1",
        "--format=%an%n%ae%n%cn%n%ce",
    ).splitlines()
    if identity != [git_name, git_email, git_name, git_email]:
        raise SealPublicReleaseError(
            "sealed commit author/committer identity differs from the "
            f"explicit caller values: {identity!r}"
        )


def _verify_git_shape(staging_dir: Path) -> None:
    branch = _git(staging_dir, "symbolic-ref", "--short", "HEAD")
    references = [
        line
        for line in _git(
            staging_dir,
            "for-each-ref",
            "--format=%(refname)",
        ).splitlines()
        if line
    ]
    commits = [
        line
        for line in _git(staging_dir, "rev-list", "--all").splitlines()
        if line
    ]
    roots = [
        line
        for line in _git(
            staging_dir,
            "rev-list",
            "--max-parents=0",
            "--all",
        ).splitlines()
        if line
    ]
    tags = _git(staging_dir, "tag", "--list")
    remotes = _git(staging_dir, "remote")
    status = _git(
        staging_dir,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
    )
    ignored = _git(
        staging_dir,
        "ls-files",
        "--others",
        "--ignored",
        "--exclude-standard",
    )
    unreachable = _git(
        staging_dir,
        "fsck",
        "--unreachable",
        "--no-reflogs",
        "--no-progress",
    )
    if branch != "main" or references != ["refs/heads/main"]:
        raise SealPublicReleaseError(
            "sealed Git repository must contain only the main reference: "
            f"{references!r}"
        )
    if len(commits) != 1 or roots != commits:
        raise SealPublicReleaseError(
            "sealed Git repository must contain one root commit"
        )
    if tags:
        raise SealPublicReleaseError(
            f"sealed Git repository contains tags: {tags}"
        )
    if remotes:
        raise SealPublicReleaseError(
            f"sealed Git repository contains remotes: {remotes}"
        )
    if status:
        raise SealPublicReleaseError(
            f"sealed Git worktree is not clean: {status}"
        )
    if ignored:
        raise SealPublicReleaseError(
            "sealed Git worktree contains ignored files: " + ignored
        )
    if unreachable:
        raise SealPublicReleaseError(
            f"sealed Git repository contains unreachable objects: {unreachable}"
        )


def _verify_staging_inventory(staging_dir: Path) -> None:
    inventory_path = staging_dir / "public-staging-inventory.json"
    try:
        inventory = json.loads(
            inventory_path.read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SealPublicReleaseError(
            "public staging inventory is unreadable"
        ) from error
    rows = inventory.get("files") if isinstance(inventory, dict) else None
    if not isinstance(rows, list):
        raise SealPublicReleaseError(
            "public staging inventory has no file rows"
        )
    expected: dict[str, tuple[int, str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise SealPublicReleaseError(
                "public staging inventory row is invalid"
            )
        relative = row.get("path")
        size = row.get("size_bytes")
        digest = row.get("sha256")
        if (
            not isinstance(relative, str)
            or not isinstance(size, int)
            or not isinstance(digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
            or relative in expected
        ):
            raise SealPublicReleaseError(
                f"public staging inventory row is invalid: {row!r}"
            )
        relative_path = Path(relative)
        if (
            relative_path.is_absolute()
            or ".." in relative_path.parts
            or relative_path.as_posix() != relative
        ):
            raise SealPublicReleaseError(
                f"public staging inventory path is unsafe: {relative}"
            )
        expected[relative] = (size, digest)
    if (
        inventory.get("file_count") != len(expected)
        or inventory.get("total_size_bytes")
        != sum(value[0] for value in expected.values())
    ):
        raise SealPublicReleaseError(
            "public staging inventory aggregate counts are invalid"
        )

    actual: dict[str, Path] = {}
    for directory, directory_names, filenames in os.walk(
        staging_dir,
        followlinks=False,
    ):
        directory_path = Path(directory)
        relative_directory = directory_path.relative_to(staging_dir)
        if relative_directory.parts[:1] == (".git",):
            directory_names[:] = []
            continue
        retained_directories: list[str] = []
        for name in directory_names:
            child = directory_path / name
            if name == ".git" and directory_path == staging_dir:
                if _is_reparse_point(child) or not child.is_dir():
                    raise SealPublicReleaseError(
                        "public staging .git is not a real local directory"
                    )
                continue
            if _is_reparse_point(child):
                raise SealPublicReleaseError(
                    f"public staging contains a reparse directory: {child}"
                )
            retained_directories.append(name)
        directory_names[:] = retained_directories
        for name in filenames:
            path = directory_path / name
            if _is_reparse_point(path) or not path.is_file():
                raise SealPublicReleaseError(
                    f"public staging contains a non-regular file: {path}"
                )
            relative = path.relative_to(staging_dir).as_posix()
            actual[relative] = path

    expected_names = set(expected) | {inventory_path.name}
    if set(actual) != expected_names:
        raise SealPublicReleaseError(
            "public staging filesystem differs from its exact inventory; "
            f"missing={sorted(expected_names - set(actual))}, "
            f"added={sorted(set(actual) - expected_names)}"
        )
    mismatched = []
    for relative, (size, digest) in expected.items():
        payload = actual[relative].read_bytes()
        if (
            len(payload) != size
            or hashlib.sha256(payload).hexdigest() != digest
        ):
            mismatched.append(relative)
    if mismatched:
        raise SealPublicReleaseError(
            "public staging bytes differ from inventory: "
            + ", ".join(sorted(mismatched))
        )


def _verify_public_asset_matches_staging(
    *,
    manifest: dict[str, Any],
    assets_dir: Path,
    staging_dir: Path,
    support_files: tuple[Path, ...],
) -> None:
    descriptors = [
        value
        for value in manifest.get("assets", ())
        if isinstance(value, dict)
        and str(value.get("filename", "")).startswith(
            "tb21-public-evidence-"
        )
    ]
    if len(descriptors) != 1:
        raise SealPublicReleaseError(
            "release manifest must identify exactly one public evidence asset"
        )
    descriptor = descriptors[0]
    filename = descriptor.get("filename")
    if not isinstance(filename, str):
        raise SealPublicReleaseError(
            "public evidence asset filename is invalid"
        )
    archive_path = assets_dir / filename
    if (
        archive_path.is_symlink()
        or not archive_path.is_file()
        or archive_path.parent.resolve(strict=True)
        != assets_dir.resolve(strict=True)
    ):
        raise SealPublicReleaseError(
            f"public evidence asset is missing or unsafe: {archive_path}"
        )
    payload = archive_path.read_bytes()
    if (
        descriptor.get("size_bytes") != len(payload)
        or descriptor.get("sha256")
        != hashlib.sha256(payload).hexdigest()
    ):
        raise SealPublicReleaseError(
            "public evidence asset bytes differ from release manifest"
        )

    expected: dict[str, bytes] = {}
    evidence_root = staging_dir / "evidence" / "public"
    for path in sorted(evidence_root.rglob("*")):
        if path.is_symlink():
            raise SealPublicReleaseError(
                f"staging public evidence contains a symlink: {path}"
            )
        if not path.is_file():
            continue
        relative = path.relative_to(evidence_root).as_posix()
        expected[f"evidence/public/{relative}"] = path.read_bytes()
    for relative in support_files:
        path = staging_dir / relative
        if path.is_symlink() or not path.is_file():
            raise SealPublicReleaseError(
                f"staging support file is missing or unsafe: {relative}"
            )
        expected[relative.as_posix()] = path.read_bytes()

    try:
        with zipfile.ZipFile(archive_path, mode="r") as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise SealPublicReleaseError(
                    "public evidence asset contains duplicate members"
                )
            if set(names) != set(expected):
                missing = sorted(set(expected) - set(names))
                added = sorted(set(names) - set(expected))
                raise SealPublicReleaseError(
                    "public evidence asset and staging have different "
                    f"members; missing={missing}, added={added}"
                )
            mismatched = [
                name
                for name, expected_bytes in expected.items()
                if archive.read(name) != expected_bytes
            ]
    except (OSError, zipfile.BadZipFile) as error:
        raise SealPublicReleaseError(
            f"cannot verify public evidence asset: {archive_path}"
        ) from error
    if mismatched:
        raise SealPublicReleaseError(
            "public evidence asset and staging bytes differ: "
            + ", ".join(sorted(mismatched))
        )
    if descriptor.get("member_count") != len(expected):
        raise SealPublicReleaseError(
            "public evidence asset member count differs from staging"
        )


def _verify_release_assets_complete(
    *,
    manifest: dict[str, Any],
    assets_dir: Path,
) -> None:
    if assets_dir.is_symlink() or not assets_dir.is_dir():
        raise SealPublicReleaseError(
            f"release assets directory is missing or unsafe: {assets_dir}"
        )
    descriptors = manifest.get("assets")
    if not isinstance(descriptors, list) or len(descriptors) != 3:
        raise SealPublicReleaseError(
            "release manifest must describe exactly three assets"
        )
    by_name: dict[str, dict[str, Any]] = {}
    for descriptor in descriptors:
        if not isinstance(descriptor, dict):
            raise SealPublicReleaseError(
                "release manifest asset descriptor is invalid"
            )
        filename = descriptor.get("filename")
        if (
            not isinstance(filename, str)
            or Path(filename).name != filename
            or filename in by_name
        ):
            raise SealPublicReleaseError(
                f"release manifest asset filename is unsafe: {filename!r}"
            )
        by_name[filename] = descriptor

    manifest_path = assets_dir / "release-manifest.json"
    sums_path = assets_dir / "SHA256SUMS"
    expected_names = set(by_name) | {
        manifest_path.name,
        sums_path.name,
    }
    actual_names = set()
    for path in assets_dir.iterdir():
        if path.is_symlink() or not path.is_file():
            raise SealPublicReleaseError(
                f"release assets contain a non-regular file: {path}"
            )
        actual_names.add(path.name)
    if actual_names != expected_names:
        raise SealPublicReleaseError(
            "release assets have the wrong exact file set; "
            f"expected={sorted(expected_names)}, actual={sorted(actual_names)}"
        )

    try:
        disk_manifest = json.loads(
            manifest_path.read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SealPublicReleaseError(
            "release-manifest.json is unreadable"
        ) from error
    if disk_manifest != manifest:
        raise SealPublicReleaseError(
            "release-manifest.json differs from the in-memory manifest"
        )

    expected_sums: dict[str, str] = {}
    for filename, descriptor in by_name.items():
        path = assets_dir / filename
        payload = path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if (
            descriptor.get("size_bytes") != len(payload)
            or descriptor.get("sha256") != digest
        ):
            raise SealPublicReleaseError(
                f"release asset differs from manifest: {filename}"
            )
        expected_sums[filename] = digest
    expected_sums[manifest_path.name] = hashlib.sha256(
        manifest_path.read_bytes()
    ).hexdigest()

    try:
        rows = sums_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise SealPublicReleaseError("SHA256SUMS is unreadable") from error
    actual_sums: dict[str, str] = {}
    for row in rows:
        match = re.fullmatch(r"([0-9a-f]{64})  ([^/\\]+)", row)
        if match is None or match.group(2) in actual_sums:
            raise SealPublicReleaseError(
                f"SHA256SUMS contains an invalid row: {row!r}"
            )
        actual_sums[match.group(2)] = match.group(1)
    if actual_sums != expected_sums:
        raise SealPublicReleaseError(
            "SHA256SUMS differs from the exact release asset bytes"
        )


def _temporary_sibling(
    target: Path,
    written_locations: list[Path],
) -> Path:
    parent = target.parent
    parent_existed = parent.exists()
    parent.mkdir(parents=True, exist_ok=True)
    if not parent_existed:
        written_locations.append(parent)
    temporary = Path(
        tempfile.mkdtemp(
            prefix=f".{target.name}.seal-incomplete-",
            dir=parent,
        )
    )
    written_locations.append(temporary)
    return temporary


def _publish_directories(
    pairs: list[tuple[Path, Path, bool]],
    *,
    verify: Callable[[], None] | None = None,
) -> None:
    for _, target, existed_empty in pairs:
        if existed_empty:
            if not target.is_dir():
                raise SealPublicReleaseError(
                    f"refusing to overwrite changed output target: {target}"
                )
            try:
                next(target.iterdir())
            except StopIteration:
                pass
            else:
                raise SealPublicReleaseError(
                    f"refusing to overwrite changed output target: {target}"
                )
        elif target.exists():
            raise SealPublicReleaseError(
                f"refusing to overwrite changed output target: {target}"
            )

    published: list[tuple[Path, Path, bool]] = []
    removed_empty: list[Path] = []
    try:
        for _, target, existed_empty in pairs:
            if existed_empty:
                target.rmdir()
                removed_empty.append(target)
        for temporary, target, existed_empty in pairs:
            temporary.replace(target)
            published.append((temporary, target, existed_empty))
        if verify is not None:
            verify()
    except BaseException as error:
        rollback_errors: list[str] = []
        for temporary, target, _ in reversed(published):
            try:
                target.replace(temporary)
            except OSError as rollback_error:
                rollback_errors.append(f"{target}: {rollback_error}")
        for target in removed_empty:
            if not target.exists():
                try:
                    target.mkdir()
                except OSError as rollback_error:
                    rollback_errors.append(f"{target}: {rollback_error}")
        detail = (
            "; rollback errors: " + " | ".join(rollback_errors)
            if rollback_errors
            else ""
        )
        if not isinstance(error, Exception):
            if hasattr(error, "add_note"):
                error.add_note(
                    "atomic output publication was interrupted"
                    + detail
                )
            raise
        raise SealPublicReleaseError(
            f"atomic output publication failed: {error}{detail}"
        ) from error


def _cleanup_incomplete_outputs(
    written_locations: list[Path],
    assets_dir: Path | None,
    staging_dir: Path | None,
) -> None:
    targets = tuple(
        target
        for target in (assets_dir, staging_dir)
        if target is not None
    )
    allowed = {
        (
            target.parent.resolve(strict=False),
            f".{target.name}.seal-incomplete-",
        )
        for target in targets
    }
    errors: list[str] = []
    for location in reversed(written_locations):
        try:
            parent = location.parent.resolve(strict=False)
        except OSError as error:
            errors.append(f"{location}: {error}")
            continue
        if not any(
            parent == allowed_parent
            and location.name.startswith(prefix)
            for allowed_parent, prefix in allowed
        ):
            continue
        if not location.exists():
            continue
        if not location.is_dir() or location.is_symlink():
            errors.append(
                f"{location}: incomplete output is not a regular directory"
            )
            continue
        try:
            shutil.rmtree(location)
        except OSError as error:
            errors.append(f"{location}: {error}")

    allowed_parents = {parent for parent, _ in allowed}
    for location in reversed(written_locations):
        try:
            resolved = location.resolve(strict=False)
        except OSError as error:
            errors.append(f"{location}: {error}")
            continue
        if (
            resolved not in allowed_parents
            or not location.is_dir()
            or location.is_symlink()
        ):
            continue
        try:
            next(location.iterdir())
        except StopIteration:
            try:
                location.rmdir()
            except OSError as error:
                errors.append(f"{location}: {error}")
        except OSError as error:
            errors.append(f"{location}: {error}")

    if errors:
        raise SealPublicReleaseError(
            "incomplete output cleanup failed: " + " | ".join(errors)
        )


def _preflight(
    *,
    project_root: Path,
    oracle_dir: Path,
    oracle_report: Path,
    nop_dir: Path,
    nop_report: Path,
    remediation_dir: Path,
    remediation_report: Path,
    version: str,
    assets_dir: Path,
    staging_dir: Path,
    git_name: str,
    git_email: str,
) -> dict[str, Any]:
    root = _existing_path(project_root, "project root", directory=True)
    safe_version = _safe_version(version)
    safe_name = _safe_identity(git_name, "Git name")
    safe_email = _safe_identity(git_email, "Git email")

    oracle = _control_directory(oracle_dir, "Oracle")
    oracle_report_path = _existing_path(
        oracle_report,
        "Oracle report",
        directory=False,
    )
    nop = _control_directory(nop_dir, "Nop")
    nop_report_path = _existing_path(
        nop_report,
        "Nop report",
        directory=False,
    )
    remediation = _control_directory(
        remediation_dir,
        "remediation",
    )
    remediation_report_path = _existing_path(
        remediation_report,
        "remediation report",
        directory=False,
    )

    directories = {oracle, nop, remediation}
    reports = {
        oracle_report_path,
        nop_report_path,
        remediation_report_path,
    }
    if len(directories) != 3:
        raise SealPublicReleaseError(
            "Oracle, Nop, and remediation directories must be distinct"
        )
    if len(reports) != 3:
        raise SealPublicReleaseError(
            "Oracle, Nop, and remediation reports must be distinct"
        )

    assets, assets_existed_empty = _output_directory(
        assets_dir,
        "assets",
    )
    staging, staging_existed_empty = _output_directory(
        staging_dir,
        "staging",
    )
    if (
        assets == staging
        or _is_relative_to(assets, staging)
        or _is_relative_to(staging, assets)
    ):
        raise SealPublicReleaseError(
            "assets and staging directories must be separate, non-nested "
            "targets"
        )
    for label, target in (("assets", assets), ("staging", staging)):
        if target == root or _is_relative_to(target, root):
            raise SealPublicReleaseError(
                f"{label} directory must be outside the private source "
                f"repository: {target}"
            )

    controls_dir = root / "evidence" / "public" / "controls"
    if controls_dir.is_symlink():
        raise SealPublicReleaseError(
            f"public controls output must not be a symlink: {controls_dir}"
        )
    if controls_dir.exists():
        if not controls_dir.is_dir():
            raise SealPublicReleaseError(
                f"public controls output is not a directory: {controls_dir}"
            )
        try:
            next(controls_dir.iterdir())
        except StopIteration:
            pass
        else:
            raise SealPublicReleaseError(
                "refusing to overwrite non-empty public controls output: "
                f"{controls_dir}"
            )

    for filename in (
        "build_control_summary.py",
        "build_control_remediation.py",
        "finalize_public_release.py",
        "build_release_assets.py",
        "build_public_staging.py",
        "verify_public_release.py",
    ):
        tool = root / "tools" / filename
        if not tool.is_file() or tool.is_symlink():
            raise SealPublicReleaseError(
                f"required release tool is missing: {tool}"
            )

    return {
        "project_root": root,
        "oracle_dir": oracle,
        "oracle_report": oracle_report_path,
        "nop_dir": nop,
        "nop_report": nop_report_path,
        "remediation_dir": remediation,
        "remediation_report": remediation_report_path,
        "version": safe_version,
        "assets_dir": assets,
        "assets_existed_empty": assets_existed_empty,
        "staging_dir": staging,
        "staging_existed_empty": staging_existed_empty,
        "git_name": safe_name,
        "git_email": safe_email,
        "controls_dir": controls_dir,
    }


def _seal(
    inputs: dict[str, Any],
    written_locations: list[Path],
) -> dict[str, Any]:
    private_root: Path = inputs["project_root"]
    private_staging_builder = _load_tool(
        private_root,
        "build_public_staging.py",
    )
    work_parent = inputs["staging_dir"].parent
    parent_existed = work_parent.exists()
    work_parent.mkdir(parents=True, exist_ok=True)
    if not parent_existed:
        written_locations.append(work_parent)

    source_directory = tempfile.TemporaryDirectory(
        prefix=f".{inputs['staging_dir'].name}.seal-incomplete-",
        dir=work_parent,
    )
    with source_directory as work_name:
        work_root = Path(work_name)
        written_locations.append(work_root)
        snapshot_inventory_path = (
            private_staging_builder.build_public_staging(
                private_root,
                work_root,
                release=False,
            )
        )
        snapshot_inventory = json.loads(
            snapshot_inventory_path.read_text(encoding="utf-8")
        )
        current_inventory = private_staging_builder.inventory_document(
            private_staging_builder.collect_public_entries(private_root)
        )
        if current_inventory != snapshot_inventory:
            raise SealPublicReleaseError(
                "private public-source files changed while the isolated "
                "release snapshot was being created"
            )

        summary_builder = _load_tool(
            work_root,
            "build_control_summary.py",
        )
        remediation_builder = _load_tool(
            work_root,
            "build_control_remediation.py",
        )
        finalizer = _load_tool(
            work_root,
            "finalize_public_release.py",
        )
        asset_builder = _load_tool(
            work_root,
            "build_release_assets.py",
        )
        staging_builder = _load_tool(
            work_root,
            "build_public_staging.py",
        )

        controls_dir = (
            work_root / "evidence" / "public" / "controls"
        )
        summary_path = controls_dir / "control-summary.json"
        attestation_path = (
            controls_dir / "control-remediation-attestation.json"
        )
        summary = summary_builder.build_summary(
            [inputs["oracle_report"], inputs["nop_report"]],
            [inputs["oracle_dir"], inputs["nop_dir"]],
        )
        summary_builder.write_json(summary_path, summary)

        attestation = remediation_builder.build_attestation(
            primary_control_dir=inputs["oracle_dir"],
            primary_report_path=inputs["oracle_report"],
            control_summary_path=summary_path,
            remediation_dir=inputs["remediation_dir"],
            remediation_report_path=inputs["remediation_report"],
        )
        if attestation.get("schema_version") != 2:
            raise SealPublicReleaseError(
                "control remediation builder did not produce schema version 2"
            )
        remediation_builder.write_attestation(
            attestation,
            attestation_path,
        )

        release_paths = finalizer.ReleasePaths.from_root(work_root)
        final_facts, _ = finalizer.finalize_release(
            release_paths,
            check=False,
        )
        checked_facts, checked_stale = finalizer.finalize_release(
            release_paths,
            check=True,
        )
        if checked_stale or checked_facts != final_facts:
            raise SealPublicReleaseError(
                "immediate public release finalization check failed: "
                + ", ".join(str(path) for path in checked_stale)
            )

        staging_temporary = _temporary_sibling(
            inputs["staging_dir"],
            written_locations,
        )
        inventory_path = staging_builder.build_public_staging(
            work_root,
            staging_temporary,
            release=True,
        )
        _verify_staging_inventory(staging_temporary)
        staged_summary = (
            staging_temporary
            / "evidence"
            / "public"
            / "controls"
            / "control-summary.json"
        )
        staged_attestation = (
            staging_temporary
            / "evidence"
            / "public"
            / "controls"
            / "control-remediation-attestation.json"
        )

        assets_temporary = _temporary_sibling(
            inputs["assets_dir"],
            written_locations,
        )
        manifest = asset_builder.build_release_assets(
            version=inputs["version"],
            public_root=(
                staging_temporary / "evidence" / "public"
            ),
            support_root=staging_temporary,
            control_dirs=[
                inputs["oracle_dir"],
                inputs["nop_dir"],
            ],
            report_paths=[
                inputs["oracle_report"],
                inputs["nop_report"],
            ],
            control_summary_path=staged_summary,
            remediation_dir=inputs["remediation_dir"],
            remediation_report_path=inputs["remediation_report"],
            remediation_attestation_path=staged_attestation,
            output_dir=assets_temporary,
            require_remediation=True,
        )
        if len(manifest.get("assets", ())) != 3:
            raise SealPublicReleaseError(
                "release asset builder did not produce exactly three ZIP "
                "assets"
            )
        support_files = tuple(asset_builder.PUBLIC_SUPPORT_FILES)
        _verify_release_assets_complete(
            manifest=manifest,
            assets_dir=assets_temporary,
        )
        _verify_public_asset_matches_staging(
            manifest=manifest,
            assets_dir=assets_temporary,
            staging_dir=staging_temporary,
            support_files=support_files,
        )

        _initialize_release_git(
            staging_temporary,
            version=inputs["version"],
            git_name=inputs["git_name"],
            git_email=inputs["git_email"],
        )
        _verify_git_shape(staging_temporary)

        environment = _controlled_git_environment(
            staging_temporary
        )
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        verified = _run(
            [
                sys.executable,
                "-I",
                str(
                    staging_temporary
                    / "tools"
                    / "verify_public_release.py"
                ),
                "--strict-git",
                "--release",
            ],
            cwd=staging_temporary,
            label="staged strict public release verifier",
            environment=environment,
        )
        _verify_staging_inventory(staging_temporary)
        _verify_release_assets_complete(
            manifest=manifest,
            assets_dir=assets_temporary,
        )
        _verify_public_asset_matches_staging(
            manifest=manifest,
            assets_dir=assets_temporary,
            staging_dir=staging_temporary,
            support_files=support_files,
        )
        _verify_git_shape(staging_temporary)
        sealed_commit = _git(
            staging_temporary,
            "rev-parse",
            "HEAD",
        )

        def verify_published_outputs() -> None:
            _verify_staging_inventory(inputs["staging_dir"])
            _verify_release_assets_complete(
                manifest=manifest,
                assets_dir=inputs["assets_dir"],
            )
            _verify_public_asset_matches_staging(
                manifest=manifest,
                assets_dir=inputs["assets_dir"],
                staging_dir=inputs["staging_dir"],
                support_files=support_files,
            )
            _verify_git_shape(inputs["staging_dir"])
            if (
                _git(inputs["staging_dir"], "rev-parse", "HEAD")
                != sealed_commit
            ):
                raise SealPublicReleaseError(
                    "published staging commit differs from verified staging"
                )

        source_directory.cleanup()
        _publish_directories(
            [
                (
                    assets_temporary,
                    inputs["assets_dir"],
                    inputs["assets_existed_empty"],
                ),
                (
                    staging_temporary,
                    inputs["staging_dir"],
                    inputs["staging_existed_empty"],
                ),
            ],
            verify=verify_published_outputs,
        )

    return {
        "version": inputs["version"],
        "control_summary": (
            inputs["staging_dir"]
            / "evidence"
            / "public"
            / "controls"
            / "control-summary.json"
        ),
        "remediation_attestation": (
            inputs["staging_dir"]
            / "evidence"
            / "public"
            / "controls"
            / "control-remediation-attestation.json"
        ),
        "assets_dir": inputs["assets_dir"],
        "staging_dir": inputs["staging_dir"],
        "manifest": manifest,
        "staging_inventory": (
            inputs["staging_dir"] / inventory_path.name
        ),
        "verifier_stdout": verified.stdout.strip(),
    }


def seal_public_release(
    *,
    oracle_dir: Path,
    oracle_report: Path,
    nop_dir: Path,
    nop_report: Path,
    remediation_dir: Path,
    remediation_report: Path,
    version: str,
    assets_dir: Path,
    staging_dir: Path,
    git_name: str,
    git_email: str,
    project_root: Path = PROJECT_ROOT,
) -> dict[str, Any]:
    """Build and verify a complete local release with no network actions."""

    written_locations: list[Path] = []
    inputs: dict[str, Any] | None = None
    try:
        inputs = _preflight(
            project_root=project_root,
            oracle_dir=oracle_dir,
            oracle_report=oracle_report,
            nop_dir=nop_dir,
            nop_report=nop_report,
            remediation_dir=remediation_dir,
            remediation_report=remediation_report,
            version=version,
            assets_dir=assets_dir,
            staging_dir=staging_dir,
            git_name=git_name,
            git_email=git_email,
        )
        return _seal(inputs, written_locations)
    except BaseException as error:
        cleanup_errors: list[str] = []
        try:
            _cleanup_incomplete_outputs(
                written_locations,
                inputs["assets_dir"] if inputs is not None else None,
                inputs["staging_dir"] if inputs is not None else None,
            )
        except SealPublicReleaseError as cleanup_error:
            cleanup_errors.append(str(cleanup_error))
        locations = sorted(
            {str(path.resolve(strict=False)) for path in written_locations}
        )
        detail = (
            ", ".join(locations)
            if locations
            else "none"
        )
        cleanup_detail = (
            "; cleanup errors: " + " | ".join(cleanup_errors)
            if cleanup_errors
            else "; isolated private source remained unmodified"
        )
        if not isinstance(error, Exception):
            note = (
                "public release seal interrupted; locations created or "
                f"written before interruption: {detail}{cleanup_detail}"
            )
            if hasattr(error, "add_note"):
                error.add_note(note)
            raise
        raise SealPublicReleaseError(
            f"{error}; locations created or written before failure: {detail}"
            f"{cleanup_detail}"
        ) from error


def parse_args(
    argv: list[str] | None = None,
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "This command only creates local files and a local Git repository; "
            "it never creates a remote or uploads/publishes anything."
        ),
    )
    parser.add_argument("--oracle-dir", required=True, type=Path)
    parser.add_argument("--oracle-report", required=True, type=Path)
    parser.add_argument("--nop-dir", required=True, type=Path)
    parser.add_argument("--nop-report", required=True, type=Path)
    parser.add_argument("--remediation-dir", required=True, type=Path)
    parser.add_argument("--remediation-report", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--assets-dir", required=True, type=Path)
    parser.add_argument("--staging-dir", required=True, type=Path)
    parser.add_argument("--git-name", required=True)
    parser.add_argument("--git-email", required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        result = seal_public_release(
            oracle_dir=args.oracle_dir,
            oracle_report=args.oracle_report,
            nop_dir=args.nop_dir,
            nop_report=args.nop_report,
            remediation_dir=args.remediation_dir,
            remediation_report=args.remediation_report,
            version=args.version,
            assets_dir=args.assets_dir,
            staging_dir=args.staging_dir,
            git_name=args.git_name,
            git_email=args.git_email,
        )
    except SealPublicReleaseError as error:
        print(f"public release seal failed: {error}", file=sys.stderr)
        return 1
    print(
        "public release sealed locally: "
        f"assets={result['assets_dir']}, "
        f"staging={result['staging_dir']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
