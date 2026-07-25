from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests.test_control_summary import (
    make_control,
    seal_control,
    write_json,
)
from tests.test_control_remediation import (
    REMEDIATION,
    build_attestation,
    build_fixture,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "tools" / "build_release_assets.py"
SPEC = importlib.util.spec_from_file_location("build_release_assets", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
ASSETS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ASSETS)

PRIVATE_WINDOWS_PATH = "C:" "\\Users\\interviewer\\private\n"
SESSION_ID_KEY = "session" "_id"
SYSTEM_SOURCE = "sys" "tem"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_control(root: Path, role: str, *, terminal: bool = True) -> Path:
    control = root / f"full-{role}-89-test"
    control.mkdir()
    result = {
        "finished_at": "2026-07-24T00:00:00Z" if terminal else None,
        "n_total_trials": 89,
        "stats": {
            "n_completed_trials": 89,
            "n_errored_trials": 1,
            "n_running_trials": 0,
            "n_pending_trials": 0,
        },
    }
    (control / "result.json").write_text(
        json.dumps(result),
        encoding="utf-8",
    )
    (control / "config.json").write_text('{"agent":"test"}\n', encoding="utf-8")
    files = []
    for path in sorted(control.glob("*.json")):
        files.append(
            {
                "path": path.name,
                "size_bytes": path.stat().st_size,
                "sha256": sha256(path),
            }
        )
    (control / "evidence-sha256.json").write_text(
        json.dumps({"files": files}),
        encoding="utf-8",
    )
    return control


def minimal_release_sources(
    root: Path,
) -> tuple[
    Path,
    Path,
    dict[str, object],
    list[tuple[str, object]],
    list[tuple[str, object]],
]:
    public = root / "public"
    public.mkdir()
    strict_summary: dict[str, object] = {
        "source_binding": {
            "official_task_set_sha256": "a" * 64,
        },
        "controls": {},
    }
    summary_path = root / "control-summary.json"
    write_json(summary_path, strict_summary)
    snapshot = ASSETS.safe_text_source(
        summary_path,
        "controls/control-summary.json",
    )
    public_members = [
        (
            "evidence/public/controls/control-summary.json",
            snapshot,
        )
    ]
    control_members = [
        ("controls/control-summary.json", snapshot)
    ]
    return (
        public,
        summary_path,
        strict_summary,
        public_members,
        control_members,
    )


class ReleaseAssetTests(unittest.TestCase):
    def test_zip_is_deterministic_sorted_and_has_fixed_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "z.txt").write_text("z\n", encoding="utf-8")
            (source / "a.txt").write_text("a\n", encoding="utf-8")
            members = [
                ("bundle/z.txt", source / "z.txt"),
                ("bundle/a.txt", source / "a.txt"),
            ]
            first = root / "first.zip"
            second = root / "second.zip"
            ASSETS.write_deterministic_zip(first, members)
            ASSETS.write_deterministic_zip(second, reversed(members))
            self.assertEqual(first.read_bytes(), second.read_bytes())

            with zipfile.ZipFile(first) as archive:
                self.assertEqual(
                    archive.namelist(),
                    ["bundle/a.txt", "bundle/z.txt"],
                )
                for info in archive.infolist():
                    self.assertEqual(info.date_time, ASSETS.FIXED_ZIP_TIME)
                    self.assertEqual((info.external_attr >> 16) & 0o777, 0o644)

    def test_zip_rejects_host_paths_sensitive_ids_and_large_members(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "unsafe.txt"
            archive = root / "unsafe.zip"
            source.write_text(
                PRIVATE_WINDOWS_PATH,
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                ASSETS.ReleaseAssetError,
                "Windows user path",
            ):
                ASSETS.write_deterministic_zip(
                    archive,
                    [("unsafe.txt", source)],
                )

            source.write_text(
                json.dumps(
                    {"path": PRIVATE_WINDOWS_PATH.strip()}
                )
                + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                ASSETS.ReleaseAssetError,
                "Windows user path",
            ):
                ASSETS.write_deterministic_zip(
                    archive,
                    [("unsafe.txt", source)],
                )

            private_workspace_path = (
                "D:" "\\Monking_Peng\\private"
            )
            source.write_text(
                json.dumps({"path": private_workspace_path}) + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                ASSETS.ReleaseAssetError,
                "Windows user path",
            ):
                ASSETS.write_deterministic_zip(
                    archive,
                    [("unsafe.txt", source)],
                )

            private_unc_path = (
                "\\\\" + "wsl.localhost\\TB21Lab\\private"
            )
            source.write_text(
                json.dumps({"path": private_unc_path}) + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                ASSETS.ReleaseAssetError,
                "WSL UNC host path",
            ):
                ASSETS.write_deterministic_zip(
                    archive,
                    [("unsafe.txt", source)],
                )

            source.write_text(
                r"source=\\wsl.localhost\$Distro\opt\tb21\jobs\$JobName"
                + "\n",
                encoding="utf-8",
            )
            ASSETS.safe_text_source(source, "portable-example.txt")

            source.write_text(
                json.dumps({SESSION_ID_KEY: "private"}) + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                ASSETS.ReleaseAssetError,
                "private execution identifier",
            ):
                ASSETS.write_deterministic_zip(
                    archive,
                    [("unsafe.txt", source)],
                )

            for prefix in ("AK" + "IA", "AS" + "IA"):
                with self.subTest(credential_prefix=prefix):
                    source.write_text(
                        prefix + ("A" * 16) + "\n",
                        encoding="utf-8",
                    )
                    with self.assertRaisesRegex(
                        ASSETS.ReleaseAssetError,
                        "provider credential",
                    ):
                        ASSETS.write_deterministic_zip(
                            archive,
                            [("unsafe.txt", source)],
                        )

            source.write_text("1234", encoding="utf-8")
            with (
                mock.patch.object(ASSETS, "MAX_MEMBER_BYTES", 3),
                self.assertRaisesRegex(
                    ASSETS.ReleaseAssetError,
                    "exceeds",
                ),
            ):
                ASSETS.write_deterministic_zip(
                    archive,
                    [("unsafe.txt", source)],
                )

    def test_zip_rejects_symlink_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.txt"
            source.write_text("safe\n", encoding="utf-8")
            with (
                mock.patch.object(Path, "is_symlink", return_value=True),
                self.assertRaisesRegex(
                    ASSETS.ReleaseAssetError,
                    "not a regular file",
                ),
            ):
                ASSETS.write_deterministic_zip(
                    root / "out.zip",
                    [("source.txt", source)],
                )

    def test_zip_uses_the_bytes_that_passed_sensitive_scanning(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.txt"
            original = b"reviewed public evidence\n"
            source.write_bytes(original)
            archive_path = root / "out.zip"
            original_zip_info = ASSETS.zip_info
            replaced = False

            def replace_after_validation(archive_name: str):
                nonlocal replaced
                if archive_name == "source.txt":
                    source.write_text(
                        PRIVATE_WINDOWS_PATH,
                        encoding="utf-8",
                    )
                    replaced = True
                return original_zip_info(archive_name)

            with mock.patch.object(
                ASSETS,
                "zip_info",
                side_effect=replace_after_validation,
            ):
                ASSETS.write_deterministic_zip(
                    archive_path,
                    [("source.txt", source)],
                )

            self.assertTrue(replaced)
            self.assertEqual(
                source.read_text(encoding="utf-8"),
                PRIVATE_WINDOWS_PATH,
            )
            with zipfile.ZipFile(archive_path) as archive:
                self.assertEqual(archive.read("source.txt"), original)

    def test_control_zip_uses_the_inventory_validated_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report, control = make_control(root, "oracle")
            control = control.resolve()
            summary = root / "control-summary.json"
            write_json(summary, {"reviewed": True})
            members = ASSETS.control_members(
                [control],
                [report],
                summary,
            )
            target = next(control.glob("*/result.json"))
            target_relative = target.relative_to(control).as_posix()
            target_archive_name = (
                f"controls/{control.name}/{target_relative}"
            )
            original = target.read_bytes()
            target.write_text(
                json.dumps({"changed_after_inventory_validation": True})
                + "\n",
                encoding="utf-8",
            )
            archive_path = root / "control.zip"
            ASSETS.write_deterministic_zip(
                archive_path,
                members,
            )

            with zipfile.ZipFile(archive_path) as archive:
                self.assertEqual(
                    archive.read(target_archive_name),
                    original,
                )

    def test_public_members_freeze_support_files_from_support_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            public = root / "public"
            public.mkdir()
            (public / "README.txt").write_text(
                "reviewed public evidence\n",
                encoding="utf-8",
            )
            support_root = root / "staging"
            expected: dict[str, bytes] = {}
            for relative in ASSETS.PUBLIC_SUPPORT_FILES:
                path = support_root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                content = (
                    f"staged support snapshot: {relative.as_posix()}\n"
                ).encode()
                path.write_bytes(content)
                expected[relative.as_posix()] = content

            members = ASSETS.public_members(
                public,
                support_root=support_root,
            )
            changed = ASSETS.PUBLIC_SUPPORT_FILES[0]
            (support_root / changed).write_text(
                "changed after staging freeze\n",
                encoding="utf-8",
            )
            archive_path = root / "public.zip"
            ASSETS.write_deterministic_zip(archive_path, members)

            with zipfile.ZipFile(archive_path) as archive:
                for archive_name, content in expected.items():
                    self.assertEqual(
                        archive.read(archive_name),
                        content,
                    )

    def test_release_rejects_output_directory_symlink_before_resolving(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            public = root / "public"
            public.mkdir()
            summary_path = root / "control-summary.json"
            write_json(summary_path, {})
            target = root / "actual-output"
            target.mkdir()
            output = root / "linked-output"
            output.symlink_to(target, target_is_directory=True)
            strict_summary = {
                "source_binding": {
                    "official_task_set_sha256": "a" * 64,
                },
                "controls": {},
            }

            with (
                mock.patch.object(
                    ASSETS,
                    "strict_control_inputs",
                    return_value=([], [], strict_summary),
                ),
                self.assertRaisesRegex(
                    ASSETS.ReleaseAssetError,
                    "must not be a symlink",
                ),
            ):
                ASSETS.build_release_assets(
                    version="v1.0.0-test",
                    public_root=public,
                    control_dirs=[],
                    report_paths=[],
                    control_summary_path=summary_path,
                    output_dir=output,
                )
            self.assertEqual(list(target.iterdir()), [])

    @unittest.skipUnless(
        os.name == "nt",
        "Windows junction regression",
    )
    def test_release_rejects_output_junction_and_ancestor_before_resolving(
        self,
    ):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (
                public,
                summary_path,
                strict_summary,
                public_members,
                control_members,
            ) = minimal_release_sources(root)
            junction_target = root / "junction-target"
            junction_target.mkdir()
            junction = root / "junction"
            result = subprocess.run(
                [
                    "cmd.exe",
                    "/d",
                    "/c",
                    "mklink",
                    "/J",
                    str(junction),
                    str(junction_target),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                self.skipTest(
                    "cannot create a Windows junction for regression test"
                )
            self.assertTrue(junction.is_junction())
            try:
                for output in (junction, junction / "release"):
                    with (
                        self.subTest(output=output),
                        mock.patch.object(
                            ASSETS,
                            "strict_control_inputs",
                            return_value=([], [], strict_summary),
                        ),
                        mock.patch.object(
                            ASSETS,
                            "public_members",
                            return_value=public_members,
                        ),
                        mock.patch.object(
                            ASSETS,
                            "control_members",
                            return_value=control_members,
                        ),
                        self.assertRaisesRegex(
                            ASSETS.ReleaseAssetError,
                            "junction|reparse point",
                        ),
                    ):
                        ASSETS.build_release_assets(
                            version="v1.0.0-junction",
                            public_root=public,
                            control_dirs=[],
                            report_paths=[],
                            control_summary_path=summary_path,
                            output_dir=output,
                        )
                self.assertFalse((junction_target / "release").exists())
                self.assertEqual(list(junction_target.iterdir()), [])
            finally:
                if junction.is_junction():
                    junction.rmdir()

    def test_release_atomically_publishes_over_existing_empty_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (
                public,
                summary_path,
                strict_summary,
                public_members,
                control_members,
            ) = minimal_release_sources(root)
            output = root / "seal-owned-empty-output"
            output.mkdir()
            initial_metadata = output.stat()
            initial_identity = (
                initial_metadata.st_dev,
                initial_metadata.st_ino,
            )

            with (
                mock.patch.object(
                    ASSETS,
                    "strict_control_inputs",
                    return_value=([], [], strict_summary),
                ),
                mock.patch.object(
                    ASSETS,
                    "public_members",
                    return_value=public_members,
                ),
                mock.patch.object(
                    ASSETS,
                    "control_members",
                    return_value=control_members,
                ),
            ):
                ASSETS.build_release_assets(
                    version="v1.0.0-atomic",
                    public_root=public,
                    control_dirs=[],
                    report_paths=[],
                    control_summary_path=summary_path,
                    output_dir=output,
                )

            published_metadata = output.stat()
            self.assertNotEqual(
                (
                    published_metadata.st_dev,
                    published_metadata.st_ino,
                ),
                initial_identity,
            )
            self.assertEqual(
                {path.name for path in output.iterdir()},
                {
                    "SHA256SUMS",
                    "release-manifest.json",
                    "tb21-full-control-results-1.0.0-atomic.zip",
                    "tb21-public-evidence-1.0.0-atomic.zip",
                },
            )

    def test_release_does_not_overwrite_target_created_during_staging(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (
                public,
                summary_path,
                strict_summary,
                public_members,
                control_members,
            ) = minimal_release_sources(root)
            output = root / "release"
            output.mkdir()
            competing_target = (
                output
                / "tb21-public-evidence-1.0.0-race.zip"
            )
            competing_bytes = b"created by a competing publisher\n"
            original_write_text = Path.write_text
            injected = False

            def create_competing_target(
                path: Path,
                data: str,
                *args: object,
                **kwargs: object,
            ) -> int:
                nonlocal injected
                written = original_write_text(
                    path,
                    data,
                    *args,
                    **kwargs,
                )
                if path.name == "SHA256SUMS" and not injected:
                    competing_target.write_bytes(competing_bytes)
                    injected = True
                return written

            with (
                mock.patch.object(
                    ASSETS,
                    "strict_control_inputs",
                    return_value=([], [], strict_summary),
                ),
                mock.patch.object(
                    ASSETS,
                    "public_members",
                    return_value=public_members,
                ),
                mock.patch.object(
                    ASSETS,
                    "control_members",
                    return_value=control_members,
                ),
                mock.patch.object(
                    Path,
                    "write_text",
                    new=create_competing_target,
                ),
                self.assertRaisesRegex(
                    ASSETS.ReleaseAssetError,
                    "target.*during build|already exists",
                ),
            ):
                ASSETS.build_release_assets(
                    version="v1.0.0-race",
                    public_root=public,
                    control_dirs=[],
                    report_paths=[],
                    control_summary_path=summary_path,
                    output_dir=output,
                )

            self.assertTrue(injected)
            self.assertEqual(
                competing_target.read_bytes(),
                competing_bytes,
            )

    def test_release_preserves_output_claimed_at_atomic_publish(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (
                public,
                summary_path,
                strict_summary,
                public_members,
                control_members,
            ) = minimal_release_sources(root)
            output = root / "seal-owned-empty-output"
            output.mkdir()
            resolved_output = output.resolve()
            intruder = output / "competing-publisher.txt"
            intruder_bytes = b"claimed after the empty directory was removed\n"
            original_rmdir = Path.rmdir
            injected = False

            def claim_output_after_rmdir(path: Path) -> None:
                nonlocal injected
                original_rmdir(path)
                if path == resolved_output and not injected:
                    resolved_output.mkdir()
                    (resolved_output / intruder.name).write_bytes(
                        intruder_bytes
                    )
                    injected = True

            with (
                mock.patch.object(
                    ASSETS,
                    "strict_control_inputs",
                    return_value=([], [], strict_summary),
                ),
                mock.patch.object(
                    ASSETS,
                    "public_members",
                    return_value=public_members,
                ),
                mock.patch.object(
                    ASSETS,
                    "control_members",
                    return_value=control_members,
                ),
                mock.patch.object(
                    Path,
                    "rmdir",
                    new=claim_output_after_rmdir,
                ),
                self.assertRaisesRegex(
                    ASSETS.ReleaseAssetError,
                    "output directory appeared during build",
                ),
            ):
                ASSETS.build_release_assets(
                    version="v1.0.0-race",
                    public_root=public,
                    control_dirs=[],
                    report_paths=[],
                    control_summary_path=summary_path,
                    output_dir=output,
                )

            self.assertTrue(injected)
            self.assertEqual(intruder.read_bytes(), intruder_bytes)
            self.assertEqual(
                {path.name for path in output.iterdir()},
                {intruder.name},
            )

    def test_release_rejects_output_entry_created_during_staging(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (
                public,
                summary_path,
                strict_summary,
                public_members,
                control_members,
            ) = minimal_release_sources(root)
            output = root / "release"
            output.mkdir()
            intruder = output / "competing-publisher.txt"
            intruder_bytes = b"created while release was staging\n"
            original_write_text = Path.write_text
            injected = False

            def create_unexpected_entry(
                path: Path,
                data: str,
                *args: object,
                **kwargs: object,
            ) -> int:
                nonlocal injected
                written = original_write_text(
                    path,
                    data,
                    *args,
                    **kwargs,
                )
                if path.name == "SHA256SUMS" and not injected:
                    intruder.write_bytes(intruder_bytes)
                    injected = True
                return written

            with (
                mock.patch.object(
                    ASSETS,
                    "strict_control_inputs",
                    return_value=([], [], strict_summary),
                ),
                mock.patch.object(
                    ASSETS,
                    "public_members",
                    return_value=public_members,
                ),
                mock.patch.object(
                    ASSETS,
                    "control_members",
                    return_value=control_members,
                ),
                mock.patch.object(
                    Path,
                    "write_text",
                    new=create_unexpected_entry,
                ),
                self.assertRaisesRegex(
                    ASSETS.ReleaseAssetError,
                    "output directory changed during build",
                ),
            ):
                ASSETS.build_release_assets(
                    version="v1.0.0-race",
                    public_root=public,
                    control_dirs=[],
                    report_paths=[],
                    control_summary_path=summary_path,
                    output_dir=output,
                )

            self.assertTrue(injected)
            self.assertEqual(intruder.read_bytes(), intruder_bytes)
            self.assertEqual(
                {path.name for path in output.iterdir()},
                {intruder.name},
            )

    def test_control_pair_requires_terminal_oracle_and_nop(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            oracle = write_control(root, "oracle")
            nop = write_control(root, "nop")
            validated = ASSETS.validate_control_pair([nop, oracle])
            self.assertEqual(
                [path.name for path in validated],
                ["full-nop-89-test", "full-oracle-89-test"],
            )
            with self.assertRaises(ASSETS.ReleaseAssetError):
                ASSETS.validate_control_pair([oracle, oracle])

    def test_unfinished_control_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            oracle = write_control(root, "oracle", terminal=False)
            with self.assertRaisesRegex(
                ASSETS.ReleaseAssetError,
                "not terminal",
            ):
                ASSETS.validate_control_dir(oracle)

    def test_inventory_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            oracle = write_control(root, "oracle")
            (oracle / "config.json").write_text("tampered\n", encoding="utf-8")
            with self.assertRaisesRegex(
                ASSETS.ReleaseAssetError,
                "hash mismatch",
            ):
                ASSETS.validate_control_dir(oracle)

    def test_release_consumes_strict_summary_and_excludes_private_payloads(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            oracle_report, oracle = make_control(root, "oracle")
            nop_report, nop = make_control(root, "nop")
            for control in (oracle, nop):
                trial = next(
                    path.parent
                    for path in sorted(control.glob("*/result.json"))
                )
                write_json(
                    trial / "agent" / "trajectory.json",
                    {"source": SYSTEM_SOURCE, "private": True},
                )
                (trial / "environment").mkdir()
                (trial / "environment" / "docker.log").write_text(
                    "private runtime log\n",
                    encoding="utf-8",
                )
                (trial / "artifacts").mkdir()
                (trial / "artifacts" / "model.bin").write_bytes(b"\x00\x01")
                seal_control(control)

            public = root / "public"
            (public / "controls").mkdir(parents=True)
            (public / "README.txt").write_text(
                "reviewed public evidence\n",
                encoding="utf-8",
            )
            summary = ASSETS.CONTROL_SUMMARY.build_summary(
                [oracle_report, nop_report],
                [oracle, nop],
            )
            summary_path = public / "controls" / "control-summary.json"
            write_json(summary_path, summary)
            support_root = root / "staged-support"
            for relative in ASSETS.PUBLIC_SUPPORT_FILES:
                destination = support_root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(
                    (PROJECT_ROOT / relative).read_bytes()
                )
            staged_report = b"staged reviewed research report\n"
            (support_root / "docs" / "research-report.md").write_bytes(
                staged_report
            )
            output = root / "release"
            manifest = ASSETS.build_release_assets(
                version="v1.0.0-test",
                public_root=public,
                control_dirs=[nop, oracle],
                report_paths=[oracle_report, nop_report],
                output_dir=output,
                support_root=support_root,
            )
            self.assertEqual(
                manifest["control_summary"]["official_task_set_sha256"],
                summary["source_binding"]["official_task_set_sha256"],
            )
            public_asset = next(
                item
                for item in manifest["assets"]
                if "public-evidence" in item["filename"]
            )
            with zipfile.ZipFile(output / public_asset["filename"]) as archive:
                public_names = archive.namelist()
                self.assertEqual(
                    archive.read("docs/research-report.md"),
                    staged_report,
                )
            self.assertFalse(
                any("demo-summary" in name for name in public_names)
            )
            self.assertFalse(
                any(name.startswith("runs/") for name in public_names)
            )
            controls_asset = next(
                item
                for item in manifest["assets"]
                if "full-control-results" in item["filename"]
            )
            with zipfile.ZipFile(output / controls_asset["filename"]) as archive:
                names = archive.namelist()
            self.assertIn(
                "controls/control-summary.json",
                names,
            )
            self.assertIn(
                f"controls/reports/{oracle_report.name}",
                names,
            )
            self.assertTrue(
                any(name.endswith("/verifier/reward.txt") for name in names)
            )
            self.assertFalse(
                any("/agent/" in name for name in names),
            )
            self.assertFalse(
                any("/environment/" in name for name in names),
            )
            self.assertFalse(
                any("/artifacts/" in name for name in names),
            )
            self.assertFalse(any(name.endswith(".bin") for name in names))

    def test_release_rejects_summary_not_equal_to_strict_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            oracle_report, oracle = make_control(root, "oracle")
            nop_report, nop = make_control(root, "nop")
            public = root / "public"
            (public / "controls").mkdir(parents=True)
            summary = ASSETS.CONTROL_SUMMARY.build_summary(
                [oracle_report, nop_report],
                [oracle, nop],
            )
            summary["controls"]["oracle"]["reward_one"] = 0
            write_json(
                public / "controls" / "control-summary.json",
                summary,
            )
            with self.assertRaisesRegex(
                ASSETS.ReleaseAssetError,
                "differs from strict source",
            ):
                ASSETS.build_release_assets(
                    version="v1.0.0-test",
                    public_root=public,
                    control_dirs=[oracle, nop],
                    report_paths=[oracle_report, nop_report],
                    output_dir=root / "release",
                )

    def test_release_mode_refuses_to_downgrade_to_two_assets(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            oracle_report, oracle = make_control(root, "oracle")
            nop_report, nop = make_control(root, "nop")
            public = root / "public"
            controls_public = public / "controls"
            controls_public.mkdir(parents=True)
            summary = ASSETS.CONTROL_SUMMARY.build_summary(
                [oracle_report, nop_report],
                [oracle, nop],
            )
            write_json(
                controls_public / "control-summary.json",
                summary,
            )

            with self.assertRaisesRegex(
                ASSETS.ReleaseAssetError,
                "release mode requires remediation",
            ):
                ASSETS.build_release_assets(
                    version="v1.0.0-release-test",
                    public_root=public,
                    control_dirs=[oracle, nop],
                    report_paths=[oracle_report, nop_report],
                    output_dir=root / "release",
                    require_remediation=True,
                )
            self.assertFalse((root / "release").exists())

    def test_release_includes_separate_strict_remediation_asset(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixture = build_fixture(root)
            public = root / "public"
            controls_public = public / "controls"
            controls_public.mkdir(parents=True)
            summary_path = controls_public / "control-summary.json"
            summary_path.write_bytes(
                fixture["control_summary"].read_bytes()
            )
            document = REMEDIATION.build_attestation(
                primary_control_dir=fixture["oracle"],
                primary_report_path=fixture["oracle_report"],
                control_summary_path=summary_path,
                remediation_dir=fixture["remediation"],
                remediation_report_path=fixture["remediation_report"],
            )
            attestation_path = (
                controls_public
                / "control-remediation-attestation.json"
            )
            REMEDIATION.write_attestation(document, attestation_path)

            output = root / "release"
            manifest = ASSETS.build_release_assets(
                version="v1.0.0-remediation-test",
                public_root=public,
                control_dirs=[fixture["oracle"], fixture["nop"]],
                report_paths=[
                    fixture["oracle_report"],
                    fixture["nop_report"],
                ],
                remediation_dir=fixture["remediation"],
                remediation_report_path=fixture[
                    "remediation_report"
                ],
                remediation_attestation_path=attestation_path,
                output_dir=output,
                require_remediation=True,
            )
            self.assertEqual(len(manifest["assets"]), 3)
            self.assertEqual(
                {path.name for path in output.iterdir()},
                {
                    "SHA256SUMS",
                    "release-manifest.json",
                    "tb21-control-remediation-1.0.0-remediation-test.zip",
                    "tb21-full-control-results-1.0.0-remediation-test.zip",
                    "tb21-public-evidence-1.0.0-remediation-test.zip",
                },
            )
            checksum_names = {
                row.split("  ", maxsplit=1)[1]
                for row in (
                    output / "SHA256SUMS"
                ).read_text(encoding="utf-8").splitlines()
            }
            self.assertEqual(
                checksum_names,
                {
                    "release-manifest.json",
                    "tb21-control-remediation-1.0.0-remediation-test.zip",
                    "tb21-full-control-results-1.0.0-remediation-test.zip",
                    "tb21-public-evidence-1.0.0-remediation-test.zip",
                },
            )
            self.assertEqual(
                manifest["control_remediation"]["targeted_case_count"],
                1,
            )
            self.assertEqual(
                manifest["control_remediation"]["reward_one_count"],
                1,
            )
            self.assertEqual(
                manifest["control_remediation"]["reward_zero_count"],
                0,
            )
            self.assertEqual(
                manifest["control_remediation"]["exception_count"],
                0,
            )
            remediation_asset = next(
                item
                for item in manifest["assets"]
                if "control-remediation" in item["filename"]
            )
            with zipfile.ZipFile(
                output / remediation_asset["filename"]
            ) as archive:
                names = archive.namelist()
            self.assertIn(
                "remediation/control-remediation-attestation.json",
                names,
            )
            self.assertIn(
                (
                    "remediation/reports/"
                    f"{fixture['remediation_report'].name}"
                ),
                names,
            )
            self.assertTrue(
                any(name.endswith("/verifier/reward.txt") for name in names)
            )
            self.assertFalse(any("/agent/" in name for name in names))


if __name__ == "__main__":
    unittest.main()
