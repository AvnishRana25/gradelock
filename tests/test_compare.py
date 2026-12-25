"""Tests for comparing two replay records: what changed between a base grader and a head grader."""

from itertools import product

import pytest

from gradelock import compare, replay

CASE = "task/the-case"
CORRECT = ("correct_accept", "correct_reject")
WRONG = ("false_accept", "false_reject")
UNKNOWN = ("inconclusive", "infra_failure", "stale", "unsupported", "skipped")
OUTCOMES = (*CORRECT, *WRONG, "flaky", *UNKNOWN)


def expected_change(base: str, head: str) -> str:
    """The transition table, written out again by hand so the test does not just read the code's own table."""
    if "flaky" in (base, head):
        return "flaky"
    if base in CORRECT:
        return "stable_correct" if head in CORRECT else "regression" if head in WRONG else "newly_inconclusive"
    if base in WRONG:
        return "fixed" if head in CORRECT else "stable_defect" if head in WRONG else "newly_inconclusive"
    return "still_inconclusive" if head in UNKNOWN else "previously_inconclusive"


def row(outcome: str, case_id: str = CASE, content: str = "c" * 64, reason: str = "", state: str = "current") -> dict:
    return {
        "case_id": case_id,
        "outcome": outcome,
        "reason": reason,
        "review": {"state": state, "content_sha256": content},
    }


def record(*rows: dict, **changes: object) -> dict:
    task = {"instruction_sha256": "i" * 64, "environment_sha256": "e" * 64, "solution_sha256": "s" * 64}
    base = {
        "schema_version": 2,
        "harbor": {"command": "harbor", "args": []},
        "execution": {"require_test_evidence": False},
        "tasks": {"task": {**task, **changes.pop("task", {})}},
        "results": list(rows),
    }
    return {**base, **changes}


@pytest.mark.parametrize(("base", "head"), list(product(OUTCOMES, OUTCOMES)))
def test_every_pair_of_outcomes_is_named(base: str, head: str) -> None:
    (change,) = compare.compare(record(row(base)), record(row(head)))

    assert (change.case_id, change.base, change.head) == (CASE, base, head)
    assert change.change == expected_change(base, head) == compare.transition(base, head)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("stable_correct", replay.EXIT_OK),
        ("fixed", replay.EXIT_OK),
        ("stable_defect", replay.EXIT_OK),  # nothing got worse; the defect is replay's to report
        ("previously_inconclusive", replay.EXIT_OK),
        ("added", replay.EXIT_OK),
        ("regression", replay.EXIT_REGRESSION),
        ("newly_inconclusive", replay.EXIT_UNDETERMINED),
        ("still_inconclusive", replay.EXIT_UNDETERMINED),
        ("flaky", replay.EXIT_UNDETERMINED),
        ("incompatible", replay.EXIT_UNDETERMINED),
        ("removed", replay.EXIT_UNDETERMINED),
    ],
)
def test_the_exit_code_for_each_kind_of_change(change: str, code: int) -> None:
    assert compare.exit_code([compare.Change(CASE, "-", "-", change)]) == code


def test_a_regression_outranks_everything_else() -> None:
    changes = [compare.Change("t/a", "-", "-", "flaky"), compare.Change("t/b", "-", "-", "regression")]

    assert compare.exit_code(changes) == replay.EXIT_REGRESSION
    assert compare.exit_code([]) == replay.EXIT_OK


def test_cases_in_only_one_record_are_added_or_removed() -> None:
    base = record(row("correct_reject", "task/gone"), row("correct_reject", "task/kept"))
    head = record(row("correct_reject", "task/kept"), row("false_accept", "task/new"))

    changes = compare.compare(base, head)

    assert [(change.case_id, change.base, change.head, change.change) for change in changes] == [
        ("task/gone", "correct_reject", "-", "removed"),
        ("task/kept", "correct_reject", "correct_reject", "stable_correct"),
        ("task/new", "-", "false_accept", "added"),
    ]


def test_a_regression_carries_the_reason_the_head_run_gave() -> None:
    head = record(row("false_accept", reason="reward 1, 2 of 2 tests reported"))

    (change,) = compare.compare(record(row("correct_reject", reason="reward 0")), head)

    assert (change.change, change.note) == ("regression", "reward 1, 2 of 2 tests reported")


@pytest.mark.parametrize(
    ("head_changes", "words"),
    [
        ({"harbor": {"command": "other-harbor", "args": []}}, "different Harbor settings"),
        ({"harbor": {"command": "harbor", "args": ["--force-build"]}}, "different Harbor settings"),
        ({"execution": {"require_test_evidence": True}}, "different Harbor settings"),
        ({"task": {"instruction_sha256": "x" * 64}}, "task's instruction differs"),
        ({"task": {"environment_sha256": "x" * 64}}, "task's environment differs"),
    ],
)
def test_a_pair_that_differs_in_more_than_the_grader_proves_nothing(head_changes: dict, words: str) -> None:
    """Called a regression, this would blame the grader for a change in the task or in how it was run."""
    (change,) = compare.compare(record(row("correct_reject")), record(row("false_accept"), **head_changes))

    assert change.change == "incompatible" and words in change.note


def test_a_case_whose_own_content_differs_between_the_runs_is_incompatible() -> None:
    head = record(row("false_accept", content="d" * 64))

    (change,) = compare.compare(record(row("correct_reject")), head)

    assert change.change == "incompatible" and "the case itself differs" in change.note


def test_a_reference_solution_that_differs_between_the_runs_is_incompatible() -> None:
    reference = "task/(reference)"
    base = record(row("correct_accept", reference, state="control"), row("correct_reject"))
    head = record(row("false_reject", reference, state="control"), row("correct_reject"), task={"solution_sha256": "x"})

    by_case = {change.case_id: change for change in compare.compare(base, head)}

    assert by_case[reference].change == "incompatible" and "reference solution differs" in by_case[reference].note
    assert by_case[CASE].change == "stable_correct"  # a case does not use the reference solution's files


@pytest.mark.parametrize("bad", [{"schema_version": 1, "results": []}, {}, [], "text"])
def test_a_record_of_another_schema_is_refused_not_guessed_at(bad: object) -> None:
    with pytest.raises(compare.CompareError, match="only schema 2 can be compared"):
        compare.compare(record(row("correct_reject")), bad)
