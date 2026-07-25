#!/usr/bin/env python3
"""Build deterministic GitHub Release assets from sealed public evidence."""

from __future__ import annotations

import argparse
import errno
import hashlib
import importlib.util
import json
import os
import re
import stat
import sys
import tempfile
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PUBLIC_ROOT = PROJECT_ROOT / "evidence" / "public"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "release-assets"
FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
CONTROL_NAME_PATTERN = re.compile(r"^full-(oracle|nop)-89-[A-Za-z0-9._-]+$")
MAX_MEMBER_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_SOURCE_BYTES = 512 * 1024 * 1024
SAFE_TEXT_SUFFIXES = frozenset({".csv", ".json", ".md", ".txt"})
SAFE_EXTENSIONLESS_NAMES = frozenset({"SHA256SUMS"})
CONTROL_ROOT_ALLOWLIST = frozenset(
    {"config.json", "lock.json", "result.json", "evidence-sha256.json"}
)
CONTROL_PROVENANCE_ALLOWLIST = frozenset(
    {
        "provenance/upstream.lock.json",
        "provenance/registry-resolution.json",
        "provenance/runtime-task-manifest.json",
    }
)
TRIAL_ROOT_ALLOWLIST = frozenset({"config.json", "lock.json", "result.json"})
TRIAL_VERIFIER_ALLOWLIST = frozenset(
    {"reward.txt", "ctrf.json", "test-stdout.txt"}
)
ENVIRONMENT_CONTEXT_TAG = "<environment" "_context>"
SENSITIVE_TEXT_PATTERNS = {
    "Windows user path": re.compile(
        r"[A-Za-z]:(?:/|\\{1,2})"
        r"(?:Users|Documents and Settings|Monking_Peng)"
        r"(?:/|\\{1,2})",
        re.IGNORECASE,
    ),
    "mounted Windows host path": re.compile(
        r"/mnt/[a-z]/(?:Users|Monking_Peng)/",
        re.IGNORECASE,
    ),
    "WSL UNC host path": re.compile(
        r"(?:/{2}|\\{2,4})wsl(?:\.localhost|\$)"
        r"(?:/|\\{1,2})(?![$<{%])[^/\\\s]+",
        re.IGNORECASE,
    ),
    "system prompt": re.compile(
        r'"source"\s*:\s*"system"|'
        + re.escape(ENVIRONMENT_CONTEXT_TAG),
        re.IGNORECASE,
    ),
    "private execution identifier": re.compile(
        r'"(?:api_call_id|codex_turn_id|item_id|session_id|source_call_id|'
        r'thread_id|tool_call_id)"\s*:',
        re.IGNORECASE,
    ),
    "provider credential": re.compile(
        r"\b(?:sk-proj-|ghp_|github_pat_|(?:AKIA|ASIA)[A-Z0-9]{16})"
    ),
}
PUBLIC_SUPPORT_FILES = (
    Path("docs/research-report.md"),
    Path("docs/public-release-scope.md"),
    Path("upstream.lock.json"),
    Path("manifests/registry-resolution.json"),
    Path("manifests/terminal-bench-2-1-runtime-tasks.json"),
    Path("manifests/terminal-bench-2-1-runtime-tasks.csv"),
    Path("site/data/summary.json"),
)


def load_control_summary_module() -> Any:
    path = PROJECT_ROOT / "tools" / "build_control_summary.py"
    spec = importlib.util.spec_from_file_location(
        "_tb21_build_control_summary",
        path,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load strict control validator: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CONTROL_SUMMARY = load_control_summary_module()


def load_control_remediation_module() -> Any:
    path = PROJECT_ROOT / "tools" / "build_control_remediation.py"
    spec = importlib.util.spec_from_file_location(
        "_tb21_build_control_remediation",
        path,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load remediation validator: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CONTROL_REMEDIATION = load_control_remediation_module()


class ReleaseAssetError(ValueError):
    """Raised when a release input is incomplete or unsafe."""


class FrozenSource:
    """One immutable read of a release source file."""

    __slots__ = ("path", "size_bytes", "sha256", "data")

    def __init__(
        self,
        *,
        path: Path,
        size_bytes: int,
        sha256: str,
        data: bytes | None,
    ) -> None:
        self.path = path
        self.size_bytes = size_bytes
        self.sha256 = sha256
        self.data = data


ReleaseSource = Path | FrozenSource
ReleaseMember = tuple[str, ReleaseSource]
FrozenMember = tuple[str, FrozenSource]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--version",
        default="v1.0.0-interview",
        help="Release label used in asset filenames.",
    )
    parser.add_argument(
        "--public-root",
        type=Path,
        default=DEFAULT_PUBLIC_ROOT,
        help="Reviewed public evidence directory.",
    )
    parser.add_argument(
        "--control-dir",
        action="append",
        type=Path,
        required=True,
        help="Immutable exported Oracle or Nop 89-task Job; pass exactly twice.",
    )
    parser.add_argument(
        "--report",
        action="append",
        type=Path,
        required=True,
        help="Strict schema-v2 report for a control Job; pass exactly twice.",
    )
    parser.add_argument(
        "--control-summary",
        type=Path,
        help=(
            "Published strict control summary. Defaults to "
            "<public-root>/controls/control-summary.json."
        ),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_ROOT,
        help="Directory in which new release assets are created.",
    )
    parser.add_argument(
        "--remediation-dir",
        type=Path,
        help="Immutable exported targeted Oracle remediation Job.",
    )
    parser.add_argument(
        "--remediation-report",
        type=Path,
        help="Strict schema-v2 report for the targeted remediation Job.",
    )
    parser.add_argument(
        "--remediation-attestation",
        type=Path,
        help=(
            "Published remediation attestation. Defaults to "
            "<public-root>/controls/control-remediation-attestation.json."
        ),
    )
    parser.add_argument(
        "--release",
        "--require-remediation",
        dest="require_remediation",
        action="store_true",
        help=(
            "Require a strict remediation input set and emit exactly three "
            "ZIP assets plus release-manifest.json and SHA256SUMS."
        ),
    )
    return parser.parse_args()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReleaseAssetError(f"cannot read JSON: {path}") from error
    if not isinstance(value, dict):
        raise ReleaseAssetError(f"expected a JSON object: {path}")
    return value


def normalized_version(version: str) -> str:
    value = version.strip()
    if not re.fullmatch(r"v?[0-9A-Za-z][0-9A-Za-z._-]*", value):
        raise ReleaseAssetError(f"unsafe release version: {version!r}")
    return value.removeprefix("v")


def iter_regular_files(root: Path) -> list[Path]:
    root = root.resolve()
    if not root.is_dir():
        raise ReleaseAssetError(f"release input is not a directory: {root}")
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ReleaseAssetError(f"symlink is not allowed in an asset: {path}")
        if path.is_file():
            resolved = path.resolve()
            if root not in resolved.parents:
                raise ReleaseAssetError(f"asset path escaped its root: {path}")
            files.append(path)
    return files


def stat_signature(value: os.stat_result) -> tuple[int, int, int, int, int]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def freeze_source(
    path: Path,
    *,
    label: str,
    retain_bytes: bool,
    max_bytes: int | None = None,
) -> FrozenSource:
    """Read a source once and retain bytes or their digest as a snapshot."""

    if path.is_symlink() or not path.is_file():
        raise ReleaseAssetError(
            f"release source is not a regular file: {path}"
        )
    try:
        with path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ReleaseAssetError(
                    f"release source is not a regular file: {path}"
                )
            if max_bytes is not None and before.st_size > max_bytes:
                raise ReleaseAssetError(
                    f"release member exceeds {max_bytes} bytes: {label}"
                )
            if retain_bytes:
                limit = max_bytes + 1 if max_bytes is not None else -1
                data = stream.read(limit)
                if max_bytes is not None and len(data) > max_bytes:
                    raise ReleaseAssetError(
                        f"release member exceeds {max_bytes} bytes: {label}"
                    )
                size_bytes = len(data)
                digest = hashlib.sha256(data).hexdigest()
            else:
                data = None
                hasher = hashlib.sha256()
                size_bytes = 0
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    hasher.update(chunk)
                    size_bytes += len(chunk)
                digest = hasher.hexdigest()
            after = os.fstat(stream.fileno())
    except OSError as error:
        raise ReleaseAssetError(f"cannot freeze release source: {path}") from error
    if (
        stat_signature(before) != stat_signature(after)
        or size_bytes != after.st_size
    ):
        raise ReleaseAssetError(
            f"release source changed while being frozen: {path}"
        )
    return FrozenSource(
        path=path,
        size_bytes=size_bytes,
        sha256=digest,
        data=data,
    )


def read_frozen_json_object(
    source: FrozenSource,
    label: str,
) -> dict[str, Any]:
    if source.data is None:
        raise ReleaseAssetError(f"JSON snapshot has no retained bytes: {label}")
    try:
        value = json.loads(source.data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReleaseAssetError(f"cannot read JSON snapshot: {label}") from error
    if not isinstance(value, dict):
        raise ReleaseAssetError(f"expected a JSON object: {label}")
    return value


def potential_release_evidence_path(relative: str) -> bool:
    if relative in CONTROL_ROOT_ALLOWLIST:
        return True
    if relative in CONTROL_PROVENANCE_ALLOWLIST:
        return True
    parts = Path(relative).parts
    if len(parts) == 2 and parts[1] in TRIAL_ROOT_ALLOWLIST:
        return True
    return (
        len(parts) == 3
        and parts[1] == "verifier"
        and parts[2] in TRIAL_VERIFIER_ALLOWLIST
    )


def freeze_evidence_files(control_dir: Path) -> dict[str, FrozenSource]:
    control_dir = control_dir.resolve()
    snapshots: dict[str, FrozenSource] = {}
    for path in iter_regular_files(control_dir):
        relative = path.relative_to(control_dir).as_posix()
        retain_bytes = potential_release_evidence_path(relative)
        snapshots[relative] = freeze_source(
            path,
            label=f"{control_dir.name}/{relative}",
            retain_bytes=retain_bytes,
            max_bytes=MAX_MEMBER_BYTES if retain_bytes else None,
        )
    return snapshots


def validate_evidence_inventory(
    control_dir: Path,
    snapshots: dict[str, FrozenSource] | None = None,
) -> dict[str, FrozenSource]:
    control_dir = control_dir.resolve()
    frozen = (
        freeze_evidence_files(control_dir)
        if snapshots is None
        else snapshots
    )
    manifest_source = frozen.get("evidence-sha256.json")
    if manifest_source is None:
        raise ReleaseAssetError(
            f"control evidence has no file inventory: {control_dir.name}"
        )
    manifest = read_frozen_json_object(
        manifest_source,
        f"{control_dir.name}/evidence-sha256.json",
    )
    rows = manifest.get("files")
    if not isinstance(rows, list):
        raise ReleaseAssetError(
            f"control evidence has no file inventory: {control_dir.name}"
        )
    expected: dict[str, tuple[int, str]] = {}
    for row in rows:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("path"), str)
            or not isinstance(row.get("size_bytes"), int)
            or not isinstance(row.get("sha256"), str)
        ):
            raise ReleaseAssetError(
                f"control evidence has an invalid inventory row: {control_dir.name}"
            )
        relative = Path(row["path"])
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or "\\" in row["path"]
            or row["path"] in expected
        ):
            raise ReleaseAssetError(
                f"control evidence has an unsafe inventory path: {row['path']}"
            )
        expected[row["path"]] = (row["size_bytes"], row["sha256"])

    actual = {
        relative: source
        for relative, source in frozen.items()
        if relative != "evidence-sha256.json"
    }
    if set(actual) != set(expected):
        raise ReleaseAssetError(
            f"control evidence inventory coverage mismatch: {control_dir.name}"
        )
    for relative, source in actual.items():
        size, digest = expected[relative]
        if source.size_bytes != size or source.sha256 != digest:
            raise ReleaseAssetError(
                f"control evidence hash mismatch: {control_dir.name}/{relative}"
            )
    return frozen


def validate_control_dir(control_dir: Path) -> str:
    control_dir = control_dir.resolve()
    match = CONTROL_NAME_PATTERN.fullmatch(control_dir.name)
    if match is None:
        raise ReleaseAssetError(
            "control directory must be an immutable full-oracle-89-* "
            f"or full-nop-89-* export: {control_dir.name}"
        )
    result = read_json_object(control_dir / "result.json")
    stats = result.get("stats")
    if not isinstance(stats, dict):
        raise ReleaseAssetError(f"control Job has no stats: {control_dir.name}")
    if not result.get("finished_at"):
        raise ReleaseAssetError(f"control Job is not terminal: {control_dir.name}")
    for field in ("n_running_trials", "n_pending_trials"):
        value = stats.get(field, 0)
        if not isinstance(value, int) or value != 0:
            raise ReleaseAssetError(
                f"control Job is not terminal: {control_dir.name} {field}={value}"
            )
    if result.get("n_total_trials") != 89:
        raise ReleaseAssetError(
            f"control Job does not contain 89 trials: {control_dir.name}"
        )
    completed = stats.get("n_completed_trials")
    errored = stats.get("n_errored_trials")
    if (
        not isinstance(completed, int)
        or not isinstance(errored, int)
        or completed != 89
        or not 0 <= errored <= completed
    ):
        raise ReleaseAssetError(
            "control completed/error counts do not match Harbor semantics: "
            f"{control_dir.name}"
        )
    validate_evidence_inventory(control_dir)
    return match.group(1)


def validate_control_pair(control_dirs: Iterable[Path]) -> list[Path]:
    directories = [path.resolve() for path in control_dirs]
    if len(directories) != 2:
        raise ReleaseAssetError("exactly two control directories are required")
    if directories[0] == directories[1]:
        raise ReleaseAssetError("control directories must be distinct")
    roles = [validate_control_dir(path) for path in directories]
    if sorted(roles) != ["nop", "oracle"]:
        raise ReleaseAssetError("one Oracle and one Nop control are required")
    return sorted(directories, key=lambda path: path.name)


def safe_text_source(
    source: ReleaseSource,
    archive_name: str,
) -> FrozenSource:
    path = source.path if isinstance(source, FrozenSource) else source
    if (
        path.suffix.lower() not in SAFE_TEXT_SUFFIXES
        and path.name not in SAFE_EXTENSIONLESS_NAMES
    ):
        raise ReleaseAssetError(
            f"release member is not an allowlisted text type: {archive_name}"
        )
    frozen = (
        source
        if isinstance(source, FrozenSource)
        else freeze_source(
            path,
            label=archive_name,
            retain_bytes=True,
            max_bytes=MAX_MEMBER_BYTES,
        )
    )
    if frozen.size_bytes > MAX_MEMBER_BYTES:
        raise ReleaseAssetError(
            f"release member exceeds {MAX_MEMBER_BYTES} bytes: {archive_name}"
        )
    if frozen.data is None:
        raise ReleaseAssetError(
            f"release member snapshot has no bytes: {archive_name}"
        )
    try:
        content = frozen.data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ReleaseAssetError(
            f"release member is not UTF-8 text: {archive_name}"
        ) from error
    if "\x00" in content:
        raise ReleaseAssetError(
            f"release member contains NUL bytes: {archive_name}"
        )
    for label, pattern in SENSITIVE_TEXT_PATTERNS.items():
        if pattern.search(content):
            raise ReleaseAssetError(
                f"release member contains {label}: {archive_name}"
            )
    return frozen


def validate_release_members(
    members: Iterable[ReleaseMember],
) -> list[FrozenMember]:
    normalized: list[FrozenMember] = []
    seen: set[str] = set()
    total_size = 0
    for archive_name, source in members:
        archive_path = Path(archive_name)
        if (
            archive_path.is_absolute()
            or ".." in archive_path.parts
            or "\\" in archive_name
            or archive_name in seen
        ):
            raise ReleaseAssetError(
                f"unsafe or duplicate ZIP member: {archive_name}"
            )
        frozen = safe_text_source(source, archive_name)
        total_size += frozen.size_bytes
        if total_size > MAX_ARCHIVE_SOURCE_BYTES:
            raise ReleaseAssetError(
                "release archive source exceeds "
                f"{MAX_ARCHIVE_SOURCE_BYTES} bytes"
            )
        seen.add(archive_name)
        normalized.append((archive_name, frozen))
    normalized.sort(key=lambda item: item[0])
    return normalized


def strict_control_inputs(
    *,
    control_dirs: Iterable[Path],
    report_paths: Iterable[Path],
    control_summary_path: Path,
) -> tuple[list[Path], list[Path], dict[str, Any]]:
    controls = validate_control_pair(control_dirs)
    reports = [path.resolve() for path in report_paths]
    if len(reports) != 2:
        raise ReleaseAssetError("exactly two strict control reports are required")
    if len(set(reports)) != 2:
        raise ReleaseAssetError("control reports must be distinct")
    try:
        regenerated = CONTROL_SUMMARY.build_summary(reports, controls)
    except CONTROL_SUMMARY.ControlSummaryError as error:
        raise ReleaseAssetError(
            f"strict control validation failed: {error}"
        ) from error
    published = read_json_object(control_summary_path.resolve())
    if published != regenerated:
        raise ReleaseAssetError(
            "published control summary differs from strict source validation"
        )

    reports_by_job: dict[str, Path] = {}
    for report in reports:
        try:
            job_name = CONTROL_SUMMARY.report_job_name(report)
        except CONTROL_SUMMARY.ControlSummaryError as error:
            raise ReleaseAssetError(
                f"invalid strict control report: {error}"
            ) from error
        if job_name in reports_by_job:
            raise ReleaseAssetError(f"duplicate report Job: {job_name}")
        reports_by_job[job_name] = report
    ordered_reports = [reports_by_job[path.name] for path in controls]
    return controls, ordered_reports, regenerated


def zip_info(archive_name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(archive_name, date_time=FIXED_ZIP_TIME)
    info.create_system = 3
    info.external_attr = (0o100644 & 0xFFFF) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def write_deterministic_zip(
    output: Path,
    members: Iterable[ReleaseMember],
) -> dict[str, Any]:
    normalized = validate_release_members(members)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        output,
        mode="x",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
        strict_timestamps=True,
    ) as archive:
        for archive_name, source in normalized:
            if source.data is None:
                raise ReleaseAssetError(
                    f"release member snapshot has no bytes: {archive_name}"
                )
            archive.writestr(
                zip_info(archive_name),
                source.data,
                compress_type=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            )
    return {
        "filename": output.name,
        "size_bytes": output.stat().st_size,
        "sha256": sha256_file(output),
        "member_count": len(normalized),
    }


def public_members(
    public_root: Path,
    *,
    support_root: Path = PROJECT_ROOT,
    validated_control_summary: dict[str, Any] | None = None,
    validated_remediation: dict[str, Any] | None = None,
) -> list[FrozenMember]:
    public_root = public_root.resolve()
    support_root = support_root.resolve()
    public_snapshots: dict[str, FrozenSource] = {}
    members: list[FrozenMember] = []
    for path in iter_regular_files(public_root):
        relative = path.relative_to(public_root).as_posix()
        archive_name = f"evidence/public/{relative}"
        snapshot = safe_text_source(path, archive_name)
        public_snapshots[relative] = snapshot
        members.append((archive_name, snapshot))
    if validated_control_summary is not None:
        relative = "controls/control-summary.json"
        source = public_snapshots.get(relative)
        if (
            source is None
            or read_frozen_json_object(source, relative)
            != validated_control_summary
        ):
            raise ReleaseAssetError(
                "frozen public control summary differs from strict validation"
            )
    if validated_remediation is not None:
        relative = "controls/control-remediation-attestation.json"
        source = public_snapshots.get(relative)
        if (
            source is None
            or read_frozen_json_object(source, relative)
            != validated_remediation
        ):
            raise ReleaseAssetError(
                "frozen public remediation attestation differs from "
                "strict validation"
            )
    for relative in PUBLIC_SUPPORT_FILES:
        path = support_root / relative
        if not path.is_file():
            raise ReleaseAssetError(f"missing public support file: {relative}")
        archive_name = relative.as_posix()
        members.append(
            (
                archive_name,
                safe_text_source(path, archive_name),
            )
        )
    return members


def allowed_control_relative_path(
    relative: str,
    trial_dirs: set[str],
) -> bool:
    if relative in CONTROL_ROOT_ALLOWLIST:
        return True
    if relative in CONTROL_PROVENANCE_ALLOWLIST:
        return True
    parts = Path(relative).parts
    if (
        len(parts) == 2
        and parts[0] in trial_dirs
        and parts[1] in TRIAL_ROOT_ALLOWLIST
    ):
        return True
    return (
        len(parts) == 3
        and parts[0] in trial_dirs
        and parts[1] == "verifier"
        and parts[2] in TRIAL_VERIFIER_ALLOWLIST
    )


def control_members(
    control_dirs: Iterable[Path],
    report_paths: Iterable[Path],
    control_summary_path: Path,
    *,
    validated_summary: dict[str, Any] | None = None,
) -> list[FrozenMember]:
    members: list[FrozenMember] = []
    evidence_manifest_hashes: dict[str, str] = {}
    for root in control_dirs:
        root = root.resolve()
        by_relative = validate_evidence_inventory(root)
        manifest_snapshot = by_relative.get("evidence-sha256.json")
        if manifest_snapshot is None:
            raise ReleaseAssetError(
                f"control evidence has no file inventory: {root.name}"
            )
        match = CONTROL_NAME_PATTERN.fullmatch(root.name)
        if match is None:
            raise ReleaseAssetError(
                f"invalid control name while freezing release: {root.name}"
            )
        evidence_manifest_hashes[match.group(1)] = (
            manifest_snapshot.sha256
        )
        trial_dirs: set[str] = set()
        for relative, source in by_relative.items():
            parts = Path(relative).parts
            if len(parts) != 2 or parts[1] != "result.json":
                continue
            result = read_frozen_json_object(
                source,
                f"{root.name}/{relative}",
            )
            if result.get("trial_name") == parts[0]:
                trial_dirs.add(parts[0])
        if len(trial_dirs) != 89:
            raise ReleaseAssetError(
                f"control evidence does not expose 89 direct trial roots: "
                f"{root.name}"
            )
        allowed = {
            relative: source
            for relative, source in by_relative.items()
            if allowed_control_relative_path(relative, trial_dirs)
        }
        missing_root = (
            CONTROL_ROOT_ALLOWLIST
            | CONTROL_PROVENANCE_ALLOWLIST
        ) - set(allowed)
        if missing_root:
            raise ReleaseAssetError(
                f"control evidence is missing release-safe files: {root.name}: "
                + ", ".join(sorted(missing_root))
            )
        trial_results = sorted(
            relative
            for relative in allowed
            if len(Path(relative).parts) == 2
            and Path(relative).name == "result.json"
        )
        if len(trial_results) != 89:
            raise ReleaseAssetError(
                f"control release allowlist does not contain 89 trial results: "
                f"{root.name}"
            )
        for result_relative in trial_results:
            trial_dir = Path(result_relative).parent.as_posix()
            required = {
                f"{trial_dir}/config.json",
                f"{trial_dir}/lock.json",
                f"{trial_dir}/result.json",
            }
            if not required <= set(allowed):
                raise ReleaseAssetError(
                    f"control trial is missing release-safe roots: "
                    f"{root.name}/{trial_dir}"
                )
        for relative, source in sorted(allowed.items()):
            members.append(
                (
                    f"controls/{root.name}/{relative}",
                    source,
                )
            )
    report_names: set[str] = set()
    report_snapshots: list[FrozenSource] = []
    for report in report_paths:
        if report.name in report_names:
            raise ReleaseAssetError(
                f"duplicate control report filename: {report.name}"
            )
        report_names.add(report.name)
        archive_name = f"controls/reports/{report.name}"
        snapshot = safe_text_source(report, archive_name)
        report_snapshots.append(snapshot)
        members.append((archive_name, snapshot))
    summary_snapshot = safe_text_source(
        control_summary_path,
        "controls/control-summary.json",
    )
    members.append(
        (
            "controls/control-summary.json",
            summary_snapshot,
        )
    )
    if validated_summary is not None:
        if (
            read_frozen_json_object(
                summary_snapshot,
                "controls/control-summary.json",
            )
            != validated_summary
        ):
            raise ReleaseAssetError(
                "frozen control summary differs from strict validation"
            )
        controls = validated_summary.get("controls")
        if not isinstance(controls, dict):
            raise ReleaseAssetError(
                "strict control summary has no controls"
            )
        expected_report_hashes = {
            value.get("report_sha256")
            for value in controls.values()
            if isinstance(value, dict)
        }
        actual_report_hashes = {
            source.sha256 for source in report_snapshots
        }
        if actual_report_hashes != expected_report_hashes:
            raise ReleaseAssetError(
                "frozen control reports differ from strict validation"
            )
        for role, digest in evidence_manifest_hashes.items():
            control = controls.get(role)
            if (
                not isinstance(control, dict)
                or control.get("evidence_manifest_sha256") != digest
            ):
                raise ReleaseAssetError(
                    "frozen control evidence manifest differs from "
                    f"strict validation: {role}"
                )
    return members


def strict_remediation_inputs(
    *,
    controls: list[Path],
    reports: list[Path],
    control_summary_path: Path,
    remediation_dir: Path,
    remediation_report_path: Path,
    remediation_attestation_path: Path,
) -> dict[str, Any]:
    oracle_control = next(
        path for path in controls if path.name.startswith("full-oracle-89-")
    )
    oracle_report = next(
        path
        for path in reports
        if CONTROL_SUMMARY.report_job_name(path) == oracle_control.name
    )
    try:
        regenerated = CONTROL_REMEDIATION.build_attestation(
            primary_control_dir=oracle_control,
            primary_report_path=oracle_report,
            control_summary_path=control_summary_path,
            remediation_dir=remediation_dir,
            remediation_report_path=remediation_report_path,
        )
    except CONTROL_REMEDIATION.RemediationAttestationError as error:
        raise ReleaseAssetError(
            f"strict remediation validation failed: {error}"
        ) from error
    published = read_json_object(remediation_attestation_path)
    if published != regenerated:
        raise ReleaseAssetError(
            "published remediation attestation differs from strict sources"
        )
    return regenerated


def remediation_members(
    remediation_dir: Path,
    remediation_report_path: Path,
    remediation_attestation_path: Path,
    attestation: dict[str, Any],
) -> list[FrozenMember]:
    remediation_dir = remediation_dir.resolve()
    by_relative = validate_evidence_inventory(remediation_dir)
    trial_dirs: set[str] = set()
    for relative, source in by_relative.items():
        parts = Path(relative).parts
        if len(parts) != 2 or parts[1] != "result.json":
            continue
        result = read_frozen_json_object(
            source,
            f"{remediation_dir.name}/{relative}",
        )
        if result.get("trial_name") == parts[0]:
            trial_dirs.add(parts[0])
    cases = attestation.get("cases")
    if not isinstance(cases, list):
        raise ReleaseAssetError("remediation attestation has no cases")
    attested_trial_dirs = {
        case.get("remediation", {}).get("trial_name")
        for case in cases
        if isinstance(case, dict)
        and isinstance(case.get("remediation"), dict)
    }
    if (
        len(trial_dirs) != len(cases)
        or trial_dirs != attested_trial_dirs
    ):
        raise ReleaseAssetError(
            "remediation trial roots differ from the attested cases"
        )
    allowed = {
        relative: source
        for relative, source in by_relative.items()
        if allowed_control_relative_path(relative, trial_dirs)
    }
    missing_root = (
        CONTROL_ROOT_ALLOWLIST | CONTROL_PROVENANCE_ALLOWLIST
    ) - set(allowed)
    if missing_root:
        raise ReleaseAssetError(
            "remediation evidence is missing release-safe files: "
            + ", ".join(sorted(missing_root))
        )
    for trial_dir in sorted(trial_dirs):
        required = {
            f"{trial_dir}/config.json",
            f"{trial_dir}/lock.json",
            f"{trial_dir}/result.json",
        }
        if not required <= set(allowed):
            raise ReleaseAssetError(
                f"remediation trial is missing release-safe roots: {trial_dir}"
            )
    members: list[FrozenMember] = [
        (
            f"remediation/{remediation_dir.name}/{relative}",
            source,
        )
        for relative, source in sorted(allowed.items())
    ]
    report_archive_name = (
        f"remediation/reports/{remediation_report_path.name}"
    )
    report_snapshot = safe_text_source(
        remediation_report_path,
        report_archive_name,
    )
    attestation_archive_name = (
        "remediation/control-remediation-attestation.json"
    )
    attestation_snapshot = safe_text_source(
        remediation_attestation_path,
        attestation_archive_name,
    )
    if (
        read_frozen_json_object(
            attestation_snapshot,
            attestation_archive_name,
        )
        != attestation
    ):
        raise ReleaseAssetError(
            "frozen remediation attestation differs from strict validation"
        )
    remediation_job = attestation.get("remediation_job")
    evidence_manifest = by_relative.get("evidence-sha256.json")
    if (
        not isinstance(remediation_job, dict)
        or remediation_job.get("report_sha256") != report_snapshot.sha256
        or evidence_manifest is None
        or remediation_job.get("evidence_manifest_sha256")
        != evidence_manifest.sha256
    ):
        raise ReleaseAssetError(
            "frozen remediation report or evidence manifest differs from "
            "strict validation"
        )
    members.extend(
        [
            (
                report_archive_name,
                report_snapshot,
            ),
            (
                attestation_archive_name,
                attestation_snapshot,
            ),
        ]
    )
    return members


def write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def frozen_member_source(
    members: Iterable[FrozenMember],
    archive_name: str,
) -> FrozenSource:
    matches = [
        source
        for name, source in members
        if name == archive_name
    ]
    if len(matches) != 1:
        raise ReleaseAssetError(
            f"release snapshot is missing a unique member: {archive_name}"
        )
    return matches[0]


def output_entry_names(output_dir: Path) -> frozenset[str]:
    try:
        return frozenset(path.name for path in output_dir.iterdir())
    except OSError as error:
        raise ReleaseAssetError(
            f"cannot inspect release output directory: {output_dir}"
        ) from error


def path_entry_exists(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError as error:
        raise ReleaseAssetError(
            f"cannot inspect release output path: {path}"
        ) from error
    return True


def reject_output_reparse_points(output_dir: Path) -> None:
    """Reject symlinks, junctions, and other reparse points before resolve."""

    raw_absolute = output_dir.absolute()
    for candidate in (raw_absolute, *raw_absolute.parents):
        try:
            metadata = candidate.lstat()
        except FileNotFoundError:
            continue
        except OSError as error:
            raise ReleaseAssetError(
                f"cannot inspect release output path component: {candidate}"
            ) from error
        if stat.S_ISLNK(metadata.st_mode):
            raise ReleaseAssetError(
                "release output directory must not be a symlink or "
                f"traverse one: {candidate}"
            )
        is_junction = getattr(candidate, "is_junction", None)
        junction = bool(is_junction()) if callable(is_junction) else False
        attributes = getattr(metadata, "st_file_attributes", 0)
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        if junction or (reparse_flag and attributes & reparse_flag):
            raise ReleaseAssetError(
                "release output directory must not traverse a junction "
                f"or reparse point: {candidate}"
            )


def output_directory_identity(output_dir: Path) -> tuple[int, int]:
    try:
        metadata = output_dir.lstat()
    except OSError as error:
        raise ReleaseAssetError(
            f"cannot inspect release output directory: {output_dir}"
        ) from error
    if not stat.S_ISDIR(metadata.st_mode):
        raise ReleaseAssetError(
            f"release output is not a directory: {output_dir}"
        )
    return metadata.st_dev, metadata.st_ino


def raise_output_directory_changed(
    actual: frozenset[str],
    target_names: frozenset[str],
) -> None:
    appeared_targets = sorted(actual & target_names)
    if appeared_targets:
        raise ReleaseAssetError(
            "release target appeared during build: "
            + ", ".join(appeared_targets)
        )
    raise ReleaseAssetError(
        "release output directory changed during build: "
        + ", ".join(sorted(actual))
    )


def atomic_rename_directory_no_replace(
    source: Path,
    target: Path,
) -> None:
    """Atomically rename a directory while refusing an existing target."""

    try:
        if os.name == "nt":
            os.rename(source, target)
        elif sys.platform.startswith("linux"):
            import ctypes

            libc = ctypes.CDLL(None, use_errno=True)
            try:
                renameat2 = libc.renameat2
            except AttributeError as error:
                raise ReleaseAssetError(
                    "atomic no-replace directory publication is unsupported"
                ) from error
            renameat2.argtypes = [
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_uint,
            ]
            renameat2.restype = ctypes.c_int
            result = renameat2(
                -100,
                os.fsencode(source),
                -100,
                os.fsencode(target),
                1,
            )
            if result != 0:
                error_number = ctypes.get_errno()
                raise OSError(
                    error_number,
                    os.strerror(error_number),
                    str(target),
                )
        elif sys.platform == "darwin":
            import ctypes

            libc = ctypes.CDLL(None, use_errno=True)
            renamex_np = libc.renamex_np
            renamex_np.argtypes = [
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_uint,
            ]
            renamex_np.restype = ctypes.c_int
            result = renamex_np(
                os.fsencode(source),
                os.fsencode(target),
                0x00000004,
            )
            if result != 0:
                error_number = ctypes.get_errno()
                raise OSError(
                    error_number,
                    os.strerror(error_number),
                    str(target),
                )
        else:
            raise ReleaseAssetError(
                "atomic no-replace directory publication is unsupported"
            )
    except ReleaseAssetError:
        raise
    except OSError as error:
        target_exists = path_entry_exists(target)
        if (
            target_exists
            or error.errno in {errno.EEXIST, errno.ENOTEMPTY}
            or getattr(error, "winerror", None) in {80, 183}
        ):
            raise ReleaseAssetError(
                f"release output directory appeared during build: {target}"
            ) from error
        raise ReleaseAssetError(
            f"cannot atomically publish release directory: {target}"
        ) from error


def publish_staged_directory_no_clobber(
    *,
    stage: Path,
    output_dir: Path,
    output_names: Iterable[str],
    raw_output_dir: Path,
    output_existed: bool,
    initial_identity: tuple[int, int] | None,
) -> None:
    """Atomically publish one complete directory without replacement."""

    target_names = frozenset(output_names)
    staged_names = output_entry_names(stage)
    if staged_names != target_names:
        raise ReleaseAssetError(
            "staged release directory does not contain the exact output set"
        )
    stage_identity = output_directory_identity(stage)
    reject_output_reparse_points(raw_output_dir)
    if output_existed:
        if initial_identity is None:
            raise ReleaseAssetError(
                "release output directory identity was not captured"
            )
        if output_directory_identity(output_dir) != initial_identity:
            raise ReleaseAssetError(
                "release output directory changed identity during build"
            )
        actual = output_entry_names(output_dir)
        if actual:
            raise_output_directory_changed(actual, target_names)
        try:
            output_dir.rmdir()
        except OSError as error:
            raise ReleaseAssetError(
                "release output directory changed during build: "
                f"{output_dir}"
            ) from error
    elif path_entry_exists(output_dir):
        raise ReleaseAssetError(
            f"release output directory appeared during build: {output_dir}"
        )
    reject_output_reparse_points(raw_output_dir)
    atomic_rename_directory_no_replace(stage, output_dir)
    if (
        output_directory_identity(output_dir) != stage_identity
        or output_entry_names(output_dir) != target_names
    ):
        raise ReleaseAssetError(
            "published release directory differs from the staged directory"
        )


def build_release_assets(
    *,
    version: str,
    public_root: Path,
    control_dirs: Iterable[Path],
    report_paths: Iterable[Path],
    control_summary_path: Path | None = None,
    remediation_dir: Path | None = None,
    remediation_report_path: Path | None = None,
    remediation_attestation_path: Path | None = None,
    output_dir: Path,
    require_remediation: bool = False,
    support_root: Path = PROJECT_ROOT,
) -> dict[str, Any]:
    label = normalized_version(version)
    public_name = f"tb21-public-evidence-{label}.zip"
    controls_name = f"tb21-full-control-results-{label}.zip"
    remediation_name = f"tb21-control-remediation-{label}.zip"
    manifest_name = "release-manifest.json"
    sums_name = "SHA256SUMS"
    raw_output_dir = output_dir.absolute()
    reject_output_reparse_points(raw_output_dir)
    output_dir = raw_output_dir.resolve()
    output_existed = path_entry_exists(output_dir)
    initial_output_identity: tuple[int, int] | None = None
    if output_existed:
        initial_output_identity = output_directory_identity(output_dir)
        initial_output_entries = output_entry_names(output_dir)
        if initial_output_entries:
            raise ReleaseAssetError(
                "release output directory must be new or empty: "
                f"{output_dir}"
            )

    public_root = public_root.resolve()
    if control_summary_path is None:
        control_summary_path = (
            public_root / "controls" / "control-summary.json"
        )
    control_summary_path = control_summary_path.resolve()
    controls, reports, strict_summary = strict_control_inputs(
        control_dirs=control_dirs,
        report_paths=report_paths,
        control_summary_path=control_summary_path,
    )
    remediation_values = (
        remediation_dir,
        remediation_report_path,
        remediation_attestation_path,
    )
    if remediation_attestation_path is None:
        candidate = (
            public_root
            / "controls"
            / "control-remediation-attestation.json"
        )
        if candidate.is_file():
            remediation_attestation_path = candidate
            remediation_values = (
                remediation_dir,
                remediation_report_path,
                remediation_attestation_path,
            )
    has_remediation = any(value is not None for value in remediation_values)
    if require_remediation and not all(
        value is not None for value in remediation_values
    ):
        raise ReleaseAssetError(
            "release mode requires remediation directory, report, "
            "and attestation"
        )
    if has_remediation and not all(
        value is not None for value in remediation_values
    ):
        raise ReleaseAssetError(
            "remediation directory, report, and attestation are all required"
        )
    strict_remediation: dict[str, Any] | None = None
    if has_remediation:
        assert remediation_dir is not None
        assert remediation_report_path is not None
        assert remediation_attestation_path is not None
        remediation_dir = remediation_dir.resolve()
        remediation_report_path = remediation_report_path.resolve()
        remediation_attestation_path = (
            remediation_attestation_path.resolve()
        )
        strict_remediation = strict_remediation_inputs(
            controls=controls,
            reports=reports,
            control_summary_path=control_summary_path,
            remediation_dir=remediation_dir,
            remediation_report_path=remediation_report_path,
            remediation_attestation_path=remediation_attestation_path,
        )
    try:
        output_dir.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise ReleaseAssetError(
            f"cannot create release output parent: {output_dir.parent}"
        ) from error
    reject_output_reparse_points(raw_output_dir)

    with tempfile.TemporaryDirectory(
        prefix=f".{output_dir.name}.tb21-release-",
        dir=output_dir.parent,
    ) as temporary:
        stage = Path(temporary)
        public_sources = public_members(
            public_root,
            support_root=support_root,
            validated_control_summary=strict_summary,
            validated_remediation=strict_remediation,
        )
        control_sources = control_members(
            controls,
            reports,
            control_summary_path,
            validated_summary=strict_summary,
        )
        remediation_sources: list[FrozenMember] | None = None
        if strict_remediation is not None:
            assert remediation_dir is not None
            assert remediation_report_path is not None
            assert remediation_attestation_path is not None
            remediation_sources = remediation_members(
                remediation_dir,
                remediation_report_path,
                remediation_attestation_path,
                strict_remediation,
            )

        public_summary_source = frozen_member_source(
            public_sources,
            "evidence/public/controls/control-summary.json",
        )
        control_summary_source = frozen_member_source(
            control_sources,
            "controls/control-summary.json",
        )
        if public_summary_source.sha256 != control_summary_source.sha256:
            raise ReleaseAssetError(
                "public and control assets froze different control summaries"
            )
        if strict_remediation is not None:
            source_binding = strict_remediation.get("source_binding")
            if (
                not isinstance(source_binding, dict)
                or source_binding.get("control_summary_sha256")
                != control_summary_source.sha256
            ):
                raise ReleaseAssetError(
                    "frozen control summary differs from remediation binding"
                )
            assert remediation_sources is not None
            public_attestation_source = frozen_member_source(
                public_sources,
                (
                    "evidence/public/controls/"
                    "control-remediation-attestation.json"
                ),
            )
            remediation_attestation_source = frozen_member_source(
                remediation_sources,
                "remediation/control-remediation-attestation.json",
            )
            if (
                public_attestation_source.sha256
                != remediation_attestation_source.sha256
            ):
                raise ReleaseAssetError(
                    "public and remediation assets froze different "
                    "attestations"
                )

        public_asset = write_deterministic_zip(
            stage / public_name,
            public_sources,
        )
        controls_asset = write_deterministic_zip(
            stage / controls_name,
            control_sources,
        )
        remediation_asset: dict[str, Any] | None = None
        if strict_remediation is not None:
            assert remediation_report_path is not None
            assert remediation_sources is not None
            remediation_asset = write_deterministic_zip(
                stage / remediation_name,
                remediation_sources,
            )
        assets = [public_asset, controls_asset]
        if remediation_asset is not None:
            assets.append(remediation_asset)
        manifest = {
            "schema_version": 1,
            "release": version,
            "assets": assets,
            "controls": [path.name for path in controls],
            "control_summary": {
                "filename": control_summary_path.name,
                "sha256": control_summary_source.sha256,
                "official_task_set_sha256": strict_summary[
                    "source_binding"
                ]["official_task_set_sha256"],
            },
            "control_reports": [
                {
                    "filename": path.name,
                    "sha256": frozen_member_source(
                        control_sources,
                        f"controls/reports/{path.name}",
                    ).sha256,
                }
                for path in reports
            ],
            "control_asset_policy": (
                "allowlisted text evidence only; agent, environment, artifact, "
                "binary, and symlink payloads are excluded"
            ),
        }
        if strict_remediation is not None:
            assert remediation_report_path is not None
            assert remediation_sources is not None
            manifest["control_remediation"] = {
                "job_name": strict_remediation["remediation_job"][
                    "job_name"
                ],
                "targeted_case_count": strict_remediation["coverage"][
                    "targeted_case_count"
                ],
                "resolved_case_count": strict_remediation["coverage"][
                    "resolved_case_count"
                ],
                "unresolved_case_count": strict_remediation["coverage"][
                    "unresolved_case_count"
                ],
                "reward_one_count": strict_remediation["remediation_job"][
                    "reward_one"
                ],
                "reward_zero_count": strict_remediation["remediation_job"][
                    "reward_zero"
                ],
                "exception_count": strict_remediation["remediation_job"][
                    "exceptions"
                ],
                "attestation_sha256": frozen_member_source(
                    remediation_sources,
                    "remediation/control-remediation-attestation.json",
                ).sha256,
                "report_sha256": frozen_member_source(
                    remediation_sources,
                    f"remediation/reports/{remediation_report_path.name}",
                ).sha256,
                "policy": strict_remediation["policy"],
            }
        write_json(stage / manifest_name, manifest)
        sums_rows = [
            (public_asset["filename"], public_asset["sha256"]),
            (controls_asset["filename"], controls_asset["sha256"]),
        ]
        if remediation_asset is not None:
            sums_rows.append(
                (
                    remediation_asset["filename"],
                    remediation_asset["sha256"],
                )
            )
        sums_rows.append(
            (manifest_name, sha256_file(stage / manifest_name))
        )
        (stage / sums_name).write_text(
            "".join(f"{digest}  {name}\n" for name, digest in sums_rows),
            encoding="utf-8",
            newline="\n",
        )
        output_names = [
            public_name,
            controls_name,
            manifest_name,
            sums_name,
        ]
        if remediation_asset is not None:
            output_names.insert(2, remediation_name)
        publish_staged_directory_no_clobber(
            stage=stage,
            output_dir=output_dir,
            output_names=output_names,
            raw_output_dir=raw_output_dir,
            output_existed=output_existed,
            initial_identity=initial_output_identity,
        )
    if require_remediation:
        expected_names = frozenset(
            {
                public_name,
                controls_name,
                remediation_name,
                manifest_name,
                sums_name,
            }
        )
        actual_names = frozenset(path.name for path in output_dir.iterdir())
        if (
            len(manifest["assets"]) != 3
            or actual_names != expected_names
        ):
            raise ReleaseAssetError(
                "release mode did not produce exactly three ZIP assets, "
                "release-manifest.json, and SHA256SUMS"
            )
    return manifest


def main() -> int:
    args = parse_args()
    manifest = build_release_assets(
        version=args.version,
        public_root=args.public_root,
        control_dirs=args.control_dir,
        report_paths=args.report,
        control_summary_path=args.control_summary,
        remediation_dir=args.remediation_dir,
        remediation_report_path=args.remediation_report,
        remediation_attestation_path=args.remediation_attestation,
        output_dir=args.output_dir,
        require_remediation=args.require_remediation,
    )
    print(
        "release assets built: "
        + ", ".join(
            f"{item['filename']} ({item['size_bytes']} bytes)"
            for item in manifest["assets"]
        )
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ReleaseAssetError, OSError) as error:
        raise SystemExit(f"release asset build failed: {error}") from error
