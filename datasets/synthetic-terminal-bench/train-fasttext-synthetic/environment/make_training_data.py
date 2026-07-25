from __future__ import annotations

import csv
import random
import sys
from pathlib import Path


POSITIVE = [
    "amazing",
    "delightful",
    "excellent",
    "fantastic",
    "friendly",
    "fresh",
    "pleasant",
    "satisfying",
    "wonderful",
]
NEGATIVE = [
    "awful",
    "disappointing",
    "frustrating",
    "horrible",
    "poor",
    "rude",
    "stale",
    "terrible",
    "unpleasant",
]
NOUNS = [
    "meal",
    "service",
    "visit",
    "experience",
    "room",
    "delivery",
    "product",
    "support",
]
NEUTRAL = [
    "during the evening",
    "on my recent visit",
    "for our small group",
    "after a short wait",
    "at the downtown location",
    "when I tried it",
]
INTENSIFIERS = ["very", "really", "surprisingly", "consistently", "remarkably"]
TEMPLATES = [
    "the {noun} was {tone} {neutral}",
    "I found the {noun} {intensifier} {tone}",
    "a {tone} {noun} {neutral}",
    "overall the {noun} felt {tone}",
    "the {noun} was {tone} and the staff handled everything",
]


def make_rows(seed: int, count_per_label: int) -> list[tuple[int, str]]:
    rng = random.Random(seed)
    rows: list[tuple[int, str]] = []
    for label, tones in ((1, POSITIVE), (0, NEGATIVE)):
        for _ in range(count_per_label):
            text = rng.choice(TEMPLATES).format(
                noun=rng.choice(NOUNS),
                tone=rng.choice(tones),
                neutral=rng.choice(NEUTRAL),
                intensifier=rng.choice(INTENSIFIERS),
            )
            rows.append((label, text))
    rng.shuffle(rows)
    return rows


def main() -> None:
    destination = Path(sys.argv[1])
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["label", "text"])
        writer.writerows(make_rows(seed=20260724, count_per_label=500))


if __name__ == "__main__":
    main()
