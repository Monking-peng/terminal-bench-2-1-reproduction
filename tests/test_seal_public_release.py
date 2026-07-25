from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_control_remediation import build_fixture


PROJECT_ROOT = Path(__file__).resolve().parents[1]

SEAL_SCRIPT = PROJECT_ROOT / "tools" / "seal_public_release.py"
SEAL_SPEC = importlib.util.spec_from_file_location(
    "seal_public_release",
    SEAL_SCRIPT,
)
assert SEAL_SPEC is not None and SEAL_SPEC.loader is not None
SEAL = importlib.util.module_from_spec(SEAL_SPEC)
SEAL_SPEC.loader.exec_module(SEAL)

STAGING_SCRIPT = PROJECT_ROOT / "tools" / "build_public_staging.py"
STAGING_SPEC = importlib.util.spec_from_file_location(
    "build_public_staging_for_seal_tests",
    STAGING_SCRIPT,
)
assert STAGING_SPEC is not None and STAGING_SPEC.loader is not None
STAGING = importlib.util.module_from_spec(STAGING_SPEC)
STAGING_SPEC.loader.exec_module(STAGING)


def copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def copy_release_checkout(destination: Path) -> Path:
    destination.mkdir()
    for relative in STAGING.EXACT_FILES:
        copy_file(PROJECT_ROOT / relative, destination / relative)
    for relative in STAGING.RECURSIVE_ROOTS:
        shutil.copytree(
            PROJECT_ROOT / relative,
            destination / relative,
            ignore=shutil.ignore_patterns(
                "__pycache__",
                ".pytest_cache",
                ".ruff_cache",
            ),
        )
    controls = destination / "evidence" / "public" / "controls"
    if controls.exists():
        shutil.rmtree(controls)
    return destination


def git_text(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def tree_snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


def dummy_inputs(root: Path) -> dict[str, Path]:
    checkout = root / "checkout"
    checkout.mkdir()
    oracle = root / "full-oracle-89-dummy"
    nop = root / "full-nop-89-dummy"
    remediation = root / "full-oracle-89-remediation-dummy"
    for directory in (oracle, nop, remediation):
        directory.mkdir()
    oracle_report = root / "oracle-report.json"
    nop_report = root / "nop-report.json"
    remediation_report = root / "remediation-report.json"
    for report in (oracle_report, nop_report, remediation_report):
        report.write_text("{}\n", encoding="utf-8", newline="\n")
    return {
        "checkout": checkout,
        "oracle": oracle,
        "oracle_report": oracle_report,
        "nop": nop,
        "nop_report": nop_report,
        "remediation": remediation,
        "remediation_report": remediation_report,
    }


def seal_kwargs(
    paths: dict[str, Path],
    root: Path,
) -> dict[str, object]:
    return {
        "project_root": paths["checkout"],
        "oracle_dir": paths["oracle"],
        "oracle_report": paths["oracle_report"],
        "nop_dir": paths["nop"],
        "nop_report": paths["nop_report"],
        "remediation_dir": paths["remediation"],
        "remediation_report": paths["remediation_report"],
        "version": "v1.0.0-seal-test",
        "assets_dir": root / "sealed-assets",
        "staging_dir": root / "sealed-staging",
        "git_name": "Release Test",
        "git_email": "release-test@example.invalid",
    }


class SealPublicReleaseTests(unittest.TestCase):
    def test_function_seals_three_assets_and_one_commit_then_refuses_repeat(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = copy_release_checkout(root / "checkout")
            inputs_root = root / "inputs"
            inputs_root.mkdir()
            fixture = build_fixture(inputs_root)
            paths = {
                "checkout": checkout,
                **fixture,
            }
            arguments = seal_kwargs(paths, root)
            arguments["assets_dir"].mkdir()
            arguments["staging_dir"].mkdir()

            result = SEAL.seal_public_release(**arguments)

            controls = (
                arguments["staging_dir"]
                / "evidence"
                / "public"
                / "controls"
            )
            summary = json.loads(
                (controls / "control-summary.json").read_text(
                    encoding="utf-8"
                )
            )
            attestation = json.loads(
                (
                    controls
                    / "control-remediation-attestation.json"
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(set(summary["controls"]), {"oracle", "nop"})
            self.assertEqual(attestation["schema_version"], 2)

            assets = arguments["assets_dir"]
            assert isinstance(assets, Path)
            asset_names = {path.name for path in assets.iterdir()}
            self.assertEqual(
                len(
                    [
                        name
                        for name in asset_names
                        if name.endswith(".zip")
                    ]
                ),
                3,
            )
            self.assertEqual(
                asset_names - {
                    "release-manifest.json",
                    "SHA256SUMS",
                },
                {
                    "tb21-public-evidence-1.0.0-seal-test.zip",
                    "tb21-full-control-results-1.0.0-seal-test.zip",
                    "tb21-control-remediation-1.0.0-seal-test.zip",
                },
            )

            staging = arguments["staging_dir"]
            assert isinstance(staging, Path)
            self.assertEqual(git_text(staging, "branch", "--show-current"), "main")
            self.assertEqual(git_text(staging, "rev-list", "--count", "--all"), "1")
            self.assertEqual(git_text(staging, "tag", "--list"), "")
            self.assertEqual(git_text(staging, "remote"), "")
            self.assertEqual(git_text(staging, "status", "--porcelain"), "")
            self.assertEqual(
                git_text(staging, "log", "-1", "--format=%an"),
                "Release Test",
            )
            self.assertEqual(
                git_text(staging, "log", "-1", "--format=%ae"),
                "release-test@example.invalid",
            )
            self.assertIn(
                "public release verification passed",
                result["verifier_stdout"],
            )
            self.assertFalse(
                (
                    checkout
                    / "evidence"
                    / "public"
                    / "controls"
                ).exists()
            )

            with self.assertRaisesRegex(
                SEAL.SealPublicReleaseError,
                "refusing to overwrite",
            ):
                SEAL.seal_public_release(**arguments)

            SEAL._verify_release_assets_complete(
                manifest=result["manifest"],
                assets_dir=assets,
            )
            controls_zip = next(
                assets / descriptor["filename"]
                for descriptor in result["manifest"]["assets"]
                if descriptor["filename"].startswith(
                    "tb21-full-control-results-"
                )
            )
            controls_bytes = controls_zip.read_bytes()
            controls_zip.write_bytes(controls_bytes + b"tampered")
            with self.assertRaisesRegex(
                SEAL.SealPublicReleaseError,
                "differs from manifest",
            ):
                SEAL._verify_release_assets_complete(
                    manifest=result["manifest"],
                    assets_dir=assets,
                )
            controls_zip.write_bytes(controls_bytes)

            staged_asset_builder = SEAL._load_tool(
                staging,
                "build_release_assets.py",
            )
            site_summary = staging / "site" / "data" / "summary.json"
            site_summary_bytes = site_summary.read_bytes()
            site_summary.write_bytes(site_summary_bytes + b" ")
            with self.assertRaisesRegex(
                SEAL.SealPublicReleaseError,
                "bytes differ",
            ):
                SEAL._verify_public_asset_matches_staging(
                    manifest=result["manifest"],
                    assets_dir=assets,
                    staging_dir=staging,
                    support_files=tuple(
                        staged_asset_builder.PUBLIC_SUPPORT_FILES
                    ),
                )
            site_summary.write_bytes(site_summary_bytes)
            ignored_log = staging / "private-debug.log"
            ignored_log.write_text(
                "private\n",
                encoding="utf-8",
                newline="\n",
            )
            with self.assertRaisesRegex(
                SEAL.SealPublicReleaseError,
                "filesystem differs from its exact inventory",
            ):
                SEAL._verify_staging_inventory(staging)
            ignored_log.unlink()
            SEAL._verify_staging_inventory(staging)
            SEAL._verify_git_shape(staging)

    def test_missing_remediation_is_rejected_before_any_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = dummy_inputs(root)
            paths["remediation"].rmdir()
            arguments = seal_kwargs(paths, root)

            with self.assertRaisesRegex(
                SEAL.SealPublicReleaseError,
                "remediation directory is missing",
            ):
                SEAL.seal_public_release(**arguments)
            self.assertFalse(arguments["assets_dir"].exists())
            self.assertFalse(arguments["staging_dir"].exists())
            self.assertFalse(
                (
                    paths["checkout"]
                    / "evidence"
                    / "public"
                    / "controls"
                ).exists()
            )

    def test_wrong_remediation_prefix_is_rejected_before_any_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = dummy_inputs(root)
            wrong = root / "full-oracle-89-dummy-remediation"
            paths["remediation"].rename(wrong)
            paths["remediation"] = wrong
            arguments = seal_kwargs(paths, root)

            with self.assertRaisesRegex(
                SEAL.SealPublicReleaseError,
                "remediation directory name",
            ):
                SEAL.seal_public_release(**arguments)
            self.assertFalse(arguments["assets_dir"].exists())
            self.assertFalse(arguments["staging_dir"].exists())

    def test_private_output_ancestor_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = copy_release_checkout(root / "checkout")
            inputs_root = root / "inputs"
            inputs_root.mkdir()
            fixture = build_fixture(inputs_root)
            paths = {
                "checkout": checkout,
                **fixture,
            }
            arguments = seal_kwargs(paths, root)
            external_docs = root / "external-docs"
            external_docs.mkdir()
            shutil.rmtree(checkout / "docs")
            try:
                os.symlink(
                    external_docs,
                    checkout / "docs",
                    target_is_directory=True,
                )
            except OSError as error:
                self.skipTest(f"directory symlinks unavailable: {error}")

            with self.assertRaisesRegex(
                SEAL.SealPublicReleaseError,
                "symlink",
            ):
                SEAL.seal_public_release(**arguments)
            self.assertFalse(arguments["assets_dir"].exists())
            self.assertFalse(arguments["staging_dir"].exists())

    def test_nonempty_staging_is_rejected_without_touching_marker(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = dummy_inputs(root)
            arguments = seal_kwargs(paths, root)
            staging = arguments["staging_dir"]
            assert isinstance(staging, Path)
            marker = staging / "keep.txt"
            marker.parent.mkdir()
            marker.write_text("keep me\n", encoding="utf-8", newline="\n")

            with self.assertRaisesRegex(
                SEAL.SealPublicReleaseError,
                "staging directory must be new or empty",
            ):
                SEAL.seal_public_release(**arguments)
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep me\n")
            self.assertFalse(arguments["assets_dir"].exists())

    @unittest.skipUnless(os.name == "nt", "Windows junction regression")
    def test_output_junction_is_rejected_before_resolution(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            external = root / "external"
            external.mkdir()
            junction = root / "assets-junction"
            created = subprocess.run(
                [
                    "cmd",
                    "/c",
                    "mklink",
                    "/J",
                    str(junction),
                    str(external),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if created.returncode != 0:
                self.skipTest(
                    "junction creation unavailable: "
                    + (created.stderr or created.stdout)
                )
            try:
                self.assertTrue(junction.is_junction())
                with self.assertRaisesRegex(
                    SEAL.SealPublicReleaseError,
                    "junction, or reparse point",
                ):
                    SEAL._output_directory(junction, "assets")
            finally:
                if junction.exists() and junction.is_junction():
                    os.rmdir(junction)
            self.assertTrue(external.is_dir())

    @unittest.skipUnless(os.name == "nt", "Windows junction regression")
    def test_git_junction_is_rejected_before_any_git_check(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staging = root / "staging"
            staging.mkdir()
            (staging / "README.md").write_text(
                "sealed\n",
                encoding="utf-8",
                newline="\n",
            )
            SEAL._initialize_release_git(
                staging,
                version="v1.0.0-test",
                git_name="Expected Author",
                git_email="expected@example.invalid",
            )
            real_git = root / "real.git"
            (staging / ".git").rename(real_git)
            junction = staging / ".git"
            created = subprocess.run(
                [
                    "cmd",
                    "/c",
                    "mklink",
                    "/J",
                    str(junction),
                    str(real_git),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if created.returncode != 0:
                real_git.rename(staging / ".git")
                self.skipTest(
                    "junction creation unavailable: "
                    + (created.stderr or created.stdout)
                )
            try:
                with self.assertRaisesRegex(
                    SEAL.SealPublicReleaseError,
                    "real local directory",
                ):
                    SEAL._verify_git_shape(staging)
            finally:
                if junction.exists() and junction.is_junction():
                    os.rmdir(junction)
                if real_git.exists():
                    real_git.rename(staging / ".git")

    def test_unsafe_version_is_rejected_before_controls_are_written(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = dummy_inputs(root)
            arguments = seal_kwargs(paths, root)
            arguments["version"] = "../v1.0.0"

            with self.assertRaisesRegex(
                SEAL.SealPublicReleaseError,
                "unsafe release version",
            ):
                SEAL.seal_public_release(**arguments)
            self.assertFalse(arguments["assets_dir"].exists())
            self.assertFalse(arguments["staging_dir"].exists())
            self.assertFalse(
                (
                    paths["checkout"]
                    / "evidence"
                    / "public"
                    / "controls"
                ).exists()
            )

    def test_failure_after_finalization_leaves_private_source_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = copy_release_checkout(root / "checkout")
            inputs_root = root / "inputs"
            inputs_root.mkdir()
            fixture = build_fixture(inputs_root)
            paths = {
                "checkout": checkout,
                **fixture,
            }
            arguments = seal_kwargs(paths, root)
            before = tree_snapshot(checkout)
            original_load_tool = SEAL._load_tool

            class FailingAssetBuilder:
                @staticmethod
                def build_release_assets(**_: object) -> None:
                    raise RuntimeError("injected asset failure")

            def load_tool(project_root: Path, filename: str) -> object:
                if filename == "build_release_assets.py":
                    return FailingAssetBuilder
                return original_load_tool(project_root, filename)

            with mock.patch.object(
                SEAL,
                "_load_tool",
                side_effect=load_tool,
            ):
                with self.assertRaisesRegex(
                    SEAL.SealPublicReleaseError,
                    "injected asset failure",
                ):
                    SEAL.seal_public_release(**arguments)

            after = tree_snapshot(checkout)
            self.assertEqual(after, before)
            self.assertFalse(
                (
                    checkout
                    / "evidence"
                    / "public"
                    / "controls"
                ).exists()
            )
            self.assertFalse(arguments["assets_dir"].exists())
            self.assertFalse(arguments["staging_dir"].exists())

            # A failed seal must not poison the next preflight.
            SEAL._preflight(**arguments)

    def test_failure_after_temporary_build_removes_incomplete_directories(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = copy_release_checkout(root / "checkout")
            inputs_root = root / "inputs"
            inputs_root.mkdir()
            fixture = build_fixture(inputs_root)
            paths = {
                "checkout": checkout,
                **fixture,
            }
            arguments = seal_kwargs(paths, root)

            with mock.patch.object(
                SEAL,
                "_initialize_release_git",
                side_effect=RuntimeError("injected Git failure"),
            ):
                with self.assertRaisesRegex(
                    SEAL.SealPublicReleaseError,
                    "injected Git failure",
                ):
                    SEAL.seal_public_release(**arguments)

            self.assertFalse(arguments["assets_dir"].exists())
            self.assertFalse(arguments["staging_dir"].exists())
            self.assertEqual(
                [
                    path.name
                    for path in root.iterdir()
                    if ".seal-incomplete-" in path.name
                ],
                [],
            )
            self.assertFalse(
                (
                    checkout
                    / "evidence"
                    / "public"
                    / "controls"
                ).exists()
            )
            SEAL._preflight(**arguments)

    def test_isolated_seal_never_overwrites_a_concurrent_private_edit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = copy_release_checkout(root / "checkout")
            inputs_root = root / "inputs"
            inputs_root.mkdir()
            fixture = build_fixture(inputs_root)
            paths = {
                "checkout": checkout,
                **fixture,
            }
            arguments = seal_kwargs(paths, root)
            readme = checkout / "README.md"
            concurrent_bytes = b"concurrent editor owns these bytes\n"
            original_load_tool = SEAL._load_tool

            class ConcurrentEditThenFailure:
                @staticmethod
                def build_release_assets(**_: object) -> None:
                    readme.write_bytes(concurrent_bytes)
                    raise RuntimeError("injected failure after concurrent edit")

            def load_tool(project_root: Path, filename: str) -> object:
                if filename == "build_release_assets.py":
                    return ConcurrentEditThenFailure
                return original_load_tool(project_root, filename)

            with mock.patch.object(
                SEAL,
                "_load_tool",
                side_effect=load_tool,
            ):
                with self.assertRaisesRegex(
                    SEAL.SealPublicReleaseError,
                    "injected failure after concurrent edit",
                ):
                    SEAL.seal_public_release(**arguments)

            self.assertEqual(readme.read_bytes(), concurrent_bytes)
            self.assertFalse(
                (
                    checkout
                    / "evidence"
                    / "public"
                    / "controls"
                ).exists()
            )

    def test_source_change_during_isolated_snapshot_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = copy_release_checkout(root / "checkout")
            inputs_root = root / "inputs"
            inputs_root.mkdir()
            fixture = build_fixture(inputs_root)
            paths = {
                "checkout": checkout,
                **fixture,
            }
            arguments = seal_kwargs(paths, root)
            readme = checkout / "README.md"
            concurrent_bytes = b"source changed while snapshotting\n"
            original_load_tool = SEAL._load_tool
            original_staging = original_load_tool(
                checkout,
                "build_public_staging.py",
            )

            class MutatingStagingBuilder:
                collect_public_entries = staticmethod(
                    original_staging.collect_public_entries
                )
                inventory_document = staticmethod(
                    original_staging.inventory_document
                )

                @staticmethod
                def build_public_staging(
                    source_root: Path,
                    output_dir: Path,
                    *,
                    release: bool,
                ) -> Path:
                    inventory = original_staging.build_public_staging(
                        source_root,
                        output_dir,
                        release=release,
                    )
                    readme.write_bytes(concurrent_bytes)
                    return inventory

            def load_tool(project_root: Path, filename: str) -> object:
                if (
                    project_root.resolve() == checkout.resolve()
                    and filename == "build_public_staging.py"
                ):
                    return MutatingStagingBuilder
                return original_load_tool(project_root, filename)

            with mock.patch.object(
                SEAL,
                "_load_tool",
                side_effect=load_tool,
            ):
                with self.assertRaisesRegex(
                    SEAL.SealPublicReleaseError,
                    "changed while the isolated release snapshot",
                ):
                    SEAL.seal_public_release(**arguments)

            self.assertEqual(readme.read_bytes(), concurrent_bytes)
            self.assertFalse(arguments["assets_dir"].exists())
            self.assertFalse(arguments["staging_dir"].exists())

    def test_keyboard_interrupt_cleans_up_then_propagates_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = copy_release_checkout(root / "checkout")
            inputs_root = root / "inputs"
            inputs_root.mkdir()
            fixture = build_fixture(inputs_root)
            paths = {
                "checkout": checkout,
                **fixture,
            }
            arguments = seal_kwargs(paths, root)
            before = tree_snapshot(checkout)
            original_load_tool = SEAL._load_tool

            class InterruptingAssetBuilder:
                @staticmethod
                def build_release_assets(**_: object) -> None:
                    raise KeyboardInterrupt()

            def load_tool(project_root: Path, filename: str) -> object:
                if filename == "build_release_assets.py":
                    return InterruptingAssetBuilder
                return original_load_tool(project_root, filename)

            with mock.patch.object(
                SEAL,
                "_load_tool",
                side_effect=load_tool,
            ):
                with self.assertRaises(KeyboardInterrupt) as caught:
                    SEAL.seal_public_release(**arguments)

            after = tree_snapshot(checkout)
            self.assertEqual(after, before)
            self.assertTrue(
                any(
                    "isolated private source remained unmodified" in note
                    for note in getattr(
                        caught.exception,
                        "__notes__",
                        (),
                    )
                )
            )
            self.assertFalse(arguments["assets_dir"].exists())
            self.assertFalse(arguments["staging_dir"].exists())

    def test_git_environment_cannot_override_identity_or_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staging = root / "staging"
            staging.mkdir()
            (staging / "README.md").write_text(
                "sealed\n",
                encoding="utf-8",
                newline="\n",
            )
            (staging / ".gitignore").write_text(
                ".env\n",
                encoding="utf-8",
                newline="\n",
            )
            poisoned_git_dir = root / "poisoned.git"
            poisoned_index = root / "poisoned.index"
            with mock.patch.dict(
                os.environ,
                {
                    "GIT_AUTHOR_NAME": "Injected Author",
                    "GIT_AUTHOR_EMAIL": "injected-author@example.invalid",
                    "GIT_COMMITTER_NAME": "Injected Committer",
                    "GIT_COMMITTER_EMAIL": (
                        "injected-committer@example.invalid"
                    ),
                    "GIT_DIR": str(poisoned_git_dir),
                    "GIT_INDEX_FILE": str(poisoned_index),
                    "GIT_OBJECT_DIRECTORY": str(root / "objects"),
                },
                clear=False,
            ):
                SEAL._initialize_release_git(
                    staging,
                    version="v1.0.0-test",
                    git_name="Expected Author",
                    git_email="expected@example.invalid",
                )
                SEAL._verify_git_shape(staging)

            self.assertFalse(poisoned_git_dir.exists())
            self.assertFalse(poisoned_index.exists())
            self.assertEqual(
                git_text(
                    staging,
                    "log",
                    "-1",
                    "--format=%an%n%ae%n%cn%n%ce",
                ).splitlines(),
                [
                    "Expected Author",
                    "expected@example.invalid",
                    "Expected Author",
                    "expected@example.invalid",
                ],
            )
            ignored = staging / ".env"
            ignored.write_text(
                "SECRET=not-public\n",
                encoding="utf-8",
                newline="\n",
            )
            with self.assertRaisesRegex(
                SEAL.SealPublicReleaseError,
                "contains ignored files",
            ):
                SEAL._verify_git_shape(staging)


if __name__ == "__main__":
    unittest.main()
