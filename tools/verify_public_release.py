#!/usr/bin/env python3
"""Verify the keyless, public portion of the reproduction release."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PUBLIC_EVIDENCE = (
    PROJECT_ROOT / "evidence" / "public" / "demo" / "codex-regex-log"
)
PUBLIC_CONTROL_SUMMARY = (
    PROJECT_ROOT / "evidence" / "public" / "controls" / "control-summary.json"
)
CONTROL_REMEDIATION_ATTESTATION = (
    PROJECT_ROOT
    / "evidence"
    / "public"
    / "controls"
    / "control-remediation-attestation.json"
)
DEMO_ATTESTATION = (
    PROJECT_ROOT
    / "evidence"
    / "public"
    / "demo"
    / "system-control-artifact-attestation.json"
)
RUNTIME_TASK_MANIFEST = (
    PROJECT_ROOT
    / "manifests"
    / "terminal-bench-2-1-runtime-tasks.json"
)
RUNTIME_TASK_MANIFEST_CSV = (
    PROJECT_ROOT
    / "manifests"
    / "terminal-bench-2-1-runtime-tasks.csv"
)
SITE_SUMMARY = PROJECT_ROOT / "site" / "data" / "summary.json"
SITE_INDEX = PROJECT_ROOT / "site" / "index.html"
UPSTREAM_LOCK = PROJECT_ROOT / "upstream.lock.json"
REGISTRY_RESOLUTION = PROJECT_ROOT / "manifests" / "registry-resolution.json"
README = PROJECT_ROOT / "README.md"
RESEARCH_REPORT = PROJECT_ROOT / "docs" / "research-report.md"
VERIFY_WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "verify-and-pages.yml"

RELEASE_PLACEHOLDERS = {
    README: (
        "15/89",
        "🔄 运行中",
        "检查点为",
        "Job 仍在继续",
    ),
    RESEARCH_REPORT: (
        "FINAL_BASELINE",
        "仍在运行",
        "将在两个 Job 完成",
        "基线未完成前",
    ),
    SITE_INDEX: (
        "封存后发布",
        "实际批量运行中",
    ),
}
PRE_RELEASE_FINAL_RESULT_FIELDS = frozenset(
    {
        "full_controls.final_results.oracle.reward_one",
        "full_controls.final_results.oracle.reward_zero",
        "full_controls.final_results.oracle.terminal_trials",
        "full_controls.final_results.oracle.exceptions",
        "full_controls.final_results.nop.reward_zero",
        "full_controls.final_results.nop.reward_one",
        "full_controls.final_results.nop.terminal_trials",
        "full_controls.final_results.nop.exceptions",
    }
)
DEMO_ATTESTATION_PURPOSE = (
    "bind public demo claims to sealed local results without redistributing "
    "official task data, raw sessions, or model binaries"
)

ENVIRONMENT_CONTEXT_TAG = "<environment" "_context>"
PRIVATE_CODEX_HOME = "/tmp/" "codex-home"
PRIVATE_TEXT_PATTERNS = {
    "system prompt step": re.compile(r'"source"\s*:\s*"system"', re.IGNORECASE),
    "environment context": re.compile(
        re.escape(ENVIRONMENT_CONTEXT_TAG),
        re.IGNORECASE,
    ),
    "private Codex home": re.compile(
        re.escape(PRIVATE_CODEX_HOME),
        re.IGNORECASE,
    ),
    "Windows host path": re.compile(
        r"[A-Z]:(?:/|\\{1,2})(?:Users|Monking_Peng)(?:/|\\{1,2})",
        re.IGNORECASE,
    ),
    "WSL host path": re.compile(r"/mnt/[a-z]/(?:Users|Monking_Peng)/", re.IGNORECASE),
    "WSL UNC host path": re.compile(
        r"(?:/{2}|\\{2,4})wsl(?:\.localhost|\$)"
        r"(?:/|\\{1,2})(?![$<{%])[^/\\\s]+",
        re.IGNORECASE,
    ),
    "provider call id": re.compile(
        r"\b(?:api_)?call_(?!id\b)[A-Za-z0-9_-]+\b"
    ),
    "internal identifier key": re.compile(
        r'"(?:api_call_id|codex_turn_id|item_id|session_id|source_call_id|'
        r'thread_id|tool_call_id)"\s*:',
        re.IGNORECASE,
    ),
    "provider credential": re.compile(
        r"\b(?:"
        r"sk-proj-[A-Za-z0-9_-]{8,}|"
        r"ghp_[A-Za-z0-9]{20,}|"
        r"github_pat_[A-Za-z0-9_]{20,}|"
        r"(?:AKIA|ASIA)[A-Z0-9]{16}"
        r")\b"
    ),
}
FORBIDDEN_TRACKED_PATHS = (
    re.compile(r"^runs/"),
    re.compile(r"^release-assets/"),
    re.compile(
        r"^reports/generated/.+\.(?:gif|jpe?g|png|webp)$",
        re.IGNORECASE,
    ),
    re.compile(r"(^|/)\.env$"),
)


class ReleaseVerificationError(ValueError):
    """Raised when the public release is internally inconsistent."""


class SummaryBindingParser(HTMLParser):
    """Collect the visible fallback text for every summary-bound element."""

    BINDING_ATTRIBUTES = (
        "data-field",
        "data-short-hash",
        "data-format-bytes",
        "data-format-integer",
    )
    VOID_ELEMENTS = frozenset(
        {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.bindings: list[dict[str, Any]] = []
        self._element_stack: list[tuple[str, dict[str, Any] | None]] = []
        self._open_bindings: list[dict[str, Any]] = []

    def _binding_from_attrs(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> dict[str, Any] | None:
        attr_map = dict(attrs)
        present = [
            attribute
            for attribute in self.BINDING_ATTRIBUTES
            if attribute in attr_map
        ]
        if len(present) > 1:
            raise ReleaseVerificationError(
                f"site binding at line {self.getpos()[0]} has multiple modes"
            )
        if not present:
            return None
        attribute = present[0]
        path = attr_map[attribute]
        if not path:
            raise ReleaseVerificationError(
                f"site binding at line {self.getpos()[0]} has an empty path"
            )
        return {
            "attribute": attribute,
            "line": self.getpos()[0],
            "path": path,
            "tag": tag,
            "text_parts": [],
        }

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        binding = self._binding_from_attrs(tag, attrs)
        if tag in self.VOID_ELEMENTS:
            if binding is not None:
                binding["text"] = ""
                self.bindings.append(binding)
            return
        self._element_stack.append((tag, binding))
        if binding is not None:
            self._open_bindings.append(binding)

    def handle_startendtag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        binding = self._binding_from_attrs(tag, attrs)
        if binding is not None:
            binding["text"] = ""
            self.bindings.append(binding)

    def handle_data(self, data: str) -> None:
        for binding in self._open_bindings:
            binding["text_parts"].append(data)

    def handle_endtag(self, tag: str) -> None:
        if not self._element_stack:
            raise ReleaseVerificationError(
                f"unexpected closing </{tag}> at line {self.getpos()[0]}"
            )
        opened_tag, binding = self._element_stack.pop()
        if opened_tag != tag:
            raise ReleaseVerificationError(
                "malformed site HTML near line "
                f"{self.getpos()[0]}: expected </{opened_tag}>, got </{tag}>"
            )
        if binding is not None:
            if not self._open_bindings or self._open_bindings[-1] is not binding:
                raise ReleaseVerificationError("site binding parser stack mismatch")
            self._open_bindings.pop()
            binding["text"] = "".join(binding.pop("text_parts"))
            self.bindings.append(binding)

    def close(self) -> None:
        super().close()
        if self._element_stack:
            tag, _ = self._element_stack[-1]
            raise ReleaseVerificationError(f"unclosed <{tag}> in site HTML")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--strict-git",
        action="store_true",
        help="Require the current Git index to exclude every private raw path.",
    )
    parser.add_argument(
        "--release",
        action="store_true",
        help="Require final rather than pre-release status and report text.",
    )
    return parser.parse_args()


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReleaseVerificationError(f"invalid JSON: {path}") from error


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def evidence_files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def parse_checksum_file(path: Path) -> dict[str, str]:
    checksums: dict[str, str] = {}
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        parts = line.split("  ", 1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            raise ReleaseVerificationError(
                f"invalid SHA256SUMS line {line_number}"
            )
        relative = parts[1]
        relative_path = Path(relative)
        if (
            "\\" in relative
            or relative_path.is_absolute()
            or ".." in relative_path.parts
        ):
            raise ReleaseVerificationError(
                f"unsafe SHA256SUMS path: {relative}"
            )
        if relative in checksums:
            raise ReleaseVerificationError(
                f"duplicate SHA256SUMS path: {relative}"
            )
        checksums[relative] = parts[0]
    return checksums


def verify_evidence_bundle(root: Path) -> dict[str, Any]:
    files = evidence_files(root)
    if "manifest.json" not in files or "SHA256SUMS" not in files:
        raise ReleaseVerificationError("public evidence manifest is incomplete")

    checksums = parse_checksum_file(files["SHA256SUMS"])
    expected_checksum_paths = set(files) - {"SHA256SUMS"}
    if set(checksums) != expected_checksum_paths:
        missing = sorted(expected_checksum_paths - set(checksums))
        extra = sorted(set(checksums) - expected_checksum_paths)
        raise ReleaseVerificationError(
            f"SHA256SUMS coverage mismatch; missing={missing}, extra={extra}"
        )
    for relative, expected in checksums.items():
        actual = sha256_file(files[relative])
        if actual != expected:
            raise ReleaseVerificationError(
                f"checksum mismatch: {relative}"
            )

    manifest = read_json(files["manifest.json"])
    if not isinstance(manifest, dict):
        raise ReleaseVerificationError("public evidence manifest is not an object")
    rows = manifest.get("files")
    if not isinstance(rows, list):
        raise ReleaseVerificationError("public evidence manifest has no file list")
    row_map = {
        row.get("path"): row
        for row in rows
        if isinstance(row, dict) and isinstance(row.get("path"), str)
    }
    payload_paths = expected_checksum_paths - {"manifest.json"}
    if set(row_map) != payload_paths:
        raise ReleaseVerificationError("manifest payload inventory mismatch")
    for relative, row in row_map.items():
        path = files[relative]
        if row.get("sha256") != sha256_file(path):
            raise ReleaseVerificationError(f"manifest hash mismatch: {relative}")
        if row.get("size_bytes") != path.stat().st_size:
            raise ReleaseVerificationError(f"manifest size mismatch: {relative}")
    if manifest.get("file_count") != len(rows):
        raise ReleaseVerificationError("manifest file count mismatch")
    if manifest.get("total_size_bytes") != sum(
        int(row["size_bytes"]) for row in rows
    ):
        raise ReleaseVerificationError("manifest total size mismatch")

    for relative, path in files.items():
        if path.suffix.lower() not in {".json", ".txt", ""}:
            continue
        text = path.read_text(encoding="utf-8")
        for label, pattern in PRIVATE_TEXT_PATTERNS.items():
            if pattern.search(text):
                raise ReleaseVerificationError(
                    f"private {label} found in public evidence: {relative}"
                )

    redaction = read_json(files["redaction.json"])
    trajectory = read_json(files["trial/agent/trajectory.public.json"])
    if not isinstance(redaction, dict) or not isinstance(trajectory, dict):
        raise ReleaseVerificationError(
            "redaction record or public trajectory is not an object"
        )
    redaction_trajectory = redaction.get("trajectory")
    steps = trajectory.get("steps")
    if not isinstance(redaction_trajectory, dict) or not isinstance(steps, list):
        raise ReleaseVerificationError(
            "redaction record or public trajectory has no step inventory"
        )
    original_steps = redaction_trajectory.get("original_step_count")
    public_steps = redaction_trajectory.get("public_step_count")
    removed_steps = redaction_trajectory.get("removed_steps")
    if (
        original_steps != manifest.get("result", {}).get("total_steps")
        or public_steps != len(steps)
        or not isinstance(removed_steps, list)
        or original_steps - public_steps != len(removed_steps)
    ):
        raise ReleaseVerificationError(
            "public trajectory and redaction step counts disagree"
        )
    if (
        trajectory.get("schema_version")
        != redaction_trajectory.get("source_schema_version")
    ):
        raise ReleaseVerificationError(
            "public trajectory schema and redaction record disagree"
        )
    return manifest


def verify_json_documents() -> int:
    roots = (
        PROJECT_ROOT / "configs",
        PROJECT_ROOT / "manifests",
        PROJECT_ROOT / "reports" / "generated",
        PROJECT_ROOT / "evidence" / "public",
        PROJECT_ROOT / "site" / "data",
    )
    count = 0
    for root in roots:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.json")):
            read_json(path)
            count += 1
    return count


def require_equal(label: str, left: Any, right: Any) -> None:
    if left != right:
        raise ReleaseVerificationError(
            f"{label} mismatch: {left!r} != {right!r}"
        )


def require_number_equal(label: str, left: Any, right: Any) -> None:
    if (
        isinstance(left, bool)
        or isinstance(right, bool)
        or not isinstance(left, (int, float))
        or not isinstance(right, (int, float))
        or not math.isclose(left, right, rel_tol=0.0, abs_tol=1e-12)
    ):
        raise ReleaseVerificationError(
            f"{label} mismatch: {left!r} != {right!r}"
        )


def finite_number(value: Any) -> int | float | None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
    ):
        return None
    return value


def configuration_fingerprint(
    evaluation_config: dict[str, Any],
    job_run_profile: dict[str, Any],
) -> str:
    payload = json.dumps(
        {
            "trial_evaluation_config": evaluation_config,
            "job_run_profile": job_run_profile,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def changed_paths(left: Any, right: Any, prefix: str = "") -> list[str]:
    """Return deterministic leaf paths whose JSON-compatible values differ."""

    if type(left) is not type(right):
        return [prefix or "$"]
    if isinstance(left, dict):
        paths: list[str] = []
        for key in sorted(set(left) | set(right)):
            child = f"{prefix}.{key}" if prefix else str(key)
            if key not in left or key not in right:
                paths.append(child)
            else:
                paths.extend(changed_paths(left[key], right[key], child))
        return paths
    if isinstance(left, list):
        paths = []
        for index in range(max(len(left), len(right))):
            child = f"{prefix}[{index}]"
            if index >= len(left) or index >= len(right):
                paths.append(child)
            else:
                paths.extend(
                    changed_paths(left[index], right[index], child)
                )
        return paths
    return [] if left == right else [prefix or "$"]


def get_nested_value(document: Any, dotted_path: str) -> Any:
    value = document
    for key in dotted_path.split("."):
        if not isinstance(value, dict) or key not in value:
            raise ReleaseVerificationError(
                f"site binding references a missing field: {dotted_path}"
            )
        value = value[key]
    return value


def javascript_string(value: Any) -> str:
    """Render JSON scalar values the same way JavaScript String(value) does."""

    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def format_bytes_fallback(value: Any) -> str:
    """Mirror site/app.js formatBytes for an audited no-JavaScript fallback."""

    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ReleaseVerificationError(
            f"data-format-bytes requires a finite number, got {value!r}"
        )
    units = ("B", "KB", "MB", "GB")
    amount = float(value)
    unit = 0
    while amount >= 1000 and unit < len(units) - 1:
        amount /= 1000
        unit += 1
    decimals = 0 if unit == 0 else 1
    return f"{amount:.{decimals}f} {units[unit]}"


def format_integer_fallback(value: Any) -> str:
    """Mirror site/app.js formatInteger for an audited no-JavaScript fallback."""

    if isinstance(value, bool) or not isinstance(value, int):
        raise ReleaseVerificationError(
            f"data-format-integer requires an integer, got {value!r}"
        )
    return f"{value:,}"


def expected_fallback_text(attribute: str, value: Any) -> str:
    if value is None:
        raise ReleaseVerificationError(
            f"{attribute} cannot bind a null release value"
        )
    if attribute == "data-field":
        return javascript_string(value)
    if attribute == "data-short-hash":
        if not isinstance(value, str) or len(value) < 12:
            raise ReleaseVerificationError(
                f"data-short-hash requires a string of at least 12 characters: {value!r}"
            )
        return value[:12]
    if attribute == "data-format-bytes":
        return format_bytes_fallback(value)
    if attribute == "data-format-integer":
        return format_integer_fallback(value)
    raise ReleaseVerificationError(f"unsupported site binding: {attribute}")


def verify_site_fallbacks(
    site: dict[str, Any],
    *,
    release: bool,
    html_text: str | None = None,
) -> int:
    if html_text is None:
        html_text = SITE_INDEX.read_text(encoding="utf-8")

    parser = SummaryBindingParser()
    parser.feed(html_text)
    parser.close()
    if not parser.bindings:
        raise ReleaseVerificationError("site HTML has no summary bindings")

    pre_release_null_results = (
        not release
        and site.get("release_status") == "pre-release"
        and isinstance(site.get("full_controls"), dict)
        and site["full_controls"].get("final_results") is None
    )
    for binding in parser.bindings:
        path = binding["path"]
        if pre_release_null_results and path in PRE_RELEASE_FINAL_RESULT_FIELDS:
            continue
        value = get_nested_value(site, path)
        expected = expected_fallback_text(binding["attribute"], value)
        actual = binding["text"].strip()
        if actual != expected:
            raise ReleaseVerificationError(
                "site fallback mismatch at line "
                f"{binding['line']} for {path}: {actual!r} != {expected!r}"
            )
    return len(parser.bindings)


def iso_datetime(value: Any, label: str) -> datetime:
    if not isinstance(value, str):
        raise ReleaseVerificationError(f"{label} is not an ISO timestamp")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ReleaseVerificationError(
            f"{label} is not an ISO timestamp"
        ) from error


def verified_demo_facts(manifest: dict[str, Any]) -> dict[str, Any]:
    """Derive site-facing facts only from the checksummed public evidence."""

    config = read_json(PUBLIC_EVIDENCE / "job" / "config.json")
    trial_result = read_json(PUBLIC_EVIDENCE / "trial" / "result.json")
    trajectory = read_json(
        PUBLIC_EVIDENCE / "trial" / "agent" / "trajectory.public.json"
    )
    redaction = read_json(PUBLIC_EVIDENCE / "redaction.json")
    if not all(
        isinstance(item, dict)
        for item in (config, trial_result, trajectory, redaction)
    ):
        raise ReleaseVerificationError(
            "public demo evidence documents must be objects"
        )

    agents = config.get("agents")
    if not isinstance(agents, list) or len(agents) != 1:
        raise ReleaseVerificationError(
            "public demo job config must contain exactly one agent"
        )
    agent = agents[0]
    if not isinstance(agent, dict) or not isinstance(agent.get("kwargs"), dict):
        raise ReleaseVerificationError("public demo agent config is invalid")

    started_at = iso_datetime(trial_result.get("started_at"), "demo started_at")
    finished_at = iso_datetime(
        trial_result.get("finished_at"),
        "demo finished_at",
    )
    duration_seconds = round((finished_at - started_at).total_seconds(), 3)
    if duration_seconds < 0:
        raise ReleaseVerificationError("public demo duration is negative")

    source = manifest.get("source")
    result = manifest.get("result")
    redaction_trajectory = redaction.get("trajectory")
    steps = trajectory.get("steps")
    if (
        not isinstance(source, dict)
        or not isinstance(result, dict)
        or not isinstance(redaction_trajectory, dict)
        or not isinstance(steps, list)
    ):
        raise ReleaseVerificationError("public demo evidence facts are incomplete")

    task_name = source.get("task_name")
    schema_version = trajectory.get("schema_version")
    if not isinstance(task_name, str) or "/" not in task_name:
        raise ReleaseVerificationError("public demo task name is invalid")
    schema_match = (
        re.fullmatch(r"ATIF-v([0-9]+(?:\.[0-9]+)*)", schema_version)
        if isinstance(schema_version, str)
        else None
    )
    if schema_match is None:
        raise ReleaseVerificationError(
            f"unsupported public trajectory schema: {schema_version!r}"
        )

    return {
        "task": task_name.rsplit("/", 1)[-1],
        "reasoning_effort": agent["kwargs"].get("reasoning_effort"),
        "duration_seconds": duration_seconds,
        "trajectory_schema": f"ATIF {schema_match.group(1)}",
        "trajectory_steps": result.get("total_steps"),
        "public_trajectory_steps": redaction_trajectory.get(
            "public_step_count"
        ),
    }


def require_sha256(value: Any, label: str, *, prefixed: bool = False) -> None:
    pattern = r"sha256:[0-9a-f]{64}" if prefixed else r"[0-9a-f]{64}"
    if not isinstance(value, str) or re.fullmatch(pattern, value) is None:
        raise ReleaseVerificationError(f"{label} is not a SHA256 digest")


def verify_attested_source_hashes(
    value: Any,
    label: str,
    *,
    expected_paths: frozenset[str],
) -> None:
    if not isinstance(value, dict) or not value:
        raise ReleaseVerificationError(f"{label} has no source-file hashes")
    if set(value) != expected_paths:
        raise ReleaseVerificationError(
            f"{label} source-file inventory mismatch"
        )
    for relative, digest in value.items():
        path = PurePosixPath(relative) if isinstance(relative, str) else None
        if (
            not isinstance(relative, str)
            or not relative
            or "\\" in relative
            or re.match(r"^[A-Za-z]:", relative) is not None
            or path is None
            or path.is_absolute()
            or ".." in path.parts
        ):
            raise ReleaseVerificationError(
                f"{label} has an unsafe source-file path"
            )
        require_sha256(digest, f"{label} {relative}")


def verified_demo_attestation(
    manifest: dict[str, Any],
) -> dict[str, Any]:
    """Validate the public control/artifact attestation and expose site facts."""

    attestation = read_json(DEMO_ATTESTATION)
    if not isinstance(attestation, dict):
        raise ReleaseVerificationError("demo attestation is not an object")
    if (
        type(attestation.get("schema_version")) is not int
        or attestation["schema_version"] != 1
    ):
        raise ReleaseVerificationError(
            "demo attestation schema must be integer 1"
        )
    require_equal(
        "demo attestation kind",
        attestation.get("artifact_kind"),
        "public-fact-attestation",
    )
    require_equal(
        "demo attestation purpose",
        attestation.get("purpose"),
        DEMO_ATTESTATION_PURPOSE,
    )

    runtime_manifest = read_json(RUNTIME_TASK_MANIFEST)
    if not isinstance(runtime_manifest, dict):
        raise ReleaseVerificationError("runtime task manifest is not an object")
    runtime_rows = runtime_manifest.get("tasks")
    if (
        runtime_manifest.get("dataset")
        != "terminal-bench/terminal-bench-2-1"
        or runtime_manifest.get("declared_task_count") != 89
        or runtime_manifest.get("observed_task_count") != 89
        or not isinstance(runtime_rows, list)
        or len(runtime_rows) != 89
    ):
        raise ReleaseVerificationError("runtime task manifest identity is invalid")
    runtime_dataset_ref = runtime_manifest.get("dataset_ref")
    require_sha256(
        runtime_dataset_ref,
        "runtime task manifest dataset ref",
        prefixed=True,
    )
    upstream_lock = read_json(UPSTREAM_LOCK)
    if not isinstance(upstream_lock, dict):
        raise ReleaseVerificationError("upstream lock is not an object")
    terminal_bench_lock = upstream_lock.get("terminal_bench_2_1")
    if not isinstance(terminal_bench_lock, dict):
        raise ReleaseVerificationError(
            "upstream lock has no Terminal-Bench 2.1 section"
        )
    runtime_manifest_sha256 = sha256_file(RUNTIME_TASK_MANIFEST)
    require_equal(
        "runtime task manifest locked dataset ref",
        runtime_dataset_ref,
        terminal_bench_lock.get("harbor_dataset_ref"),
    )
    require_equal(
        "runtime task manifest locked digest",
        runtime_manifest_sha256,
        terminal_bench_lock.get("runtime_task_manifest_sha256"),
    )
    require_equal(
        "runtime task manifest CSV locked digest",
        sha256_file(RUNTIME_TASK_MANIFEST_CSV),
        terminal_bench_lock.get("runtime_task_manifest_csv_sha256"),
    )
    runtime_tasks: dict[str, dict[str, str]] = {}
    for row in runtime_rows:
        if not isinstance(row, dict):
            raise ReleaseVerificationError(
                "runtime task manifest row is not an object"
            )
        name = row.get("directory_name")
        package_digest = row.get("official_registry_ref")
        checksum = row.get("harbor_task_checksum")
        if not isinstance(name, str) or not name or name in runtime_tasks:
            raise ReleaseVerificationError(
                "runtime task manifest task names are invalid or duplicated"
            )
        require_sha256(
            package_digest,
            f"runtime task manifest {name} package",
            prefixed=True,
        )
        require_sha256(
            checksum,
            f"runtime task manifest {name} checksum",
        )
        runtime_tasks[name] = {
            "task_package_digest": package_digest,
            "task_checksum": checksum,
        }

    source_binding = attestation.get("source_binding")
    if (
        not isinstance(source_binding, dict)
        or set(source_binding)
        != {"dataset_ref", "runtime_manifest_sha256"}
    ):
        raise ReleaseVerificationError(
            "demo attestation source binding is invalid"
        )
    require_equal(
        "demo attestation dataset ref",
        source_binding.get("dataset_ref"),
        runtime_dataset_ref,
    )
    require_equal(
        "demo attestation runtime manifest digest",
        source_binding.get("runtime_manifest_sha256"),
        runtime_manifest_sha256,
    )

    source = manifest.get("source")
    if not isinstance(source, dict):
        raise ReleaseVerificationError("public demo manifest source is invalid")
    source_task = source.get("task_name")
    source_checksum = source.get("task_checksum")
    if not isinstance(source_task, str) or "/" not in source_task:
        raise ReleaseVerificationError("public demo manifest task is invalid")
    task = source_task.rsplit("/", 1)[-1]
    require_sha256(source_checksum, "public demo task checksum")
    if task not in runtime_tasks:
        raise ReleaseVerificationError(
            "public demo task is absent from the runtime task manifest"
        )
    runtime_control_truth = runtime_tasks[task]

    controls = attestation.get("controls")
    if not isinstance(controls, dict) or set(controls) != {"oracle", "nop"}:
        raise ReleaseVerificationError(
            "demo attestation controls must be exactly Oracle and Nop"
        )
    expected_controls = {
        "oracle": ("oracle", 1.0),
        "nop": ("nop", 0.0),
    }
    package_digest: str | None = None
    for name, (expected_agent, expected_reward) in expected_controls.items():
        control = controls[name]
        if not isinstance(control, dict):
            raise ReleaseVerificationError(
                f"demo attestation {name} control is not an object"
            )
        require_equal(
            f"demo attestation {name} task",
            control.get("task"),
            task,
        )
        require_equal(
            f"demo attestation {name} agent",
            control.get("agent"),
            expected_agent,
        )
        require_number_equal(
            f"demo attestation {name} reward",
            control.get("reward"),
            expected_reward,
        )
        require_equal(
            f"demo attestation {name} exception",
            control.get("exception"),
            None,
        )
        require_equal(
            f"demo attestation {name} task checksum",
            control.get("task_checksum"),
            source_checksum,
        )
        require_equal(
            f"demo attestation {name} official task checksum",
            control.get("task_checksum"),
            runtime_control_truth["task_checksum"],
        )
        require_sha256(
            control.get("task_package_digest"),
            f"demo attestation {name} task package",
            prefixed=True,
        )
        require_equal(
            f"demo attestation {name} official task package",
            control.get("task_package_digest"),
            runtime_control_truth["task_package_digest"],
        )
        if package_digest is None:
            package_digest = control["task_package_digest"]
        else:
            require_equal(
                "Oracle/Nop task package digest",
                control["task_package_digest"],
                package_digest,
            )
        verify_attested_source_hashes(
            control.get("source_file_sha256"),
            f"demo attestation {name}",
            expected_paths=frozenset(
                {"lock.json", "result.json", "verifier/reward.txt"}
            ),
        )

    artifact_claim = attestation.get("artifact_demo")
    if not isinstance(artifact_claim, dict):
        raise ReleaseVerificationError(
            "demo attestation artifact claim is not an object"
        )
    require_equal(
        "attested artifact task",
        artifact_claim.get("task"),
        "train-fasttext",
    )
    artifact_task = artifact_claim["task"]
    if artifact_task not in runtime_tasks:
        raise ReleaseVerificationError(
            "artifact demo task is absent from the runtime task manifest"
        )
    runtime_artifact_truth = runtime_tasks[artifact_task]
    require_equal(
        "attested artifact agent",
        artifact_claim.get("agent"),
        "oracle",
    )
    require_number_equal(
        "attested artifact reward",
        artifact_claim.get("reward"),
        1.0,
    )
    require_equal(
        "attested artifact exception",
        artifact_claim.get("exception"),
        None,
    )
    require_sha256(
        artifact_claim.get("task_checksum"),
        "attested artifact task checksum",
    )
    require_equal(
        "attested artifact official task checksum",
        artifact_claim.get("task_checksum"),
        runtime_artifact_truth["task_checksum"],
    )
    require_sha256(
        artifact_claim.get("task_package_digest"),
        "attested artifact task package",
        prefixed=True,
    )
    require_equal(
        "attested artifact official task package",
        artifact_claim.get("task_package_digest"),
        runtime_artifact_truth["task_package_digest"],
    )
    verify_attested_source_hashes(
        artifact_claim.get("source_file_sha256"),
        "demo artifact attestation",
        expected_paths=frozenset(
            {
                "artifacts/manifest.json",
                "lock.json",
                "result.json",
                "verifier/reward.txt",
            }
        ),
    )

    artifact = artifact_claim.get("artifact")
    if not isinstance(artifact, dict):
        raise ReleaseVerificationError(
            "demo attestation has no artifact metadata"
        )
    require_equal("attested artifact name", artifact.get("name"), "model.bin")
    if (
        type(artifact.get("distributed")) is not bool
        or artifact["distributed"] is not False
    ):
        raise ReleaseVerificationError(
            "attested artifact distributed flag must be boolean false"
        )
    size_bytes = artifact.get("size_bytes")
    if (
        isinstance(size_bytes, bool)
        or not isinstance(size_bytes, int)
        or size_bytes <= 0
    ):
        raise ReleaseVerificationError(
            "attested artifact size must be a positive integer"
        )
    require_sha256(artifact.get("sha256"), "attested artifact")

    return {
        "oracle_reward": controls["oracle"]["reward"],
        "nop_reward": controls["nop"]["reward"],
        "artifact_demo": {
            "task": artifact_claim["task"],
            "oracle_reward": artifact_claim["reward"],
            "artifact_bytes": artifact["size_bytes"],
            "artifact_sha256": artifact["sha256"],
        },
    }


def verified_control_remediation() -> dict[str, Any]:
    """Validate the public remediation attestation and expose site facts."""

    attestation = read_json(CONTROL_REMEDIATION_ATTESTATION)
    control_summary = read_json(PUBLIC_CONTROL_SUMMARY)
    runtime_manifest = read_json(RUNTIME_TASK_MANIFEST)
    upstream_lock = read_json(UPSTREAM_LOCK)
    if not all(
        isinstance(value, dict)
        for value in (
            attestation,
            control_summary,
            runtime_manifest,
            upstream_lock,
        )
    ):
        raise ReleaseVerificationError(
            "control remediation inputs must be JSON objects"
        )
    if (
        type(attestation.get("schema_version")) is not int
        or attestation["schema_version"] != 2
    ):
        raise ReleaseVerificationError(
            "control remediation schema must be integer 2"
        )
    require_equal(
        "control remediation artifact kind",
        attestation.get("artifact_kind"),
        "control-remediation-attestation",
    )
    require_equal(
        "control remediation purpose",
        attestation.get("purpose"),
        "bind isolated remediation reruns to preserved primary control anomalies",
    )

    runtime_rows = runtime_manifest.get("tasks")
    if not isinstance(runtime_rows, list) or len(runtime_rows) != 89:
        raise ReleaseVerificationError(
            "runtime manifest is not 89-task shaped"
        )
    runtime_tasks: dict[str, dict[str, str]] = {}
    canonical_rows: list[dict[str, str]] = []
    for row in runtime_rows:
        if not isinstance(row, dict):
            raise ReleaseVerificationError("runtime task row is invalid")
        name = row.get("directory_name")
        qualified = row.get("task_name")
        package = row.get("official_registry_ref")
        checksum = row.get("harbor_task_checksum")
        if (
            not isinstance(name, str)
            or not name
            or name in runtime_tasks
            or qualified != f"terminal-bench/{name}"
        ):
            raise ReleaseVerificationError(
                "runtime remediation task identity is invalid"
            )
        require_sha256(
            package,
            f"runtime remediation task package {name}",
            prefixed=True,
        )
        require_sha256(
            checksum,
            f"runtime remediation task checksum {name}",
        )
        runtime_tasks[name] = {
            "task_package_digest": package,
            "task_checksum": checksum,
        }
        canonical_rows.append(
            {
                "name": name,
                "qualified_name": qualified,
                "official_registry_ref": package,
                "harbor_task_checksum": checksum,
            }
        )
    canonical_payload = json.dumps(
        sorted(canonical_rows, key=lambda row: row["name"]),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    official_task_set_sha256 = hashlib.sha256(
        canonical_payload.encode("utf-8")
    ).hexdigest()

    benchmark_lock = upstream_lock.get("terminal_bench_2_1")
    if not isinstance(benchmark_lock, dict):
        raise ReleaseVerificationError(
            "upstream lock has no Terminal-Bench 2.1 section"
        )
    expected_binding = {
        "dataset_ref": runtime_manifest.get("dataset_ref"),
        "manifest_sha256": sha256_file(RUNTIME_TASK_MANIFEST),
        "upstream_lock_sha256": sha256_file(UPSTREAM_LOCK),
        "registry_resolution_sha256": sha256_file(REGISTRY_RESOLUTION),
        "official_task_set_sha256": official_task_set_sha256,
    }
    require_equal(
        "locked runtime manifest digest",
        expected_binding["manifest_sha256"],
        benchmark_lock.get("runtime_task_manifest_sha256"),
    )
    require_equal(
        "locked registry resolution digest",
        expected_binding["registry_resolution_sha256"],
        benchmark_lock.get("registry_resolution_sha256"),
    )
    require_equal(
        "control summary source binding",
        control_summary.get("source_binding"),
        expected_binding,
    )
    source_binding = attestation.get("source_binding")
    require_equal(
        "remediation source binding",
        source_binding,
        {
            **expected_binding,
            "control_summary_sha256": sha256_file(
                PUBLIC_CONTROL_SUMMARY
            ),
        },
    )

    controls = control_summary.get("controls")
    if not isinstance(controls, dict) or not isinstance(
        controls.get("oracle"),
        dict,
    ):
        raise ReleaseVerificationError(
            "control summary has no Oracle control"
        )
    oracle = controls["oracle"]
    primary = attestation.get("primary_control")
    if not isinstance(primary, dict):
        raise ReleaseVerificationError(
            "remediation attestation has no primary control"
        )
    require_equal("remediation primary role", primary.get("role"), "oracle")
    for field in (
        "job_name",
        "report_sha256",
        "evidence_manifest_sha256",
        "exceptions",
        "exception_kinds",
    ):
        require_equal(
            f"remediation primary {field}",
            primary.get(field),
            oracle.get(field),
        )
    require_sha256(primary.get("report_sha256"), "primary control report")
    require_sha256(
        primary.get("evidence_manifest_sha256"),
        "primary control evidence manifest",
    )

    policy = attestation.get("policy")
    if (
        not isinstance(policy, dict)
        or set(policy)
        != {
            "original_results_preserved",
            "affects_primary_control_summary",
            "benchmark_score_claimed",
        }
        or type(policy.get("original_results_preserved")) is not bool
        or policy["original_results_preserved"] is not True
        or type(policy.get("affects_primary_control_summary")) is not bool
        or policy["affects_primary_control_summary"] is not False
        or type(policy.get("benchmark_score_claimed")) is not bool
        or policy["benchmark_score_claimed"] is not False
    ):
        raise ReleaseVerificationError(
            "remediation non-replacement policy is invalid"
        )

    cases = attestation.get("cases")
    coverage = attestation.get("coverage")
    remediation_job = attestation.get("remediation_job")
    if (
        not isinstance(cases, list)
        or not isinstance(coverage, dict)
        or not isinstance(remediation_job, dict)
    ):
        raise ReleaseVerificationError(
            "remediation coverage/cases are invalid"
        )
    observed_tasks: set[str] = set()
    original_kinds: dict[str, int] = {}
    resolved = 0
    reward_one = 0
    reward_zero = 0
    remediation_exceptions = 0
    remediation_job_names: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ReleaseVerificationError(
                "remediation case is not an object"
            )
        task = case.get("task")
        if (
            not isinstance(task, str)
            or task not in runtime_tasks
            or task in observed_tasks
        ):
            raise ReleaseVerificationError(
                "remediation case task is invalid or duplicated"
            )
        observed_tasks.add(task)
        truth = runtime_tasks[task]
        require_equal(
            f"remediation task package {task}",
            case.get("task_package_digest"),
            truth["task_package_digest"],
        )
        require_equal(
            f"remediation task checksum {task}",
            case.get("task_checksum"),
            truth["task_checksum"],
        )
        require_equal(
            f"remediation supersedes policy {task}",
            case.get("supersedes_original"),
            False,
        )
        if type(case.get("supersedes_original")) is not bool:
            raise ReleaseVerificationError(
                f"remediation supersedes flag is not boolean: {task}"
            )
        if case.get("classification") not in {
            "environment-startup",
            "verifier-timeout",
            "other",
        }:
            raise ReleaseVerificationError(
                f"remediation classification is invalid: {task}"
            )

        original = case.get("original")
        rerun = case.get("remediation")
        if not isinstance(original, dict) or not isinstance(rerun, dict):
            raise ReleaseVerificationError(
                f"remediation case evidence is invalid: {task}"
            )
        require_equal(f"original status {task}", original.get("status"), "errored")
        require_equal(f"original reward {task}", original.get("reward"), None)
        original_kind = original.get("exception_kind")
        if not isinstance(original_kind, str) or not original_kind:
            raise ReleaseVerificationError(
                f"original exception kind is invalid: {task}"
            )
        original_kinds[original_kind] = original_kinds.get(original_kind, 0) + 1
        require_sha256(
            original.get("exception_message_sha256"),
            f"original exception message {task}",
        )
        require_sha256(
            original.get("configuration_fingerprint"),
            f"original configuration {task}",
        )
        original_evaluation_config = original.get("evaluation_config")
        original_job_run_profile = original.get("job_run_profile")
        if not isinstance(
            original_evaluation_config,
            dict,
        ) or not isinstance(original_job_run_profile, dict):
            raise ReleaseVerificationError(
                f"original configuration inputs are invalid: {task}"
            )
        require_equal(
            f"original configuration fingerprint {task}",
            original.get("configuration_fingerprint"),
            configuration_fingerprint(
                original_evaluation_config,
                original_job_run_profile,
            ),
        )
        if (
            not isinstance(original.get("trial_name"), str)
            or not original["trial_name"]
            or finite_number(original.get("duration_seconds")) is None
            or float(original["duration_seconds"]) < 0
        ):
            raise ReleaseVerificationError(
                f"original remediation metadata is invalid: {task}"
            )
        verify_attested_source_hashes(
            original.get("source_file_sha256"),
            f"original remediation case {task}",
            expected_paths=frozenset({"lock.json", "result.json"}),
        )

        rerun_status = rerun.get("status")
        rerun_reward_value = rerun.get("reward")
        rerun_reward = finite_number(rerun_reward_value)
        rerun_exception = rerun.get("exception_kind")
        if rerun_status not in {
            "completed_scored",
            "completed_unscored",
            "errored",
        }:
            raise ReleaseVerificationError(
                f"remediation status is invalid: {task}"
            )
        if rerun_status == "completed_scored":
            if (
                rerun_reward is None
                or float(rerun_reward) not in {0.0, 1.0}
                or rerun_exception is not None
            ):
                raise ReleaseVerificationError(
                    "completed_scored remediation must have a binary reward "
                    f"and no exception: {task}"
                )
            if float(rerun_reward) == 1.0:
                reward_one += 1
            else:
                reward_zero += 1
        elif rerun_status == "completed_unscored":
            if rerun_reward_value is not None or rerun_exception is not None:
                raise ReleaseVerificationError(
                    "completed_unscored remediation must have no reward or "
                    f"exception: {task}"
                )
        elif rerun_reward_value is not None or not isinstance(
            rerun_exception,
            str,
        ) or not rerun_exception:
            raise ReleaseVerificationError(
                "errored remediation must have an exception and no reward: "
                f"{task}"
            )
        else:
            remediation_exceptions += 1
        require_sha256(
            rerun.get("configuration_fingerprint"),
            f"remediation configuration {task}",
        )
        rerun_evaluation_config = rerun.get("evaluation_config")
        rerun_job_run_profile = rerun.get("job_run_profile")
        if not isinstance(
            rerun_evaluation_config,
            dict,
        ) or not isinstance(rerun_job_run_profile, dict):
            raise ReleaseVerificationError(
                f"remediation configuration inputs are invalid: {task}"
            )
        require_equal(
            f"remediation configuration fingerprint {task}",
            rerun.get("configuration_fingerprint"),
            configuration_fingerprint(
                rerun_evaluation_config,
                rerun_job_run_profile,
            ),
        )
        if (
            not isinstance(rerun.get("job_name"), str)
            or not rerun["job_name"].startswith(
                "full-oracle-89-remediation-"
            )
            or not isinstance(rerun.get("trial_name"), str)
            or not rerun["trial_name"]
            or finite_number(rerun.get("duration_seconds")) is None
            or float(rerun["duration_seconds"]) < 0
            or not isinstance(rerun.get("finished_at"), str)
            or not rerun["finished_at"]
        ):
            raise ReleaseVerificationError(
                f"remediation case metadata is invalid: {task}"
            )
        remediation_job_names.add(rerun["job_name"])
        differences = rerun.get("intentional_configuration_differences")
        if (
            not isinstance(differences, dict)
            or type(differences.get("evaluation_config_equal")) is not bool
            or type(differences.get("configuration_fingerprint_equal"))
            is not bool
            or not isinstance(differences.get("changed_paths"), list)
            or not all(
                isinstance(path, str) and path
                for path in differences["changed_paths"]
            )
        ):
            raise ReleaseVerificationError(
                f"remediation configuration differences are invalid: {task}"
            )
        evaluation_config_equal = (
            original_evaluation_config == rerun_evaluation_config
        )
        configuration_fingerprint_equal = (
            original.get("configuration_fingerprint")
            == rerun.get("configuration_fingerprint")
        )
        actual_changed_paths = changed_paths(
            {
                "evaluation_config": original_evaluation_config,
                "job_run_profile": original_job_run_profile,
            },
            {
                "evaluation_config": rerun_evaluation_config,
                "job_run_profile": rerun_job_run_profile,
            },
        )
        require_equal(
            f"remediation evaluation equality flag {task}",
            differences["evaluation_config_equal"],
            evaluation_config_equal,
        )
        require_equal(
            f"remediation evaluation identity {task}",
            evaluation_config_equal,
            True,
        )
        require_equal(
            f"remediation fingerprint equality flag {task}",
            differences["configuration_fingerprint_equal"],
            configuration_fingerprint_equal,
        )
        require_equal(
            f"remediation composite fingerprint difference {task}",
            configuration_fingerprint_equal,
            False,
        )
        require_equal(
            f"remediation approved configuration changes {task}",
            differences["changed_paths"],
            actual_changed_paths,
        )
        require_equal(
            f"remediation actual configuration changes {task}",
            actual_changed_paths,
            ["job_run_profile.retry.max_retries"],
        )
        original_retry = original_job_run_profile.get("retry")
        rerun_retry = rerun_job_run_profile.get("retry")
        if (
            not isinstance(original_retry, dict)
            or type(original_retry.get("max_retries")) is not int
            or original_retry["max_retries"] != 3
            or not isinstance(rerun_retry, dict)
            or type(rerun_retry.get("max_retries")) is not int
            or rerun_retry["max_retries"] != 0
        ):
            raise ReleaseVerificationError(
                "remediation retry profile must change max_retries from "
                f"3 to 0: {task}"
            )
        expected_source_paths = (
            frozenset(
                {"lock.json", "result.json", "verifier/reward.txt"}
            )
            if rerun_reward is not None
            else frozenset({"lock.json", "result.json"})
        )
        verify_attested_source_hashes(
            rerun.get("source_file_sha256"),
            f"remediation rerun case {task}",
            expected_paths=expected_source_paths,
        )
        expected_outcome = (
            "resolved"
            if rerun_status == "completed_scored"
            and rerun_reward is not None
            and math.isclose(
                float(rerun_reward),
                1.0,
                rel_tol=0.0,
                abs_tol=1e-12,
            )
            and rerun_exception is None
            else "unresolved"
        )
        require_equal(
            f"remediation outcome {task}",
            case.get("outcome"),
            expected_outcome,
        )
        if expected_outcome == "resolved":
            resolved += 1

    targeted = len(cases)
    require_equal(
        "remediation primary exception task count",
        targeted,
        oracle.get("exceptions"),
    )
    require_equal(
        "remediation primary exception kinds",
        dict(sorted(original_kinds.items())),
        oracle.get("exception_kinds"),
    )
    expected_coverage = {
        "targeted_case_count": targeted,
        "terminal_case_count": targeted,
        "resolved_case_count": resolved,
        "unresolved_case_count": targeted - resolved,
    }
    require_equal("remediation coverage", coverage, expected_coverage)
    require_equal(
        "remediation terminal case count",
        remediation_job.get("terminal_cases"),
        targeted,
    )
    require_equal(
        "remediation reward-one count",
        remediation_job.get("reward_one"),
        reward_one,
    )
    require_equal(
        "remediation reward-zero count",
        remediation_job.get("reward_zero"),
        reward_zero,
    )
    require_equal(
        "remediation exception count",
        remediation_job.get("exceptions"),
        remediation_exceptions,
    )
    require_sha256(
        remediation_job.get("report_sha256"),
        "remediation report",
    )
    require_sha256(
        remediation_job.get("evidence_manifest_sha256"),
        "remediation evidence manifest",
    )
    if (
        not isinstance(remediation_job.get("job_name"), str)
        or not remediation_job["job_name"].startswith(
            "full-oracle-89-remediation-"
        )
        or not isinstance(remediation_job.get("finished_at"), str)
        or not remediation_job["finished_at"]
    ):
        raise ReleaseVerificationError(
            "remediation Job identity is invalid"
        )
    require_equal(
        "remediation case Job identity",
        remediation_job_names,
        {remediation_job["job_name"]},
    )
    return {
        "job_name": remediation_job["job_name"],
        "targeted_cases": targeted,
        "resolved_cases": resolved,
        "unresolved_cases": targeted - resolved,
        "reward_one": reward_one,
        "reward_zero": reward_zero,
        "exceptions": remediation_exceptions,
        "attestation_sha256": sha256_file(
            CONTROL_REMEDIATION_ATTESTATION
        ),
    }


def verify_site_demo_fields(
    site: dict[str, Any],
    manifest: dict[str, Any],
) -> None:
    demo = site.get("critical_demo")
    if not isinstance(demo, dict):
        raise ReleaseVerificationError("site has no critical demo section")
    facts = verified_demo_facts(manifest)
    require_equal("demo task", demo.get("task"), facts["task"])
    require_equal(
        "demo reasoning effort",
        demo.get("reasoning_effort"),
        facts["reasoning_effort"],
    )
    require_number_equal(
        "demo duration",
        demo.get("duration_seconds"),
        facts["duration_seconds"],
    )
    require_equal(
        "demo trajectory schema",
        demo.get("trajectory_schema"),
        facts["trajectory_schema"],
    )
    require_equal(
        "demo trajectory step count",
        demo.get("trajectory_steps"),
        facts["trajectory_steps"],
    )
    require_equal(
        "demo public trajectory step count",
        demo.get("public_trajectory_steps"),
        facts["public_trajectory_steps"],
    )
    attested = verified_demo_attestation(manifest)
    require_number_equal(
        "demo Oracle reward",
        demo.get("oracle_reward"),
        attested["oracle_reward"],
    )
    require_number_equal(
        "demo Nop reward",
        demo.get("nop_reward"),
        attested["nop_reward"],
    )
    artifact_demo = site.get("artifact_demo")
    if not isinstance(artifact_demo, dict):
        raise ReleaseVerificationError("site has no artifact demo section")
    for field, expected in attested["artifact_demo"].items():
        if field in {"oracle_reward", "artifact_bytes"}:
            require_number_equal(
                f"artifact demo {field}",
                artifact_demo.get(field),
                expected,
            )
        else:
            require_equal(
                f"artifact demo {field}",
                artifact_demo.get(field),
                expected,
            )


def verify_release_placeholders(
    documents: dict[Path, str] | None = None,
) -> int:
    """Reject only known live-state text in the three interview documents."""

    if documents is None:
        documents = {
            path: path.read_text(encoding="utf-8")
            for path in RELEASE_PLACEHOLDERS
        }
    checked = 0
    for path, placeholders in RELEASE_PLACEHOLDERS.items():
        if path not in documents:
            raise ReleaseVerificationError(
                f"release placeholder scan is missing {path.name}"
            )
        text = documents[path]
        checked += 1
        for placeholder in placeholders:
            if placeholder in text:
                relative = path.relative_to(PROJECT_ROOT).as_posix()
                raise ReleaseVerificationError(
                    f"release placeholder remains in {relative}: {placeholder}"
                )
    return checked


def verify_site_summary(manifest: dict[str, Any], *, release: bool) -> None:
    site = read_json(SITE_SUMMARY)
    lock = read_json(UPSTREAM_LOCK)
    if not isinstance(site, dict) or not isinstance(lock, dict):
        raise ReleaseVerificationError("site summary or upstream lock is invalid")

    dataset = site["dataset"]
    runtime = site["runtime"]
    demo = site["critical_demo"]
    terminal_bench = lock["terminal_bench_2_1"]
    harbor = lock["harbor"]
    result = manifest["result"]
    source = manifest["source"]

    require_equal("dataset task count", dataset["task_count"], terminal_bench["task_count"])
    require_equal("dataset ref", dataset["reference"], terminal_bench["harbor_dataset_ref"])
    require_equal("Harbor version", runtime["harbor_version"], harbor["release"])
    require_equal("Harbor commit", runtime["harbor_commit"], harbor["commit"])
    require_equal(
        "Terminal-Bench commit",
        runtime["terminal_bench_commit"],
        terminal_bench["commit"],
    )
    verify_site_demo_fields(site, manifest)
    require_equal("demo reward", demo["agent_reward"], result["reward"])
    require_equal("demo input tokens", demo["input_tokens"], result["n_input_tokens"])
    require_equal(
        "demo cached tokens",
        demo["cached_input_tokens"],
        result["n_cache_tokens"],
    )
    require_equal("demo output tokens", demo["output_tokens"], result["n_output_tokens"])
    require_equal("demo step count", demo["trajectory_steps"], result["total_steps"])
    require_number_equal(
        "demo cost",
        demo["estimated_cost_usd"],
        result["cost_usd"],
    )
    require_equal("demo agent", demo["agent"], f"{source['agent']['name'].title()} {source['agent']['version']}")
    require_equal(
        "demo model",
        demo["model"],
        f"{source['agent']['model_info']['provider']}/{source['agent']['model_info']['name']}",
    )
    site_controls = site.get("full_controls")
    if not isinstance(site_controls, dict):
        raise ReleaseVerificationError("site has no full control section")
    require_equal(
        "Oracle expected trial count",
        site_controls.get("oracle_expected_trials"),
        terminal_bench["task_count"],
    )
    require_equal(
        "Nop expected trial count",
        site_controls.get("nop_expected_trials"),
        terminal_bench["task_count"],
    )
    verify_site_fallbacks(site, release=release)

    if release:
        require_equal("site release status", site.get("release_status"), "final")
        controls = read_json(PUBLIC_CONTROL_SUMMARY)
        if not isinstance(controls, dict):
            raise ReleaseVerificationError(
                "public control summary is not an object"
            )
        require_equal(
            "control summary purpose",
            controls.get("purpose"),
            "terminal system controls; not a model benchmark score",
        )
        require_equal(
            "control summary task count",
            controls.get("official_task_count"),
            terminal_bench["task_count"],
        )
        require_equal("site control status", site_controls.get("status"), "complete")
        require_equal(
            "site control results",
            site_controls.get("final_results"),
            controls.get("controls"),
        )
        require_equal(
            "site remediation summary",
            site.get("remediation"),
            verified_control_remediation(),
        )
        verify_release_placeholders()


def tracked_paths() -> list[str]:
    completed = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
    )
    return [
        item.decode("utf-8").replace("\\", "/")
        for item in completed.stdout.split(b"\0")
        if item
    ]


def forbidden_paths(paths: list[str]) -> list[str]:
    return [
        path
        for path in paths
        if any(pattern.search(path) for pattern in FORBIDDEN_TRACKED_PATHS)
    ]


def verify_text_for_private_patterns(text: str, label: str) -> None:
    for pattern_label, pattern in PRIVATE_TEXT_PATTERNS.items():
        if pattern.search(text):
            raise ReleaseVerificationError(
                f"private {pattern_label} found in {label}"
            )


def verify_text_file_for_private_patterns(path: Path, label: str) -> None:
    try:
        with path.open(
            "r",
            encoding="utf-8",
            errors="strict",
            newline="",
        ) as stream:
            for line in stream:
                verify_text_for_private_patterns(line, label)
    except UnicodeDecodeError as error:
        raise ReleaseVerificationError(
            f"tracked public file is not UTF-8 text: {label}"
        ) from error


def verify_git_index() -> int:
    paths = tracked_paths()
    forbidden = forbidden_paths(paths)
    if forbidden:
        raise ReleaseVerificationError(
            "private raw files are tracked: " + ", ".join(forbidden)
        )

    for relative in paths:
        path = PROJECT_ROOT / relative
        if not path.is_file():
            continue
        verify_text_file_for_private_patterns(
            path,
            f"tracked file: {relative}",
        )
    return len(paths)


def git_output(*arguments: str) -> bytes:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
    )
    return completed.stdout


def verify_git_blob_for_private_patterns(
    object_id: str,
    label: str,
) -> None:
    process = subprocess.Popen(
        ["git", "cat-file", "blob", object_id],
        cwd=PROJECT_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="strict",
    )
    assert process.stdout is not None
    assert process.stderr is not None
    try:
        for line in process.stdout:
            verify_text_for_private_patterns(line, label)
    except UnicodeDecodeError as error:
        process.kill()
        process.wait()
        raise ReleaseVerificationError(
            f"reachable public Git blob is not UTF-8 text: {label}"
        ) from error
    except BaseException:
        process.kill()
        process.wait()
        raise
    finally:
        process.stdout.close()
    stderr = process.stderr.read()
    return_code = process.wait()
    if return_code != 0:
        raise ReleaseVerificationError(
            f"cannot stream reachable Git blob {object_id[:12]}: "
            f"{stderr.strip() or f'exit {return_code}'}"
        )


def verify_git_history() -> int:
    commits = [
        line
        for line in git_output("rev-list", "--all").decode("ascii").splitlines()
        if line
    ]
    seen_blobs: set[str] = set()
    for commit in commits:
        listing = git_output(
            "ls-tree",
            "-r",
            "-l",
            "--full-tree",
            commit,
        ).decode("utf-8")
        for line in listing.splitlines():
            metadata, separator, relative = line.partition("\t")
            if not separator:
                raise ReleaseVerificationError(
                    f"cannot parse Git tree row in {commit}"
                )
            fields = metadata.split()
            if len(fields) != 4 or fields[1] != "blob":
                continue
            object_id = fields[2]
            try:
                size = int(fields[3])
            except ValueError as error:
                raise ReleaseVerificationError(
                    f"cannot parse Git blob size in {commit}"
                ) from error
            normalized = relative.replace("\\", "/")
            if forbidden_paths([normalized]):
                raise ReleaseVerificationError(
                    "private path exists in reachable Git history: "
                    f"{normalized} ({commit[:12]})"
                )
            if object_id in seen_blobs:
                continue
            seen_blobs.add(object_id)
            verify_git_blob_for_private_patterns(
                object_id,
                f"reachable Git blob {object_id[:12]} ({normalized})",
            )

    unreachable = subprocess.run(
        ["git", "fsck", "--unreachable", "--no-reflogs"],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if unreachable:
        first_line = unreachable.splitlines()[0]
        raise ReleaseVerificationError(
            f"unreachable Git objects remain in release repository: {first_line}"
        )
    return len(seen_blobs)


def main() -> int:
    args = parse_args()
    manifest = verify_evidence_bundle(PUBLIC_EVIDENCE)
    json_count = verify_json_documents()
    verify_site_summary(manifest, release=args.release)
    tracked_count = verify_git_index() if args.strict_git else None
    history_blob_count = verify_git_history() if args.strict_git else None
    print(
        "public release verification passed: "
        f"json={json_count}, evidence_files={manifest['file_count']}, "
        f"tracked={tracked_count if tracked_count is not None else 'not-checked'}, "
        "history_blobs="
        f"{history_blob_count if history_blob_count is not None else 'not-checked'}, "
        f"release_gate={'on' if args.release else 'off'}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ReleaseVerificationError, KeyError, OSError) as error:
        print(f"verification failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
