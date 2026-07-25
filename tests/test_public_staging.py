from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "tools" / "build_public_staging.py"
SPEC = importlib.util.spec_from_file_location("build_public_staging", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
STAGING = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(STAGING)


def write_text(path: Path, text: str = "public\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def make_source(root: Path) -> Path:
    source = root / "private-source"
    source.mkdir()
    for relative in STAGING.EXACT_FILES:
        write_text(source / relative)
    for relative in STAGING.RECURSIVE_ROOTS:
        directory = source / relative
        directory.mkdir(parents=True, exist_ok=True)
        write_text(directory / "safe.txt", f"{relative.as_posix()}\n")

    # These private roots exist in a real development checkout. The builder
    # must not traverse them merely to prove that it excluded them.
    write_text(source / ".git" / "config", "private git history\n")
    (source / "runs" / "private").mkdir(parents=True)
    (source / "runs" / "private" / "session.bin").write_bytes(b"\x00secret")
    write_text(
        source / "reports/generated/oracle-89-live-status.md",
        "stale and private\n",
    )
    write_text(
        source / "manifests/terminal-bench-2-1-tasks.json",
        '{"host_path":"D:\\\\private"}\n',
    )
    return source


class PublicStagingTests(unittest.TestCase):
    def test_denylist_stays_outside_inventory_and_candidates_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            output = root / "public"
            inventory_path = STAGING.build_public_staging(source, output)
            inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
            paths = {row["path"] for row in inventory["files"]}

            self.assertFalse(any(path.startswith(".git/") for path in paths))
            self.assertFalse(any(path.startswith("runs/") for path in paths))
            self.assertNotIn(
                "reports/generated/oracle-89-live-status.md",
                paths,
            )
            self.assertNotIn(
                "manifests/terminal-bench-2-1-tasks.json",
                paths,
            )
            self.assertFalse((output / ".git").exists())
            self.assertFalse((output / "runs").exists())

            for relative in (
                Path(".git/config"),
                Path("runs/trial/session.json"),
                Path("release-assets/evidence.zip"),
                Path("docs/screenshot.png"),
                Path("docs/oracle-live-status.md"),
                Path("tools/__pycache__/module.pyc"),
                Path("../escape.md"),
            ):
                with self.subTest(relative=relative):
                    with self.assertRaises(STAGING.PublicStagingError):
                        STAGING._validate_public_file_policy(relative)

    def test_binary_inside_allowlisted_tree_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            (source / "docs" / "screenshot.png").write_bytes(b"\x89PNG\r\n")
            with self.assertRaisesRegex(
                STAGING.PublicStagingError,
                "binary or screenshot",
            ):
                STAGING.collect_public_entries(source)

    def test_crlf_inside_public_candidate_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            (source / "docs" / "crlf.txt").write_bytes(b"first\r\nsecond\r\n")
            with self.assertRaisesRegex(
                STAGING.PublicStagingError,
                "canonical LF",
            ):
                STAGING.collect_public_entries(source)

    def test_symlink_inside_allowlisted_tree_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            target = source / "outside.txt"
            write_text(target, "do not follow\n")
            link = source / "docs" / "linked.txt"
            try:
                os.symlink(target, link)
            except OSError as error:
                self.skipTest(f"symlink creation is unavailable: {error}")

            with self.assertRaisesRegex(
                STAGING.PublicStagingError,
                "symlink is forbidden",
            ):
                STAGING.collect_public_entries(source)

    def test_non_empty_output_is_rejected_without_modification(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            output = root / "public"
            marker = output / "keep.txt"
            write_text(marker, "keep me\n")

            with self.assertRaisesRegex(
                STAGING.PublicStagingError,
                "must be empty",
            ):
                STAGING.build_public_staging(source, output)
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep me\n")
            self.assertEqual(list(output.iterdir()), [marker])

    def test_output_inside_private_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            output = source / "public-output"
            with self.assertRaisesRegex(
                STAGING.PublicStagingError,
                "outside the private source",
            ):
                STAGING.build_public_staging(source, output)
            self.assertFalse(output.exists())

    def test_inventory_and_staged_bytes_are_deterministic(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            first = root / "public-one"
            second = root / "public-two"

            first_inventory = STAGING.build_public_staging(source, first)
            second_inventory = STAGING.build_public_staging(source, second)

            self.assertEqual(
                first_inventory.read_bytes(),
                second_inventory.read_bytes(),
            )
            first_files = {
                path.relative_to(first).as_posix(): path.read_bytes()
                for path in first.rglob("*")
                if path.is_file()
            }
            second_files = {
                path.relative_to(second).as_posix(): path.read_bytes()
                for path in second.rglob("*")
                if path.is_file()
            }
            self.assertEqual(first_files, second_files)

            inventory = json.loads(first_inventory.read_text(encoding="utf-8"))
            rows = inventory["files"]
            self.assertEqual(
                [row["path"] for row in rows],
                sorted(row["path"] for row in rows),
            )
            for row in rows:
                self.assertEqual(
                    set(row),
                    {"path", "size_bytes", "sha256"},
                )
                self.assertEqual(len(row["sha256"]), 64)

    def test_release_staging_requires_complete_control_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            with self.assertRaisesRegex(
                STAGING.PublicStagingError,
                "missing release evidence",
            ):
                STAGING.build_public_staging(
                    source,
                    root / "incomplete-public",
                    release=True,
                )

            for relative in STAGING.RELEASE_REQUIRED_FILES:
                write_text(source / relative, "{}\n")
            inventory = STAGING.build_public_staging(
                source,
                root / "complete-public",
                release=True,
            )
            self.assertTrue(inventory.is_file())


if __name__ == "__main__":
    unittest.main()
