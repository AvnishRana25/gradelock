"""Cases: a solution to a task, plus a claim about whether it meets the task's instruction.

A case lives in its own folder, `<cases>/<task>/<case>/`, outside the task folder:

    case.toml   the claim, the reason for it, and who reviewed it
    solve.sh    the solution (any other files here are copied in beside it)

The claim is made against the task's instruction, never against its grader. The grader is
the thing under test, so a case does not pin it.

A review signs a digest of everything the claim rests on: the solution files, the claim, its
reason, the instruction and environment it was judged against, and the tests the case says
must show the verdict (`[expectation]`), when it names any. Change any of them and the
review no longer applies. The `[review]` table, the known-defect record and the recorded
execution context are left out of the digest, so recording a review, resolving a defect or
acknowledging a change of memory or timeout does not undo the review.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
import unicodedata
from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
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
CONTEXT_TABLE = "context"
CONTEXT_NOTES = ("acknowledged_by", "acknowledged_at")  # who recorded the context, and when; not settings
RESOLVED_ON_EVIDENCE = "evidence"  # a replay record showed the known defect fixed
RESOLVED_ON_WORD = "manual"  # a person said so, with no run behind it
RESOLUTION_KINDS = (RESOLVED_ON_EVIDENCE, RESOLVED_ON_WORD)
SIGNED = (REVIEWED, SYNTHETIC)  # the statuses that carry a content digest and are enforced
# What a case's review is worth right now.
CURRENT = "current"
CHANGED = "changed"  # the content no longer matches the digest the review signed
LEGACY = "legacy"  # reviewed under schema 1, which signed nothing
UNREVIEWED = "unreviewed"
SHA256_HEX_LENGTH = 64
MAX_TEST_ID_CHARS = 2000  # a longer test id is not an id
MAX_NAMED_TESTS = 500  # in one case's [expectation], all its lists together
EXPECTATION_TABLE = "expectation"
REQUIRED_FAIL, REQUIRED_FAIL_ANY = "required_fail", "required_fail_any"
REQUIRED_PASS, REQUIRED_RUN = "required_pass", "required_run"
EXPECTATION_KEYS = (REQUIRED_FAIL, REQUIRED_FAIL_ANY, REQUIRED_PASS, REQUIRED_RUN)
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
class Expectation:
    """The tests a case says must show its verdict. Empty when the case names none: only the outcome is checked."""

    required_fail: tuple[str, ...] = ()  # each must have run and failed
    required_fail_any: tuple[tuple[str, ...], ...] = ()  # groups: at least one test of each must have run and failed
    required_pass: tuple[str, ...] = ()  # each must have run and passed
    required_run: tuple[str, ...] = ()  # each must have run, whatever it showed

    def names(self) -> tuple[str, ...]:
        grouped = (name for group in self.required_fail_any for name in group)
        return tuple(dict.fromkeys((*self.required_fail, *grouped, *self.required_pass, *self.required_run)))

    def __bool__(self) -> bool:
        return bool(self.names())

    def signed(self) -> dict[str, object]:
        """What a review signs of it. The order the names were written in is not part of it."""
        fields = {
            REQUIRED_FAIL: sorted(self.required_fail),
            REQUIRED_FAIL_ANY: sorted(sorted(group) for group in self.required_fail_any),
            REQUIRED_PASS: sorted(self.required_pass),
            REQUIRED_RUN: sorted(self.required_run),
        }
        return {key: value for key, value in fields.items() if value}


NO_EXPECTATION = Expectation()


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
    resolved_kind: str  # evidence (a replay record showed the fix), manual (a person's word), or empty: not recorded
    review_status: str  # proposed, reviewed, synthetic or retired, as written in the file
    reviewed_by: str
    reviewed_at: str
    review_notes: str
    reviewed_sha256: str  # the content digest the review signed; empty when it signed none
    content_sha256: str  # the digest of the case as it is on disk now
    instruction_sha256: str  # the instruction the claim was judged against
    environment_sha256: str  # the environment the solution was written for
    expectation: Expectation = field(default=NO_EXPECTATION)  # the tests that must show the verdict, if any are named
    # The task's run settings when the case was last looked at; None when none are on record. Not signed (context.py).
    context: Mapping[str, str] | None = None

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
    expectation: Mapping[str, object] | None = None,
) -> str:
    """The digest a review signs: the claim and everything it rests on, and nothing about the review itself.

    The case's own name is part of it, so a copy of a reviewed case under another name is not a reviewed case.
    A case that names no test signs exactly what it signed before expectations existed.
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
        **({EXPECTATION_TABLE: expectation} if expectation else {}),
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


def _context(data: dict[str, object], case_file: Path) -> dict[str, str] | None:
    """The run settings on record, without the note of who recorded them. None when the case records none."""
    table = data.get(CONTEXT_TABLE)
    if table is None:
        return None
    if not isinstance(table, dict):
        raise CaseError(f"{case_file}: {CONTEXT_TABLE} must be a table")
    for key, value in table.items():
        if not isinstance(value, str):
            raise CaseError(f"{case_file}: {CONTEXT_TABLE}.{key} must be text")
    return {key: table[key] for key in sorted(table) if key not in CONTEXT_NOTES}


def _resolution(data: dict[str, object], case_file: Path) -> tuple[str, str, str, str]:
    """Who recorded the known defect as fixed, when, at which grader revision, and on what: evidence or their word.

    A resolution written by 0.1.0 does not say on what, and that stays empty: it is not guessed.
    """
    if "resolution" not in data:
        return "", "", "", ""
    kind = _optional_text(data, case_file, "resolution.kind")
    if kind and kind not in RESOLUTION_KINDS:
        raise CaseError(f"{case_file}: resolution.kind must be one of {', '.join(RESOLUTION_KINDS)}, not {kind!r}")
    if _lookup(data, "resolution.content_sha256") is not None:
        _digest(data, case_file, "resolution.content_sha256")
    return (
        _text(data, case_file, "resolution.resolved_by").strip(),  # a resolution names who confirmed the fix
        _optional_date(data, case_file, "resolution.resolved_at"),
        _optional_text(data, case_file, "resolution.revision"),
        kind,
    )


def _known_defect(data: dict[str, object], case_file: Path) -> tuple[str, str]:
    """The link and the expiry day. Written as plain text, or as a table with `url` and optional `expires`."""
    value = data.get("known_defect", "")
    if isinstance(value, str):
        return value.strip(), ""
    if not isinstance(value, dict):
        raise CaseError(f"{case_file}: known_defect must be text or a table with a url")
    return _text(data, case_file, "known_defect.url").strip(), _optional_date(data, case_file, "known_defect.expires")


def _test_ids(value: object, where: str, key: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise CaseError(f"{where}: {EXPECTATION_TABLE}.{key} must be a list of test ids")
    for name in value:
        if not isinstance(name, str) or not name.strip() or len(name) > MAX_TEST_ID_CHARS:
            limit = f"text of 1 to {MAX_TEST_ID_CHARS} characters, written as the grader's report lists them"
            raise CaseError(f"{where}: {EXPECTATION_TABLE}.{key} holds something else than test ids, which are {limit}")
    twice = sorted(name for name, count in Counter(value).items() if count > 1)
    if twice:
        raise CaseError(f"{where}: {EXPECTATION_TABLE}.{key} names {twice[0]!r} twice")
    return tuple(value)


def _groups(value: object, where: str) -> tuple[tuple[str, ...], ...]:
    """One group written as a list of ids, or several written as a list of such lists."""
    if isinstance(value, list) and value and all(isinstance(group, list) for group in value):
        groups = tuple(_test_ids(group, where, REQUIRED_FAIL_ANY) for group in value)
    elif isinstance(value, list) and not any(isinstance(group, list) for group in value):
        groups = (_test_ids(value, where, REQUIRED_FAIL_ANY),)
    else:
        groups = ((),)
    if not all(groups):
        raise CaseError(
            f"{where}: {EXPECTATION_TABLE}.{REQUIRED_FAIL_ANY} must be a list of test ids, or a list of groups of them"
        )
    return groups


def parse_expectation(table: object, validity: str, where: object) -> Expectation:
    """Read an `[expectation]` table. One that cannot mean what it says is an error, never a weaker check."""
    if not isinstance(table, dict):
        raise CaseError(f"{where}: [{EXPECTATION_TABLE}] must be a table")
    unknown = sorted(set(table) - set(EXPECTATION_KEYS))
    if unknown:
        raise CaseError(
            f"{where}: [{EXPECTATION_TABLE}] has no key {unknown[0]!r}; its keys are {', '.join(EXPECTATION_KEYS)}"
        )
    lists = [value for value in table.values() if isinstance(value, list)]
    named = sum(len(item) if isinstance(item, list) else 1 for value in lists for item in value)
    if (
        named > MAX_NAMED_TESTS
    ):  # every name is looked up in every report: a case file must not be able to stall a check
        raise CaseError(
            f"{where}: [{EXPECTATION_TABLE}] names more than {MAX_NAMED_TESTS} tests. A case is about one requirement"
        )
    expects = Expectation(
        required_fail=_test_ids(table.get(REQUIRED_FAIL, []), where, REQUIRED_FAIL),
        required_fail_any=_groups(table[REQUIRED_FAIL_ANY], where) if REQUIRED_FAIL_ANY in table else (),
        required_pass=_test_ids(table.get(REQUIRED_PASS, []), where, REQUIRED_PASS),
        required_run=_test_ids(table.get(REQUIRED_RUN, []), where, REQUIRED_RUN),
    )
    must_fail = {*expects.required_fail, *(name for group in expects.required_fail_any for name in group)}
    if validity == VALID and must_fail:
        raise CaseError(f"{where}: a valid case cannot expect a test to fail; name the tests it must pass")
    if validity == INVALID and not must_fail:
        needed = f"{REQUIRED_FAIL} or {REQUIRED_FAIL_ANY}"
        raise CaseError(f"{where}: an invalid case's [{EXPECTATION_TABLE}] must name a test that must fail ({needed})")
    if not expects:
        raise CaseError(f"{where}: [{EXPECTATION_TABLE}] must name at least one test")
    both = sorted(must_fail & set(expects.required_pass))
    if both:
        raise CaseError(f"{where}: {both[0]!r} is in both {REQUIRED_FAIL} and {REQUIRED_PASS}")
    return expects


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


def _read_case_file(case_dir: Path) -> tuple[Path, dict, int]:
    """The case file, what it holds and its schema version, or an error that says what is wrong with it."""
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
    return case_file, data, schema_version


def _check_folder(case_dir: Path) -> None:
    """A case is a plain folder with a safe name, a solution script and no links."""
    if not (case_dir / SOLVE_SCRIPT).is_file():
        raise CaseError(f"{case_dir}: {SOLVE_SCRIPT} is missing")
    for name in (case_dir.parent.name, case_dir.name):
        if not SAFE_NAME.fullmatch(name) or case_dir.name == RESERVED_CASE_NAME:
            raise CaseError(f"{case_dir}: {name!r} cannot be used as a task or case folder name")
    for folder in (case_dir.parent, case_dir):
        if folder.is_symlink():  # a command that rewrites the case would write wherever the link points
            raise CaseError(f"{folder} is a link. A case is kept in a folder of its own, inside its cases folder")
    links = [path for path in case_dir.rglob("*") if path.is_symlink()]
    if links:
        raise CaseError(f"{links[0]}: a case may not contain links to other files")


def load_case(case_dir: Path) -> Case:
    case_file, data, schema_version = _read_case_file(case_dir)
    _check_folder(case_dir)
    task = case_dir.parent.name
    validity = _text(data, case_file, "validity", (VALID, INVALID))
    requirement = _text(data, case_file, "requirement")
    justification = _text(data, case_file, "justification")
    instruction_sha256 = _digest(data, case_file, "task.instruction_sha256")
    environment_sha256 = _digest(data, case_file, "task.environment_sha256")
    known_defect, known_defect_expires = _known_defect(data, case_file)
    review_status, reviewed_by, reviewed_at, review_notes, reviewed_sha256 = _review(data, case_file, schema_version)
    resolved_by, resolved_at, resolved_revision, resolved_kind = _resolution(data, case_file)
    expects = NO_EXPECTATION
    if EXPECTATION_TABLE in data:
        expects = parse_expectation(data[EXPECTATION_TABLE], validity, case_file)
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
        resolved_by=resolved_by,
        resolved_at=resolved_at,
        resolved_revision=resolved_revision,
        resolved_kind=resolved_kind,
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
            expects.signed(),
        ),
        instruction_sha256=instruction_sha256,
        environment_sha256=environment_sha256,
        expectation=expects,
        context=_context(data, case_file),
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
