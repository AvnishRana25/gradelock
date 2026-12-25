"""Cases: a solution to a task, plus a reviewed claim about whether it meets the task's instruction.

A case lives in its own folder, `<cases>/<task>/<case>/`, outside the task folder:

    case.toml   the claim, the reason for it, and who reviewed it
    solve.sh    the solution (any other files here are copied in beside it)

The claim is made against the task's instruction, never against its grader. The grader is
the thing under test, so a case does not pin it.
"""

from __future__ import annotations

import hashlib
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

SCHEMA_VERSION = 1
CASE_FILE = "case.toml"
SOLVE_SCRIPT = "solve.sh"
VALID = "valid"
INVALID = "invalid"
PROPOSED = "proposed"
REVIEWED = "reviewed"
RETIRED = "retired"
SHA256_HEX_LENGTH = 64
# Folder names become file paths, Harbor job names and git arguments, so they are kept plain.
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
RESERVED_CASE_NAME = "reference"  # the task's own solution is run under this name


class CaseError(Exception):
    """A case file is missing something, or says something this version does not understand."""


@dataclass(frozen=True)
class Case:
    id: str
    task: str
    path: Path
    validity: str  # valid or invalid: does the solution meet the instruction?
    requirement: str  # the part of the instruction this case is about
    justification: str  # why the claim holds, written by a person
    known_defect: str  # link to the report, while the grader is known to get this case wrong
    review_status: str  # proposed, reviewed or retired
    instruction_sha256: str  # the instruction the claim was judged against
    environment_sha256: str  # the environment the solution was written for


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _entry_digest(path: Path) -> str:
    # A link is digested as where it points, never followed: it could lead outside the folder.
    return hashlib.sha256(os.readlink(path).encode()).hexdigest() if path.is_symlink() else file_digest(path)


def tree_digest(folder: Path) -> str:
    """One digest for every file under `folder`: each file's relative path and content."""
    files = sorted(path for path in folder.rglob("*") if path.is_symlink() or path.is_file())
    lines = [f"{path.relative_to(folder).as_posix()}\0{_entry_digest(path)}\n" for path in files]
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def _text(data: dict[str, object], case_file: Path, dotted_key: str, choices: tuple[str, ...] = ()) -> str:
    value: object = data
    for part in dotted_key.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise CaseError(f"{case_file}: {dotted_key} is missing or empty")
    if choices and value not in choices:
        raise CaseError(f"{case_file}: {dotted_key} must be one of {', '.join(choices)}, not {value!r}")
    return value


def _digest(data: dict[str, object], case_file: Path, dotted_key: str) -> str:
    value = _text(data, case_file, dotted_key)
    if len(value) != SHA256_HEX_LENGTH or any(char not in "0123456789abcdef" for char in value):
        raise CaseError(f"{case_file}: {dotted_key} is not a SHA-256 digest")
    return value


def load_case(case_dir: Path) -> Case:
    case_file = case_dir / CASE_FILE
    try:
        data = tomllib.loads(case_file.read_text())
    except (OSError, ValueError) as error:
        raise CaseError(f"{case_file}: cannot be read: {error}") from error
    if data.get("schema_version") != SCHEMA_VERSION:
        raise CaseError(f"{case_file}: schema_version must be {SCHEMA_VERSION}, not {data.get('schema_version')!r}")
    if not (case_dir / SOLVE_SCRIPT).is_file():
        raise CaseError(f"{case_dir}: {SOLVE_SCRIPT} is missing")
    for name in (case_dir.parent.name, case_dir.name):
        if not SAFE_NAME.fullmatch(name) or case_dir.name == RESERVED_CASE_NAME:
            raise CaseError(f"{case_dir}: {name!r} cannot be used as a task or case folder name")
    links = [path for path in case_dir.rglob("*") if path.is_symlink()]
    if links:
        raise CaseError(f"{links[0]}: a case may not contain links to other files")
    known_defect = data.get("known_defect", "")
    if not isinstance(known_defect, str):
        raise CaseError(f"{case_file}: known_defect must be text")
    review_status = _text(data, case_file, "review.status", (PROPOSED, REVIEWED, RETIRED))
    if review_status == REVIEWED:
        _text(data, case_file, "review.reviewed_by")  # a reviewed claim names the person who reviewed it
    return Case(
        id=f"{case_dir.parent.name}/{case_dir.name}",
        task=case_dir.parent.name,
        path=case_dir,
        validity=_text(data, case_file, "validity", (VALID, INVALID)),
        requirement=_text(data, case_file, "requirement"),
        justification=_text(data, case_file, "justification"),
        known_defect=known_defect.strip(),
        review_status=review_status,
        instruction_sha256=_digest(data, case_file, "task.instruction_sha256"),
        environment_sha256=_digest(data, case_file, "task.environment_sha256"),
    )


def load_cases(root: Path) -> tuple[Case, ...]:
    """Load every case under `root`, ordered by id."""
    return tuple(load_case(case_file.parent) for case_file in sorted(root.glob(f"*/*/{CASE_FILE}")))
