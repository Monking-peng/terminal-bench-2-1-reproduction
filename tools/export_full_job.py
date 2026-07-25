#!/usr/bin/env python3
"""Safely export one terminal Harbor Job from a UNC tree to local storage.

The exporter deliberately does not invoke ``wsl.exe``.  It treats the source
as immutable evidence: every ordinary file is inventoried by relative path,
size, and SHA-256; copied with streaming I/O; and checked again before a
same-parent, no-replace atomic publication.

Only file bytes and the directory layout are reproduced.  Linux ownership,
mode bits, timestamps, sparse-file layout, and other filesystem metadata are
not claimed to be preserved.
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import os
import stat
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence


CHUNK_SIZE = 1024 * 1024
EVIDENCE_MANIFEST_NAME = "evidence-sha256.json"
WINDOWS_FORBIDDEN_CHARS = frozenset('<>:"|?*')
WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{index}" for index in range(1, 10)}
    | {f"LPT{index}" for index in range(1, 10)}
)


class ExportError(RuntimeError):
    """Raised when an export cannot be proven safe and complete."""


@dataclass(frozen=True)
class StatSignature:
    mode: int
    size: int
    device: int
    inode: int
    mtime_ns: int


@dataclass(frozen=True)
class FileSnapshot:
    relative: tuple[str, ...]
    size_bytes: int
    sha256: str
    stat_signature: StatSignature

    @property
    def relative_posix(self) -> str:
        return "/".join(self.relative)


@dataclass(frozen=True)
class DirectorySnapshot:
    relative: tuple[str, ...]
    stat_signature: StatSignature

    @property
    def relative_posix(self) -> str:
        return "/".join(self.relative)


@dataclass(frozen=True)
class TreeSnapshot:
    root_signature: StatSignature
    directories: tuple[DirectorySnapshot, ...]
    files: tuple[FileSnapshot, ...]

    def files_by_relative(self) -> dict[str, FileSnapshot]:
        return {item.relative_posix: item for item in self.files}


@dataclass(frozen=True)
class ExtraFile:
    source: Path
    relative: tuple[str, ...]

    @property
    def relative_posix(self) -> str:
        return "/".join(self.relative)


@dataclass(frozen=True)
class ExportResult:
    destination: Path
    file_count: int
    total_size_bytes: int
    manifest_sha256: str | None


def _is_unc_path(path: Path) -> bool:
    value = os.fspath(path)
    return value.startswith("\\\\") or value.startswith("//")


def _has_lexical_parent_reference(path: Path) -> bool:
    anchor = path.anchor
    return any(part in {".", ".."} for part in path.parts if part != anchor)


def _require_absolute_path(
    raw: str | os.PathLike[str],
    *,
    role: str,
) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        raise ExportError(f"{role} must be an absolute path: {path}")
    if _has_lexical_parent_reference(path):
        raise ExportError(f"{role} may not contain '.' or '..': {path}")
    return path


def _validate_component(component: str) -> None:
    if (
        not component
        or component in {".", ".."}
        or "/" in component
        or "\\" in component
        or "\x00" in component
    ):
        raise ExportError(f"Unsafe relative path component: {component!r}")
    if component[-1:] in {" ", "."}:
        raise ExportError(
            f"Relative path is not safely representable on Windows: {component!r}"
        )
    if any(ord(char) < 32 or char in WINDOWS_FORBIDDEN_CHARS for char in component):
        raise ExportError(
            f"Relative path is not safely representable on Windows: {component!r}"
        )
    stem = component.split(".", 1)[0].upper()
    if stem in WINDOWS_RESERVED_NAMES:
        raise ExportError(
            f"Relative path uses a reserved Windows name: {component!r}"
        )


def parse_relative_path(value: str) -> tuple[str, ...]:
    """Parse a destination-relative path without allowing traversal."""

    if not value or value.startswith(("/", "\\")):
        raise ExportError(f"Unsafe relative path: {value!r}")
    normalized = value.replace("\\", "/")
    components = normalized.split("/")
    for component in components:
        _validate_component(component)
    return tuple(components)


def parse_extra_file_spec(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError(
            "--extra-file must use SOURCE=RELATIVE syntax"
        )
    source, relative = value.split("=", 1)
    if not source or not relative:
        raise argparse.ArgumentTypeError(
            "--extra-file must use non-empty SOURCE=RELATIVE values"
        )
    return source, relative


def _stat_is_reparse_point(value: os.stat_result) -> bool:
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    attributes = getattr(value, "st_file_attributes", 0)
    return bool(attributes & reparse_flag)


def _signature(value: os.stat_result) -> StatSignature:
    # WSL's Plan9/UNC view can lazily reconcile ctime on the first open of a
    # recently-created file or directory even when its bytes, mtime, inode,
    # type, and directory entries are unchanged.  ctime is metadata rather
    # than exported evidence, so it is deliberately excluded.  Byte changes
    # remain guarded by size + SHA-256 and by independent whole-tree scans.
    return StatSignature(
        mode=value.st_mode,
        size=value.st_size,
        device=value.st_dev,
        inode=value.st_ino,
        mtime_ns=value.st_mtime_ns,
    )


def _lstat_ordinary(path: Path, *, expected: str) -> os.stat_result:
    try:
        value = os.lstat(path)
    except OSError as exc:
        raise ExportError(f"Cannot inspect {path}: {exc}") from exc
    if stat.S_ISLNK(value.st_mode) or _stat_is_reparse_point(value):
        raise ExportError(f"Symlink, junction, or reparse point is forbidden: {path}")
    if expected == "file" and not stat.S_ISREG(value.st_mode):
        raise ExportError(f"Expected an ordinary file: {path}")
    if expected == "directory" and not stat.S_ISDIR(value.st_mode):
        raise ExportError(f"Expected an ordinary directory: {path}")
    return value


def _same_open_file(
    path_value: os.stat_result,
    open_value: os.stat_result,
) -> bool:
    if not stat.S_ISREG(open_value.st_mode):
        return False
    if path_value.st_dev and path_value.st_ino:
        return (
            path_value.st_dev == open_value.st_dev
            and path_value.st_ino == open_value.st_ino
        )
    return (
        path_value.st_size == open_value.st_size
        and path_value.st_mtime_ns == open_value.st_mtime_ns
    )


def _same_stream_state(
    path_value: os.stat_result,
    open_value: os.stat_result,
) -> bool:
    """Compare stable stream fields.

    On Windows, ``fstat`` can report a creation/change timestamp with slightly
    different precision or semantics than ``lstat`` for the same handle.
    Identity, type, size, and modification time remain comparable; the two
    path-based ``lstat`` calls still compare ctime as a mutation signal.
    """

    return (
        stat.S_IFMT(path_value.st_mode) == stat.S_IFMT(open_value.st_mode)
        and path_value.st_size == open_value.st_size
        and path_value.st_dev == open_value.st_dev
        and path_value.st_ino == open_value.st_ino
        and path_value.st_mtime_ns == open_value.st_mtime_ns
    )


def _open_source_file(path: Path) -> tuple[int, os.stat_result]:
    before = _lstat_ordinary(path, expected="file")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise ExportError(f"Cannot open source file {path}: {exc}") from exc
    try:
        opened = os.fstat(descriptor)
        after = _lstat_ordinary(path, expected="file")
        if (
            not _same_open_file(before, opened)
            or not _same_open_file(after, opened)
            or _signature(before) != _signature(after)
        ):
            raise ExportError(f"Source file changed while it was opened: {path}")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor, before


def _hash_file(path: Path) -> tuple[int, str, StatSignature]:
    descriptor, before = _open_source_file(path)
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(descriptor, "rb", closefd=True) as stream:
            for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
                size += len(chunk)
                digest.update(chunk)
            after_open = os.fstat(stream.fileno())
    except OSError as exc:
        raise ExportError(f"Cannot hash source file {path}: {exc}") from exc
    after_path = _lstat_ordinary(path, expected="file")
    if (
        not _same_stream_state(before, after_open)
        or _signature(before) != _signature(after_path)
        or size != before.st_size
    ):
        raise ExportError(f"Source file changed while hashing: {path}")
    return size, digest.hexdigest(), _signature(before)


def _snapshot_tree(root: Path) -> TreeSnapshot:
    root_before = _lstat_ordinary(root, expected="directory")
    directories: list[DirectorySnapshot] = []
    files: list[FileSnapshot] = []
    windows_keys: dict[str, str] = {}

    def register(relative: tuple[str, ...]) -> None:
        relative_posix = "/".join(relative)
        key = relative_posix.casefold()
        previous = windows_keys.get(key)
        if previous is not None and previous != relative_posix:
            raise ExportError(
                "Source contains paths that collide on Windows: "
                f"{previous!r} and {relative_posix!r}"
            )
        windows_keys[key] = relative_posix

    def walk(directory: Path, relative: tuple[str, ...]) -> None:
        directory_before = _lstat_ordinary(directory, expected="directory")
        try:
            with os.scandir(directory) as stream:
                entries = sorted(stream, key=lambda item: item.name)
        except OSError as exc:
            raise ExportError(f"Cannot enumerate source directory {directory}: {exc}") from exc

        for entry in entries:
            _validate_component(entry.name)
            child_relative = (*relative, entry.name)
            register(child_relative)
            child = directory / entry.name
            try:
                entry_stat = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise ExportError(f"Cannot inspect source entry {child}: {exc}") from exc
            if (
                entry.is_symlink()
                or stat.S_ISLNK(entry_stat.st_mode)
                or _stat_is_reparse_point(entry_stat)
            ):
                raise ExportError(
                    f"Symlink, junction, or reparse point is forbidden: {child}"
                )
            if stat.S_ISDIR(entry_stat.st_mode):
                walk(child, child_relative)
                stable = _lstat_ordinary(child, expected="directory")
                directories.append(
                    DirectorySnapshot(child_relative, _signature(stable))
                )
            elif stat.S_ISREG(entry_stat.st_mode):
                size, digest, file_signature = _hash_file(child)
                files.append(
                    FileSnapshot(
                        relative=child_relative,
                        size_bytes=size,
                        sha256=digest,
                        stat_signature=file_signature,
                    )
                )
            else:
                raise ExportError(f"Special filesystem object is forbidden: {child}")

        directory_after = _lstat_ordinary(directory, expected="directory")
        if _signature(directory_before) != _signature(directory_after):
            raise ExportError(
                f"Source directory changed while it was enumerated: {directory}"
            )

    walk(root, ())
    root_after = _lstat_ordinary(root, expected="directory")
    if _signature(root_before) != _signature(root_after):
        raise ExportError(f"Source root changed while it was inventoried: {root}")
    directories.sort(key=lambda item: item.relative_posix)
    files.sort(key=lambda item: item.relative_posix)
    return TreeSnapshot(
        root_signature=_signature(root_before),
        directories=tuple(directories),
        files=tuple(files),
    )


def _snapshot_content_equal(first: TreeSnapshot, second: TreeSnapshot) -> bool:
    if first.root_signature != second.root_signature:
        return False
    if first.directories != second.directories:
        return False
    return first.files == second.files


def _copy_file_verified(
    source: Path,
    destination: Path,
    expected: FileSnapshot,
) -> None:
    descriptor, before = _open_source_file(source)
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(descriptor, "rb", closefd=True) as input_stream:
            try:
                with destination.open("xb") as output_stream:
                    for chunk in iter(lambda: input_stream.read(CHUNK_SIZE), b""):
                        size += len(chunk)
                        digest.update(chunk)
                        output_stream.write(chunk)
                    output_stream.flush()
                    os.fsync(output_stream.fileno())
            except OSError as exc:
                raise ExportError(
                    f"Cannot write staging file {destination}: {exc}"
                ) from exc
            after_open = os.fstat(input_stream.fileno())
    except OSError as exc:
        raise ExportError(f"Cannot copy source file {source}: {exc}") from exc

    after_path = _lstat_ordinary(source, expected="file")
    actual_signature = _signature(before)
    if (
        actual_signature != expected.stat_signature
        or not _same_stream_state(before, after_open)
        or actual_signature != _signature(after_path)
        or size != expected.size_bytes
        or digest.hexdigest() != expected.sha256
    ):
        raise ExportError(f"Source file changed while copying: {source}")


def _read_terminal_result(path: Path, expected: FileSnapshot) -> dict:
    descriptor, before = _open_source_file(path)
    try:
        with os.fdopen(descriptor, "r", encoding="utf-8", closefd=True) as stream:
            payload = json.load(stream)
            after_open = os.fstat(stream.fileno())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportError(f"Root result.json is not valid UTF-8 JSON: {exc}") from exc
    after_path = _lstat_ordinary(path, expected="file")
    if (
        _signature(before) != expected.stat_signature
        or not _same_stream_state(before, after_open)
        or _signature(before) != _signature(after_path)
    ):
        raise ExportError("Root result.json changed while validating terminal state")
    if not isinstance(payload, dict):
        raise ExportError("Root result.json must contain a JSON object")
    return payload


def _strict_nonnegative_integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ExportError(f"Root result.json field {field} must be a non-negative integer")
    return value


def _validate_terminal_result(payload: dict) -> None:
    finished_at = payload.get("finished_at")
    if not isinstance(finished_at, str) or not finished_at.strip():
        raise ExportError(
            "Harbor Job is not terminal: finished_at must be a non-empty string"
        )
    total = _strict_nonnegative_integer(
        payload.get("n_total_trials"),
        "n_total_trials",
    )
    stats = payload.get("stats")
    if not isinstance(stats, dict):
        raise ExportError("Root result.json field stats must be an object")
    completed = _strict_nonnegative_integer(
        stats.get("n_completed_trials"),
        "stats.n_completed_trials",
    )
    errored = _strict_nonnegative_integer(
        stats.get("n_errored_trials"),
        "stats.n_errored_trials",
    )
    running = _strict_nonnegative_integer(
        stats.get("n_running_trials"),
        "stats.n_running_trials",
    )
    pending = _strict_nonnegative_integer(
        stats.get("n_pending_trials"),
        "stats.n_pending_trials",
    )
    if completed != total:
        raise ExportError(
            "Harbor Job is not terminal: n_completed_trials must equal n_total_trials"
        )
    if running != 0 or pending != 0:
        raise ExportError(
            "Harbor Job is not terminal: running and pending trials must both be zero"
        )
    if errored > completed:
        raise ExportError(
            "Harbor Job result is inconsistent: errored trials exceed completed trials"
        )


def _build_extra_files(
    specifications: Sequence[tuple[str, str]],
) -> tuple[ExtraFile, ...]:
    extras: list[ExtraFile] = []
    destination_keys: dict[str, str] = {}
    for source_raw, relative_raw in specifications:
        source = _require_absolute_path(source_raw, role="Extra-file source")
        relative = parse_relative_path(relative_raw)
        relative_posix = "/".join(relative)
        key = relative_posix.casefold()
        previous = destination_keys.get(key)
        if previous is not None:
            raise ExportError(
                "Duplicate extra-file destination: "
                f"{previous!r} and {relative_posix!r}"
            )
        destination_keys[key] = relative_posix
        extras.append(ExtraFile(source=source, relative=relative))
    return tuple(extras)


def _ensure_combined_layout_safe(
    source_snapshot: TreeSnapshot,
    extras: Sequence[ExtraFile],
    *,
    build_evidence_manifest: bool,
) -> None:
    files = {item.relative_posix.casefold(): item.relative_posix for item in source_snapshot.files}
    directories = {
        item.relative_posix.casefold(): item.relative_posix
        for item in source_snapshot.directories
    }

    def add_file(relative: tuple[str, ...], display: str) -> None:
        key = display.casefold()
        if key in files or key in directories:
            existing = files.get(key) or directories.get(key)
            raise ExportError(
                f"Destination path collision: {existing!r} and {display!r}"
            )
        for index in range(1, len(relative)):
            parent = "/".join(relative[:index]).casefold()
            if parent in files:
                raise ExportError(
                    f"Destination file would be used as a directory: {display!r}"
                )
        prefix = f"{key}/"
        if any(item.startswith(prefix) for item in files) or any(
            item.startswith(prefix) for item in directories
        ):
            raise ExportError(
                f"Destination directory would be replaced by a file: {display!r}"
            )
        files[key] = display
        for index in range(1, len(relative)):
            parent_display = "/".join(relative[:index])
            directories.setdefault(parent_display.casefold(), parent_display)

    for extra in extras:
        add_file(extra.relative, extra.relative_posix)
    if build_evidence_manifest:
        add_file((EVIDENCE_MANIFEST_NAME,), EVIDENCE_MANIFEST_NAME)


def _snapshot_one_file(source: Path, relative: tuple[str, ...]) -> FileSnapshot:
    size, digest, signature = _hash_file(source)
    return FileSnapshot(
        relative=relative,
        size_bytes=size,
        sha256=digest,
        stat_signature=signature,
    )


def _verify_staging_files(
    staging: Path,
    expected_files: dict[str, FileSnapshot],
    *,
    expected_directories: set[str],
    expected_manifest_sha256: str | None,
) -> TreeSnapshot:
    snapshot = _snapshot_tree(staging)
    actual_directories = {
        item.relative_posix for item in snapshot.directories
    }
    if actual_directories != expected_directories:
        missing = sorted(expected_directories - actual_directories)
        extra = sorted(actual_directories - expected_directories)
        raise ExportError(
            f"Staging directory set mismatch; missing={missing!r}, extra={extra!r}"
        )
    actual = snapshot.files_by_relative()
    manifest = actual.pop(EVIDENCE_MANIFEST_NAME, None)
    if expected_manifest_sha256 is None:
        if manifest is not None:
            raise ExportError(
                f"Unexpected staging file: {EVIDENCE_MANIFEST_NAME}"
            )
    elif manifest is None:
        raise ExportError(
            f"Staging is missing generated {EVIDENCE_MANIFEST_NAME}"
        )
    elif manifest.sha256 != expected_manifest_sha256:
        raise ExportError(
            f"Generated {EVIDENCE_MANIFEST_NAME} changed before publication"
        )
    if set(actual) != set(expected_files):
        missing = sorted(set(expected_files) - set(actual))
        extra = sorted(set(actual) - set(expected_files))
        raise ExportError(
            f"Staging file set mismatch; missing={missing!r}, extra={extra!r}"
        )
    for relative, expected in expected_files.items():
        observed = actual[relative]
        if (
            observed.size_bytes != expected.size_bytes
            or observed.sha256 != expected.sha256
        ):
            raise ExportError(f"Staging bytes do not match source: {relative}")
    return snapshot


def _atomic_move_no_replace(source: Path, destination: Path) -> None:
    if os.path.lexists(destination):
        raise ExportError(f"Destination already exists and will not be replaced: {destination}")
    try:
        if os.name == "nt":
            os.rename(source, destination)
            return
        if sys.platform.startswith("linux"):
            libc = ctypes.CDLL(None, use_errno=True)
            renameat2 = getattr(libc, "renameat2", None)
            if renameat2 is None:
                raise ExportError(
                    "This platform lacks atomic rename-without-replace support"
                )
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
                os.fsencode(destination),
                1,
            )
            if result != 0:
                error = ctypes.get_errno()
                raise OSError(error, os.strerror(error), os.fspath(destination))
            return
        raise ExportError(
            "This platform lacks atomic rename-without-replace support"
        )
    except FileExistsError as exc:
        raise ExportError(
            f"Destination appeared during publication and was not replaced: {destination}"
        ) from exc
    except OSError as exc:
        if exc.errno in {errno.EEXIST, errno.ENOTEMPTY}:
            raise ExportError(
                f"Destination appeared during publication and was not replaced: {destination}"
            ) from exc
        raise ExportError(
            f"Cannot atomically publish {source} to {destination}: {exc}"
        ) from exc


def _write_evidence_manifest(
    staging: Path,
    *,
    final_bundle_name: str,
) -> str:
    required = {"config.json", "lock.json", "result.json"}
    before = _snapshot_tree(staging)
    by_relative = before.files_by_relative()
    missing = sorted(required - set(by_relative))
    if missing:
        raise ExportError(
            "Bundle is missing files required by the schema-v1 evidence manifest: "
            + ", ".join(missing)
        )
    if EVIDENCE_MANIFEST_NAME in by_relative:
        raise ExportError(
            f"Refusing to overwrite existing {EVIDENCE_MANIFEST_NAME}"
        )

    files = [
        {
            "path": item.relative_posix,
            "size_bytes": item.size_bytes,
            "sha256": item.sha256,
        }
        for item in before.files
    ]
    payload = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "bundle_name": final_bundle_name,
        "file_count": len(files),
        "total_size_bytes": sum(item["size_bytes"] for item in files),
        "files": files,
    }
    output = staging / EVIDENCE_MANIFEST_NAME
    temporary = staging / f".{EVIDENCE_MANIFEST_NAME}.{uuid.uuid4().hex}.tmp"
    encoded = (
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    try:
        with temporary.open("xb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        _atomic_move_no_replace(temporary, output)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass

    size, digest, _ = _hash_file(output)
    if size != len(encoded) or digest != hashlib.sha256(encoded).hexdigest():
        raise ExportError("Generated evidence manifest failed its own byte check")
    try:
        observed = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportError(f"Generated evidence manifest is unreadable: {exc}") from exc
    if observed != payload:
        raise ExportError("Generated evidence manifest failed its schema payload check")
    return digest


def _object_identity(value: os.stat_result) -> tuple[int, int]:
    identity = (value.st_dev, value.st_ino)
    if identity == (0, 0):
        raise ExportError("Filesystem does not expose a stable object identity")
    return identity


def _remove_owned_directory(
    directory: Path,
    expected_identity: tuple[int, int],
) -> None:
    before = os.lstat(directory)
    if (
        stat.S_ISLNK(before.st_mode)
        or _stat_is_reparse_point(before)
        or not stat.S_ISDIR(before.st_mode)
    ):
        raise ExportError(
            f"Refusing to clean a replaced or linked staging path: {directory}"
        )
    if _object_identity(before) != expected_identity:
        raise ExportError(
            f"Refusing to clean staging after its identity changed: {directory}"
        )
    try:
        with os.scandir(directory) as stream:
            entries = sorted(stream, key=lambda item: item.name)
    except OSError as exc:
        raise ExportError(f"Cannot enumerate staging during cleanup: {directory}") from exc

    for entry in entries:
        child = directory / entry.name
        try:
            child_stat = os.lstat(child)
        except OSError as exc:
            raise ExportError(f"Cannot inspect staging during cleanup: {child}") from exc
        if stat.S_ISLNK(child_stat.st_mode) or _stat_is_reparse_point(child_stat):
            raise ExportError(
                f"Refusing to traverse a linked staging entry during cleanup: {child}"
            )
        if stat.S_ISDIR(child_stat.st_mode):
            _remove_owned_directory(child, _object_identity(child_stat))
        elif stat.S_ISREG(child_stat.st_mode):
            try:
                os.unlink(child)
            except OSError as exc:
                raise ExportError(
                    f"Cannot remove staging file during cleanup: {child}"
                ) from exc
        else:
            raise ExportError(
                f"Refusing to remove a special staging entry during cleanup: {child}"
            )

    after = os.lstat(directory)
    if (
        stat.S_ISLNK(after.st_mode)
        or _stat_is_reparse_point(after)
        or not stat.S_ISDIR(after.st_mode)
        or _object_identity(after) != expected_identity
    ):
        raise ExportError(
            f"Refusing to remove staging after its identity changed: {directory}"
        )
    try:
        os.rmdir(directory)
    except OSError as exc:
        raise ExportError(f"Cannot remove staging directory: {directory}") from exc


def _cleanup_staging(
    staging: Path,
    expected_identity: tuple[int, int],
) -> None:
    if not os.path.lexists(staging):
        return
    _remove_owned_directory(staging, expected_identity)


def export_full_job(
    *,
    source: str | os.PathLike[str],
    destination: str | os.PathLike[str],
    extra_files: Sequence[tuple[str, str]] = (),
    build_evidence_manifest: bool = False,
    require_unc_source: bool = False,
) -> ExportResult:
    """Export one immutable, terminal Job tree.

    ``require_unc_source`` is enabled by the CLI.  Tests and library callers
    may disable only that transport check while retaining all evidence gates.
    """

    source_path = _require_absolute_path(source, role="Source")
    destination_path = _require_absolute_path(destination, role="Destination")
    if require_unc_source and not _is_unc_path(source_path):
        raise ExportError(f"Source must be an absolute UNC path: {source_path}")
    if _is_unc_path(destination_path):
        raise ExportError(
            f"Destination must be on a local filesystem, not UNC: {destination_path}"
        )
    if os.path.lexists(destination_path):
        raise ExportError(
            f"Destination already exists and will not be replaced: {destination_path}"
        )

    parent = destination_path.parent
    _lstat_ordinary(parent, expected="directory")
    source_snapshot = _snapshot_tree(source_path)
    source_files = source_snapshot.files_by_relative()
    result_snapshot = source_files.get("result.json")
    if result_snapshot is None:
        raise ExportError("Source Job root is missing result.json")
    terminal_result = _read_terminal_result(
        source_path / "result.json",
        result_snapshot,
    )
    _validate_terminal_result(terminal_result)

    extras = _build_extra_files(extra_files)
    _ensure_combined_layout_safe(
        source_snapshot,
        extras,
        build_evidence_manifest=build_evidence_manifest,
    )
    extra_snapshots = {
        item.relative_posix: _snapshot_one_file(item.source, item.relative)
        for item in extras
    }
    expected_files = {**source_files, **extra_snapshots}
    expected_directories = {
        item.relative_posix for item in source_snapshot.directories
    }
    for extra in extras:
        for index in range(1, len(extra.relative)):
            expected_directories.add("/".join(extra.relative[:index]))

    staging = parent / (
        f".{destination_path.name}.export-{uuid.uuid4().hex}.tmp"
    )
    try:
        staging.mkdir()
    except OSError as exc:
        raise ExportError(
            f"Cannot create private staging directory {staging}: {exc}"
        ) from exc
    staging_identity = _object_identity(
        _lstat_ordinary(staging, expected="directory")
    )
    try:
        for directory in source_snapshot.directories:
            target = staging.joinpath(*directory.relative)
            target.mkdir()
        for relative in sorted(expected_files):
            target = staging.joinpath(*expected_files[relative].relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            if relative in source_files:
                input_path = source_path.joinpath(*source_files[relative].relative)
            else:
                input_path = next(
                    item.source for item in extras if item.relative_posix == relative
                )
            _copy_file_verified(input_path, target, expected_files[relative])

        _verify_staging_files(
            staging,
            expected_files,
            expected_directories=expected_directories,
            expected_manifest_sha256=None,
        )
        manifest_sha256 = None
        if build_evidence_manifest:
            manifest_sha256 = _write_evidence_manifest(
                staging,
                final_bundle_name=destination_path.name,
            )
            final_staging = _verify_staging_files(
                staging,
                expected_files,
                expected_directories=expected_directories,
                expected_manifest_sha256=manifest_sha256,
            )
            manifest_snapshot = final_staging.files_by_relative().get(
                EVIDENCE_MANIFEST_NAME
            )
            if (
                manifest_snapshot is None
                or manifest_snapshot.sha256 != manifest_sha256
            ):
                raise ExportError(
                    "Generated evidence manifest changed before publication"
                )

        final_source = _snapshot_tree(source_path)
        if not _snapshot_content_equal(source_snapshot, final_source):
            raise ExportError("Source Job tree changed during export")
        for extra in extras:
            if (
                _snapshot_one_file(extra.source, extra.relative)
                != extra_snapshots[extra.relative_posix]
            ):
                raise ExportError(
                    f"Extra-file source changed during export: {extra.source}"
                )

        _verify_staging_files(
            staging,
            expected_files,
            expected_directories=expected_directories,
            expected_manifest_sha256=manifest_sha256,
        )
        _atomic_move_no_replace(staging, destination_path)
        _verify_staging_files(
            destination_path,
            expected_files,
            expected_directories=expected_directories,
            expected_manifest_sha256=manifest_sha256,
        )
    except BaseException as original:
        try:
            _cleanup_staging(staging, staging_identity)
        except ExportError as cleanup_error:
            message = (
                f"Automatic staging cleanup was refused: {cleanup_error}. "
                f"Original failure: {original}"
            )
            if isinstance(original, (KeyboardInterrupt, SystemExit)):
                original.add_note(message)
                raise
            raise ExportError(message) from original
        raise

    final_files = len(expected_files) + int(build_evidence_manifest)
    total_size = sum(item.size_bytes for item in expected_files.values())
    if build_evidence_manifest:
        total_size += destination_path.joinpath(
            EVIDENCE_MANIFEST_NAME
        ).stat().st_size
    return ExportResult(
        destination=destination_path,
        file_count=final_files,
        total_size_bytes=total_size,
        manifest_sha256=manifest_sha256,
    )


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Strictly export one terminal Harbor Job from UNC to a new local "
            "directory without invoking wsl.exe."
        )
    )
    parser.add_argument("--source", required=True)
    parser.add_argument("--destination", required=True)
    parser.add_argument(
        "--extra-file",
        action="append",
        default=[],
        type=parse_extra_file_spec,
        metavar="SOURCE=RELATIVE",
    )
    parser.add_argument("--build-evidence-manifest", action="store_true")
    return parser.parse_args(argv)


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        result = export_full_job(
            source=args.source,
            destination=args.destination,
            extra_files=args.extra_file,
            build_evidence_manifest=args.build_evidence_manifest,
            require_unc_source=True,
        )
    except (ExportError, OSError) as exc:
        print(f"export-full-job: ERROR: {exc}", file=sys.stderr)
        return 2
    manifest = result.manifest_sha256 or "not-built"
    print(
        f"destination={result.destination} files={result.file_count} "
        f"bytes={result.total_size_bytes} evidence_manifest_sha256={manifest}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
