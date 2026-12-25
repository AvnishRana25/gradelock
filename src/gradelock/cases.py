"""Cases: a solution to a task, plus a claim about whether it meets the task's instruction.

A case lives in its own folder, `<cases>/<task>/<case>/`, outside the task folder:

    case.toml   the claim, the reason for it, and who reviewed it
    solve.sh    the solution (any other files here are copied in beside it)

The claim is made against the task's instruction, never against its grader. The grader is
the thing under test, so a case does not pin it.

A review signs a digest of everything the claim rests on: the solution files, the claim, its
reason, and the instruction and environment it was judged against. Change any of them and
the review no longer applies. The `[review]` table and the known-defect record are left out
of the digest, so recording a review or resolving a defect does not undo the review.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

SCHEMA_VERSION = 2
LEGACY_SCHEMA_VERSION = 1  # still read, but a review recorded under it is not trusted
DIGEST_FORMAT = 1
CASE_FILE = "case.toml"
SOLVE_SCRIPT = "solve.sh"
VALID = "valid"
INVALID = "invalid"
PROPOSED = "proposed"
REVIEWED = "reviewed"  # a named person judged the claim against the instruction
SYNTHETIC = "synthetic"  # the task and the solution were written together, so the claim holds by construction
RETIRED = "retired"
SIGNED = (REVIEWED, SYNTHETIC)  # the statuses that carry a content digest and are enforced
# What a case's review is worth right now.
CURRENT = "current"
CHANGED = "changed"  # the content no longer matches the digest the review signed
LEGACY = "legacy"  # reviewed under schema 1, which signed nothing
UNREVIEWED = "unreviewed"
SHA256_HEX_LENGTH = 64
# Folder names become file paths, Harbor job names and git arguments, so they are kept plain.
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
RESERVED_CASE_NAME = "reference"  # the task's own solution is run under this name
REVIEW_PROBLEMS = {
    CHANGED: "the solution, its files or its claim changed after the review, so the review no longer covers it",
    LEGACY: "its review was recorded under case schema 1, which did not bind a review to the solution",
}


class CaseError(Exception):
    """A case file is missing something, or says something this version does not understand."""


@dataclass(frozen=True)
class Case:
    id: str
    task: str
    path: Path
    schema_version: int
    validity: str  # valid or invalid: does the solution meet the instruction?
    requirement: str  # the part of the instruction this case is about
    justification: str  # why the claim holds, written by a person
    known_defect: str  # link to the report, while the grader is known to get this case wrong
    known_defect_expires: str  # the day after which that record excuses nothing; empty for no limit
    resolved_by: str  # who confirmed the known defect was fixed; from then on the case is enforced again
    resolved_at: str
    resolved_revision: str
    review_status: str  # proposed, reviewed, synthetic or retired, as written in the file
    reviewed_by: str
    reviewed_at: str
    review_notes: str
    reviewed_sha256: str  # the content digest the review signed; empty when it signed none
    content_sha256: str  # the digest of the case as it is on disk now
    instruction_sha256: str  # the instruction the claim was judged against
    environment_sha256: str  # the environment the solution was written for

    @property
    def review_state(self) -> str:
        if self.review_status == RETIRED:
            return RETIRED
        if self.review_status not in SIGNED:
            return UNREVIEWED
        if self.schema_version == LEGACY_SCHEMA_VERSION:
            return LEGACY
        return CURRENT if self.reviewed_sha256 == self.content_sha256 else CHANGED

    @property
    def review_problem(self) -> str:
        """Why the recorded review cannot be relied on. Empty when it can, or when no review is claimed."""
        return REVIEW_PROBLEMS.get(self.review_state, "")

    @property
    def trusted(self) -> bool:
        return self.review_state == CURRENT

    def exemption(self, today: date) -> str:
        """The known-defect link, while it still excuses a wrong verdict: not resolved and not past its expiry."""
        if not self.known_defect or self.resolved_by:
            return ""
        if self.known_defect_expires and date.fromisoformat(self.known_defect_expires) < today:
            return ""
        return self.known_defect

    def enforced(self, today: date) -> bool:
        """Would a wrong verdict on this case fail the run?"""
        return self.trusted and not self.exemption(today)


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _entry_digest(path: Path) -> str:
    # A link is digested as where it points, never followed: it could lead outside the folder.
    return hashlib.sha256(os.readlink(path).encode()).hexdigest() if path.is_symlink() else file_digest(path)


def tree_digest(folder: Path, exclude: Collection[str] = ()) -> str:
    """One digest for every file under `folder`: each file's relative path and content.

    The same bytes give the same digest on every platform: entries are ordered by their path
    parts, written with forward slashes, and names are compared in one Unicode form. File
    modes and line endings are not normalised, so keep case files as LF (see .gitattributes).
    """
    files = [path for path in folder.rglob("*") if path.is_symlink() or path.is_file()]
    entries = sorted((path.relative_to(folder).parts, path) for path in files)
    lines = [
        f"{unicodedata.normalize('NFC', '/'.join(parts))}\0{_entry_digest(path)}\n"
        for parts, path in entries
        if "/".join(parts) not in exclude
    ]
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def claim_digest(
    task: str,
    case: str,
    validity: str,
    requirement: str,
    justification: str,
    instruction_sha256: str,
    environment_sha256: str,
    files_sha256: str,
) -> str:
    """The digest a review signs: the claim and everything it rests on, and nothing about the review itself.

    The case's own name is part of it, so a copy of a reviewed case under another name is not a reviewed case.
    """
    claim = {
        "format": DIGEST_FORMAT,
        "task": task,
        "case": case,
        "validity": validity,
        "requirement": requirement,
        "justification": justification,
        "instruction_sha256": instruction_sha256,
        "environment_sha256": environment_sha256,
        "files_sha256": files_sha256,
    }
    return hashlib.sha256(json.dumps(claim, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _lookup(data: dict[str, object], dotted_key: str) -> object:
    value: object = data
    for part in dotted_key.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _text(data: dict[str, object], case_file: Path, dotted_key: str, choices: tuple[str, ...] = ()) -> str:
    value = _lookup(data, dotted_key)
    if not isinstance(value, str) or not value.strip():
        raise CaseError(f"{case_file}: {dotted_key} is missing or empty")
    if choices and value not in choices:
        raise CaseError(f"{case_file}: {dotted_key} must be one of {', '.join(choices)}, not {value!r}")
    return value


def _optional_text(data: dict[str, object], case_file: Path, dotted_key: str) -> str:
    value = _lookup(data, dotted_key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise CaseError(f"{case_file}: {dotted_key} must be text")
    return value.strip()


def _optional_date(data: dict[str, object], case_file: Path, dotted_key: str) -> str:
    """A day, as YYYY-MM-DD. TOML allows it quoted or bare, so both are read."""
    value = _lookup(data, dotted_key)
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        value = value.date()
    try:
        return value.isoformat() if isinstance(value, date) else date.fromisoformat(str(value)).isoformat()
    except ValueError as error:
        raise CaseError(f"{case_file}: {dotted_key} is not a date like 2027-01-31") from error


def _digest(data: dict[str, object], case_file: Path, dotted_key: str) -> str:
    value = _text(data, case_file, dotted_key)
    if len(value) != SHA256_HEX_LENGTH or any(char not in "0123456789abcdef" for char in value):
        raise CaseError(f"{case_file}: {dotted_key} is not a SHA-256 digest")
    return value


def _known_defect(data: dict[str, object], case_file: Path) -> tuple[str, str]:
    """The link and the expiry day. Written as plain text, or as a table with `url` and optional `expires`."""
    value = data.get("known_defect", "")
    if isinstance(value, str):
        return value.strip(), ""
    if not isinstance(value, dict):
        raise CaseError(f"{case_file}: known_defect must be text or a table with a url")
    return _text(data, case_file, "known_defect.url").strip(), _optional_date(data, case_file, "known_defect.expires")


def _review(data: dict[str, object], case_file: Path, schema_version: int) -> tuple[str, str, str, str, str]:
    """Status, reviewer, day, notes and the digest the review signed. A status that claims a review must back it."""
    status = _text(data, case_file, "review.status", (PROPOSED, REVIEWED, SYNTHETIC, RETIRED))
    if status == REVIEWED:
        _text(data, case_file, "review.reviewed_by")  # a reviewed claim names the person who reviewed it
    signed = ""
    if status in SIGNED and schema_version == SCHEMA_VERSION:
        signed = _digest(data, case_file, "review.content_sha256")
    return (
        status,
        _optional_text(data, case_file, "review.reviewed_by"),
        _optional_date(data, case_file, "review.reviewed_at"),
        _optional_text(data, case_file, "review.notes"),
        signed,
    )


def load_case(case_dir: Path) -> Case:
    case_file = case_dir / CASE_FILE
    if not case_file.is_file():
        raise CaseError(f"{case_dir}: {CASE_FILE} is missing, so this folder's claim and review are unknown")
    try:
        data = tomllib.loads(case_file.read_text())
    except (OSError, ValueError) as error:
        raise CaseError(f"{case_file}: cannot be read: {error}") from error
    schema_version = data.get("schema_version")
    if schema_version not in (SCHEMA_VERSION, LEGACY_SCHEMA_VERSION):
        raise CaseError(f"{case_file}: schema_version must be {SCHEMA_VERSION}, not {schema_version!r}")
    if not (case_dir / SOLVE_SCRIPT).is_file():
        raise CaseError(f"{case_dir}: {SOLVE_SCRIPT} is missing")
    for name in (case_dir.parent.name, case_dir.name):
        if not SAFE_NAME.fullmatch(name) or case_dir.name == RESERVED_CASE_NAME:
            raise CaseError(f"{case_dir}: {name!r} cannot be used as a task or case folder name")
    links = [path for path in case_dir.rglob("*") if path.is_symlink()]
    if links:
        raise CaseError(f"{links[0]}: a case may not contain links to other files")
    task = case_dir.parent.name
    validity = _text(data, case_file, "validity", (VALID, INVALID))
    requirement = _text(data, case_file, "requirement")
    justification = _text(data, case_file, "justification")
    instruction_sha256 = _digest(data, case_file, "task.instruction_sha256")
    environment_sha256 = _digest(data, case_file, "task.environment_sha256")
    known_defect, known_defect_expires = _known_defect(data, case_file)
    review_status, reviewed_by, reviewed_at, review_notes, reviewed_sha256 = _review(data, case_file, schema_version)
    if "resolution" in data:
        _text(data, case_file, "resolution.resolved_by")  # a resolution names the person who confirmed the fix
    return Case(
        id=f"{task}/{case_dir.name}",
        task=task,
        path=case_dir,
        schema_version=schema_version,
        validity=validity,
        requirement=requirement,
        justification=justification,
        known_defect=known_defect,
        known_defect_expires=known_defect_expires,
        resolved_by=_optional_text(data, case_file, "resolution.resolved_by"),
        resolved_at=_optional_date(data, case_file, "resolution.resolved_at"),
        resolved_revision=_optional_text(data, case_file, "resolution.revision"),
        review_status=review_status,
        reviewed_by=reviewed_by,
        reviewed_at=reviewed_at,
        review_notes=review_notes,
        reviewed_sha256=reviewed_sha256,
        content_sha256=claim_digest(
            task,
            case_dir.name,
            validity,
            requirement,
            justification,
            instruction_sha256,
            environment_sha256,
            tree_digest(case_dir, exclude=(CASE_FILE,)),
        ),
        instruction_sha256=instruction_sha256,
        environment_sha256=environment_sha256,
    )


def case_dirs(root: Path) -> tuple[Path, ...]:
    """Every case folder under `root`, as `<root>/<task>/<case>/`, in order.

    A task folder whose name starts with a dot (`.git`) is not a task. Every folder inside
    a task is a case, so a hidden one is refused by name and never quietly left out.
    """
    if not root.is_dir():
        return ()
    tasks = sorted(path for path in root.iterdir() if path.is_dir() and not path.name.startswith("."))
    return tuple(case for task in tasks for case in sorted(task.iterdir()) if case.is_dir())


def load_cases(root: Path) -> tuple[Case, ...]:
    """Load every case under `root`, ordered by id. A case folder with no case file is an error, never skipped."""
    return tuple(load_case(case_dir) for case_dir in case_dirs(root))
