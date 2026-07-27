from __future__ import annotations

import copy
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "tools" / "verify_public_release.py"
SPEC = importlib.util.spec_from_file_location("verify_public_release", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
VERIFY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFY)


class SiteSummaryTests(unittest.TestCase):
    def public_manifest(self):
        return VERIFY.verify_evidence_bundle(VERIFY.PUBLIC_EVIDENCE)

    def site_summary(self):
        return json.loads(VERIFY.SITE_SUMMARY.read_text(encoding="utf-8"))

    def test_provider_credential_patterns_are_rejected(self):
        synthetic_credentials = (
            "sk-proj-" + "A" * 24,
            "ghp_" + "B" * 36,
            "github_pat_" + "C" * 30,
            "AKIA" + "D" * 16,
            "ASIA" + "E" * 16,
        )
        for credential in synthetic_credentials:
            with self.subTest(prefix=credential.split("_", 1)[0]):
                with self.assertRaisesRegex(
                    VERIFY.ReleaseVerificationError,
                    "provider credential",
                ):
                    VERIFY.verify_text_for_private_patterns(
                        f"token={credential}\n",
                        "synthetic tracked file",
                    )

    def test_wsl_unc_placeholders_are_public_but_concrete_paths_are_rejected(self):
        VERIFY.verify_text_for_private_patterns(
            r"source=\\wsl.localhost\$Distro\opt\tb21\jobs\$JobName",
            "portable tracked example",
        )
        VERIFY.verify_text_for_private_patterns(
            r"source=\\wsl.localhost\<Distro>\opt\tb21\jobs\<JobName>",
            "portable documentation example",
        )
        with self.assertRaisesRegex(
            VERIFY.ReleaseVerificationError,
            "WSL UNC host path",
        ):
            VERIFY.verify_text_for_private_patterns(
                "source="
                + "\\\\"
                + "wsl.localhost\\TB21Lab\\opt\\tb21\\jobs\\private",
                "concrete private path",
            )

    def test_large_utf8_file_is_stream_scanned_without_size_skip(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "large-public-source.txt"
            synthetic = "ghp_" + "F" * 36
            with path.open(
                "w",
                encoding="utf-8",
                newline="\n",
            ) as stream:
                stream.write("x" * (5 * 1024 * 1024 + 1))
                stream.write("\n")
                stream.write(f"token={synthetic}\n")
            with self.assertRaisesRegex(
                VERIFY.ReleaseVerificationError,
                "provider credential",
            ):
                VERIFY.verify_text_file_for_private_patterns(
                    path,
                    "large synthetic tracked file",
                )

    def test_committed_public_evidence_and_site_summary_agree(self):
        VERIFY.verify_site_summary(self.public_manifest(), release=False)

    def test_site_has_final_release_gate(self):
        site = self.site_summary()
        self.assertIn(site["release_status"], {"pre-release", "final"})
        controls = site["full_controls"]
        self.assertEqual(controls["oracle_expected_trials"], 89)
        self.assertEqual(controls["nop_expected_trials"], 89)
        if site["release_status"] == "final":
            self.assertEqual(controls["status"], "complete")
            self.assertIsInstance(controls["final_results"], dict)
            public_controls = json.loads(
                VERIFY.PUBLIC_CONTROL_SUMMARY.read_text(encoding="utf-8")
            )
            self.assertEqual(
                controls["final_results"],
                public_controls["controls"],
            )

    def test_demo_facts_are_derived_from_checksummed_public_evidence(self):
        facts = VERIFY.verified_demo_facts(self.public_manifest())
        self.assertEqual(
            facts,
            {
                "task": "regex-log",
                "reasoning_effort": "xhigh",
                "duration_seconds": 307.768,
                "trajectory_schema": "ATIF 1.7",
                "trajectory_steps": 10,
                "public_trajectory_steps": 8,
            },
        )
        self.assertRegex(
            f"{facts['duration_seconds']:.3f}",
            re.compile(r"^\d+\.\d{3}$"),
        )

    def test_each_evidence_bound_demo_field_rejects_tampering(self):
        manifest = self.public_manifest()
        site = self.site_summary()
        bad_values = {
            "task": "different-task",
            "reasoning_effort": "low",
            "duration_seconds": 307.769,
            "trajectory_schema": "ATIF 1.6",
            "trajectory_steps": 9,
            "public_trajectory_steps": 10,
        }
        for field, bad_value in bad_values.items():
            with self.subTest(field=field):
                tampered = copy.deepcopy(site)
                tampered["critical_demo"][field] = bad_value
                with self.assertRaises(VERIFY.ReleaseVerificationError):
                    VERIFY.verify_site_demo_fields(tampered, manifest)

    def test_attestation_binds_control_rewards_and_entire_artifact_demo(self):
        manifest = self.public_manifest()
        facts = VERIFY.verified_demo_attestation(manifest)
        self.assertEqual(facts["oracle_reward"], 1.0)
        self.assertEqual(facts["nop_reward"], 0.0)
        self.assertEqual(
            facts["artifact_demo"],
            {
                "task": "train-fasttext",
                "oracle_reward": 1.0,
                "artifact_bytes": 106_785_163,
                "artifact_sha256": (
                    "0110122f15532848b51230609b070a177"
                    "ed4065b4d53bd496e592bf80cc3013f"
                ),
            },
        )

        site = self.site_summary()
        tampered_fields = (
            ("critical_demo", "oracle_reward", 0),
            ("critical_demo", "nop_reward", 1),
            ("artifact_demo", "task", "other-task"),
            ("artifact_demo", "oracle_reward", 0),
            ("artifact_demo", "artifact_bytes", 1),
            ("artifact_demo", "artifact_sha256", "0" * 64),
        )
        for section, field, bad_value in tampered_fields:
            with self.subTest(section=section, field=field):
                tampered = copy.deepcopy(site)
                tampered[section][field] = bad_value
                with self.assertRaises(VERIFY.ReleaseVerificationError):
                    VERIFY.verify_site_demo_fields(tampered, manifest)

    def test_attestation_contract_rejects_metadata_or_distribution_tampering(self):
        manifest = self.public_manifest()
        committed = json.loads(
            VERIFY.DEMO_ATTESTATION.read_text(encoding="utf-8")
        )
        mutations = (
            ("schema", lambda value: value.update(schema_version=2)),
            ("schema bool", lambda value: value.update(schema_version=True)),
            ("purpose", lambda value: value.update(purpose="different")),
            (
                "dataset binding",
                lambda value: value["source_binding"].update(
                    dataset_ref=f"sha256:{'0' * 64}"
                ),
            ),
            (
                "runtime manifest binding",
                lambda value: value["source_binding"].update(
                    runtime_manifest_sha256="0" * 64
                ),
            ),
            (
                "control task",
                lambda value: value["controls"]["nop"].update(task="other"),
            ),
            (
                "control package digest",
                lambda value: value["controls"]["oracle"].update(
                    task_package_digest=f"sha256:{'0' * 64}"
                ),
            ),
            (
                "artifact task checksum",
                lambda value: value["artifact_demo"].update(
                    task_checksum="0" * 64
                ),
            ),
            (
                "distributed artifact",
                lambda value: value["artifact_demo"]["artifact"].update(
                    distributed=True
                ),
            ),
            (
                "distributed artifact integer",
                lambda value: value["artifact_demo"]["artifact"].update(
                    distributed=0
                ),
            ),
            (
                "unsafe source hash path",
                lambda value: value["controls"]["nop"][
                    "source_file_sha256"
                ].update({"..\\private.json": "0" * 64}),
            ),
            (
                "missing source hash",
                lambda value: value["controls"]["nop"][
                    "source_file_sha256"
                ].pop("lock.json"),
            ),
        )
        original_path = VERIFY.DEMO_ATTESTATION
        try:
            with tempfile.TemporaryDirectory() as temporary:
                temporary_path = Path(temporary) / "attestation.json"
                VERIFY.DEMO_ATTESTATION = temporary_path
                for label, mutate in mutations:
                    with self.subTest(label=label):
                        tampered = copy.deepcopy(committed)
                        mutate(tampered)
                        temporary_path.write_text(
                            json.dumps(tampered),
                            encoding="utf-8",
                        )
                        with self.assertRaises(
                            VERIFY.ReleaseVerificationError
                        ):
                            VERIFY.verified_demo_attestation(manifest)
        finally:
            VERIFY.DEMO_ATTESTATION = original_path

    def test_runtime_manifest_cannot_be_rebound_away_from_upstream_lock(self):
        manifest = self.public_manifest()
        committed_attestation = json.loads(
            VERIFY.DEMO_ATTESTATION.read_text(encoding="utf-8")
        )
        committed_runtime = json.loads(
            VERIFY.RUNTIME_TASK_MANIFEST.read_text(encoding="utf-8")
        )
        original_attestation_path = VERIFY.DEMO_ATTESTATION
        original_runtime_path = VERIFY.RUNTIME_TASK_MANIFEST
        try:
            with tempfile.TemporaryDirectory() as temporary:
                temporary_root = Path(temporary)
                runtime_path = temporary_root / "runtime-tasks.json"
                attestation_path = temporary_root / "attestation.json"
                committed_runtime["source_tasks_dir"] = "/different/source"
                runtime_path.write_text(
                    json.dumps(
                        committed_runtime,
                        ensure_ascii=False,
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
                committed_attestation["source_binding"][
                    "runtime_manifest_sha256"
                ] = VERIFY.sha256_file(runtime_path)
                attestation_path.write_text(
                    json.dumps(
                        committed_attestation,
                        ensure_ascii=False,
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
                VERIFY.RUNTIME_TASK_MANIFEST = runtime_path
                VERIFY.DEMO_ATTESTATION = attestation_path
                with self.assertRaisesRegex(
                    VERIFY.ReleaseVerificationError,
                    "locked digest",
                ):
                    VERIFY.verified_demo_attestation(manifest)
        finally:
            VERIFY.DEMO_ATTESTATION = original_attestation_path
            VERIFY.RUNTIME_TASK_MANIFEST = original_runtime_path

    def test_runtime_manifest_csv_must_match_upstream_lock(self):
        manifest = self.public_manifest()
        original_csv_path = VERIFY.RUNTIME_TASK_MANIFEST_CSV
        try:
            with tempfile.TemporaryDirectory() as temporary:
                csv_path = Path(temporary) / "runtime-tasks.csv"
                csv_path.write_bytes(
                    original_csv_path.read_bytes() + b"tampered\n"
                )
                VERIFY.RUNTIME_TASK_MANIFEST_CSV = csv_path
                with self.assertRaisesRegex(
                    VERIFY.ReleaseVerificationError,
                    "CSV locked digest",
                ):
                    VERIFY.verified_demo_attestation(manifest)
        finally:
            VERIFY.RUNTIME_TASK_MANIFEST_CSV = original_csv_path

    def test_all_four_html_binding_modes_match_fallback_text(self):
        site = {
            "release_status": "final",
            "plain": "value",
            "number": 89,
            "sha": "0123456789abcdef",
            "bytes": 106_785_163,
            "integer": 123_365,
        }
        html = """
        <html><body>
          <span data-field="plain">value</span>
          <span data-field="number">89</span>
          <code data-short-hash="sha">0123456789ab</code>
          <span data-format-bytes="bytes">106.8 MB</span>
          <span data-format-integer="integer">123,365</span>
        </body></html>
        """
        self.assertEqual(
            VERIFY.verify_site_fallbacks(site, release=True, html_text=html),
            5,
        )

    def test_html_binding_mismatch_is_rejected(self):
        site = {"release_status": "final", "value": "audited"}
        html = (
            '<html><body><span data-field="value">'
            "stale</span></body></html>"
        )
        with self.assertRaisesRegex(
            VERIFY.ReleaseVerificationError,
            "site fallback mismatch",
        ):
            VERIFY.verify_site_fallbacks(site, release=True, html_text=html)

    def test_integer_binding_rejects_non_integer_values(self):
        site = {"release_status": "final", "value": 1.5}
        html = (
            '<html><body><span data-format-integer="value">'
            "1.5</span></body></html>"
        )
        with self.assertRaisesRegex(
            VERIFY.ReleaseVerificationError,
            "data-format-integer requires an integer",
        ):
            VERIFY.verify_site_fallbacks(site, release=True, html_text=html)

    def test_pre_release_allows_only_declared_null_result_placeholders(self):
        site = {
            "release_status": "pre-release",
            "full_controls": {"final_results": None},
        }
        html = """
        <html><body>
          <strong data-field="full_controls.final_results.oracle.reward_one">
            封存后发布
          </strong>
        </body></html>
        """
        self.assertEqual(
            VERIFY.verify_site_fallbacks(site, release=False, html_text=html),
            1,
        )
        with self.assertRaises(VERIFY.ReleaseVerificationError):
            VERIFY.verify_site_fallbacks(site, release=True, html_text=html)

    def test_release_requires_null_result_fallbacks_to_be_final_values(self):
        site = {
            "release_status": "final",
            "full_controls": {
                "final_results": {
                    "oracle": {"reward_one": 84},
                }
            },
        }
        html = """
        <html><body>
          <strong data-field="full_controls.final_results.oracle.reward_one">
            84
          </strong>
        </body></html>
        """
        self.assertEqual(
            VERIFY.verify_site_fallbacks(site, release=True, html_text=html),
            1,
        )

    def test_release_placeholder_gate_checks_each_exact_document_phrase(self):
        clean = {path: "final content" for path in VERIFY.RELEASE_PLACEHOLDERS}
        self.assertEqual(VERIFY.verify_release_placeholders(clean), 3)
        for path, placeholders in VERIFY.RELEASE_PLACEHOLDERS.items():
            for placeholder in placeholders:
                with self.subTest(path=path.name, placeholder=placeholder):
                    documents = dict(clean)
                    documents[path] = f"prefix {placeholder} suffix"
                    with self.assertRaisesRegex(
                        VERIFY.ReleaseVerificationError,
                        re.escape(placeholder),
                    ):
                        VERIFY.verify_release_placeholders(documents)

    def test_committed_artifact_hash_uses_short_hash_binding(self):
        parser = VERIFY.SummaryBindingParser()
        parser.feed(VERIFY.SITE_INDEX.read_text(encoding="utf-8"))
        parser.close()
        matches = [
            binding
            for binding in parser.bindings
            if binding["path"] == "artifact_demo.artifact_sha256"
        ]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["attribute"], "data-short-hash")
        self.assertEqual(matches[0]["text"].strip(), "0110122f1553")

    def test_workflow_shell_syntax_gate_includes_harbor_wrapper(self):
        workflow = VERIFY.VERIFY_WORKFLOW.read_text(encoding="utf-8")
        self.assertRegex(
            workflow,
            re.compile(
                r"(?m)^\s*bash -n [^\n]*\binfra/bin/harbor\b"
            ),
        )


if __name__ == "__main__":
    unittest.main()
