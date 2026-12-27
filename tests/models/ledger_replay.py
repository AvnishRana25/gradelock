"""A model of the `ledger-replay` example task: what the answer is, worked out apart from every solution and grader.

`inputs` makes up an input from a seeded generator. `is_the_models` says whether what a solution left in the
folder standing in for /app is the model's answer for that input.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

ANSWER_FILE = "balances.json"


def ledger_model(journal: str) -> dict[str, int]:
    lines = [line.split() for line in journal.splitlines()]
    committed = {words[1] for words in lines if words[0] == "COMMIT"}
    totals: dict[str, int] = {}
    for words in lines:
        if words[0] == "ADD" and words[1] in committed:
            totals[words[2]] = totals.get(words[2], 0) + int(words[3])
    return totals


def inputs(rng: random.Random) -> dict[str, str]:
    scripts = []
    for number in range(rng.randint(2, 7)):
        name = f"t{number}"
        adds = [
            f"ADD {name} {rng.choice(['ann', 'bo', 'cy', 'di'])} {rng.choice([-40, -7, 0, 7, 40])}"
            for _ in range(rng.randint(0, 4))
        ]
        ending = rng.choice(["COMMIT", "COMMIT", "ABORT", ""])
        scripts.append([f"BEGIN {name}", *adds, *([f"{ending} {name}"] if ending else [])])
    lines = []
    while scripts:  # the lines of different transactions are mixed, each transaction's own order kept
        script = rng.choice(scripts)
        lines.append(script.pop(0))
        scripts = [left for left in scripts if left]
    return {"journal.log": "\n".join(lines) + "\n"}


def _as_json(path: Path) -> object:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return "not JSON"


def is_the_models(app: Path, given: dict[str, str]) -> bool:
    return _as_json(app / ANSWER_FILE) == ledger_model(given["journal.log"])
