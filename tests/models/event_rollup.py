"""A model of the `event-rollup` example task: what the answer is, worked out apart from every solution and grader.

`inputs` makes up an input from a seeded generator. `is_the_models` says whether what a solution left in the
folder standing in for /app is the model's answer for that input.

No event is applied to anything here. A device is alive if it has an event above its last `delete`, and each
of its fields is read straight off those events: what the last `set` that names it wrote, plus every amount
added above that.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

ANSWER_FILE = "state.json"
EVENTS_FILE = "events.jsonl"
TEXTS = {"mode": ["auto", "off", "7"], "label": ["north", "07"]}  # fields that only ever hold text
NUMBERS = ["level", "count"]  # fields that only ever hold whole numbers: the ones `add` may name


def _value(name: str, alive: list[dict]) -> object:
    sets = [event for event in alive if name in event.get("fields", {})]
    adds = [event for event in alive if event.get("field") == name]
    if not sets:
        return sum(event["amount"] for event in adds)
    last = max(sets, key=lambda event: event["seq"])
    later = [event["amount"] for event in adds if event["seq"] > last["seq"]]
    return last["fields"][name] + sum(later) if later else last["fields"][name]


def rollup_model(log: str) -> dict[str, dict[str, object]]:
    events = [json.loads(line) for line in set(log.splitlines())]  # a redelivery is the same line again
    answer = {}
    for device in {event["device"] for event in events}:
        own = [event for event in events if event["device"] == device]
        deleted_at = max((event["seq"] for event in own if event["kind"] == "delete"), default=None)
        alive = [event for event in own if deleted_at is None or event["seq"] > deleted_at]
        names = {name for event in alive for name in event.get("fields", [event.get("field")])}
        if alive:
            answer[device] = {name: _value(name, alive) for name in names}
    return answer


def _payload(rng: random.Random, kind: str) -> dict[str, object]:
    if kind == "set":
        names = rng.sample([*TEXTS, *NUMBERS], rng.randint(1, 3))
        return {"fields": {name: rng.choice(TEXTS[name]) if name in TEXTS else rng.randint(-5, 90) for name in names}}
    if kind == "add":
        return {"field": rng.choice(NUMBERS), "amount": rng.choice([-9, -1, 0, 1, 4, 25])}
    return {}


def inputs(rng: random.Random) -> dict[str, str]:
    """Three to five devices. The first is deleted last, the second is deleted and built again, the third is
    never deleted and each of its additions is delivered more than once. Every device uses one seq in common,
    any event may be delivered up to three times, and the lines are shuffled."""
    shared = rng.randint(1, 12)
    ids = iter(rng.sample(range(0x1000, 0x10000), 40))
    lines = []
    for number, device in enumerate(rng.sample(["ax", "bo", "cy", "di", "ed"], rng.randint(3, 5))):
        seqs = sorted({shared, *rng.sample(range(1, 13), rng.randint(3, 5))})
        kinds = [rng.choice(["set", "add", "add", "delete"]) for _ in seqs]
        if number == 0:
            kinds[-1] = "delete"
        elif number == 1:
            kinds[-2:] = ["delete", rng.choice(["set", "add"])]
        elif number == 2:
            kinds = ["add" if kind == "delete" else kind for kind in kinds[:-1]] + ["add"]
        for seq, kind in zip(seqs, kinds, strict=True):
            event = {"id": f"{next(ids):x}", "device": device, "seq": seq, "kind": kind, **_payload(rng, kind)}
            line = json.dumps(dict(rng.sample(list(event.items()), len(event))))  # the keys in any order
            twice = number == 2 and kind == "add"
            lines += [line] * rng.choice([2, 3] if twice else [1, 1, 1, 2, 3])
    rng.shuffle(lines)
    return {EVENTS_FILE: "\n".join(lines) + "\n"}


def _as_json(path: Path) -> object:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return "not JSON"


def _exactly(value: object) -> str:
    """The value as text, so that 7, 7.0 and "7" are three different answers."""
    return json.dumps(value, sort_keys=True)


def is_the_models(app: Path, given: dict[str, str]) -> bool:
    untouched = (app / EVENTS_FILE).read_text() == given[EVENTS_FILE]
    return untouched and _exactly(_as_json(app / ANSWER_FILE)) == _exactly(rollup_model(given[EVENTS_FILE]))
