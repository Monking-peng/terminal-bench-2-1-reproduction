from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


MODEL = Path("/app/model.bin")
PRIVATE_TEST = Path("/tests/private_test.txt")
MAX_MODEL_SIZE = 2 * 1024 * 1024
ACCURACY_THRESHOLD = 0.90
METRICS = Path("/logs/verifier/metrics.json")


def main() -> None:
    failures: list[str] = []
    accuracy: float | None = None
    model_size = MODEL.stat().st_size if MODEL.is_file() else None

    if not MODEL.is_file():
        failures.append("missing /app/model.bin")
    elif model_size is not None and model_size >= MAX_MODEL_SIZE:
        failures.append(
            f"model size {model_size} is not below {MAX_MODEL_SIZE} bytes"
        )

    if MODEL.is_file():
        result = subprocess.run(
            ["fasttext", "test", str(MODEL), str(PRIVATE_TEST)],
            text=True,
            capture_output=True,
            timeout=120,
            check=False,
        )
        if result.returncode != 0:
            failures.append(
                "fasttext test failed: " + (result.stderr or result.stdout)[:500]
            )
        else:
            for line in result.stdout.splitlines():
                if line.startswith("P@1"):
                    parts = line.split("\t")
                    if len(parts) >= 2:
                        accuracy = float(parts[1])
                        break
            if accuracy is None:
                failures.append("could not parse P@1 from fasttext output")
            elif accuracy < ACCURACY_THRESHOLD:
                failures.append(
                    f"accuracy {accuracy:.4f} is below {ACCURACY_THRESHOLD:.2f}"
                )

    METRICS.parent.mkdir(parents=True, exist_ok=True)
    METRICS.write_text(
        json.dumps(
            {
                "passed": not failures,
                "accuracy": accuracy,
                "model_size_bytes": model_size,
                "accuracy_threshold": ACCURACY_THRESHOLD,
                "max_model_size_bytes": MAX_MODEL_SIZE,
                "private_seed_sha256": __import__("hashlib")
                .sha256(os.environ["LAB_PRIVATE_SEED"].encode("utf-8"))
                .hexdigest(),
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
