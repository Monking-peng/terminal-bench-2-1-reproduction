#!/usr/bin/env python3
"""Deterministically materialize the evidence-bound public release facts."""

from __future__ import annotations

import argparse
import copy
import hashlib
import html
import json
import math
import re
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Iterator

_previous_dont_write_bytecode = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    try:
        from tools import verify_public_release as verifier
    except ModuleNotFoundError:  # Direct execution from the tools directory.
        import verify_public_release as verifier  # type: ignore[no-redef]
finally:
    sys.dont_write_bytecode = _previous_dont_write_bytecode


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONTROL_ORDER = ("oracle", "nop")
REMEDIATION_FIELDS = (
    "job_name",
    "targeted_cases",
    "resolved_cases",
    "unresolved_cases",
    "reward_one",
    "reward_zero",
    "exceptions",
    "attestation_sha256",
)
GENERATED_START = "<!-- BEGIN GENERATED: FINAL CONTROL RESULTS -->"
GENERATED_END = "<!-- END GENERATED: FINAL CONTROL RESULTS -->"
FINAL_CLAIM = (
    "Terminal-Bench 2.1 evaluation stack and critical end-to-end loop "
    "reproduced locally; no official leaderboard score is claimed."
)
BOUND_ELEMENT = re.compile(
    r"(?P<open>"
    r"<(?P<tag>[A-Za-z][A-Za-z0-9:_-]*)\b"
    r"(?P<before>[^>]*?)"
    r"\b(?P<attribute>data-field|data-short-hash|data-format-bytes|data-format-integer)"
    r"\s*=\s*(?P<quote>[\"'])"
    r"(?P<path>[^\"']+)"
    r"(?P=quote)"
    r"(?P<after>[^>]*)>"
    r")"
    r"(?P<body>.*?)"
    r"(?P<close></(?P=tag)\s*>)",
    flags=re.IGNORECASE | re.DOTALL,
)


class FinalizationError(ValueError):
    """Raised when public inputs cannot support a deterministic final release."""


class ReleasePaths:
    """All inputs and outputs, rooted at one release checkout."""

    __slots__ = ("root",)

    def __init__(self, root: Path) -> None:
        self.root = root

    @classmethod
    def from_root(cls, root: Path) -> "ReleasePaths":
        return cls(root.resolve())

    @property
    def public_evidence(self) -> Path:
        return self.root / "evidence" / "public" / "demo" / "codex-regex-log"

    @property
    def control_summary(self) -> Path:
        return (
            self.root
            / "evidence"
            / "public"
            / "controls"
            / "control-summary.json"
        )

    @property
    def remediation_attestation(self) -> Path:
        return (
            self.root
            / "evidence"
            / "public"
            / "controls"
            / "control-remediation-attestation.json"
        )

    @property
    def demo_attestation(self) -> Path:
        return (
            self.root
            / "evidence"
            / "public"
            / "demo"
            / "system-control-artifact-attestation.json"
        )

    @property
    def runtime_manifest(self) -> Path:
        return (
            self.root
            / "manifests"
            / "terminal-bench-2-1-runtime-tasks.json"
        )

    @property
    def runtime_manifest_csv(self) -> Path:
        return (
            self.root
            / "manifests"
            / "terminal-bench-2-1-runtime-tasks.csv"
        )

    @property
    def registry_resolution(self) -> Path:
        return self.root / "manifests" / "registry-resolution.json"

    @property
    def upstream_lock(self) -> Path:
        return self.root / "upstream.lock.json"

    @property
    def site_summary(self) -> Path:
        return self.root / "site" / "data" / "summary.json"

    @property
    def site_index(self) -> Path:
        return self.root / "site" / "index.html"

    @property
    def readme(self) -> Path:
        return self.root / "README.md"

    @property
    def research_report(self) -> Path:
        return self.root / "docs" / "research-report.md"


class ReleaseInputSnapshot:
    """Validated source bytes plus an isolated tree consumed by the verifier."""

    __slots__ = ("source_paths", "paths", "_source_bytes")

    def __init__(
        self,
        source_paths: ReleasePaths,
        snapshot_paths: ReleasePaths,
        source_bytes: dict[str, bytes],
    ) -> None:
        self.source_paths = source_paths
        self.paths = snapshot_paths
        self._source_bytes = source_bytes

    def assert_stable(self) -> None:
        current_files = release_input_files(self.source_paths)
        expected_names = set(self._source_bytes)
        current_names = set(current_files)
        if current_names != expected_names:
            missing = sorted(expected_names - current_names)
            added = sorted(current_names - expected_names)
            raise FinalizationError(
                "public inputs changed during finalization; "
                f"missing={missing}, added={added}"
            )
        changed = []
        for relative in sorted(expected_names):
            try:
                current = current_files[relative].read_bytes()
            except OSError as error:
                raise FinalizationError(
                    "public input became unreadable during finalization: "
                    f"{relative}"
                ) from error
            if current != self._source_bytes[relative]:
                changed.append(relative)
        if changed:
            raise FinalizationError(
                "public inputs changed during finalization: "
                + ", ".join(changed)
            )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise FinalizationError(message)


def read_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise FinalizationError(f"invalid {label}: {path}") from error
    require(isinstance(value, dict), f"{label} is not an object")
    return value


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as error:
        raise FinalizationError(f"cannot hash public input: {path}") from error
    return digest.hexdigest()


def release_input_files(paths: ReleasePaths) -> dict[str, Path]:
    """Enumerate every evidence byte that can influence final facts."""

    static_paths = (
        paths.control_summary,
        paths.remediation_attestation,
        paths.demo_attestation,
        paths.runtime_manifest,
        paths.runtime_manifest_csv,
        paths.registry_resolution,
        paths.upstream_lock,
    )
    files: dict[str, Path] = {}
    for path in static_paths:
        require(
            not path.is_symlink(),
            f"public input must not be a symlink: {path}",
        )
        relative = path.relative_to(paths.root).as_posix()
        require(relative not in files, f"duplicate public input: {relative}")
        files[relative] = path

    require(
        paths.public_evidence.is_dir(),
        f"public demo evidence is missing: {paths.public_evidence}",
    )
    for path in sorted(paths.public_evidence.rglob("*")):
        require(
            not path.is_symlink(),
            f"public input must not be a symlink: {path}",
        )
        if not path.is_file():
            continue
        relative = path.relative_to(paths.root).as_posix()
        require(relative not in files, f"duplicate public input: {relative}")
        files[relative] = path
    return files


def read_release_inputs(files: dict[str, Path]) -> dict[str, bytes]:
    values: dict[str, bytes] = {}
    for relative, path in sorted(files.items()):
        try:
            values[relative] = path.read_bytes()
        except OSError as error:
            raise FinalizationError(
                f"cannot read public input: {relative}"
            ) from error
    return values


@contextmanager
def captured_release_inputs(
    paths: ReleasePaths,
) -> Iterator[ReleaseInputSnapshot]:
    """Capture a stable byte snapshot and make verifier reads use only it."""

    first_files = release_input_files(paths)
    first_bytes = read_release_inputs(first_files)
    second_files = release_input_files(paths)
    second_bytes = read_release_inputs(second_files)
    require(
        set(first_files) == set(second_files)
        and first_bytes == second_bytes,
        "public inputs changed while their snapshot was being captured",
    )

    with TemporaryDirectory(prefix="tb21-public-finalizer-") as temporary:
        snapshot_root = Path(temporary) / "release"
        for relative, data in sorted(first_bytes.items()):
            destination = snapshot_root / Path(relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        snapshot = ReleaseInputSnapshot(
            source_paths=paths,
            snapshot_paths=ReleasePaths.from_root(snapshot_root),
            source_bytes=first_bytes,
        )
        snapshot.assert_stable()
        try:
            yield snapshot
        finally:
            snapshot.assert_stable()


@contextmanager
def verifier_paths(paths: ReleasePaths) -> Iterator[None]:
    """Point the existing verifier at an isolated checkout for one operation."""

    replacements: dict[str, Any] = {
        "PROJECT_ROOT": paths.root,
        "PUBLIC_EVIDENCE": paths.public_evidence,
        "PUBLIC_CONTROL_SUMMARY": paths.control_summary,
        "CONTROL_REMEDIATION_ATTESTATION": paths.remediation_attestation,
        "DEMO_ATTESTATION": paths.demo_attestation,
        "RUNTIME_TASK_MANIFEST": paths.runtime_manifest,
        "RUNTIME_TASK_MANIFEST_CSV": paths.runtime_manifest_csv,
        "SITE_SUMMARY": paths.site_summary,
        "SITE_INDEX": paths.site_index,
        "UPSTREAM_LOCK": paths.upstream_lock,
        "REGISTRY_RESOLUTION": paths.registry_resolution,
        "README": paths.readme,
        "RESEARCH_REPORT": paths.research_report,
    }
    originals = {
        name: getattr(verifier, name)
        for name in replacements
    }
    try:
        for name, value in replacements.items():
            setattr(verifier, name, value)
        yield
    finally:
        for name, value in originals.items():
            setattr(verifier, name, value)


def finite_nonnegative_number(value: Any, label: str) -> int | float:
    require(
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
        and float(value) >= 0,
        f"{label} is not a finite non-negative number",
    )
    return value


def evidence_timestamp(value: Any, label: str):
    try:
        timestamp = verifier.iso_datetime(value, label)
    except verifier.ReleaseVerificationError as error:
        raise FinalizationError(str(error)) from error
    require(
        timestamp.tzinfo is not None
        and timestamp.utcoffset() is not None,
        f"{label} must include an offset",
    )
    return timestamp


def validate_control_results(
    controls: dict[str, Any],
    official_task_count: int,
) -> dict[str, dict[str, Any]]:
    require(
        set(controls) == set(CONTROL_ORDER),
        "control summary must contain exactly Oracle and Nop",
    )
    normalized: dict[str, dict[str, Any]] = {}
    for role in CONTROL_ORDER:
        source = controls[role]
        require(isinstance(source, dict), f"{role} control is not an object")
        terminal = source.get("terminal_trials")
        require(
            type(terminal) is int and terminal == official_task_count,
            f"{role} control does not contain {official_task_count} terminal trials",
        )
        statuses = (
            source.get("completed_scored"),
            source.get("completed_unscored"),
            source.get("errored"),
        )
        require(
            all(type(value) is int and value >= 0 for value in statuses)
            and sum(statuses) == terminal,
            f"{role} terminal status counts are inconsistent",
        )
        for field in (
            "reward_one",
            "reward_zero",
            "other_scored_rewards",
            "exceptions",
        ):
            value = source.get(field)
            require(
                type(value) is int and 0 <= value <= terminal,
                f"{role} {field} count is invalid",
            )
        require(
            source["reward_one"]
            + source["reward_zero"]
            + source["other_scored_rewards"]
            == source["completed_scored"],
            f"{role} scored reward counts do not equal completed_scored",
        )
        require(
            source["other_scored_rewards"] == 0,
            f"{role} control contains a non-binary scored reward",
        )
        kinds = source.get("exception_kinds")
        require(
            isinstance(kinds, dict)
            and all(
                isinstance(kind, str)
                and kind
                and type(count) is int
                and count > 0
                for kind, count in kinds.items()
            )
            and sum(kinds.values()) == source["exceptions"],
            f"{role} exception kinds are inconsistent",
        )
        require(
            source["exceptions"] == source["errored"],
            f"{role} exceptions do not equal errored trials",
        )
        duration = source.get("duration_seconds")
        require(isinstance(duration, dict), f"{role} duration is not an object")
        for field in ("total", "mean", "median"):
            finite_nonnegative_number(
                duration.get(field),
                f"{role} duration {field}",
            )
        evidence_timestamp(
            source.get("finished_at"),
            f"{role} finished_at",
        )
        for field in ("report_sha256", "evidence_manifest_sha256"):
            value = source.get(field)
            require(
                isinstance(value, str)
                and re.fullmatch(r"[0-9a-f]{64}", value) is not None,
                f"{role} {field} is not a SHA256 digest",
            )

        result = copy.deepcopy(source)
        result["exception_kinds"] = {
            kind: kinds[kind]
            for kind in sorted(kinds)
        }
        normalized[role] = result
    return normalized


def evidence_updated_date(
    controls: dict[str, dict[str, Any]],
    remediation_attestation: dict[str, Any],
) -> str:
    remediation_job = remediation_attestation.get("remediation_job")
    require(
        isinstance(remediation_job, dict),
        "remediation attestation has no remediation job",
    )
    timestamp_rows = [
        ("Oracle", controls["oracle"].get("finished_at")),
        ("Nop", controls["nop"].get("finished_at")),
        ("remediation", remediation_job.get("finished_at")),
    ]
    parsed = []
    for label, value in timestamp_rows:
        timestamp = evidence_timestamp(
            value,
            f"{label} finished_at",
        )
        parsed.append((timestamp, value))
    latest_timestamp, _ = max(parsed, key=lambda row: row[0])
    return latest_timestamp.date().isoformat()


def normalized_cost(value: Any) -> int | float:
    number = finite_nonnegative_number(value, "demo estimated cost")
    if isinstance(number, float):
        return round(number, 6)
    return number


def _build_final_facts_from_snapshot(
    paths: ReleasePaths,
) -> dict[str, Any]:
    """Build facts from the isolated bytes that the verifier also consumes."""

    controls_document = read_json_object(
        paths.control_summary,
        "control summary",
    )
    upstream = read_json_object(paths.upstream_lock, "upstream lock")
    remediation_attestation = read_json_object(
        paths.remediation_attestation,
        "remediation attestation",
    )

    try:
        with verifier_paths(paths):
            manifest = verifier.verify_evidence_bundle(paths.public_evidence)
            demo_facts = verifier.verified_demo_facts(manifest)
            demo_attestation = verifier.verified_demo_attestation(manifest)
            remediation_verified = verifier.verified_control_remediation()
    except (verifier.ReleaseVerificationError, KeyError, OSError) as error:
        raise FinalizationError(
            f"public evidence verification failed: {error}"
        ) from error

    require(
        controls_document.get("schema_version") == 1,
        "control summary schema must be integer 1",
    )
    require(
        controls_document.get("purpose")
        == "terminal system controls; not a model benchmark score",
        "control summary purpose is invalid",
    )
    terminal_bench = upstream.get("terminal_bench_2_1")
    harbor = upstream.get("harbor")
    require(
        isinstance(terminal_bench, dict) and isinstance(harbor, dict),
        "upstream lock is missing benchmark or Harbor facts",
    )
    task_count = terminal_bench.get("task_count")
    require(
        type(task_count) is int
        and task_count > 0
        and controls_document.get("official_task_count") == task_count,
        "control and upstream task counts differ",
    )
    raw_controls = controls_document.get("controls")
    require(isinstance(raw_controls, dict), "control summary has no controls")
    control_results = validate_control_results(raw_controls, task_count)

    require(
        set(remediation_verified) == set(REMEDIATION_FIELDS),
        "verifier remediation projection has unexpected fields",
    )
    remediation = {
        field: remediation_verified[field]
        for field in REMEDIATION_FIELDS
    }
    require(
        remediation["attestation_sha256"]
        == sha256_file(paths.remediation_attestation),
        "remediation projection is not bound to the attestation bytes",
    )

    source = manifest.get("source")
    result = manifest.get("result")
    require(
        isinstance(source, dict) and isinstance(result, dict),
        "public demo manifest has no source or result facts",
    )
    agent = source.get("agent")
    require(isinstance(agent, dict), "public demo manifest has no agent")
    model_info = agent.get("model_info")
    require(isinstance(model_info, dict), "public demo manifest has no model")
    for value, label in (
        (terminal_bench.get("harbor_dataset"), "locked dataset name"),
        (terminal_bench.get("harbor_dataset_ref"), "locked dataset ref"),
        (terminal_bench.get("commit"), "locked Terminal-Bench commit"),
        (harbor.get("release"), "locked Harbor release"),
        (harbor.get("commit"), "locked Harbor commit"),
        (agent.get("name"), "public demo agent name"),
        (agent.get("version"), "public demo agent version"),
        (model_info.get("provider"), "public demo model provider"),
        (model_info.get("name"), "public demo model name"),
    ):
        require(
            isinstance(value, str) and value,
            f"{label} is invalid",
        )
    for field in (
        "n_input_tokens",
        "n_cache_tokens",
        "n_output_tokens",
        "total_steps",
    ):
        require(
            type(result.get(field)) is int and result[field] >= 0,
            f"public demo manifest {field} is invalid",
        )
    finite_nonnegative_number(result.get("reward"), "demo reward")

    status_label = (
        f"Oracle 与 Nop 均已完成 {task_count} 个终态 Trial 并封存；"
        f"Oracle Reward=1/0 为 "
        f"{control_results['oracle']['reward_one']}/"
        f"{control_results['oracle']['reward_zero']}，"
        f"Nop Reward=0/1 为 "
        f"{control_results['nop']['reward_zero']}/"
        f"{control_results['nop']['reward_one']}；"
        f"修复性重跑定向 {remediation['targeted_cases']} 个首次异常，"
        f"解决 {remediation['resolved_cases']} 个、"
        f"仍未解决 {remediation['unresolved_cases']} 个，"
        f"Reward=1/0 为 {remediation['reward_one']}/"
        f"{remediation['reward_zero']}，"
        "且不替换首次控制汇总。"
    )
    final_facts = {
        "schema_version": "1.0",
        "updated_at": evidence_updated_date(
            control_results,
            remediation_attestation,
        ),
        "release_status": "final",
        "claim": FINAL_CLAIM,
        "dataset": {
            "name": terminal_bench.get("harbor_dataset"),
            "task_count": task_count,
            "reference": terminal_bench.get("harbor_dataset_ref"),
        },
        "runtime": {
            "harbor_version": harbor.get("release"),
            "harbor_commit": harbor.get("commit"),
            "terminal_bench_commit": terminal_bench.get("commit"),
        },
        "critical_demo": {
            "task": demo_facts["task"],
            "oracle_reward": demo_attestation["oracle_reward"],
            "nop_reward": demo_attestation["nop_reward"],
            "agent_reward": result.get("reward"),
            "agent": f"{agent['name'].title()} {agent['version']}",
            "model": (
                f"{model_info['provider']}/{model_info['name']}"
            ),
            "reasoning_effort": demo_facts["reasoning_effort"],
            "duration_seconds": demo_facts["duration_seconds"],
            "input_tokens": result["n_input_tokens"],
            "cached_input_tokens": result["n_cache_tokens"],
            "output_tokens": result["n_output_tokens"],
            "estimated_cost_usd": normalized_cost(result.get("cost_usd")),
            "trajectory_schema": demo_facts["trajectory_schema"],
            "trajectory_steps": demo_facts["trajectory_steps"],
            "public_trajectory_steps": demo_facts[
                "public_trajectory_steps"
            ],
        },
        "artifact_demo": copy.deepcopy(
            demo_attestation["artifact_demo"]
        ),
        "full_controls": {
            "status": "complete",
            "status_label": status_label,
            "oracle_expected_trials": task_count,
            "nop_expected_trials": task_count,
            "final_results": copy.deepcopy(control_results),
        },
        "remediation": remediation,
    }

    try:
        with verifier_paths(paths):
            verifier.verify_site_demo_fields(final_facts, manifest)
    except (verifier.ReleaseVerificationError, KeyError) as error:
        raise FinalizationError(
            f"derived site demo facts are inconsistent: {error}"
        ) from error
    return final_facts


def build_final_facts(paths: ReleasePaths) -> dict[str, Any]:
    """Build one canonical object from a stable, verifier-consumed snapshot."""

    with captured_release_inputs(paths) as snapshot:
        final_facts = _build_final_facts_from_snapshot(snapshot.paths)
        snapshot.assert_stable()
        return final_facts


def json_text(value: dict[str, Any]) -> str:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
        + "\n"
    )


def canonical_exception_kinds(value: Any) -> str:
    require(isinstance(value, dict), "exception kinds are not an object")
    return json.dumps(
        {kind: value[kind] for kind in sorted(value)},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def prose_number(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FinalizationError(f"cannot render non-numeric fact: {value!r}")
    if not math.isfinite(float(value)):
        raise FinalizationError(f"cannot render non-finite fact: {value!r}")
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def generated_prose_block(final_facts: dict[str, Any]) -> str:
    controls = final_facts["full_controls"]["final_results"]
    remediation = final_facts["remediation"]
    rows = []
    details = []
    labels = {"oracle": "Oracle", "nop": "Nop"}
    for role in CONTROL_ORDER:
        control = controls[role]
        rows.append(
            "| "
            + " | ".join(
                (
                    labels[role],
                    f"`{control['job_name']}`",
                    str(control["terminal_trials"]),
                    str(control["completed_scored"]),
                    str(control["completed_unscored"]),
                    str(control["errored"]),
                    str(control["reward_one"]),
                    str(control["reward_zero"]),
                    str(control["exceptions"]),
                )
            )
            + " |"
        )
        duration = control["duration_seconds"]
        details.extend(
            (
                (
                    f"- **{labels[role]} 异常分类：** "
                    f"`{canonical_exception_kinds(control['exception_kinds'])}`"
                ),
                (
                    f"- **{labels[role]} 时长：** 总计 "
                    f"{prose_number(duration['total'])} 秒，均值 "
                    f"{prose_number(duration['mean'])} 秒，中位数 "
                    f"{prose_number(duration['median'])} 秒。"
                ),
                (
                    f"- **{labels[role]} 封存：** finished_at "
                    f"`{control['finished_at']}`；report SHA256 "
                    f"`{control['report_sha256']}`；evidence manifest SHA256 "
                    f"`{control['evidence_manifest_sha256']}`。"
                ),
            )
        )

    return "\n".join(
        (
            GENERATED_START,
            "### 89 题系统控制已完成并封存",
            "",
            (
                "**结论：Oracle 与 Nop 均已覆盖全部 89 个官方任务并达到终态；"
                f"独立修复性重跑定向 {remediation['targeted_cases']} 个首次异常，"
                f"解决 {remediation['resolved_cases']} 个，"
                "但不覆盖、不改写首次控制结果。**"
            ),
            "",
            (
                "| 对照 | job_name | 终态 | completed_scored | "
                "completed_unscored | errored | Reward=1 | Reward=0 | "
                "exceptions |"
            ),
            "|---|---|---:|---:|---:|---:|---:|---:|---:|",
            *rows,
            "",
            *details,
            "",
            (
                f"- **修复性重跑：** job_name `{remediation['job_name']}`；"
                f"targeted={remediation['targeted_cases']}，"
                f"resolved={remediation['resolved_cases']}，"
                f"unresolved={remediation['unresolved_cases']}，"
                f"Reward=1 为 {remediation['reward_one']}，"
                f"Reward=0 为 {remediation['reward_zero']}，"
                f"exceptions={remediation['exceptions']}；attestation SHA256 "
                f"`{remediation['attestation_sha256']}`。"
            ),
            (
                "- **非替换政策：** 修复性重跑只解释首次异常；原始结果保留，"
                "不影响首次控制汇总，也不产生 benchmark score。"
            ),
            GENERATED_END,
        )
    )


def markdown_section_bounds(
    text: str,
    heading: str,
) -> tuple[int, int, int]:
    matches = list(
        re.finditer(
            rf"(?m)^## {re.escape(heading)}$",
            text,
        )
    )
    require(
        len(matches) == 1,
        f"document must contain exactly one '## {heading}' section",
    )
    heading_match = matches[0]
    following = re.search(
        r"(?m)^#{1,2}[ \t]+",
        text[heading_match.end() :],
    )
    section_end = (
        heading_match.end() + following.start()
        if following is not None
        else len(text)
    )
    return heading_match.start(), heading_match.end(), section_end


def generated_block_bounds(
    text: str,
    *,
    expected_heading: str,
    allow_absent: bool,
) -> tuple[int, int] | None:
    start_count = text.count(GENERATED_START)
    end_count = text.count(GENERATED_END)
    if start_count == 0 and end_count == 0:
        require(allow_absent, "document has no final-results markers")
        return None
    require(
        start_count == 1 and end_count == 1,
        "document has malformed or duplicate final-results markers",
    )
    start_lines = list(
        re.finditer(rf"(?m)^{re.escape(GENERATED_START)}$", text)
    )
    end_lines = list(
        re.finditer(rf"(?m)^{re.escape(GENERATED_END)}$", text)
    )
    require(
        len(start_lines) == 1 and len(end_lines) == 1,
        "final-results markers must each occupy one complete line",
    )
    start = start_lines[0].start()
    end = end_lines[0].end()
    require(
        start_lines[0].end() < end_lines[0].start(),
        "document final-results markers are reversed or overlapping",
    )
    _, section_start, section_end = markdown_section_bounds(
        text,
        expected_heading,
    )
    require(
        section_start < start
        and end <= section_end,
        (
            "final-results markers are outside the expected "
            f"'## {expected_heading}' section"
        ),
    )
    return start, end


def replace_existing_generated_block(
    text: str,
    block: str,
    *,
    expected_heading: str,
) -> str | None:
    bounds = generated_block_bounds(
        text,
        expected_heading=expected_heading,
        allow_absent=True,
    )
    if bounds is None:
        return None
    start, end = bounds
    prefix = text[:start]
    suffix = text[end:]
    updated = prefix + block + suffix
    require(
        updated[: len(prefix)] == prefix,
        "generated-block replacement changed the document prefix",
    )
    if suffix:
        require(
            updated[-len(suffix) :] == suffix,
            "generated-block replacement changed the document suffix",
        )
    generated_block_bounds(
        updated,
        expected_heading=expected_heading,
        allow_absent=False,
    )
    return updated


def update_readme(text: str, block: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    replaced = replace_existing_generated_block(
        text,
        block,
        expected_heading="当前结论",
    )
    if replaced is None:
        _, heading_end, _ = markdown_section_bounds(text, "当前结论")
        text = text[:heading_end] + f"\n\n{block}" + text[heading_end:]
    else:
        text = replaced

    text = text.replace(
        (
            "当前成果是“全量复现工程的可工作的第一检查点”，"
            "**不是已经完成的全量排行榜复现**。"
        ),
        (
            "当前成果已包含封存的 89 题 Oracle/Nop 系统控制；"
            "**仍不声称完成官方排行榜复现**。"
        ),
    )
    text = re.sub(
        r"(?m)^\| 89 题 Oracle 全量体检 \|.*$",
        (
            "| 89 题 Oracle/Nop 全量控制 | ✅ 已完成 | "
            "两组各 89 个终态 Trial 已封存；修复性重跑独立披露，不替换首次结果 |"
        ),
        text,
        count=1,
    )
    text = re.sub(
        (
            r"(?ms)^当前 Oracle 扩量检查点为 15/89："
            r".*?Job 仍在继续。\n"
        ),
        (
            "Oracle/Nop 首次控制结果与独立修复性重跑均已封存；"
            "修复结果只用于解释异常，不覆盖或改写首次结果。\n"
        ),
        text,
        count=1,
    )
    text = text if text.endswith("\n") else text + "\n"
    generated_block_bounds(
        text,
        expected_heading="当前结论",
        allow_absent=False,
    )
    return text


def update_research_report(text: str, block: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    replaced = replace_existing_generated_block(
        text,
        block,
        expected_heading="全量控制最终结果",
    )
    if replaced is None:
        section = re.compile(
            r"(?ms)^## FINAL_BASELINE\s*\n.*?(?=^## |\Z)"
        )
        require(
            section.search(text) is not None,
            "research report has no FINAL_BASELINE section or generated markers",
        )
        text = section.sub(
            f"## 全量控制最终结果\n\n{block}\n\n",
            text,
            count=1,
        )
    else:
        text = replaced

    text = re.sub(
        (
            r"(?m)^> 当前状态：核心 Demo 已完成；"
            r"89 题 Oracle/Nop 控制实验仍在运行。最终封存会替换\n"
            r"> `FINAL_BASELINE`，否则发布门禁不会放行。\n"
        ),
        (
            "> 当前状态：核心 Demo 与 89 题 Oracle/Nop 控制实验均已封存；"
            "修复性重跑独立披露，不替换首次结果。\n"
        ),
        text,
        count=1,
    )
    text = text if text.endswith("\n") else text + "\n"
    generated_block_bounds(
        text,
        expected_heading="全量控制最终结果",
        allow_absent=False,
    )
    return text


def update_html_fallbacks(
    html_text: str,
    final_facts: dict[str, Any],
) -> str:
    html_text = html_text.replace("\r\n", "\n").replace("\r", "\n")
    parser = verifier.SummaryBindingParser()
    try:
        parser.feed(html_text)
        parser.close()
    except verifier.ReleaseVerificationError as error:
        raise FinalizationError(f"site HTML bindings are invalid: {error}") from error
    require(parser.bindings, "site HTML has no summary bindings")

    replacements = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal replacements
        body = match.group("body")
        require(
            "<" not in body,
            (
                "summary-bound HTML fallback must contain only text: "
                f"{match.group('path')}"
            ),
        )
        path = match.group("path")
        attribute = match.group("attribute").lower()
        try:
            value = verifier.get_nested_value(final_facts, path)
            expected = verifier.expected_fallback_text(attribute, value)
        except verifier.ReleaseVerificationError as error:
            raise FinalizationError(
                f"cannot render site fallback for {path}: {error}"
            ) from error
        replacements += 1
        return (
            match.group("open")
            + html.escape(expected, quote=False)
            + match.group("close")
        )

    updated = BOUND_ELEMENT.sub(replace, html_text)
    require(
        replacements == len(parser.bindings),
        (
            "site HTML fallback updater did not cover every binding: "
            f"{replacements} != {len(parser.bindings)}"
        ),
    )
    updated = updated.replace(
        "实际批量运行中，依赖冷启动可能占满 Verifier 的官方时限。",
        "首轮全量控制中，依赖冷启动曾占满 Verifier 的官方时限。",
    )
    try:
        verifier.verify_site_fallbacks(
            final_facts,
            release=True,
            html_text=updated,
        )
    except verifier.ReleaseVerificationError as error:
        raise FinalizationError(
            f"generated site fallbacks are inconsistent: {error}"
        ) from error
    return updated if updated.endswith("\n") else updated + "\n"


def release_placeholder_values() -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            placeholder
            for placeholders in verifier.RELEASE_PLACEHOLDERS.values()
            for placeholder in placeholders
        )
    )


def require_no_release_placeholders(
    outputs: dict[Path, str],
    paths: ReleasePaths,
) -> None:
    for path in (paths.readme, paths.research_report, paths.site_index):
        text = outputs[path]
        for placeholder in release_placeholder_values():
            require(
                placeholder not in text,
                (
                    "release placeholder remains in "
                    f"{path.relative_to(paths.root).as_posix()}: "
                    f"{placeholder}"
                ),
            )


def expected_outputs(
    paths: ReleasePaths,
    final_facts: dict[str, Any],
) -> dict[Path, str]:
    try:
        html_text = paths.site_index.read_text(encoding="utf-8")
        readme_text = paths.readme.read_text(encoding="utf-8")
        report_text = paths.research_report.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise FinalizationError(f"cannot read release document: {error}") from error

    block = generated_prose_block(final_facts)
    outputs = {
        paths.site_summary: json_text(final_facts),
        paths.site_index: update_html_fallbacks(html_text, final_facts),
        paths.readme: update_readme(readme_text, block),
        paths.research_report: update_research_report(report_text, block),
    }
    require_no_release_placeholders(outputs, paths)
    return outputs


def stale_outputs(outputs: dict[Path, str]) -> list[Path]:
    stale = []
    for path, expected in outputs.items():
        try:
            actual = path.read_bytes()
        except OSError:
            stale.append(path)
            continue
        if actual != expected.encode("utf-8"):
            stale.append(path)
    return stale


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.tmp")
    temporary.write_text(
        text,
        encoding="utf-8",
        newline="\n",
    )
    temporary.replace(path)


def finalize_release(
    paths: ReleasePaths,
    *,
    check: bool,
) -> tuple[dict[str, Any], list[Path]]:
    with captured_release_inputs(paths) as snapshot:
        final_facts = _build_final_facts_from_snapshot(snapshot.paths)
        snapshot.assert_stable()
        outputs = expected_outputs(paths, final_facts)
        snapshot.assert_stable()
        stale = stale_outputs(outputs)
        snapshot.assert_stable()
        if not check:
            for path in stale:
                snapshot.assert_stable()
                write_text_atomic(path, outputs[path])
            snapshot.assert_stable()
        return final_facts, stale


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=PROJECT_ROOT,
        help="Release checkout root; facts still come only from sealed inputs.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "Fail if any generated release output is stale; "
            "write no release output."
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    paths = ReleasePaths.from_root(args.root)
    try:
        final_facts, stale = finalize_release(paths, check=args.check)
    except (
        FinalizationError,
        verifier.ReleaseVerificationError,
        KeyError,
        TypeError,
        OSError,
    ) as error:
        print(f"public release finalization failed: {error}", file=sys.stderr)
        return 1

    if args.check and stale:
        for path in stale:
            try:
                relative = path.relative_to(paths.root).as_posix()
            except ValueError:
                relative = str(path)
            print(f"stale generated release output: {relative}", file=sys.stderr)
        return 1

    action = "checked" if args.check else "finalized"
    print(
        "public release "
        f"{action}: updated_at={final_facts['updated_at']}, "
        f"controls={final_facts['full_controls']['status']}, "
        f"changed={0 if args.check else len(stale)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
