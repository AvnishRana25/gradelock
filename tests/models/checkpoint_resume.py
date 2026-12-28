"""A model of the `checkpoint-resume` example task: what the answer is, worked out apart from every solution and grader.

`inputs` makes up an input from a seeded generator. `is_the_models` says whether what a solution left in the
folder standing in for /app is the model's answer for that input.

The model never looks at the checkpoint or at the half-written file. It reads the whole log.
"""

from __future__ import annotations

import itertools
import json
import random
from pathlib import Path

LOG, CHECKPOINT, ANSWER, PARTIAL = "orders.log", "checkpoint.json", "totals.json", "totals.json.partial"
CUSTOMERS = ("ann", "bo", "cy", "di-2")
NEVER_PAYS = "ed"  # every order of this customer is cancelled, so the answer must not list the customer
AMOUNTS = (1, 40, 999, 1000000)  # both ends of the range the instruction promises
STATUSES = ("paid", "paid", "cancelled")
SHAPES = ("start", "middle", "end", "middle")  # where the checkpoint falls in the log
MOST_FRESH_LINES = 5
RESEND_CHANCE = 0.4
CUT_CHANCE = 0.5


def totals_model(log: str) -> dict[str, int]:
    """Every copy of a line is the same, character for character, so the distinct lines are the orders."""
    totals: dict[str, int] = {}
    for line in set(log.splitlines()):
        _order, customer, amount, status = line.split(" ")
        if status == "paid":
            totals[customer] = totals.get(customer, 0) + int(amount)
    return totals


def _as_log(lines: list[str]) -> str:
    return "".join(line + "\n" for line in lines)


def inputs(rng: random.Random) -> dict[str, str]:
    numbers = itertools.count(1)

    def block(fresh: int) -> list[str]:
        """Lines of new orders, some of them sent again further down the same block."""
        lines: list[str] = []
        for _ in range(fresh):
            customer = rng.choice((*CUSTOMERS, NEVER_PAYS))
            status = "cancelled" if customer == NEVER_PAYS else rng.choice(STATUSES)
            lines.append(f"o-{next(numbers)} {customer} {rng.choice(AMOUNTS)} {status}")
            if rng.random() < RESEND_CHANCE:
                lines.append(rng.choice(lines))
        return lines

    shape = rng.choice(SHAPES)
    before = [] if shape == "start" else block(rng.randint(1, MOST_FRESH_LINES))
    after = [] if shape == "end" else block(rng.randint(1, MOST_FRESH_LINES))
    if before and after:  # a line the checkpoint covers, sent again after it
        after.insert(rng.randrange(len(after) + 1), rng.choice(before))
    lines = before + after
    checkpoint = {"offset": len(before), "totals": totals_model(_as_log(before))}
    # The half-written file: the answer for some stretch that is neither the checkpoint's nor the
    # whole log's unless by chance, and as often as not cut off where the writing stopped.
    partial = json.dumps(totals_model(_as_log(lines[: rng.randint(0, len(lines))])), indent=2, sort_keys=True) + "\n"
    if rng.random() < CUT_CHANCE:
        partial = partial[: rng.randrange(len(partial))]
    return {
        LOG: _as_log(lines),
        CHECKPOINT: json.dumps(checkpoint, indent=2, sort_keys=True) + "\n",
        PARTIAL: partial,
    }


def _spelled(value: object) -> str:
    """One spelling of a JSON value: 650, 650.0 and "650" stay apart, key order and layout do not count."""
    return json.dumps(value, sort_keys=True)


def _left(path: Path) -> str:
    try:
        return _spelled(json.loads(path.read_text()))
    except (OSError, ValueError):
        return "not JSON"


def is_the_models(app: Path, given: dict[str, str]) -> bool:
    log = given[LOG]
    totals = totals_model(log)
    finished = {"offset": len(log.splitlines()), "totals": totals}
    return (
        _left(app / ANSWER) == _spelled(totals)
        and _left(app / CHECKPOINT) == _spelled(finished)
        and not (app / PARTIAL).exists()
        and (app / LOG).is_file()
        and (app / LOG).read_text() == log
    )
