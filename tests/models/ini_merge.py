"""A model of the `ini-merge` example task: what the answer is, worked out apart from every solution and grader.

`inputs` makes up an input from a seeded generator. `is_the_models` says whether what a solution left in the
folder standing in for /app is the model's answer for that input.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

ANSWER_FILE = "merged.json"
FILES = ("base.ini", "override.ini")
# Names and keys that are ordinary by the instruction, and that a parser with habits of its own may treat specially:
# DEFAULT as a section, a colon in a key, an equals sign in a value.
SECTIONS = ["server", "cache", "Cache", "Log", "log", "DEFAULT"]
TWINS = [("Cache", "cache"), ("Log", "log")]  # section names that differ only in case
KEYS = ["port", "Port", "host", "level", "size", "db:port"]
VALUES = ["1", "on", "a b", "/var/x", "a=b"]
GAPS = ["", " ", "  "]  # spaces around a section name, a key and a value, which are not part of them


def _settings(text: str) -> dict[str, dict[str, str]]:
    sections: dict[str, dict[str, str]] = {}
    name = ""
    for line in (raw.strip() for raw in text.splitlines()):
        if not line or line[0] in "#;":
            continue
        if line[0] == "[":
            name = line.strip("[]").strip()
            sections[name] = {}
        else:
            key, value = line.split("=", 1)
            sections[name][key.strip()] = value.strip()
    return sections


def settings_model(base: str, override: str) -> dict[str, dict[str, str]]:
    merged = _settings(base)
    for name, settings in _settings(override).items():
        merged[name] = {**merged.get(name, {}), **settings}
    return merged


def inputs(rng: random.Random) -> dict[str, str]:
    """Two files that always hold the hard parts of the task.

    One section is in both files, its name padded inside the brackets in one of them only: it is one section.
    Two sections have names that differ only in case: they are two sections. No name is in a file twice, since
    the instruction does not say what that would mean.
    """
    first, second = rng.sample(rng.choice(TWINS), 2)
    shared = rng.choice([name for name in SECTIONS if name not in (first, second)])
    spare = [name for name in SECTIONS if name not in (first, second, shared)]
    padded_in, second_in = rng.choice(FILES), rng.choice(FILES)

    def header(name: str, file: str) -> str:
        if name == shared:
            return f"[ {name}  ]" if file == padded_in else f"[{name}]"
        return f"[{rng.choice(GAPS)}{name}{rng.choice(GAPS)}]"

    def setting(key: str) -> str:
        written = f"{key}{rng.choice(GAPS)}={rng.choice(GAPS)}{rng.choice(VALUES)}"
        return rng.choice(GAPS) + written + rng.choice(GAPS)

    def one_file(file: str) -> str:
        own = [first] if file == FILES[0] else []
        names = [shared, *own, *([second] if file == second_in else []), *rng.sample(spare, rng.randint(0, 2))]
        lines = [rng.choice(["# a comment", "; another", ""])]
        for name in rng.sample(names, len(names)):
            lines.append(header(name, file))
            lines += [setting(key) for key in rng.sample(KEYS, rng.randint(1, 4))]
            lines.append(rng.choice(["", "# between sections"]))
        return "\n".join(lines) + "\n"

    return {file: one_file(file) for file in FILES}


def _as_json(path: Path) -> object:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return "not JSON"


def is_the_models(app: Path, given: dict[str, str]) -> bool:
    return _as_json(app / ANSWER_FILE) == settings_model(given["base.ini"], given["override.ini"])
