from __future__ import annotations

import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_control_remediation import (
    REMEDIATION,
    build_attestation,
    build_fixture,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "tools" / "finalize_public_release.py"
SPEC = importlib.util.spec_from_file_location(
    "finalize_public_release",
    SCRIPT,
)
assert SPEC is not None and SPEC.loader is not None
FINALIZER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FINALIZER)


def copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def build_release_fixture(root: Path) -> FINALIZER.ReleasePaths:
    source_root = root / "sealed-source"
    source_root.mkdir()
    fixture = build_fixture(source_root)

    for relative in (
        "upstream.lock.json",
        "manifests/terminal-bench-2-1-runtime-tasks.json",
        "manifests/terminal-bench-2-1-runtime-tasks.csv",
        "manifests/registry-resolution.json",
        "README.md",
        "docs/research-report.md",
        "site/index.html",
        "tools/finalize_public_release.py",
        "tools/verify_public_release.py",
    ):
        copy_file(PROJECT_ROOT / relative, root / relative)
    shutil.copytree(
        PROJECT_ROOT / "evidence" / "public" / "demo",
        root / "evidence" / "public" / "demo",
    )

    controls = root / "evidence" / "public" / "controls"
    controls.mkdir(parents=True)
    copy_file(
        fixture["control_summary"],
        controls / "control-summary.json",
    )
    attestation = build_attestation(fixture)
    attestation["remediation_job"]["finished_at"] = (
        "2026-07-26T03:04:05+00:00"
    )
    REMEDIATION.write_attestation(
        attestation,
        controls / "control-remediation-attestation.json",
    )
    return FINALIZER.ReleasePaths.from_root(root)


def tree_inventory(root: Path) -> tuple[tuple[str, ...], dict[str, bytes]]:
    directories = tuple(
        path.relative_to(root).as_posix()
        for path in sorted(root.rglob("*"))
        if path.is_dir()
    )
    files = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }
    return directories, files


class FinalizePublicReleaseTests(unittest.TestCase):
    def test_deterministic_final_facts_site_html_and_generated_prose(self):
        with tempfile.TemporaryDirectory() as temporary:
            paths = build_release_fixture(Path(temporary))

            first_facts, first_stale = FINALIZER.finalize_release(
                paths,
                check=False,
            )
            self.assertEqual(first_facts["updated_at"], "2026-07-26")
            self.assertEqual(first_facts["release_status"], "final")
            self.assertEqual(
                first_facts["full_controls"]["status"],
                "complete",
            )
            self.assertEqual(len(first_stale), 4)

            output_paths = (
                paths.site_summary,
                paths.site_index,
                paths.readme,
                paths.research_report,
            )
            first_bytes = {
                path: path.read_bytes()
                for path in output_paths
            }
            second_facts, second_stale = FINALIZER.finalize_release(
                paths,
                check=False,
            )
            self.assertEqual(second_facts, first_facts)
            self.assertEqual(second_stale, [])
            self.assertEqual(
                {path: path.read_bytes() for path in output_paths},
                first_bytes,
            )

            site = json.loads(
                paths.site_summary.read_text(encoding="utf-8")
            )
            self.assertEqual(site, FINALIZER.build_final_facts(paths))
            controls = json.loads(
                paths.control_summary.read_text(encoding="utf-8")
            )
            self.assertEqual(
                site["full_controls"]["final_results"],
                controls["controls"],
            )
            self.assertEqual(
                tuple(site["remediation"]),
                FINALIZER.REMEDIATION_FIELDS,
            )
            self.assertEqual(
                site["remediation"]["attestation_sha256"],
                FINALIZER.sha256_file(paths.remediation_attestation),
            )

            html_text = paths.site_index.read_text(encoding="utf-8")
            parser = FINALIZER.verifier.SummaryBindingParser()
            parser.feed(html_text)
            parser.close()
            self.assertGreater(len(parser.bindings), 0)
            self.assertEqual(
                FINALIZER.verifier.verify_site_fallbacks(
                    site,
                    release=True,
                    html_text=html_text,
                ),
                len(parser.bindings),
            )
            for binding in parser.bindings:
                value = FINALIZER.verifier.get_nested_value(
                    site,
                    binding["path"],
                )
                self.assertEqual(
                    binding["text"].strip(),
                    FINALIZER.verifier.expected_fallback_text(
                        binding["attribute"],
                        value,
                    ),
                )

            for document in (paths.readme, paths.research_report):
                text = document.read_text(encoding="utf-8")
                self.assertEqual(text.count(FINALIZER.GENERATED_START), 1)
                self.assertEqual(text.count(FINALIZER.GENERATED_END), 1)
                for placeholder in FINALIZER.release_placeholder_values():
                    self.assertNotIn(placeholder, text)
                generated = text[
                    text.index(FINALIZER.GENERATED_START) :
                    text.index(FINALIZER.GENERATED_END)
                ]
                self.assertLess(
                    generated.index("Oracle"),
                    generated.index("Nop"),
                )
                self.assertIn("completed_scored", generated)
                self.assertIn("evidence manifest SHA256", generated)
                self.assertIn("attestation SHA256", generated)
                self.assertIn("Reward=0 为", generated)
                self.assertIn("非替换政策", generated)

    def test_check_mode_is_read_only_and_detects_source_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            paths = build_release_fixture(Path(temporary))
            FINALIZER.finalize_release(paths, check=False)
            fixture_script = (
                paths.root / "tools" / "finalize_public_release.py"
            )
            output_paths = (
                paths.site_summary,
                paths.site_index,
                paths.readme,
                paths.research_report,
            )
            self.assertFalse(
                any(
                    path.name == "__pycache__"
                    for path in paths.root.rglob("*")
                )
            )
            before_tree = tree_inventory(paths.root)
            environment = os.environ.copy()
            environment["PYTHONPYCACHEPREFIX"] = ""
            environment.pop("PYTHONDONTWRITEBYTECODE", None)

            completed = subprocess.run(
                [
                    sys.executable,
                    str(fixture_script),
                    "--root",
                    str(paths.root),
                    "--check",
                ],
                cwd=paths.root,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(tree_inventory(paths.root), before_tree)

            before = {
                path: path.read_bytes()
                for path in output_paths
            }
            attestation = json.loads(
                paths.remediation_attestation.read_text(encoding="utf-8")
            )
            attestation["remediation_job"]["finished_at"] = (
                "2026-07-27T03:04:05+00:00"
            )
            REMEDIATION.write_attestation(
                attestation,
                paths.remediation_attestation,
            )
            stale = subprocess.run(
                [
                    sys.executable,
                    str(fixture_script),
                    "--root",
                    str(paths.root),
                    "--check",
                ],
                cwd=paths.root,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(stale.returncode, 1)
            self.assertIn("stale generated release output", stale.stderr)
            self.assertEqual(
                {path: path.read_bytes() for path in output_paths},
                before,
            )

    def test_atomic_source_replacement_during_one_call_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            paths = build_release_fixture(Path(temporary))
            verified_remediation = (
                FINALIZER.verifier.verified_control_remediation
            )
            replaced = False

            def verify_then_replace():
                nonlocal replaced
                result = verified_remediation()
                if not replaced:
                    replacement = paths.control_summary.with_suffix(
                        ".replacement"
                    )
                    replacement.write_bytes(
                        paths.control_summary.read_bytes() + b" "
                    )
                    replacement.replace(paths.control_summary)
                    replaced = True
                return result

            with (
                mock.patch.object(
                    FINALIZER.verifier,
                    "verified_control_remediation",
                    side_effect=verify_then_replace,
                ),
                self.assertRaisesRegex(
                    FINALIZER.FinalizationError,
                    "public inputs changed during finalization",
                ),
            ):
                FINALIZER.build_final_facts(paths)
            self.assertTrue(replaced)

    def test_rejects_impossible_control_reward_and_exception_combinations(self):
        with tempfile.TemporaryDirectory() as temporary:
            paths = build_release_fixture(Path(temporary))
            document = json.loads(
                paths.control_summary.read_text(encoding="utf-8")
            )
            controls = document["controls"]

            def reward_total_mismatch(value):
                value["oracle"]["reward_zero"] = 1

            def non_binary_reward(value):
                value["oracle"]["reward_one"] -= 1
                value["oracle"]["other_scored_rewards"] = 1

            def exception_error_mismatch(value):
                value["oracle"]["exceptions"] = 0
                value["oracle"]["exception_kinds"] = {}

            cases = (
                (
                    "reward total",
                    reward_total_mismatch,
                    "do not equal completed_scored",
                ),
                (
                    "non-binary reward",
                    non_binary_reward,
                    "non-binary scored reward",
                ),
                (
                    "exceptions",
                    exception_error_mismatch,
                    "do not equal errored trials",
                ),
            )
            for label, mutate, message in cases:
                with self.subTest(label=label):
                    impossible = copy.deepcopy(controls)
                    mutate(impossible)
                    with self.assertRaisesRegex(
                        FINALIZER.FinalizationError,
                        message,
                    ):
                        FINALIZER.validate_control_results(
                            impossible,
                            89,
                        )

            diagnostic = copy.deepcopy(controls)
            diagnostic["oracle"]["reward_one"] -= 1
            diagnostic["oracle"]["reward_zero"] += 1
            diagnostic["nop"]["reward_zero"] -= 1
            diagnostic["nop"]["reward_one"] += 1
            normalized = FINALIZER.validate_control_results(
                diagnostic,
                89,
            )
            self.assertEqual(normalized["oracle"]["reward_zero"], 1)
            self.assertEqual(normalized["nop"]["reward_one"], 1)

    def test_marker_replacement_is_section_scoped_and_preserves_boundaries(self):
        block = "\n".join(
            (
                FINALIZER.GENERATED_START,
                "fresh facts",
                FINALIZER.GENERATED_END,
            )
        )
        prefix = "# 文档\n\n## 当前结论\n\n块前原文\n\n"
        suffix = "\n\n块后原文\n\n## 下一节\n\n正文\n"
        source = (
            prefix
            + FINALIZER.GENERATED_START
            + "\nstale\n"
            + FINALIZER.GENERATED_END
            + suffix
        )
        updated = FINALIZER.replace_existing_generated_block(
            source,
            block,
            expected_heading="当前结论",
        )
        self.assertEqual(updated, prefix + block + suffix)

        malformed = {
            "misplaced": (
                "# 文档\n\n## 其他\n\n"
                f"{FINALIZER.GENERATED_START}\nstale\n"
                f"{FINALIZER.GENERATED_END}\n\n"
                "## 当前结论\n\n正文\n"
            ),
            "inline": (
                "# 文档\n\n## 当前结论\n\nprefix "
                f"{FINALIZER.GENERATED_START}\nstale\n"
                f"{FINALIZER.GENERATED_END}\n"
            ),
            "cross-section": (
                "# 文档\n\n## 当前结论\n\n"
                f"{FINALIZER.GENERATED_START}\nstale\n"
                "## 下一节\n\n正文\n"
                f"{FINALIZER.GENERATED_END}\n"
            ),
            "reversed": (
                "# 文档\n\n## 当前结论\n\n"
                f"{FINALIZER.GENERATED_END}\nstale\n"
                f"{FINALIZER.GENERATED_START}\n"
            ),
            "duplicate": (
                "# 文档\n\n## 当前结论\n\n"
                f"{FINALIZER.GENERATED_START}\na\n"
                f"{FINALIZER.GENERATED_END}\n"
                f"{FINALIZER.GENERATED_START}\nb\n"
                f"{FINALIZER.GENERATED_END}\n"
            ),
        }
        for label, text in malformed.items():
            with (
                self.subTest(label=label),
                self.assertRaises(FINALIZER.FinalizationError),
            ):
                FINALIZER.replace_existing_generated_block(
                    text,
                    block,
                    expected_heading="当前结论",
                )


if __name__ == "__main__":
    unittest.main()
