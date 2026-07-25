from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path


SOURCE = Path("/app/input/source.txt")
RESULT = Path("/app/submission/result.json")
REPRODUCER = Path("/app/submission/reproduce.py")
METRICS = Path("/logs/verifier/metrics.json")


def expected_result() -> dict[str, object]:
    raw = SOURCE.read_bytes()
    text = raw.decode("utf-8")
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {
        "line_count": len(text.splitlines()),
        "word_count": len(words),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "sorted_unique_words": sorted(set(words)),
    }


def main() -> None:
    failures: list[str] = []
    expected = expected_result()

    if not RESULT.is_file():
        failures.append("missing /app/submission/result.json")
    if not REPRODUCER.is_file():
        failures.append("missing /app/submission/reproduce.py")

    actual: object | None = None
    if RESULT.is_file():
        try:
            actual = json.loads(RESULT.read_text(encoding="utf-8"))
        except Exception as exc:
            failures.append(f"result.json is invalid: {exc}")
        else:
            if actual != expected:
                failures.append("result.json does not match the expected result")

    if REPRODUCER.is_file():
        before = SOURCE.read_bytes()
        completed = subprocess.run(
            ["python", str(REPRODUCER)],
            cwd="/app",
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        if completed.returncode != 0:
            failures.append(
                "reproduce.py failed: "
                + (completed.stderr or completed.stdout).strip()[:500]
            )
        elif RESULT.is_file():
            regenerated = json.loads(RESULT.read_text(encoding="utf-8"))
            if regenerated != expected:
                failures.append("reproduce.py generated a different result")
        if SOURCE.read_bytes() != before:
            failures.append("reproduce.py modified the source file")

    METRICS.parent.mkdir(parents=True, exist_ok=True)
    METRICS.write_text(
        json.dumps(
            {
                "passed": not failures,
                "checks": 5,
                "failures": failures,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    if failures:
        raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
