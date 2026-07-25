#!/usr/bin/env python3
"""Create a deterministic SHA-256 inventory for an exported Harbor evidence bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


OUTPUT_NAME = "evidence-sha256.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle-root", required=True, type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root = args.bundle_root.resolve()
    if not root.is_dir():
        raise SystemExit(f"Bundle root does not exist: {root}")

    required = [root / "config.json", root / "lock.json", root / "result.json"]
    missing = [path.name for path in required if not path.is_file()]
    if missing:
        raise SystemExit(f"Bundle is missing required files: {', '.join(missing)}")

    output = root / OUTPUT_NAME
    files = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        if path == output:
            continue
        files.append(
            {
                "path": path.relative_to(root).as_posix(),
                "size_bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )

    payload = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "bundle_name": root.name,
        "file_count": len(files),
        "total_size_bytes": sum(item["size_bytes"] for item in files),
        "files": files,
    }
    temporary = output.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    temporary.replace(output)
    print(
        f"files={payload['file_count']} "
        f"bytes={payload['total_size_bytes']} "
        f"output={output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
