"""Write case files: start one, record a review, its run settings, or that a known defect is fixed.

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

from gradelock import context
from gradelock.cases import (
    CASE_FILE,
    CONTEXT_TABLE,
    CURRENT,
    LEGACY_SCHEMA_VERSION,
    PROPOSED,
    RESERVED_CASE_NAME,
    RESOLVED_ON_EVIDENCE,
    RESOLVED_ON_WORD,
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
TASK_TABLE = "task"
RESOLUTION_TABLE = "resolution"
# The version line of an old case file. A comment after the number is left where it is.
LEGACY_VERSION = re.compile(
    rf"^(schema_version[ \t]*=[ \t]*){LEGACY_SCHEMA_VERSION}(?=[ \t]*(?:#[^\n]*)?$)", re.MULTILINE
)
ONE_LINE_STRING = r"""(?:"(?:[^"\\\n]|\\.)*"|'[^'\n]*')"""
KEY = re.compile(r"^[ \t]*([A-Za-z0-9_-]+)[ \t]*=")
PLAIN_VALUE = re.compile(rf"^[ \t]*[A-Za-z0-9_-]+[ \t]*=[ \t]*{ONE_LINE_STRING}[ \t]*(#.*)?$")


def _quoted(text: str) -> str:
    """Text as a one-line TOML string. JSON's escapes are all valid TOML, except that TOML also forbids a raw DEL."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def _with_table(text: str, name: str, fields: Mapping[str, str]) -> str:
    """`text` with the keys of `fields` set in the table `name`, which is added at the end when it is not there yet.

    Every other line of the table stays as it is: its comments, and the keys this program
    does not manage. A comment beside a value that is replaced is kept on a line of its own.
    """
    new = [f"{key} = {_quoted(value)}" for key, value in fields.items() if value]
    existing = re.search(rf"^\[{name}\][^\n]*\n(?:(?!\[)[^\n]*(?:\n|$))*", text, re.MULTILINE)
    if existing is None:
        return f"{text.rstrip()}\n\n" + "\n".join([f"[{name}]", *new]) + "\n"
    header, *body = existing.group().splitlines()
    kept: list[str] = []
    for line in body:
        key = KEY.match(line)
        if key is None or key.group(1) not in fields:
            kept += [line] if line.strip() else []
            continue
        plain = PLAIN_VALUE.match(line)
        if plain is None:  # a value over several lines, or not a string: nothing here can replace it safely
            raise CaseError(
                f"the line `{line.strip()}` in [{name}] is not a plain one-line value; edit the file by hand"
            )
        kept += [plain.group(1)] if plain.group(1) else []
    rest = text[existing.end() :]
    return text[: existing.start()] + "\n".join([header, *new, *kept]) + "\n" + (f"\n{rest}" if rest else "")


def _rewrite(
    case_dir: Path, name: str, fields: Mapping[str, str], also_changed: Collection[str] = (), text: str | None = None
) -> Case:
    """Set `fields` in the table `name` of the case file, and check that nothing else in the file changed.

    `text` is the file's text to start from when the caller has already edited it; the keys
    in `also_changed` are the top-level keys that edit was allowed to touch.
    """
    case_file = case_dir / CASE_FILE
    original = case_file.read_text()
    try:
        text = _with_table(original if text is None else text, name, fields)
        before, after = tomllib.loads(original), tomllib.loads(text)
    except (CaseError, ValueError) as error:
        raise CaseError(f"{case_file}: could not be updated: {error}") from error
    untouched = {name, *also_changed}
    wanted = {
        **{key: value for key, value in before.get(name, {}).items() if key not in fields},
        **{key: value for key, value in fields.items() if value},
    }
    same_elsewhere = {k: v for k, v in before.items() if k not in untouched} == {
        k: v for k, v in after.items() if k not in untouched
    }
    if not same_elsewhere or after.get(name) != wanted:
        raise CaseError(f"{case_file}: could not be updated without disturbing the rest of it; edit it by hand")
    case_file.write_text(text)
    try:
        return load_case(case_dir)
    except CaseError:
        case_file.write_text(original)  # leave the file as it was found
        raise


def _task_digests(task_dir: Path) -> dict[str, str]:
    """What a case records about its task: the instruction it was judged against, and the environment it ran in."""
    instruction = task_dir / "instruction.md"
    if not instruction.is_file():
        raise CaseError(f"{task_dir}: a task must hold an instruction.md")
    return {"instruction_sha256": file_digest(instruction), "environment_sha256": tree_digest(task_dir / "environment")}


def _context_lines(task_dir: Path) -> list[str]:
    """The task's run settings as a [context] table for a new case. Nothing when they cannot be read."""
    settings = context.settings(task_dir)
    if not settings:
        return []
    return ["", f"[{CONTEXT_TABLE}]", *(f"{name} = {_quoted(value)}" for name, value in settings.items())]


def record_context(case_dir: Path, today: date, task_dir: Path, by: str = "") -> Case:
    """Write the task's run settings, as they are now, into the case as its execution context.

    This is not a review and does not touch one: the context is no part of what a review
    signs. `by` names the person who acknowledges the settings; without a name only the
    settings are kept, and any earlier acknowledgement goes, since it was of other settings.
    """
    settings = context.settings(task_dir)
    if settings is None:
        raise CaseError(f"{task_dir / 'task.toml'}: cannot be read, so its run settings are not known")
    recorded = load_case(case_dir).context or {}
    by = by.strip()
    notes = {"acknowledged_by": by, "acknowledged_at": today.isoformat() if by else ""}
    return _rewrite(case_dir, CONTEXT_TABLE, {**dict.fromkeys(recorded, ""), **settings, **notes})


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
        allowed = "plain letters, digits, dots, dashes and underscores"
        raise CaseError(f"{case_dir}: its task and case folder names must be {allowed}")
    if case_dir.exists():
        raise CaseError(f"{case_dir}: already exists")
    if not solve.is_file():
        raise CaseError(f"{solve}: the solution script to copy in was not found")
    digests = _task_digests(task_dir)
    lines = [
        *([f"# {comment}"] if comment else []),
        f"schema_version = {SCHEMA_VERSION}",
        f"validity = {_quoted(validity)}",
        f"requirement = {_quoted(requirement)}",
        f"justification = {_quoted(justification)}",
        *([f"known_defect = {_quoted(known_defect)}"] if known_defect else []),
        "",
        f"[{TASK_TABLE}]",
        *(f"{key} = {_quoted(digest)}" for key, digest in digests.items()),
        *_context_lines(task_dir),  # before [review], which stays the last table of a new case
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


def review_case(
    case_dir: Path,
    today: date,
    reviewer: str = "",
    notes: str = "",
    synthetic: bool = False,
    task_dir: Path | None = None,
) -> Case:
    """Record a review of the case as it is on disk now. The review signs the case's content digest.

    `synthetic` records instead that the case belongs to a task written together with its
    solutions, so nobody had to judge it. It is enforced like a reviewed case and never
    counted as one.

    With `task_dir`, the review is of the claim against that task as it is now: its
    instruction and environment digests are written into the case before it is signed.
    That is how a case the task has moved on from is brought back.
    """
    case = load_case(case_dir)
    if not synthetic and not reviewer.strip():
        raise CaseError(f"{case.id}: a review needs the name of the person who did it")
    case_file = case_dir / CASE_FILE
    original = case_file.read_text()
    try:
        if task_dir is not None:
            case = _rewrite(case_dir, TASK_TABLE, _task_digests(task_dir))
            if context.settings(task_dir) is not None:  # the reviewer looked at the task as it runs now
                record_context(case_dir, today, task_dir, reviewer)
        fields = {
            "status": SYNTHETIC if synthetic else REVIEWED,
            "reviewed_by": "" if synthetic else reviewer.strip(),
            "reviewed_at": today.isoformat(),
            "content_sha256": case.content_sha256,
            "notes": notes.strip(),
        }
        upgraded = LEGACY_VERSION.sub(rf"\g<1>{SCHEMA_VERSION}", case_file.read_text(), count=1)
        reviewed = _rewrite(case_dir, REVIEW_TABLE, fields, ("schema_version",), upgraded)
    except CaseError:
        case_file.write_text(original)  # a review is recorded whole or not at all
        raise
    if reviewed.review_state != CURRENT:
        case_file.write_text(original)  # a review that did not take must not look as if it had
        raise CaseError(
            f"{case.id}: the review could not be recorded: the case would still read as {reviewed.review_state}. "
            "Edit the file by hand"
        )
    return reviewed


def resolve_case(
    case_dir: Path,
    today: date,
    resolved_by: str,
    revision: str = "",
    reason: str = "",
    evidence: Mapping[str, str] | None = None,
) -> Case:
    """Record that the case's known defect was seen fixed. From now on a wrong verdict on it is a regression.

    The record says what it rests on: `evidence`, the provenance of a replay record that
    showed the fix (see resolution.py), or else `reason`, a person's own word for it. It
    names the revision of the case it was made for, and it is never written over.
    """
    case = load_case(case_dir)
    if not case.known_defect:
        raise CaseError(f"{case.id}: has no known_defect to resolve")
    if case.resolved_by:
        raise CaseError(f"{case.id}: its known defect was already resolved by {case.resolved_by} on {case.resolved_at}")
    if not resolved_by.strip():
        raise CaseError(f"{case.id}: a resolution needs the name of the person confirming the fix")
    if evidence is None and not reason.strip():
        raise CaseError(f"{case.id}: a resolution with no run behind it needs a reason, in the resolver's own words")
    fields = {
        "resolved_by": resolved_by.strip(),
        "resolved_at": today.isoformat(),
        "kind": RESOLVED_ON_WORD if evidence is None else RESOLVED_ON_EVIDENCE,
        "known_defect": case.known_defect,
        "content_sha256": case.content_sha256,
        **(evidence or {"reason": reason.strip()}),
        "revision": revision.strip() or (evidence or {}).get("revision", ""),
    }
    return _rewrite(case_dir, RESOLUTION_TABLE, fields)
