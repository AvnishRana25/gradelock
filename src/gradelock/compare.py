"""Compare two replay records of the same cases: what changed between a base grader and a head grader.

A difference is blamed on the grader only when nothing else differs. If the case, the
task's instruction or environment, or the way the runs were made and judged is not the
same in both records, the pair is reported as incompatible instead of as a regression or
a fix. A comparison that compared nothing is never a pass.

`replay` answers "is this grader right about every case?". `compare` answers "what did
this change do to the grader?". A defect that was already there is not a regression, and
a new case that fails was never right: both are shown, and only `--require-head-pass`
makes them fail the comparison.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from gradelock import harbor, records, replay
from gradelock.records import RecordError as CompareError  # noqa: F401  (the name this module has always raised)

REGRESSION = "regression"  # graded correctly at base, wrongly at head
FIXED = "fixed"  # graded wrongly at base, correctly at head
STABLE_CORRECT = "stable_correct"
STABLE_DEFECT = "stable_defect"  # graded wrongly in both: a defect that was already there
NEWLY_INCONCLUSIVE = "newly_inconclusive"
PREVIOUSLY_INCONCLUSIVE = "previously_inconclusive"  # no verdict at base, graded correctly at head
WRONG_AT_HEAD = "wrong_at_head"  # no verdict at base, graded wrongly at head: not known to be a regression
STILL_INCONCLUSIVE = "still_inconclusive"
FLAKY = "flaky"
INCOMPATIBLE = "incompatible"  # something other than the grader differs, so the pair proves nothing
ADDED = "added"
ADDED_FAILING = "added_failing"  # not in the base record, and the head run failed on it
REMOVED = "removed"
NEWLY_UNENFORCED = "newly_unenforced"  # enforced at base and not at head, though the case's content is the same

CORRECT, WRONG, UNKNOWN = "correct", "wrong", "unknown"
TRANSITIONS = {
    (CORRECT, CORRECT): STABLE_CORRECT,
    (CORRECT, WRONG): REGRESSION,
    (CORRECT, UNKNOWN): NEWLY_INCONCLUSIVE,
    (WRONG, CORRECT): FIXED,
    (WRONG, WRONG): STABLE_DEFECT,
    (WRONG, UNKNOWN): NEWLY_INCONCLUSIVE,
    (UNKNOWN, CORRECT): PREVIOUSLY_INCONCLUSIVE,
    (UNKNOWN, WRONG): WRONG_AT_HEAD,
    (UNKNOWN, UNKNOWN): STILL_INCONCLUSIVE,
}
INCONCLUSIVE = (NEWLY_INCONCLUSIVE, STILL_INCONCLUSIVE, WRONG_AT_HEAD, FLAKY)
# Changes that leave the comparison unable to say the head grader is no worse than the base.
UNSETTLED = (*INCONCLUSIVE, INCOMPATIBLE, REMOVED, ADDED_FAILING, NEWLY_UNENFORCED)
NOT_A_PAIR = (ADDED, ADDED_FAILING, REMOVED, INCOMPATIBLE)
EXPLAINED_BY_HEAD = (REGRESSION, NEWLY_INCONCLUSIVE, STILL_INCONCLUSIVE, WRONG_AT_HEAD, FLAKY, ADDED_FAILING)
# What a reader must not miss, most serious first.
PROMINENT = (REGRESSION, ADDED_FAILING, REMOVED, NEWLY_UNENFORCED, INCOMPATIBLE)
ABSENT = "-"
UNRECORDED = "not recorded"
NAMES_SHOWN = 8
SETTING_CHARS_SHOWN = 300
TASK_PARTS = (
    ("instruction_sha256", "instruction differs"),
    ("environment_sha256", "environment differs"),
    # Without --build Harbor runs the image task.toml names, with the memory and time it allows.
    ("docker_image", "image (task.toml) differs"),
)
# What a solution runs under. A record from 0.2.0 on holds a digest of the run settings alone (context.py); an
# older one holds a digest of everything in task.toml outside its verifier, a description included.
RUN_SETTINGS = ("context_sha256", "run settings (task.toml) differ")
OLDER_SETTINGS = ("settings_sha256", "settings outside its verifier (task.toml) differ")
NOT_ENFORCED = (
    "not counted as a confirmed regression: the head run did not fail on this case, because it is not enforced "
    "(nobody has reviewed it, or a known defect excuses it)"
)
SUMMARY_KEYS = (
    "comparable",
    "enforced_comparable",
    "regressions",
    "unenforced_regressions",
    "existing_defects",
    "added_failing",
    "fixed",
    "stable_correct",
    "previously_inconclusive",
    "added",
    "removed",
    "newly_unenforced",
    "incompatible",
    "inconclusive",
    "policy_violations",
)


@dataclass(frozen=True)
class Change:
    case_id: str
    base: str  # the outcome at base, or "-" when the case was not there
    head: str
    change: str
    note: str = ""
    # Whether the head run itself failed on this row. A wrong verdict on a draft, or on a case
    # excused by a known defect, is a regression in name only: the claim was never confirmed.
    enforced: bool = True
    head_status: str = ""  # the head row's status; FAIL is a confirmed wrong verdict on an enforced case
    head_enforced: bool | None = None  # whether the case was enforced in the head run; None when not recorded


def _kind(outcome: str) -> str:
    if outcome in replay.CORRECT:
        return CORRECT
    return WRONG if outcome in replay.WRONG else UNKNOWN


def transition(base_outcome: str, head_outcome: str) -> str:
    """Name the change from one outcome to another. Flaky on either side is flaky."""
    if replay.FLAKY in (base_outcome, head_outcome):
        return FLAKY
    return TRANSITIONS[_kind(base_outcome), _kind(head_outcome)]


def _get(record: Mapping[str, object], table: str, key: str) -> object:
    """A recorded setting, or None when the record does not hold it. Missing is never the same as different."""
    value = record.get(table)
    return value.get(key) if isinstance(value, Mapping) else None


def _run_marks(record: Mapping[str, object]) -> list[tuple[object, object]]:
    """Of every run a record lists: whether it says it was a recording played back, and its verdict.

    Read from the runs themselves. `records.check` has already refused a record whose counts disagree with them.
    """
    runs = [run for row in record["results"] for run in row.get("runs") or []]
    return [((run.get("observation") or {}).get("recorded"), run.get("verdict")) for run in runs]


def _always(record: Mapping[str, object]) -> dict[str, object]:
    """What can change a verdict without the grader changing. A difference here always makes a pair incompatible."""
    return {
        "Harbor command": _get(record, "harbor", "command"),
        "Harbor arguments": tuple(_get(record, "harbor", "args") or ()),
        "Harbor version": _get(record, "harbor", "version"),
        "verdict rules (Gradelock's verdict engine)": records.engine(record),
        "whether full marks need a test report": bool(_get(record, "execution", "require_test_evidence")),
        "--require-complete-reports": bool(_get(record, "execution", "require_complete_reports")),
    }


def _when_strict(record: Mapping[str, object]) -> dict[str, object]:
    """What changes how much stands behind a verdict, or where it was made. Noted always; incompatible when strict."""
    return {
        "--repeat": _get(record, "execution", "repeat"),
        "--confirm": _get(record, "execution", "confirm"),
        "--enforce-all": _get(record, "execution", "enforce_all"),
        "machine architecture": _get(record, "host", "machine"),
        "operating system": _get(record, "host", "system"),
    }


def _differing(base: Mapping[str, object], head: Mapping[str, object]) -> list[str]:
    def text(value: object) -> str:  # a record is a file anyone can edit: what it says is printed as one clean line
        return UNRECORDED if value is None else harbor.printable(str(value), SETTING_CHARS_SHOWN)

    return [
        f"{name} ({text(base[name])} at base, {text(head[name])} at head)" for name in base if base[name] != head[name]
    ]


def notes(base: Mapping[str, object], head: Mapping[str, object]) -> tuple[str, ...]:
    """Differences between the two runs that do not stop a comparison unless it is strict. Never timestamps or paths."""
    found = _differing(_when_strict(base), _when_strict(head))
    return (f"the two runs differ in: {'; '.join(found)}",) if found else ()


def simulations(base: Mapping[str, object], head: Mapping[str, object]) -> tuple[str, ...]:
    """Which of the two records rest a verdict on a recording played back. Such a record is a simulation.

    What changed between two of them is a demonstration, and no evidence of a regression or of a fix.
    """
    found = []
    for name, record in (("base", base), ("head", head)):
        marks = _run_marks(record)
        counted = sum(recorded is True and verdict != harbor.UNDETERMINED for recorded, verdict in marks)
        if counted:
            found.append(f"the {name} record gives a verdict to {counted} recordings played back, of {len(marks)} runs")
    return tuple(found)


JUDGED = (replay.CORRECT_ACCEPT, replay.CORRECT_REJECT, replay.FALSE_ACCEPT, replay.FALSE_REJECT)


def _says_what_its_runs_were(record: Mapping[str, object]) -> bool:
    """Whether every run says it was a trial or a recording, and every verdict lists the runs it rests on.

    A verdict with no run listed says nothing either way: "no run is marked a recording" must not read as
    "every run was a trial".
    """
    silent = any(row.get("outcome") in JUDGED and not row.get("runs") for row in record["results"])
    return not silent and all(isinstance(recorded, bool) for recorded, _ in _run_marks(record))


def unsaid(base: Mapping[str, object], head: Mapping[str, object]) -> tuple[str, ...]:
    """Which records do not say, run by run, what a run was. 0.1.0 wrote no such mark: not known is not "none"."""
    return tuple(
        f"the {name} record does not say whether its runs were trials run then or recordings played back"
        for name, record in (("base", base), ("head", head))
        if not _says_what_its_runs_were(record)
    )


def _run_mismatch(base: Mapping[str, object], head: Mapping[str, object], strict: bool) -> str:
    """Why no pair from these two records can be set side by side; empty when they can."""
    found = _differing(_always(base), _always(head))
    found += _differing(_when_strict(base), _when_strict(head)) if strict else []
    if not found:
        return ""
    problem = (
        "the two runs used different Harbor settings or verdict rules, so their verdicts cannot be set side by side"
    )
    return f"{problem}: {'; '.join(found)}"


def _difference(
    base: Mapping[str, object],
    head: Mapping[str, object],
    base_row: Mapping[str, object],
    head_row: Mapping[str, object],
    strict: bool,
) -> str:
    """Why this pair of results cannot be compared; empty when it can."""
    task = str(base_row["case_id"]).split("/")[0]
    base_task, head_task = base["tasks"].get(task, {}), head["tasks"].get(task, {})
    both_hold_it = base_task.get(RUN_SETTINGS[0]) and head_task.get(RUN_SETTINGS[0])
    for key, part in (*TASK_PARTS, RUN_SETTINGS if both_hold_it else OLDER_SETTINGS):
        if base_task.get(key) != head_task.get(key):
            return f"the task's {part} between the two runs, so a different verdict may not be the grader's doing"
    is_reference = base_row["review"].get("state") == replay.CONTROL
    if (is_reference or strict) and base_task.get("solution_sha256") != head_task.get("solution_sha256"):
        whose = "" if is_reference else ", and every case's verdict is checked against its test report"
        return f"the reference solution differs between the two runs{whose}"
    if base_row["review"].get("content_sha256") != head_row["review"].get("content_sha256"):
        return "the case itself differs between the two runs: its solution, its files or its claim"
    return ""


def _head_facts(head_row: Mapping[str, object]) -> dict[str, object]:
    enforced = head_row.get("enforced")
    return {"head_status": head_row["status"], "head_enforced": enforced if isinstance(enforced, bool) else None}


def _pair(
    base: Mapping[str, object],
    head: Mapping[str, object],
    base_row: Mapping[str, object],
    head_row: Mapping[str, object],
    run_mismatch: str,
    strict: bool,
) -> Change:
    case_id, facts = base_row["case_id"], _head_facts(head_row)
    mismatch = run_mismatch or _difference(base, head, base_row, head_row, strict)
    if mismatch:
        return Change(case_id, base_row["outcome"], head_row["outcome"], INCOMPATIBLE, mismatch, **facts)
    kind = transition(base_row["outcome"], head_row["outcome"])
    dropped = base_row.get("enforced") is True and head_row.get("enforced") is False
    # A case the base run already failed counts too: recording a known defect against it is how a failure goes quiet.
    # A head run that reached no verdict keeps that name: it is unsettled already, and nobody unenforced the case.
    if dropped and kind not in (REGRESSION, *INCONCLUSIVE):
        note = (
            "it was enforced in the base run and is not in the head run, though the case's content is the same: "
            "a known defect was recorded against it, or its review no longer counts"
        )
        return Change(case_id, base_row["outcome"], head_row["outcome"], NEWLY_UNENFORCED, note, **facts)
    note = str(head_row.get("reason", "")) if kind in EXPLAINED_BY_HEAD else ""
    confirmed = kind != REGRESSION or head_row["status"] == replay.FAIL
    if not confirmed:
        note = f"{note}; {NOT_ENFORCED}" if note else NOT_ENFORCED
    return Change(case_id, base_row["outcome"], head_row["outcome"], kind, note, confirmed, **facts)


def compare(base: Mapping[str, object], head: Mapping[str, object], strict: bool = False) -> tuple[Change, ...]:
    """One change per case seen in either record, ordered by case id.

    `strict` also refuses to pair runs that differ in how often a solution was run, on what
    machine, or in the reference solution: see the compatibility table in docs/RECORDS.md.
    """
    base, head = records.check(base, "the base"), records.check(head, "the head")
    run_mismatch = _run_mismatch(base, head, strict)
    base_rows = {row["case_id"]: row for row in base["results"]}
    head_rows = {row["case_id"]: row for row in head["results"]}
    changes: tuple[Change, ...] = ()
    for case_id in sorted(set(base_rows) | set(head_rows)):
        base_row, head_row = base_rows.get(case_id), head_rows.get(case_id)
        if base_row is None:
            failing = head_row["status"] == replay.FAIL
            note = str(head_row.get("reason", "")) if failing else ""
            kind = ADDED_FAILING if failing else ADDED
            change = Change(case_id, ABSENT, head_row["outcome"], kind, note, **_head_facts(head_row))
        elif head_row is None:
            note = "it was enforced in the base run" if base_row.get("enforced") is True else ""
            change = Change(case_id, base_row["outcome"], ABSENT, REMOVED, note)
        else:
            change = _pair(base, head, base_row, head_row, run_mismatch, strict)
        changes = (*changes, change)
    return changes


def summary(changes: Sequence[Change], unmet: Sequence[str] = ()) -> dict[str, int]:
    """The comparison in numbers. The terminal report, the Markdown report and comparison.json all print this."""

    def count(*kinds: str) -> int:
        return sum(change.change in kinds for change in changes)

    pairs = [change for change in changes if change.change not in NOT_A_PAIR]
    counts = {
        "comparable": len(pairs),
        "enforced_comparable": sum(change.head_enforced is True for change in pairs),
        "regressions": sum(change.change == REGRESSION and change.enforced for change in changes),
        "unenforced_regressions": sum(change.change == REGRESSION and not change.enforced for change in changes),
        "existing_defects": count(STABLE_DEFECT),
        "added_failing": count(ADDED_FAILING),
        "fixed": count(FIXED),
        "stable_correct": count(STABLE_CORRECT),
        "previously_inconclusive": count(PREVIOUSLY_INCONCLUSIVE),
        "added": count(ADDED),
        "removed": count(REMOVED),
        "newly_unenforced": count(NEWLY_UNENFORCED),
        "incompatible": count(INCOMPATIBLE),
        "inconclusive": count(*INCONCLUSIVE),
        "policy_violations": len(unmet),
    }
    return {key: counts[key] for key in SUMMARY_KEYS}


def head_failures(changes: Sequence[Change]) -> tuple[str, ...]:
    """The cases the head run failed on, whatever the base run showed: what --require-head-pass looks at."""
    return tuple(change.case_id for change in changes if change.head_status == replay.FAIL)


def violations(changes: Sequence[Change], require_comparable: bool = False) -> tuple[str, ...]:
    """Why the comparison cannot be relied on as a check, under --require-comparable-cases. Empty when it can."""
    if not require_comparable:
        return ()
    found = []
    if not summary(changes)["enforced_comparable"]:
        found.append("no enforced case is in both records and comparable, so the comparison checked nothing")
    for kind, what in (
        (INCOMPATIBLE, "cannot be compared"),
        (REMOVED, "in the base record and not in the head record"),
        (NEWLY_UNENFORCED, "enforced at base and not at head"),
    ):
        names = [change.case_id for change in changes if change.change == kind]
        more = f" and {len(names) - NAMES_SHOWN} more" if len(names) > NAMES_SHOWN else ""
        if names:
            found.append(f"{len(names)} {what}: {', '.join(names[:NAMES_SHOWN])}{more}")
    return tuple(found)


def exit_code(changes: Sequence[Change], unmet: Sequence[str] = (), require_head_pass: bool = False) -> int:
    """1: a confirmed failure under the policy chosen. 2: the comparison cannot vouch for the head grader. 0: neither.

    A comparison in which no case could be set side by side is 2, whatever else is in it.
    """
    if any(change.change == REGRESSION and change.enforced for change in changes):
        return replay.EXIT_REGRESSION
    if require_head_pass and head_failures(changes):
        return replay.EXIT_REGRESSION
    unsettled = any(change.change in (*UNSETTLED, REGRESSION) for change in changes)
    # A task's reference solution is the control, not a case: two records that share only that compared nothing.
    control = f"/{replay.REFERENCE}"
    nothing_compared = all(change.change in NOT_A_PAIR or change.case_id.endswith(control) for change in changes)
    return replay.EXIT_UNDETERMINED if unsettled or nothing_compared or unmet else replay.EXIT_OK
