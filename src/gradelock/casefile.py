"""Write case files: start one, record a review, record that a known defect is fixed.

The standard library reads TOML and does not write it. These functions edit the text of
`case.toml` in place, so its comments survive, then read it back and check that nothing
but the intended table changed.
"""

from __future__ import annotations

import json
import re
import shutil
import tomllib
from collections.abc import Collection, Mapping
from datetime import date
from pathlib import Path

from gradelock.cases import (
    CASE_FILE,
    LEGACY_SCHEMA_VERSION,
    PROPOSED,
    RESERVED_CASE_NAME,
    REVIEWED,
    SAFE_NAME,
    SCHEMA_VERSION,
    SOLVE_SCRIPT,
    SYNTHETIC,
    Case,
    CaseError,
    file_digest,
    load_case,
    tree_digest,
)

REVIEW_TABLE = "review"
RESOLUTION_TABLE = "resolution"
LEGACY_VERSION_LINE = re.compile(rf"^schema_version[ \t]*=[ \t]*{LEGACY_SCHEMA_VERSION}[ \t]*$", re.MULTILINE)


def _quoted(text: str) -> str:
    """Text as a one-line TOML string. JSON's escapes are all valid TOML, except that TOML also forbids a raw DEL."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def _with_table(text: str, name: str, fields: Mapping[str, str]) -> str:
    """`text` with the table `name` replaced by `fields`, or added at the end when it is not there yet."""
    table = "\n".join([f"[{name}]", *(f"{key} = {_quoted(value)}" for key, value in fields.items() if value)]) + "\n"
    existing = re.search(rf"^\[{name}\][^\n]*\n(?:(?!\[)[^\n]*(?:\n|$))*", text, re.MULTILINE)
    if existing is None:
        return f"{text.rstrip()}\n\n{table}"
    rest = text[existing.end() :]
    return text[: existing.start()] + table + (f"\n{rest}" if rest else "")


def _rewrite(case_dir: Path, text: str, changed: Collection[str]) -> Case:
    """Make `text` the case file, having checked that only the top-level keys in `changed` differ from before."""
    case_file = case_dir / CASE_FILE
    original = case_file.read_text()
    try:
        before, after = tomllib.loads(original), tomllib.loads(text)
    except ValueError as error:
        raise CaseError(f"{case_file}: could not be updated: {error}") from error
    if {k: v for k, v in before.items() if k not in changed} != {k: v for k, v in after.items() if k not in changed}:
        raise CaseError(f"{case_file}: could not be updated without disturbing the rest of it; edit it by hand")
    case_file.write_text(text)
    try:
        return load_case(case_dir)
    except CaseError:
        case_file.write_text(original)  # leave the file as it was found
        raise


def new_case(
    case_dir: Path,
    task_dir: Path,
    validity: str,
    requirement: str,
    justification: str,
    solve: Path,
    comment: str = "",
    known_defect: str = "",
) -> Case:
    """Start a proposed case for the task in `task_dir`: its digests filled in, and `solve` as its solution."""
    names_ok = all(SAFE_NAME.fullmatch(name) for name in (case_dir.parent.name, case_dir.name))
    if not names_ok or case_dir.name == RESERVED_CASE_NAME:
        raise CaseError(f"{case_dir}: its task and case folder names must be plain letters, digits, dots and dashes")
    if case_dir.exists():
        raise CaseError(f"{case_dir}: already exists")
    if not (task_dir / "instruction.md").is_file() or not solve.is_file():
        raise CaseError(f"{task_dir} must hold an instruction.md, and {solve} must be the solution script")
    lines = [
        *([f"# {comment}"] if comment else []),
        f"schema_version = {SCHEMA_VERSION}",
        f"validity = {_quoted(validity)}",
        f"requirement = {_quoted(requirement)}",
        f"justification = {_quoted(justification)}",
        *([f"known_defect = {_quoted(known_defect)}"] if known_defect else []),
        "",
        "[task]",
        f"instruction_sha256 = {_quoted(file_digest(task_dir / 'instruction.md'))}",
        f"environment_sha256 = {_quoted(tree_digest(task_dir / 'environment'))}",
        "",
        f"[{REVIEW_TABLE}]",
        f"status = {_quoted(PROPOSED)}",
    ]
    case_dir.mkdir(parents=True)
    try:
        shutil.copyfile(solve, case_dir / SOLVE_SCRIPT)
        (case_dir / CASE_FILE).write_text("\n".join(lines) + "\n")
        return load_case(case_dir)
    except (CaseError, OSError):
        shutil.rmtree(case_dir)  # only the folder made a moment ago
        raise


def review_case(case_dir: Path, today: date, reviewer: str = "", notes: str = "", synthetic: bool = False) -> Case:
    """Record a review of the case as it is on disk now. The review signs the case's content digest.

    `synthetic` records instead that the case belongs to a task written together with its
    solutions, so nobody had to judge it. It is enforced like a reviewed case and never
    counted as one.
    """
    case = load_case(case_dir)
    if not synthetic and not reviewer.strip():
        raise CaseError(f"{case.id}: a review needs the name of the person who did it")
    text = (case_dir / CASE_FILE).read_text()
    earlier = tomllib.loads(text).get(REVIEW_TABLE, {})
    fields = {
        "status": SYNTHETIC if synthetic else REVIEWED,
        "reviewed_by": "" if synthetic else reviewer.strip(),
        "reviewed_at": today.isoformat(),
        "content_sha256": case.content_sha256,
        "notes": notes.strip(),
    }
    # Whatever else the table held, such as who drafted the case, is kept.
    kept = {key: value for key, value in earlier.items() if key not in fields and isinstance(value, str)}
    text = LEGACY_VERSION_LINE.sub(f"schema_version = {SCHEMA_VERSION}", text, count=1)
    return _rewrite(case_dir, _with_table(text, REVIEW_TABLE, {**fields, **kept}), (REVIEW_TABLE, "schema_version"))


def resolve_case(case_dir: Path, today: date, resolved_by: str, revision: str = "") -> Case:
    """Record that the case's known defect was seen fixed. From now on a wrong verdict on it is a regression."""
    case = load_case(case_dir)
    if not case.known_defect:
        raise CaseError(f"{case.id}: has no known_defect to resolve")
    if case.resolved_by:
        raise CaseError(f"{case.id}: its known defect was already resolved by {case.resolved_by} on {case.resolved_at}")
    if not resolved_by.strip():
        raise CaseError(f"{case.id}: a resolution needs the name of the person confirming the fix")
    fields = {"resolved_by": resolved_by.strip(), "resolved_at": today.isoformat(), "revision": revision.strip()}
    text = (case_dir / CASE_FILE).read_text()
    return _rewrite(case_dir, _with_table(text, RESOLUTION_TABLE, fields), (RESOLUTION_TABLE,))
