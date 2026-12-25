"""The execution context of a case: the settings its trials run under, kept apart from what a review signed.

Four things can change under a reviewed case, and each is treated differently:

    what was reviewed   The claim, the solution, the instruction and the environment's
                        files. A review signs a digest of these (cases.py). A change means
                        a person reviews the case again.
    how a trial is run  The task's settings in task.toml: image, CPUs, memory, time
                        limits, network, the names of environment variables. This module.
                        A change leaves the review standing and is shown; a person
                        acknowledges it with `gradelock cases revalidate`.
    where it was run    Architecture, operating system, Harbor's version and arguments.
                        They belong to a run, are written into its record, and are
                        compared when two records are (compare.py).
    the grader          The task's tests and its [verifier] settings: the thing under
                        test. Part of neither.

Nothing here holds the value of an environment variable, and anything nested (a list of
servers, a table of headers) is kept only as a digest. What cannot be read is unknown, and
unknown is never reported as changed.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path

from gradelock.cases import CONTEXT_NOTES

# Tables of task.toml that say nothing about how a solution runs: the grader's own settings, and descriptions.
NOT_KEPT = ("verifier", "metadata", "task")
SAME = "same"
CHANGED = "changed"
UNRECORDED = "unrecorded"  # the case holds no [context]: every case written before 0.2.0
UNKNOWN = "unknown"  # the task's task.toml cannot be read now
NOT_SET = "(not set)"
NO_NAMES = "(none)"
NOT_A_KEY_CHARACTER = re.compile(r"[^A-Za-z0-9_-]")


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _entry(table: str, key: str, value: object) -> tuple[str, str]:
    """One setting as a name and a line of text. The name is a plain TOML key, so it can be written into a case."""
    name = NOT_A_KEY_CHARACTER.sub("_", f"{table}_{key}")
    name = f"task_{name}" if name in CONTEXT_NOTES else name
    if key == "env" and isinstance(value, Mapping):
        return f"{name}_names", ",".join(sorted(value)) or NO_NAMES  # what is set, never what it is set to
    if isinstance(value, (Mapping, list)):
        return f"{name}_sha256", _digest(value)  # it may hold a header or a URL with a token in it
    return name, value if isinstance(value, str) else json.dumps(value, default=str)


def settings(task_dir: Path) -> dict[str, str] | None:
    """The task's run settings by name, in order. None when its task.toml cannot be read: unknown, not empty."""
    try:
        task = tomllib.loads((task_dir / "task.toml").read_text())
    except (OSError, ValueError):
        return None
    found: dict[str, str] = {}
    for key, value in task.items():
        if key in NOT_KEPT:
            continue
        inner = value.items() if isinstance(value, Mapping) else ()
        found.update(_entry(key, name, item) for name, item in inner)
        if not isinstance(value, Mapping):
            found.update([_entry("toml", key, value)])
    # A setting left empty is a setting not made. A case file could not tell the two apart either.
    return {name: found[name] for name in sorted(found) if found[name] != ""}


def fingerprint(context: Mapping[str, str]) -> str:
    """One digest for a set of run settings: equal settings, equal digest, whatever their order."""
    return _digest(dict(context))


def state(recorded: Mapping[str, str] | None, current: Mapping[str, str] | None) -> tuple[str, tuple[str, ...]]:
    """How the context a case has on record stands against the task's now, and each setting that differs."""
    if current is None:
        return UNKNOWN, ()
    if recorded is None:
        return UNRECORDED, ()
    differing = tuple(
        f"{name}: {recorded.get(name, NOT_SET)} -> {current.get(name, NOT_SET)}"
        for name in sorted({*recorded, *current})
        if recorded.get(name) != current.get(name)
    )
    return (CHANGED if differing else SAME), differing


def image_is_pinned(image: str) -> bool | None:
    """Whether the task names its image by digest. None when it names no image.

    An image named by tag can be replaced under the same name, and nothing here can tell:
    Harbor removes the image when a trial ends, so the digest that ran cannot be looked up.
    """
    return ("@sha256:" in image) if image else None
