from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "export_full_job.py"
SPEC = importlib.util.spec_from_file_location("export_full_job", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
EXPORT = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = EXPORT
SPEC.loader.exec_module(EXPORT)


def terminal_result(
    *,
    total: int = 3,
    completed: int = 3,
    errored: int = 1,
    running: int = 0,
    pending: int = 0,
) -> dict:
    return {
        "n_total_trials": total,
        "finished_at": "2026-07-25T02:44:08.322306+00:00",
        "stats": {
            "n_completed_trials": completed,
            "n_errored_trials": errored,
            "n_running_trials": running,
            "n_pending_trials": pending,
        },
    }


def write_job(root: Path, result: dict | None = None) -> None:
    root.mkdir()
    (root / "result.json").write_text(
        json.dumps(result or terminal_result()),
        encoding="utf-8",
    )
    (root / "config.json").write_text('{"agent":"oracle"}\n', encoding="utf-8")
    (root / "lock.json").write_text('{"task":"locked"}\n', encoding="utf-8")
    trial = root / "task__abc"
    trial.mkdir()
    (trial / "result.json").write_text('{"reward":1}\n', encoding="utf-8")
    (trial / "binary.dat").write_bytes((b"\x00\xffpayload" * 131_073) + b"end")
    (root / "empty").mkdir()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


class ExportFullJobTests(unittest.TestCase):
    def test_signature_ignores_unc_ctime_only_reconciliation(self):
        values = {
            "st_mode": 0o100666,
            "st_size": 915,
            "st_dev": 0,
            "st_ino": 12944,
            "st_mtime_ns": 1_784_947_436_123_565_900,
            "st_ctime_ns": 1_784_947_436_120_036_900,
        }
        before = SimpleNamespace(**values)
        after = SimpleNamespace(
            **{
                **values,
                "st_ctime_ns": values["st_mtime_ns"],
            }
        )
        self.assertEqual(EXPORT._signature(before), EXPORT._signature(after))

    def test_signature_still_binds_every_material_stat_field(self):
        values = {
            "st_mode": 0o100666,
            "st_size": 915,
            "st_dev": 0,
            "st_ino": 12944,
            "st_mtime_ns": 1_784_947_436_123_565_900,
            "st_ctime_ns": 1,
        }
        baseline = EXPORT._signature(SimpleNamespace(**values))
        replacements = {
            "st_mode": 0o100600,
            "st_size": 916,
            "st_dev": 1,
            "st_ino": 12945,
            "st_mtime_ns": values["st_mtime_ns"] + 1,
        }
        for field, replacement in replacements.items():
            with self.subTest(field=field):
                changed = {**values, field: replacement}
                self.assertNotEqual(
                    baseline,
                    EXPORT._signature(SimpleNamespace(**changed)),
                )

    def test_demo_full_export_uses_strict_unc_exporter_without_wsl_cli(self):
        demo = (SCRIPT.parents[1] / "demo.ps1").read_text(encoding="utf-8")
        section = demo.split("function Export-FullEvidence {", 1)[1].split(
            "function Start-OracleExceptionRemediation {",
            1,
        )[0]
        self.assertIn(r"\\wsl.localhost\$Distro\opt\tb21\jobs\$JobName", section)
        self.assertIn(r"tools\export_full_job.py", section)
        self.assertIn(
            '"$upstreamLock=provenance/upstream.lock.json"',
            section,
        )
        self.assertIn(
            '"$registryResolution=provenance/registry-resolution.json"',
            section,
        )
        self.assertIn(
            '"$runtimeManifest=provenance/runtime-task-manifest.json"',
            section,
        )
        self.assertIn('"--build-evidence-manifest"', section)
        self.assertNotIn("wsl.exe", section)
        self.assertNotIn("Invoke-WslBash", section)

    def test_exports_bytes_extras_and_schema_v1_manifest_atomically(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source-job"
            destination = base / "published-job"
            write_job(source)
            provenance = base / "provenance"
            provenance.mkdir()
            extras = []
            expected_extra_paths = []
            for index, name in enumerate(
                ("upstream.lock.json", "task-manifest.json", "registry.json")
            ):
                item = provenance / name
                item.write_text(
                    json.dumps({"index": index}) + "\n",
                    encoding="utf-8",
                )
                relative = f"provenance/{name}"
                extras.append((str(item.resolve()), relative))
                expected_extra_paths.append(relative)

            result = EXPORT.export_full_job(
                source=str(source.resolve()),
                destination=str(destination.resolve()),
                extra_files=extras,
                build_evidence_manifest=True,
            )

            self.assertEqual(result.destination, destination.resolve())
            self.assertTrue(destination.is_dir())
            self.assertTrue((destination / "empty").is_dir())
            self.assertEqual(
                (destination / "task__abc" / "binary.dat").read_bytes(),
                (source / "task__abc" / "binary.dat").read_bytes(),
            )
            for relative in expected_extra_paths:
                self.assertEqual(
                    destination.joinpath(*relative.split("/")).read_bytes(),
                    provenance.joinpath(Path(relative).name).read_bytes(),
                )
            manifest_path = destination / EXPORT.EVIDENCE_MANIFEST_NAME
            manifest_bytes = manifest_path.read_bytes()
            manifest = json.loads(manifest_bytes)
            self.assertEqual(manifest["schema_version"], 1)
            self.assertEqual(manifest["bundle_name"], destination.name)
            self.assertEqual(
                [item["path"] for item in manifest["files"]],
                sorted(item["path"] for item in manifest["files"]),
            )
            self.assertNotIn(
                EXPORT.EVIDENCE_MANIFEST_NAME,
                {item["path"] for item in manifest["files"]},
            )
            self.assertTrue(set(expected_extra_paths).issubset(
                {item["path"] for item in manifest["files"]}
            ))
            self.assertEqual(manifest["file_count"], len(manifest["files"]))
            self.assertEqual(
                manifest["total_size_bytes"],
                sum(item["size_bytes"] for item in manifest["files"]),
            )
            for item in manifest["files"]:
                value = destination.joinpath(*item["path"].split("/")).read_bytes()
                self.assertEqual(item["size_bytes"], len(value))
                self.assertEqual(item["sha256"], sha256_bytes(value))
            self.assertEqual(result.manifest_sha256, sha256_bytes(manifest_bytes))
            self.assertFalse(list(base.glob(".published-job.export-*.tmp")))

    def test_terminal_gate_rejects_every_inconsistent_state(self):
        invalid = [
            terminal_result(total=3, completed=2),
            terminal_result(running=1),
            terminal_result(pending=1),
            terminal_result(total=3, completed=3, errored=4),
            {
                **terminal_result(),
                "finished_at": None,
            },
            {
                **terminal_result(),
                "finished_at": " ",
            },
            {
                key: value
                for key, value in terminal_result().items()
                if key != "finished_at"
            },
            {
                "n_total_trials": True,
                "stats": {
                    "n_completed_trials": 1,
                    "n_errored_trials": 0,
                    "n_running_trials": 0,
                    "n_pending_trials": 0,
                },
            },
        ]
        for index, payload in enumerate(invalid):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary)
                source = base / "source"
                destination = base / "destination"
                write_job(source, payload)
                with self.assertRaises(EXPORT.ExportError):
                    EXPORT.export_full_job(
                        source=str(source.resolve()),
                        destination=str(destination.resolve()),
                    )
                self.assertFalse(destination.exists())

    def test_source_mutation_during_copy_aborts_and_cleans_staging(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            destination = base / "destination"
            write_job(source)
            payload = source / "task__abc" / "binary.dat"
            original_copy = EXPORT._copy_file_verified
            changed = False

            def mutate_after_copy(input_path, output_path, expected):
                nonlocal changed
                original_copy(input_path, output_path, expected)
                if input_path.name == payload.name and not changed:
                    changed = True
                    payload.write_bytes(payload.read_bytes() + b"mutation")

            with mock.patch.object(
                EXPORT,
                "_copy_file_verified",
                side_effect=mutate_after_copy,
            ):
                with self.assertRaisesRegex(
                    EXPORT.ExportError,
                    "Source Job tree changed",
                ):
                    EXPORT.export_full_job(
                        source=str(source.resolve()),
                        destination=str(destination.resolve()),
                    )
            self.assertFalse(destination.exists())
            self.assertFalse(list(base.glob(".destination.export-*.tmp")))

    def test_unexpected_empty_directory_is_detected_before_publish(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            destination = base / "destination"
            write_job(source)
            original_verify = EXPORT._verify_staging_files
            calls = 0

            def inject_after_first_verify(*args, **kwargs):
                nonlocal calls
                observed = original_verify(*args, **kwargs)
                calls += 1
                if calls == 1:
                    (args[0] / "injected-empty-directory").mkdir()
                return observed

            with mock.patch.object(
                EXPORT,
                "_verify_staging_files",
                side_effect=inject_after_first_verify,
            ):
                with self.assertRaisesRegex(
                    EXPORT.ExportError,
                    "directory set mismatch",
                ):
                    EXPORT.export_full_job(
                        source=str(source.resolve()),
                        destination=str(destination.resolve()),
                    )
            self.assertFalse(destination.exists())
            self.assertFalse(list(base.glob(".destination.export-*.tmp")))

    def test_extra_file_mutation_is_detected_before_publish(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            destination = base / "destination"
            write_job(source)
            extra = base / "upstream.lock.json"
            extra.write_text('{"value":1}\n', encoding="utf-8")
            original_verify = EXPORT._verify_staging_files
            calls = 0

            def mutate_after_first_verify(*args, **kwargs):
                nonlocal calls
                observed = original_verify(*args, **kwargs)
                calls += 1
                if calls == 1:
                    extra.write_text('{"value":2}\n', encoding="utf-8")
                return observed

            with mock.patch.object(
                EXPORT,
                "_verify_staging_files",
                side_effect=mutate_after_first_verify,
            ):
                with self.assertRaisesRegex(
                    EXPORT.ExportError,
                    "Extra-file source changed",
                ):
                    EXPORT.export_full_job(
                        source=str(source.resolve()),
                        destination=str(destination.resolve()),
                        extra_files=[
                            (str(extra.resolve()), "provenance/upstream.lock.json")
                        ],
                    )
            self.assertFalse(destination.exists())
            self.assertFalse(list(base.glob(".destination.export-*.tmp")))

    def test_keyboard_interrupt_cleans_private_staging(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            destination = base / "destination"
            write_job(source)
            with mock.patch.object(
                EXPORT,
                "_copy_file_verified",
                side_effect=KeyboardInterrupt,
            ):
                with self.assertRaises(KeyboardInterrupt):
                    EXPORT.export_full_job(
                        source=str(source.resolve()),
                        destination=str(destination.resolve()),
                    )
            self.assertFalse(destination.exists())
            self.assertFalse(list(base.glob(".destination.export-*.tmp")))

    def test_existing_and_racing_destinations_are_never_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            destination = base / "destination"
            write_job(source)
            destination.mkdir()
            marker = destination / "owned-by-other-process.txt"
            marker.write_text("keep", encoding="utf-8")
            with self.assertRaisesRegex(EXPORT.ExportError, "will not be replaced"):
                EXPORT.export_full_job(
                    source=str(source.resolve()),
                    destination=str(destination.resolve()),
                )
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            destination = base / "destination"
            write_job(source)
            real_publish = EXPORT._atomic_move_no_replace

            def competing_publish(staging, final):
                final.mkdir()
                (final / "competitor.txt").write_text("keep", encoding="utf-8")
                real_publish(staging, final)

            with mock.patch.object(
                EXPORT,
                "_atomic_move_no_replace",
                side_effect=competing_publish,
            ):
                with self.assertRaisesRegex(EXPORT.ExportError, "not be replaced"):
                    EXPORT.export_full_job(
                        source=str(source.resolve()),
                        destination=str(destination.resolve()),
                    )
            self.assertEqual(
                (destination / "competitor.txt").read_text(encoding="utf-8"),
                "keep",
            )
            self.assertFalse(list(base.glob(".destination.export-*.tmp")))

    def test_preexisting_staging_collision_is_not_deleted(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            destination = base / "destination"
            write_job(source)
            collision = base / ".destination.export-collision.tmp"
            collision.mkdir()
            marker = collision / "owned-by-someone-else.txt"
            marker.write_text("keep", encoding="utf-8")

            with mock.patch.object(
                EXPORT.uuid,
                "uuid4",
                return_value=SimpleNamespace(hex="collision"),
            ):
                with self.assertRaisesRegex(
                    EXPORT.ExportError,
                    "Cannot create private staging directory",
                ):
                    EXPORT.export_full_job(
                        source=str(source.resolve()),
                        destination=str(destination.resolve()),
                    )
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
            self.assertFalse(destination.exists())

    def test_replaced_staging_identity_is_preserved_on_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            destination = base / "destination"
            write_job(source)
            original_copy = EXPORT._copy_file_verified
            moved_owned_staging = base / "moved-owned-staging"
            replaced = False

            def replace_staging_then_fail(input_path, output_path, expected):
                nonlocal replaced
                original_copy(input_path, output_path, expected)
                if not replaced:
                    replaced = True
                    staging = output_path
                    for _ in expected.relative:
                        staging = staging.parent
                    staging.rename(moved_owned_staging)
                    staging.mkdir()
                    (staging / "owned-by-someone-else.txt").write_text(
                        "keep",
                        encoding="utf-8",
                    )
                    raise EXPORT.ExportError("forced copy failure")

            with mock.patch.object(
                EXPORT,
                "_copy_file_verified",
                side_effect=replace_staging_then_fail,
            ):
                with self.assertRaisesRegex(
                    EXPORT.ExportError,
                    "cleanup was refused",
                ):
                    EXPORT.export_full_job(
                        source=str(source.resolve()),
                        destination=str(destination.resolve()),
                    )
            attacker_marker = next(base.glob(".destination.export-*.tmp")) / (
                "owned-by-someone-else.txt"
            )
            self.assertEqual(attacker_marker.read_text(encoding="utf-8"), "keep")
            self.assertTrue(moved_owned_staging.is_dir())
            self.assertFalse(destination.exists())

    def test_rejects_symlink_or_reparse_source_entries(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            destination = base / "destination"
            external = base / "external"
            write_job(source)
            external.mkdir()
            (external / "secret.txt").write_text("secret", encoding="utf-8")
            link = source / "linked"
            created = False
            try:
                os.symlink(external, link, target_is_directory=True)
                created = True
            except (OSError, NotImplementedError):
                if os.name == "nt":
                    command = subprocess.run(
                        ["cmd", "/c", "mklink", "/J", str(link), str(external)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    created = command.returncode == 0
            if not created:
                self.skipTest("This platform cannot create a symlink or junction")
            with self.assertRaisesRegex(
                EXPORT.ExportError,
                "reparse point|Symlink",
            ):
                EXPORT.export_full_job(
                    source=str(source.resolve()),
                    destination=str(destination.resolve()),
                )
            self.assertFalse(destination.exists())

    def test_manifest_collision_and_unsafe_extra_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            write_job(source)
            (source / EXPORT.EVIDENCE_MANIFEST_NAME).write_text(
                "old",
                encoding="utf-8",
            )
            destination = base / "destination"
            with self.assertRaisesRegex(EXPORT.ExportError, "collision"):
                EXPORT.export_full_job(
                    source=str(source.resolve()),
                    destination=str(destination.resolve()),
                    build_evidence_manifest=True,
                )
            self.assertEqual(
                (source / EXPORT.EVIDENCE_MANIFEST_NAME).read_text(encoding="utf-8"),
                "old",
            )

            extra = base / "extra.json"
            extra.write_text("{}", encoding="utf-8")
            for relative in ("../escape.json", "/absolute.json", "CON", "a//b"):
                with self.subTest(relative=relative):
                    with self.assertRaises(EXPORT.ExportError):
                        EXPORT.export_full_job(
                            source=str(source.resolve()),
                            destination=str(destination.resolve()),
                            extra_files=[(str(extra.resolve()), relative)],
                        )
            self.assertFalse(destination.exists())

    def test_cli_rejects_non_unc_source_with_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source"
            destination = base / "destination"
            write_job(source)
            completed = subprocess.run(
                [
                    os.fspath(Path(os.sys.executable)),
                    os.fspath(SCRIPT),
                    "--source",
                    str(source.resolve()),
                    "--destination",
                    str(destination.resolve()),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("UNC", completed.stderr)
            self.assertFalse(destination.exists())


if __name__ == "__main__":
    unittest.main()
