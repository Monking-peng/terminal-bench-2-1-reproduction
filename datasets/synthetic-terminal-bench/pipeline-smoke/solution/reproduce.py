#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path


SOURCE = Path("/app/input/source.txt")
OUTPUT = Path("/app/submission/result.json")


def main() -> None:
    raw = SOURCE.read_bytes()
    text = raw.decode("utf-8")
    words = re.findall(r"[a-z0-9]+", text.lower())
    result = {
        "line_count": len(text.splitlines()),
        "word_count": len(words),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "sorted_unique_words": sorted(set(words)),
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
