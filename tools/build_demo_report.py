#!/usr/bin/env python3
"""Build auditable JSON and Markdown summaries from Harbor demo job artifacts.

The script intentionally uses only the Python standard library. It discovers
trial-level ``result.json`` files instead of depending on fixed trial IDs, and
it tolerates missing optional Harbor fields so partial or failed trials can
still be summarized.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUNS_DIR = PROJECT_ROOT / "runs" / "demo"
DEFAULT_JSON_OUT = PROJECT_ROOT / "reports" / "generated" / "demo-summary.json"
DEFAULT_MARKDOWN_OUT = (
    PROJECT_ROOT / "reports" / "generated" / "demo-summary.md"
)


def read_json_value(path: Path) -> Any:
    """Read JSON, returning None for missing or invalid data."""

    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def read_json(path: Path) -> dict[str, Any] | None:
    """Read a JSON object, returning None for non-object data."""

    value = read_json_value(path)
    return value if isinstance(value, dict) else None


def deep_get(value: Any, *keys: str) -> Any:
    """Safely descend through dictionaries."""

    current = value
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def as_number(value: Any) -> int | float | None:
    """Return a finite JSON number without accepting booleans."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def first_number(values: Iterable[Any]) -> int | float | None:
    for value in values:
        number = as_number(value)
        if number is not None:
            return number
    return None


def parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def duration_seconds(started_at: Any, finished_at: Any) -> float | None:
    start = parse_timestamp(started_at)
    finish = parse_timestamp(finished_at)
    if start is None or finish is None:
        return None
    if (start.tzinfo is None) != (finish.tzinfo is None):
        return None
    duration = (finish - start).total_seconds()
    if duration < 0:
        return None
    return round(duration, 6)


def relative_path(path: Path, root: Path = PROJECT_ROOT) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.resolve().as_posix()


def sha256_file(path: Path) -> str | None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def reward_from(result: dict[str, Any], trial_dir: Path) -> int | float | None:
    rewards = deep_get(result, "verifier_result", "rewards")
    if isinstance(rewards, dict):
        reward = as_number(rewards.get("reward"))
        if reward is not None:
            return reward
        reward = first_number(rewards.values())
        if reward is not None:
            return reward

    reward_path = trial_dir / "verifier" / "reward.txt"
    try:
        reward_text = reward_path.read_text(encoding="utf-8").strip()
        reward = float(reward_text)
        if math.isfinite(reward):
            return reward
    except (OSError, UnicodeDecodeError, ValueError):
        pass
    return None


def phase_durations(result: dict[str, Any]) -> dict[str, float | None]:
    phase_names = (
        "environment_setup",
        "agent_setup",
        "agent_execution",
        "verifier",
    )
    phases: dict[str, float | None] = {}
    for phase_name in phase_names:
        phase = result.get(phase_name)
        if isinstance(phase, dict):
            phases[f"{phase_name}_seconds"] = duration_seconds(
                phase.get("started_at"), phase.get("finished_at")
            )
        else:
            phases[f"{phase_name}_seconds"] = None
    return phases


def evidence_paths(trial_dir: Path) -> dict[str, str]:
    candidates = {
        "trial_result": trial_dir / "result.json",
        "trial_config": trial_dir / "config.json",
        "trial_lock": trial_dir / "lock.json",
        "job_result": trial_dir.parent / "result.json",
        "job_config": trial_dir.parent / "config.json",
        "job_lock": trial_dir.parent / "lock.json",
        "trajectory": trial_dir / "agent" / "trajectory.json",
        "agent_log_codex": trial_dir / "agent" / "codex.txt",
        "agent_log_oracle": trial_dir / "agent" / "oracle.txt",
        "verifier_stdout": trial_dir / "verifier" / "test-stdout.txt",
        "verifier_reward": trial_dir / "verifier" / "reward.txt",
        "verifier_ctrf": trial_dir / "verifier" / "ctrf.json",
        "artifact_manifest": trial_dir / "artifacts" / "manifest.json",
    }
    return {
        name: relative_path(path)
        for name, path in candidates.items()
        if path.is_file()
    }


def summarize_trial(result_path: Path) -> dict[str, Any] | None:
    result = read_json(result_path)
    if result is None or not isinstance(result.get("trial_name"), str):
        return None

    trial_dir = result_path.parent
    job_dir = trial_dir.parent
    job_result = read_json(job_dir / "result.json") or {}

    config_agent = deep_get(result, "config", "agent")
    if not isinstance(config_agent, dict):
        config_agent = {}
    agent_info = result.get("agent_info")
    if not isinstance(agent_info, dict):
        agent_info = {}
    agent_result = result.get("agent_result")
    if not isinstance(agent_result, dict):
        agent_result = {}
    job_stats = job_result.get("stats")
    if not isinstance(job_stats, dict):
        job_stats = {}

    single_trial_job = job_result.get("n_total_trials") == 1

    def metric(name: str) -> int | float | None:
        trial_value = as_number(agent_result.get(name))
        if trial_value is not None:
            return trial_value
        if single_trial_job:
            return as_number(job_stats.get(name))
        return None

    input_tokens = metric("n_input_tokens")
    cache_tokens = metric("n_cache_tokens")
    output_tokens = metric("n_output_tokens")
    cost_usd = metric("cost_usd")
    uncached_input_tokens: int | float | None = None
    if input_tokens is not None and cache_tokens is not None:
        uncached_input_tokens = max(0, input_tokens - cache_tokens)

    model_info = agent_info.get("model_info")
    if not isinstance(model_info, dict):
        model_info = {}
    model_name = config_agent.get("model_name")
    if not isinstance(model_name, str) or not model_name:
        provider = model_info.get("provider")
        bare_name = model_info.get("name")
        if isinstance(provider, str) and isinstance(bare_name, str):
            model_name = f"{provider}/{bare_name}"
        elif isinstance(bare_name, str):
            model_name = bare_name
        else:
            model_name = None

    agent_kwargs = config_agent.get("kwargs")
    if not isinstance(agent_kwargs, dict):
        agent_kwargs = {}
    agent_name = agent_info.get("name") or config_agent.get("name") or "unknown"
    agent_version = agent_info.get("version") or agent_kwargs.get("version")

    trajectory_path = trial_dir / "agent" / "trajectory.json"
    trajectory = read_json(trajectory_path) or {}
    trajectory_steps = trajectory.get("steps")
    trajectory_step_count = (
        len(trajectory_steps) if isinstance(trajectory_steps, list) else None
    )

    ctrf = read_json(trial_dir / "verifier" / "ctrf.json") or {}
    ctrf_summary = deep_get(ctrf, "results", "summary")
    if not isinstance(ctrf_summary, dict):
        ctrf_summary = {}

    artifact_manifest = read_json_value(
        trial_dir / "artifacts" / "manifest.json"
    )
    if not isinstance(artifact_manifest, list):
        artifact_manifest = []
    artifact_items = [
        item
        for item in artifact_manifest
        if isinstance(item, dict)
    ]
    artifact_files = sorted(
        relative_path(path)
        for path in (trial_dir / "artifacts").rglob("*")
        if path.is_file() and path.name != "manifest.json"
    ) if (trial_dir / "artifacts").is_dir() else []
    artifact_file_details = []
    for artifact_path_text in artifact_files:
        artifact_path = PROJECT_ROOT / artifact_path_text
        try:
            size_bytes = artifact_path.stat().st_size
        except OSError:
            size_bytes = None
        artifact_file_details.append(
            {
                "path": artifact_path_text,
                "size_bytes": size_bytes,
                "sha256": sha256_file(artifact_path),
            }
        )

    exception = result.get("exception_info")
    finished_at = result.get("finished_at")
    if exception:
        status = "errored"
    elif finished_at:
        status = "completed"
    else:
        status = "incomplete"

    total_duration = duration_seconds(result.get("started_at"), finished_at)
    task_id = result.get("task_id")
    if not isinstance(task_id, dict):
        task_id = {}

    return {
        "job_name": job_dir.name,
        "trial_name": result.get("trial_name"),
        "trial_id": result.get("id"),
        "status": status,
        "task": {
            "name": result.get("task_name"),
            "source": result.get("source"),
            "path": task_id.get("path"),
            "checksum": result.get("task_checksum"),
        },
        "agent": {
            "name": agent_name,
            "version": agent_version,
            "model_name": model_name,
            "reasoning_effort": agent_kwargs.get("reasoning_effort"),
        },
        "score": {
            "reward": reward_from(result, trial_dir),
        },
        "usage": {
            "input_tokens": input_tokens,
            "cached_input_tokens": cache_tokens,
            "uncached_input_tokens": uncached_input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
        },
        "timing": {
            "started_at": result.get("started_at"),
            "finished_at": finished_at,
            "total_seconds": total_duration,
            **phase_durations(result),
        },
        "trajectory": {
            "schema_version": trajectory.get("schema_version"),
            "step_count": trajectory_step_count,
        },
        "verifier": {
            "tool": deep_get(ctrf, "results", "tool", "name"),
            "tests": as_number(ctrf_summary.get("tests")),
            "passed": as_number(ctrf_summary.get("passed")),
            "failed": as_number(ctrf_summary.get("failed")),
            "skipped": as_number(ctrf_summary.get("skipped")),
        },
        "artifacts": {
            "manifest_entries": artifact_items,
            "collected_files": artifact_files,
            "collected_file_details": artifact_file_details,
        },
        "exception_info": exception,
        "evidence": evidence_paths(trial_dir),
    }


def discover_trials(runs_dir: Path) -> list[dict[str, Any]]:
    if not runs_dir.is_dir():
        return []
    trials: list[dict[str, Any]] = []
    for result_path in sorted(runs_dir.rglob("result.json")):
        trial = summarize_trial(result_path)
        if trial is not None:
            trials.append(trial)
    return trials


def sum_numbers(values: Iterable[Any]) -> int | float | None:
    numbers = [number for value in values if (number := as_number(value)) is not None]
    return sum(numbers) if numbers else None


def build_report(runs_dir: Path) -> dict[str, Any]:
    trials = discover_trials(runs_dir)
    rewards = [
        reward
        for trial in trials
        if (reward := as_number(deep_get(trial, "score", "reward"))) is not None
    ]
    completed = sum(1 for trial in trials if trial["status"] == "completed")
    errored = sum(1 for trial in trials if trial["status"] == "errored")

    upstream_lock = read_json(PROJECT_ROOT / "upstream.lock.json")
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_dir": relative_path(runs_dir),
        "scope": {
            "description": "Local Terminal-Bench 2.1 core demo evidence",
            "is_full_benchmark_reproduction": False,
            "note": (
                "Only discovered local demo trials are summarized. "
                "This is not the 89-task, 5-attempt leaderboard run."
            ),
        },
        "upstream_lock": upstream_lock,
        "summary": {
            "trial_count": len(trials),
            "completed_trials": completed,
            "errored_trials": errored,
            "scored_trials": len(rewards),
            "mixed_demo_descriptive_mean_reward": round(
                sum(rewards) / len(rewards),
                6,
            )
            if rewards
            else None,
            "mixed_demo_mean_is_benchmark_score": False,
            "total_input_tokens": sum_numbers(
                deep_get(trial, "usage", "input_tokens") for trial in trials
            ),
            "total_cached_input_tokens": sum_numbers(
                deep_get(trial, "usage", "cached_input_tokens")
                for trial in trials
            ),
            "total_output_tokens": sum_numbers(
                deep_get(trial, "usage", "output_tokens") for trial in trials
            ),
            "total_cost_usd": sum_numbers(
                deep_get(trial, "usage", "cost_usd") for trial in trials
            ),
        },
        "trials": trials,
    }


def markdown_escape(value: Any) -> str:
    if value is None:
        return "—"
    return str(value).replace("|", r"\|").replace("\n", " ")


def format_reward(value: Any) -> str:
    number = as_number(value)
    if number is None:
        return "—"
    return f"{number:g}"


def format_seconds(value: Any) -> str:
    number = as_number(value)
    if number is None:
        return "—"
    minutes, seconds = divmod(float(number), 60)
    if minutes >= 1:
        return f"{int(minutes)}m {seconds:.1f}s"
    return f"{seconds:.1f}s"


def format_tokens(trial: dict[str, Any]) -> str:
    input_tokens = as_number(deep_get(trial, "usage", "input_tokens"))
    cache_tokens = as_number(deep_get(trial, "usage", "cached_input_tokens"))
    output_tokens = as_number(deep_get(trial, "usage", "output_tokens"))
    if input_tokens is None and cache_tokens is None and output_tokens is None:
        return "—"

    def one(value: int | float | None) -> str:
        return f"{value:,.0f}" if value is not None else "—"

    return f"{one(input_tokens)} in / {one(cache_tokens)} cache / {one(output_tokens)} out"


def format_cost(value: Any) -> str:
    number = as_number(value)
    if number is None:
        return "—"
    return f"${float(number):.6f}"


def render_markdown(report: dict[str, Any]) -> str:
    trials = report.get("trials")
    if not isinstance(trials, list):
        trials = []

    lines = [
        "# Terminal-Bench 2.1 核心 Demo 自动摘要",
        "",
        f"- 生成时间（UTC）：`{markdown_escape(report.get('generated_at'))}`",
        f"- 数据来源：`{markdown_escape(report.get('source_dir'))}`",
        f"- 自动发现 Trial：`{len(trials)}`",
        "- 范围声明：这是本地核心链路证据，不是 89 题 × 5 次的排行榜全量复现。",
        "",
        "## 结果",
        "",
        "| Job | Trial | Agent | Model / effort | Reward | 总时长 | Tokens | 估算成本 | ATIF |",
        "|---|---|---|---|---:|---:|---|---:|---|",
    ]

    for trial in trials:
        agent = trial.get("agent") if isinstance(trial.get("agent"), dict) else {}
        trajectory = (
            trial.get("trajectory")
            if isinstance(trial.get("trajectory"), dict)
            else {}
        )
        model = agent.get("model_name") or "—"
        effort = agent.get("reasoning_effort")
        if effort:
            model = f"{model} / {effort}"
        atif_schema = trajectory.get("schema_version") or "—"
        atif_steps = trajectory.get("step_count")
        atif = (
            f"{atif_schema}, {atif_steps} steps"
            if atif_steps is not None
            else str(atif_schema)
        )
        lines.append(
            "| "
            + " | ".join(
                [
                    markdown_escape(trial.get("job_name")),
                    markdown_escape(trial.get("trial_name")),
                    markdown_escape(
                        f"{agent.get('name', 'unknown')} {agent.get('version') or ''}".strip()
                    ),
                    markdown_escape(model),
                    format_reward(deep_get(trial, "score", "reward")),
                    format_seconds(deep_get(trial, "timing", "total_seconds")),
                    format_tokens(trial),
                    format_cost(deep_get(trial, "usage", "cost_usd")),
                    markdown_escape(atif),
                ]
            )
            + " |"
        )

    if not trials:
        lines.append("| — | — | — | — | — | — | — | — | — |")

    lines.extend(["", "## 可审计证据", ""])
    for trial in trials:
        lines.append(
            f"### `{markdown_escape(trial.get('trial_name'))}`"
        )
        lines.append("")
        evidence = trial.get("evidence")
        if isinstance(evidence, dict) and evidence:
            for name, path in sorted(evidence.items()):
                lines.append(f"- `{name}`：[`{path}`](../../{path})")
        else:
            lines.append("- 未发现可列出的证据文件。")
        verifier = (
            trial.get("verifier")
            if isinstance(trial.get("verifier"), dict)
            else {}
        )
        if verifier.get("tests") is not None:
            lines.append(
                "- Verifier tests："
                f"{verifier.get('passed', 0)}/{verifier.get('tests')} passed，"
                f"{verifier.get('failed', 0)} failed，"
                f"{verifier.get('skipped', 0)} skipped。"
            )
        artifacts = (
            trial.get("artifacts")
            if isinstance(trial.get("artifacts"), dict)
            else {}
        )
        collected_files = artifacts.get("collected_files")
        if isinstance(collected_files, list) and collected_files:
            details = artifacts.get("collected_file_details")
            if isinstance(details, list) and details:
                for detail in details:
                    if not isinstance(detail, dict):
                        continue
                    lines.append(
                        "- Collected artifact："
                        f"`{detail.get('path')}`；"
                        f"{detail.get('size_bytes')} bytes；"
                        f"SHA256 `{detail.get('sha256')}`。"
                    )
            else:
                lines.append(
                    "- Collected artifacts："
                    + "、".join(f"`{path}`" for path in collected_files)
                )
        lines.append("")

    lines.extend(
        [
            "## 解读边界",
            "",
            "- Oracle=1 证明官方解答与评分器在该环境中能闭环；Nop=0 证明评分器不会无条件放行；真实 Agent=1 证明“模型推理—终端操作—延迟注入测试—评分—轨迹落盘”的核心链路已打通。",
            "- 单题单次通过不能外推为全基准成绩，也不能与官方 445 Trials 的 Codex 排行榜结果直接比较。",
            "- `cost_usd` 是 Agent 适配器写入结果的估算字段，不等同于账单结算金额。",
            "",
            "_本文件由 `tools/build_demo_report.py` 生成，请勿手工维护数值。_",
            "",
        ]
    )
    return "\n".join(lines)


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(f"{path.suffix}.tmp")
    temporary_path.write_text(content, encoding="utf-8", newline="\n")
    temporary_path.replace(path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Summarize Harbor Terminal-Bench demo artifacts."
    )
    parser.add_argument(
        "--runs-dir",
        type=Path,
        default=DEFAULT_RUNS_DIR,
        help=f"Demo jobs directory (default: {DEFAULT_RUNS_DIR})",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=DEFAULT_JSON_OUT,
        help=f"JSON output path (default: {DEFAULT_JSON_OUT})",
    )
    parser.add_argument(
        "--markdown-out",
        type=Path,
        default=DEFAULT_MARKDOWN_OUT,
        help=f"Markdown output path (default: {DEFAULT_MARKDOWN_OUT})",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    report = build_report(args.runs_dir.resolve())
    write_text(
        args.json_out.resolve(),
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
    )
    write_text(args.markdown_out.resolve(), render_markdown(report))
    print(
        f"Summarized {report['summary']['trial_count']} trial(s): "
        f"{args.json_out.resolve()} and {args.markdown_out.resolve()}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
