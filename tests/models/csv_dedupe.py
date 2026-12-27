"""A model of the `csv-dedupe` example task: what the answer is, worked out apart from every solution and grader.

`inputs` makes up an input from a seeded generator. `is_the_models` says whether what a solution left in the
folder standing in for /app is the model's answer for that input.
"""

from __future__ import annotations

import random
from pathlib import Path

ANSWER_FILE = "deduped.csv"


def contacts_model(contacts: str) -> list[str]:
    header, *rows = contacts.splitlines()
    first: dict[str, str] = {}
    for row in rows:
        first.setdefault(row.split(",")[1].strip().lower(), row)
    return [header, *first.values()]


def inputs(rng: random.Random) -> dict[str, str]:
    def address() -> str:
        name = rng.choice(["ana", "ben", "cy", "dee"])
        written = rng.choice([name, name.upper(), name.capitalize()]) + "@example.test"
        return rng.choice(["", " "]) + written + rng.choice(["", " ", "  "])

    rows = [f"{number},{address()},Name {number}" for number in range(1, rng.randint(3, 12))]
    return {"contacts.csv": "\n".join(["id,email,name", *rows]) + "\n"}


def is_the_models(app: Path, given: dict[str, str]) -> bool:
    written = app / ANSWER_FILE
    return written.is_file() and written.read_text().splitlines() == contacts_model(given["contacts.csv"])
