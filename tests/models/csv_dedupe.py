"""A model of the `csv-dedupe` example task: what the answer is, worked out apart from every solution and grader.

`inputs` makes up an input from a seeded generator. `is_the_models` says whether what a solution left in the
folder standing in for /app is the model's answer for that input.
"""

from __future__ import annotations

import random
from pathlib import Path

ANSWER_FILE = "deduped.csv"
PEOPLE = ["ana", "ben", "cy", "dee"]
TWO_DIGIT_IDS = range(10, 100)  # all of one length, so that the order of the ids is the order of the lines too


def contacts_model(contacts: str) -> list[str]:
    header, *rows = contacts.splitlines()
    first: dict[str, str] = {}
    for row in rows:
        first.setdefault(row.split(",")[1].strip().lower(), row)
    return [header, *first.values()]


def inputs(rng: random.Random) -> dict[str, str]:
    def written(person: str) -> str:
        address = rng.choice([person, person.upper(), person.capitalize()]) + "@example.test"
        return rng.choice(["", " "]) + address + rng.choice(["", " ", "  "])

    # The first two rows hold two different addresses: the later one in the alphabet comes first, under the
    # higher id. So the rows to keep are never in sorted order, whether of address, of id or of the whole line,
    # and a solution that sorts what it keeps gives another answer on every generated input.
    late, early = sorted(rng.sample(PEOPLE, 2), reverse=True)
    people = [late, early, *rng.choices(PEOPLE, k=rng.randint(1, 10))]
    one, another, *others = rng.sample(TWO_DIGIT_IDS, len(people))
    numbers = [max(one, another), min(one, another), *others]
    rows = [f"{number},{written(person)},Name {number}" for number, person in zip(numbers, people, strict=True)]
    return {"contacts.csv": "\n".join(["id,email,name", *rows]) + "\n"}


def is_the_models(app: Path, given: dict[str, str]) -> bool:
    written = app / ANSWER_FILE
    return written.is_file() and written.read_text().splitlines() == contacts_model(given["contacts.csv"])
