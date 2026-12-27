"""A model of the `ini-merge` example task: what the answer is, worked out apart from every solution and grader.

`inputs` makes up an input from a seeded generator. `is_the_models` says whether what a solution left in the
folder standing in for /app is the model's answer for that input.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

ANSWER_FILE = "merged.json"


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
    def one_file() -> str:
        lines = [rng.choice(["# a comment", "; another", ""])]
        for name in rng.sample(["server", "cache", "Log", "log"], rng.randint(1, 3)):
            lines.append(f"[{name}]")
            for key in rng.sample(["port", "Port", "host", "level", "size"], rng.randint(1, 4)):
                lines.append(f"{key}{rng.choice([' = ', '=', '  =  '])}{rng.choice(['1', 'on', 'a b', '/var/x'])}")
            lines.append(rng.choice(["", "# between sections"]))
        return "\n".join(lines) + "\n"

    return {"base.ini": one_file(), "override.ini": one_file()}


def _as_json(path: Path) -> object:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return "not JSON"


def is_the_models(app: Path, given: dict[str, str]) -> bool:
    return _as_json(app / ANSWER_FILE) == settings_model(given["base.ini"], given["override.ini"])
