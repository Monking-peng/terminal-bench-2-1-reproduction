from __future__ import annotations

import csv
from pathlib import Path


SOURCE = Path("/app/data/train.csv")
OUTPUT = Path("/app/data/train.txt")


with SOURCE.open(encoding="utf-8", newline="") as source, OUTPUT.open(
    "w", encoding="utf-8"
) as output:
    for row in csv.DictReader(source):
        text = row["text"].replace("\n", " ").strip()
        output.write(f"__label__{row['label']} {text}\n")
