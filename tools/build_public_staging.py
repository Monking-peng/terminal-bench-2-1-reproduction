#!/usr/bin/env python3
"""Build a deterministic, allowlisted public-repository staging directory.

The builder deliberately never walks the source repository as a whole. It
visits only the reviewed roots and files declared below, so private run
directories and the development Git history are outside its read boundary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
INVENTORY_NAME = "public-staging-inventory.json"

# Root files reviewed for the public repository.
ROOT_FILES = (
    Path(".env.example"),
    Path(".gitattributes"),
    Path(".gitignore"),
    Path("CITATION.cff"),
    Path("demo.ps1"),
    Path("LICENSE"),
    Path("pyproject.toml"),
    Path("README.md"),
    Path("THIRD_PARTY_NOTICES.md"),
    Path("upstream.lock.json"),
)

# These are the only directory trees the builder is allowed to traverse.
RECURSIVE_ROOTS = (
    Path("configs"),
    Path("datasets/synthetic-terminal-bench"),
    Path("docs"),
    Path("evidence/public"),
    Path("infra"),
    Path("site"),
    Path("tests"),
    Path("tools"),
)

# Manifests are individually reviewed. In particular,
# terminal-bench-2-1-tasks.{json,csv} are intentionally absent because the
# former contains a development-host path.
APPROVED_MANIFEST_FILES = (
    Path("manifests/registry-resolution.json"),
    Path("manifests/terminal-bench-2-1-runtime-tasks.csv"),
    Path("manifests/terminal-bench-2-1-runtime-tasks.json"),
)

# Generated reports are not copied recursively. Only these text artifacts have
# been approved; screenshots and live/status reports remain private.
APPROVED_REPORT_FILES = (
    Path("reports/generated/harbor-extras-validation.json"),
    Path("reports/generated/harbor-extras-validation.md"),
)

APPROVED_WORKFLOW_FILES = (
    Path(".github/workflows/verify-and-pages.yml"),
)

RELEASE_REQUIRED_FILES = frozenset(
    {
        Path("evidence/public/controls/control-summary.json"),
        Path(
            "evidence/public/controls/"
            "control-remediation-attestation.json"
        ),
    }
)

EXACT_FILES = (
    *ROOT_FILES,
    *APPROVED_MANIFEST_FILES,
    *APPROVED_REPORT_FILES,
    *APPROVED_WORKFLOW_FILES,
)
EXACT_FILE_KEYS = frozenset(path.as_posix() for path in EXACT_FILES)

HARD_DENIED_PARTS = frozenset(
    {
        ".git",
        "runs",
        "release-assets",
    }
)
CACHE_DIRECTORY_NAMES = frozenset(
    {
        ".cache",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        "__pycache__",
        "htmlcov",
        "node_modules",
    }
)
DENIED_FILE_NAMES = frozenset(
    {
        ".env",
        INVENTORY_NAME.casefold(),
    }
)
DENIED_EXTENSIONS = frozenset(
    {
        ".7z",
        ".avi",
        ".bin",
        ".bmp",
        ".db",
        ".dll",
        ".doc",
        ".docx",
        ".dylib",
        ".exe",
        ".gif",
        ".gz",
        ".har",
        ".ico",
        ".jpeg",
        ".jpg",
        ".log",
        ".model",
        ".mov",
        ".mp3",
        ".mp4",
        ".onnx",
        ".otf",
        ".out",
        ".pdf",
        ".pickle",
        ".pkl",
        ".png",
        ".ppt",
        ".pptx",
        ".pt",
        ".pth",
        ".pyc",
        ".so",
        ".sqlite",
        ".sqlite3",
        ".svg",
        ".tar",
        ".tgz",
        ".trace",
        ".ttf",
        ".wav",
        ".webm",
        ".webp",
        ".woff",
        ".woff2",
        ".xls",
        ".xlsx",
        ".xz",
        ".zip",
    }
)
ALLOWED_TEXT_EXTENSIONS = frozenset(
    {
        ".cff",
        ".cfg",
        ".conf",
        ".css",
        ".csv",
        ".env",
        ".html",
        ".ini",
        ".js",
        ".json",
        ".lock",
        ".md",
        ".mjs",
        ".ps1",
        ".py",
        ".service",
        ".sh",
        ".sources",
        ".toml",
        ".ts",
        ".txt",
        ".xml",
        ".yaml",
        ".yml",
    }
)
ALLOWED_EXTENSIONLESS_NAMES = frozenset(
    {
        "dockerfile",
        "harbor",
        "license",
        "sha256sums",
    }
)
STATUS_NAME_PATTERN = re.compile(
    r"(?:^|[-_])(?:live[-_])?status(?:[-_.]|$)",
    re.IGNORECASE,
)


class PublicStagingError(ValueError):
    """Raised when a public staging input or destination is unsafe."""


class InventoryEntry:
    """A source file and its deterministic public inventory metadata."""

    __slots__ = ("relative_path", "sha256", "size_bytes", "source_path")

    def __init__(
        self,
        *,
        relative_path: Path,
        source_path: Path,
        size_bytes: int,
        sha256: str,
    ) -> None:
        self.relative_path = relative_path
        self.source_path = source_path
        self.size_bytes = size_bytes
        self.sha256 = sha256

    def as_json(self) -> dict[str, object]:
        return {
            "path": self.relative_path.as_posix(),
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
        }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-root",
        type=Path,
        default=PROJECT_ROOT,
        help="Private development checkout to read through the fixed allowlist.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="New or empty directory that receives the public staging tree.",
    )
    parser.add_argument(
        "--release",
        action="store_true",
        help=(
            "Require the final control summary and remediation attestation "
            "to be present in the staged dependency closure."
        ),
    )
    return parser.parse_args()


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _validate_relative_shape(relative: Path) -> None:
    rendered = relative.as_posix()
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in {"", ".", ".."} for part in relative.parts)
        or "\\" in rendered
    ):
        raise PublicStagingError(f"unsafe relative path: {rendered!r}")


def _validate_public_file_policy(relative: Path) -> None:
    """Reject a candidate that cannot be part of the public repository."""

    _validate_relative_shape(relative)
    folded_parts = tuple(part.casefold() for part in relative.parts)
    denied = HARD_DENIED_PARTS.intersection(folded_parts)
    if denied:
        raise PublicStagingError(
            f"private path is forbidden in public staging: {relative.as_posix()}"
        )
    if CACHE_DIRECTORY_NAMES.intersection(folded_parts):
        raise PublicStagingError(
            f"cache path is forbidden in public staging: {relative.as_posix()}"
        )

    file_name = relative.name.casefold()
    if file_name in DENIED_FILE_NAMES:
        raise PublicStagingError(
            f"private file is forbidden in public staging: {relative.as_posix()}"
        )
    if STATUS_NAME_PATTERN.search(file_name):
        raise PublicStagingError(
            f"live/status file is forbidden in public staging: "
            f"{relative.as_posix()}"
        )

    suffix = relative.suffix.casefold()
    if suffix in DENIED_EXTENSIONS:
        raise PublicStagingError(
            f"binary or screenshot is forbidden in public staging: "
            f"{relative.as_posix()}"
        )
    if (
        relative.as_posix() not in EXACT_FILE_KEYS
        and suffix not in ALLOWED_TEXT_EXTENSIONS
        and file_name not in ALLOWED_EXTENSIONLESS_NAMES
    ):
        raise PublicStagingError(
            f"unreviewed file type is forbidden in public staging: "
            f"{relative.as_posix()}"
        )


def _validate_source_file(
    source_root: Path,
    relative: Path,
    source_path: Path,
) -> InventoryEntry:
    _validate_public_file_policy(relative)
    if source_path.is_symlink():
        raise PublicStagingError(
            f"symlink is forbidden in public staging: {relative.as_posix()}"
        )
    if not source_path.is_file():
        raise PublicStagingError(
            f"allowlisted source is not a regular file: {relative.as_posix()}"
        )

    try:
        resolved = source_path.resolve(strict=True)
    except OSError as error:
        raise PublicStagingError(
            f"cannot resolve allowlisted source: {relative.as_posix()}"
        ) from error
    if not _is_relative_to(resolved, source_root):
        raise PublicStagingError(
            f"allowlisted source escaped the repository: {relative.as_posix()}"
        )

    try:
        payload = source_path.read_bytes()
        payload.decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise PublicStagingError(
            f"public candidate is not readable UTF-8 text: {relative.as_posix()}"
        ) from error
    if b"\x00" in payload:
        raise PublicStagingError(
            f"public candidate contains binary NUL bytes: {relative.as_posix()}"
        )
    if b"\r\n" in payload:
        raise PublicStagingError(
            f"public candidate must use canonical LF line endings: "
            f"{relative.as_posix()}"
        )

    return InventoryEntry(
        relative_path=relative,
        source_path=source_path,
        size_bytes=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
    )


def _walk_allowed_tree(source_root: Path, relative_root: Path) -> list[Path]:
    """Walk one allowlisted tree without following or reading denied trees."""

    absolute_root = source_root / relative_root
    if absolute_root.is_symlink():
        raise PublicStagingError(
            f"allowlisted root is a symlink: {relative_root.as_posix()}"
        )
    if not absolute_root.is_dir():
        raise PublicStagingError(
            f"missing allowlisted directory: {relative_root.as_posix()}"
        )

    discovered: list[Path] = []

    def visit(directory: Path) -> None:
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda item: item.name)
        except OSError as error:
            relative = directory.relative_to(source_root)
            raise PublicStagingError(
                f"cannot inspect allowlisted directory: {relative.as_posix()}"
            ) from error
        for entry in entries:
            path = Path(entry.path)
            relative = path.relative_to(source_root)
            folded_name = entry.name.casefold()
            if entry.is_symlink():
                raise PublicStagingError(
                    f"symlink is forbidden in public staging: "
                    f"{relative.as_posix()}"
                )
            if entry.is_dir(follow_symlinks=False):
                if folded_name in CACHE_DIRECTORY_NAMES:
                    # Caches are outside the read boundary, even when they
                    # happen to sit under an allowlisted source tree.
                    continue
                if folded_name in HARD_DENIED_PARTS:
                    raise PublicStagingError(
                        f"private directory appeared inside an allowlisted "
                        f"tree: {relative.as_posix()}"
                    )
                visit(path)
                continue
            if entry.is_file(follow_symlinks=False):
                discovered.append(relative)
                continue
            raise PublicStagingError(
                f"non-regular source entry is forbidden: "
                f"{relative.as_posix()}"
            )

    visit(absolute_root)
    return discovered


def collect_public_entries(source_root: Path) -> list[InventoryEntry]:
    """Collect and hash only files reachable from the explicit allowlist."""

    if source_root.is_symlink():
        raise PublicStagingError("source root must not be a symlink")
    try:
        source_root = source_root.resolve(strict=True)
    except OSError as error:
        raise PublicStagingError(f"source root does not exist: {source_root}") from error
    if not source_root.is_dir():
        raise PublicStagingError(f"source root is not a directory: {source_root}")

    relative_files: list[Path] = list(EXACT_FILES)
    for relative_root in RECURSIVE_ROOTS:
        relative_files.extend(_walk_allowed_tree(source_root, relative_root))

    keys = [path.as_posix() for path in relative_files]
    duplicates = sorted(key for key in set(keys) if keys.count(key) > 1)
    if duplicates:
        raise PublicStagingError(
            f"allowlist produced duplicate paths: {', '.join(duplicates)}"
        )

    entries = [
        _validate_source_file(source_root, relative, source_root / relative)
        for relative in relative_files
    ]
    entries.sort(key=lambda entry: entry.relative_path.as_posix())
    return entries


def _prepare_output(source_root: Path, output_dir: Path) -> Path:
    if output_dir.is_symlink():
        raise PublicStagingError("output directory must not be a symlink")

    source_root = source_root.resolve(strict=True)
    output_resolved = output_dir.resolve(strict=False)
    if output_resolved == source_root or _is_relative_to(output_resolved, source_root):
        raise PublicStagingError(
            "output directory must be outside the private source repository"
        )

    if output_dir.exists():
        if not output_dir.is_dir():
            raise PublicStagingError(f"output path is not a directory: {output_dir}")
        try:
            next(output_dir.iterdir())
        except StopIteration:
            pass
        else:
            raise PublicStagingError(
                f"output directory must be empty: {output_dir}"
            )
    else:
        output_dir.mkdir(parents=True)
    return output_dir.resolve(strict=True)


def inventory_document(entries: list[InventoryEntry]) -> dict[str, object]:
    rows = [entry.as_json() for entry in entries]
    return {
        "schema_version": 1,
        "hash_algorithm": "sha256",
        "file_count": len(rows),
        "total_size_bytes": sum(entry.size_bytes for entry in entries),
        "files": rows,
    }


def build_public_staging(
    source_root: Path,
    output_dir: Path,
    *,
    release: bool = False,
) -> Path:
    """Copy reviewed files and return the deterministic inventory path."""

    entries = collect_public_entries(source_root)
    if release:
        present = {entry.relative_path for entry in entries}
        missing = sorted(
            RELEASE_REQUIRED_FILES - present,
            key=lambda path: path.as_posix(),
        )
        if missing:
            raise PublicStagingError(
                "final public staging is missing release evidence: "
                + ", ".join(path.as_posix() for path in missing)
            )
    destination_root = _prepare_output(source_root, output_dir)

    for entry in entries:
        destination = destination_root / entry.relative_path
        resolved_destination = destination.resolve(strict=False)
        if not _is_relative_to(resolved_destination, destination_root):
            raise PublicStagingError(
                f"destination escaped staging root: "
                f"{entry.relative_path.as_posix()}"
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(entry.source_path, destination)
        copied_payload = destination.read_bytes()
        if (
            len(copied_payload) != entry.size_bytes
            or hashlib.sha256(copied_payload).hexdigest() != entry.sha256
        ):
            raise PublicStagingError(
                f"source changed while staging: {entry.relative_path.as_posix()}"
            )

    inventory_path = destination_root / INVENTORY_NAME
    inventory_path.write_text(
        json.dumps(
            inventory_document(entries),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return inventory_path


def main() -> int:
    args = parse_args()
    try:
        inventory_path = build_public_staging(
            args.source_root,
            args.output_dir,
            release=args.release,
        )
    except PublicStagingError as error:
        raise SystemExit(f"public staging failed: {error}") from error

    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    print(
        "public staging built: "
        f"files={inventory['file_count']}, "
        f"bytes={inventory['total_size_bytes']}, "
        f"inventory={inventory_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
