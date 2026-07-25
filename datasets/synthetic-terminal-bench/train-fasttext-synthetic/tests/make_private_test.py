from __future__ import annotations

import hashlib
import os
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
    "during the weekend",
    "on another visit",
    "for a family order",
    "after checking in",
    "at a nearby location",
    "when we tested it",
]
INTENSIFIERS = ["extremely", "genuinely", "noticeably", "consistently", "quite"]
TEMPLATES = [
    "the {noun} remained {tone} {neutral}",
    "we considered the {noun} {intensifier} {tone}",
    "this was a {tone} {noun} {neutral}",
    "in summary the {noun} seemed {tone}",
    "the {noun} was {tone} from beginning to end",
]


def numeric_seed(secret: str) -> int:
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def main() -> None:
    secret = os.environ.get("LAB_PRIVATE_SEED")
    if not secret:
        raise SystemExit("LAB_PRIVATE_SEED was not provided to the verifier")

    rng = random.Random(numeric_seed(secret))
    rows: list[tuple[int, str]] = []
    for label, tones in ((1, POSITIVE), (0, NEGATIVE)):
        for _ in range(250):
            text = rng.choice(TEMPLATES).format(
                noun=rng.choice(NOUNS),
                tone=rng.choice(tones),
                neutral=rng.choice(NEUTRAL),
                intensifier=rng.choice(INTENSIFIERS),
            )
            rows.append((label, text))
    rng.shuffle(rows)

    destination = Path(sys.argv[1])
    destination.write_text(
        "".join(f"__label__{label} {text}\n" for label, text in rows),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
