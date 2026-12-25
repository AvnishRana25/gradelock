"""Compare two replay records of the same cases: what changed between a base grader and a head grader.

A difference is blamed on the grader only when nothing else differs. If the case, the
task's instruction or environment, or the way Harbor was run is not the same in both
records, the pair is reported as incompatible instead of as a regression or a fix.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from gradelock import replay

RECORD_SCHEMA_VERSION = 2

REGRESSION = "regression"  # graded correctly at base, wrongly at head
FIXED = "fixed"  # graded wrongly at base, correctly at head
STABLE_CORRECT = "stable_correct"
STABLE_DEFECT = "stable_defect"  # graded wrongly in both: a defect that is still there
NEWLY_INCONCLUSIVE = "newly_inconclusive"
PREVIOUSLY_INCONCLUSIVE = "previously_inconclusive"  # no verdict at base, graded correctly at head
WRONG_AT_HEAD = "wrong_at_head"  # no verdict at base, graded wrongly at head: not known to be a regression
STILL_INCONCLUSIVE = "still_inconclusive"
FLAKY = "flaky"
INCOMPATIBLE = "incompatible"  # something other than the grader differs, so the pair proves nothing
ADDED = "added"
REMOVED = "removed"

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
# Changes that leave the comparison unable to say the head grader is no worse than the base.
UNSETTLED = (NEWLY_INCONCLUSIVE, STILL_INCONCLUSIVE, WRONG_AT_HEAD, FLAKY, INCOMPATIBLE, REMOVED)
EXPLAINED_BY_HEAD = (REGRESSION, NEWLY_INCONCLUSIVE, STILL_INCONCLUSIVE, WRONG_AT_HEAD, FLAKY)
ABSENT = "-"
TASK_PARTS = (
    ("instruction_sha256", "instruction"),
    ("environment_sha256", "environment"),
    # Without --build Harbor runs the image task.toml names, with the memory and time it allows.
    ("docker_image", "image (task.toml)"),
    ("settings_sha256", "settings outside its verifier (task.toml)"),
)
NOT_ENFORCED = (
    "not counted as a confirmed regression: the head run did not fail on this case, because it is not enforced "
    "(nobody has reviewed it, or a known defect excuses it)"
)


class CompareError(Exception):
    """A record cannot be compared: it is not a replay record of the schema this version writes."""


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


def _kind(outcome: str) -> str:
    if outcome in replay.CORRECT:
        return CORRECT
    return WRONG if outcome in replay.WRONG else UNKNOWN


def transition(base_outcome: str, head_outcome: str) -> str:
    """Name the change from one outcome to another. Flaky on either side is flaky."""
    if replay.FLAKY in (base_outcome, head_outcome):
        return FLAKY
    return TRANSITIONS[_kind(base_outcome), _kind(head_outcome)]


def _checked(record: Mapping[str, object], name: str) -> Mapping[str, object]:
    version = record.get("schema_version") if isinstance(record, Mapping) else None
    if version != RECORD_SCHEMA_VERSION:
        raise CompareError(
            f"the {name} record has results schema {version!r}; only schema {RECORD_SCHEMA_VERSION} can be compared. "
            "Replay it again with this version"
        )
    return record


def _settings(record: Mapping[str, object]) -> tuple[object, ...]:
    """What about the way Harbor was run can change a verdict without the grader changing."""
    harbor, execution = record["harbor"], record["execution"]
    return harbor["command"], tuple(harbor["args"]), execution["require_test_evidence"]


def _difference(
    base: Mapping[str, object],
    head: Mapping[str, object],
    base_row: Mapping[str, object],
    head_row: Mapping[str, object],
) -> str:
    """Why this pair of results cannot be compared; empty when it can."""
    task = str(base_row["case_id"]).split("/")[0]
    base_task, head_task = base["tasks"].get(task, {}), head["tasks"].get(task, {})
    for key, part in TASK_PARTS:
        if base_task.get(key) != head_task.get(key):
            return (
                f"the task's {part} differs between the two runs, so a different verdict may not be the grader's doing"
            )
    is_reference = base_row["review"].get("state") == replay.CONTROL
    if is_reference and base_task.get("solution_sha256") != head_task.get("solution_sha256"):
        return "the reference solution differs between the two runs"
    if base_row["review"].get("content_sha256") != head_row["review"].get("content_sha256"):
        return "the case itself differs between the two runs: its solution, its files or its claim"
    return ""


def compare(base: Mapping[str, object], head: Mapping[str, object]) -> tuple[Change, ...]:
    """One change per case seen in either record, ordered by case id."""
    base, head = _checked(base, "base"), _checked(head, "head")
    settings_differ = _settings(base) != _settings(head)
    base_rows = {row["case_id"]: row for row in base["results"]}
    head_rows = {row["case_id"]: row for row in head["results"]}
    changes: tuple[Change, ...] = ()
    for case_id in sorted(set(base_rows) | set(head_rows)):
        base_row, head_row = base_rows.get(case_id), head_rows.get(case_id)
        if base_row is None:
            change = Change(case_id, ABSENT, head_row["outcome"], ADDED)
        elif head_row is None:
            change = Change(case_id, base_row["outcome"], ABSENT, REMOVED)
        else:
            mismatch = (
                "the two runs used different Harbor settings, so their verdicts cannot be set side by side"
                if settings_differ
                else _difference(base, head, base_row, head_row)
            )
            kind = INCOMPATIBLE if mismatch else transition(base_row["outcome"], head_row["outcome"])
            note = mismatch or (str(head_row.get("reason", "")) if kind in EXPLAINED_BY_HEAD else "")
            enforced = kind != REGRESSION or head_row.get("status") == replay.FAIL
            if not enforced:
                note = f"{note}; {NOT_ENFORCED}" if note else NOT_ENFORCED
            change = Change(case_id, base_row["outcome"], head_row["outcome"], kind, note, enforced)
        changes = (*changes, change)
    return changes


def exit_code(changes: Sequence[Change]) -> int:
    """1: a regression the head run failed on. 2: the comparison cannot vouch for the head grader. 0: neither."""
    if any(change.change == REGRESSION and change.enforced for change in changes):
        return replay.EXIT_REGRESSION
    unsettled = any(change.change in (*UNSETTLED, REGRESSION) for change in changes)
    return replay.EXIT_UNDETERMINED if unsettled else replay.EXIT_OK
