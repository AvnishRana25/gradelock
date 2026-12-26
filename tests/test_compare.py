"""Tests for comparing two replay records: what changed between a base grader and a head grader."""

import json
from itertools import product
from pathlib import Path

import pytest

from gradelock import compare, records, replay, report

FROM_0_1_0 = Path(__file__).parent / "data" / "results-0.1.0.json"  # written by Gradelock 0.1.0, paths shortened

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
    if head in UNKNOWN:
        return "still_inconclusive"
    return "previously_inconclusive" if head in CORRECT else "wrong_at_head"


def row(
    outcome: str,
    case_id: str = CASE,
    content: str = "c" * 64,
    reason: str = "",
    state: str = "current",
    status: str | None = None,
    **more: object,
) -> dict:
    by_outcome = {**dict.fromkeys(CORRECT, "pass"), **dict.fromkeys(WRONG, "FAIL"), "flaky": "flaky"}
    return {
        "case_id": case_id,
        "outcome": outcome,
        "status": status or by_outcome.get(outcome, "undetermined"),
        "reason": reason,
        "review": {"state": state, "content_sha256": content},
        **more,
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
        ("added", replay.EXIT_UNDETERMINED),  # by itself: nothing was in both records, so nothing was compared
        ("added_failing", replay.EXIT_UNDETERMINED),  # the head run failed on it, and the base run cannot say why
        ("newly_unenforced", replay.EXIT_UNDETERMINED),
        ("regression", replay.EXIT_REGRESSION),
        ("newly_inconclusive", replay.EXIT_UNDETERMINED),
        ("wrong_at_head", replay.EXIT_UNDETERMINED),  # the base run cannot say it was ever right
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
    assert compare.exit_code([]) == replay.EXIT_UNDETERMINED  # a comparison of nothing is never a pass


def test_cases_in_only_one_record_are_added_or_removed() -> None:
    base = record(row("correct_reject", "task/gone"), row("correct_reject", "task/kept"))
    head = record(row("correct_reject", "task/kept"), row("false_accept", "task/new"), row("correct_reject", "task/ok"))

    changes = compare.compare(base, head)

    assert [(change.case_id, change.base, change.head, change.change) for change in changes] == [
        ("task/gone", "correct_reject", "-", "removed"),
        ("task/kept", "correct_reject", "correct_reject", "stable_correct"),
        ("task/new", "-", "false_accept", "added_failing"),
        ("task/ok", "-", "correct_reject", "added"),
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
    with pytest.raises(compare.CompareError, match="this version reads schema 2 and 3"):
        compare.compare(record(row("correct_reject")), bad)


@pytest.mark.parametrize("status", ["suspect", "known"])
def test_a_regression_the_head_run_did_not_fail_on_is_listed_and_is_not_exit_1(status: str) -> None:
    """Exit code 1 is for a confirmed wrong verdict on an enforced case. A draft's claim may itself be wrong."""
    base = record(row("correct_reject", state="unreviewed"))
    head = record(row("false_accept", state="unreviewed", status=status, reason="reward 1"))

    (change,) = changes = compare.compare(base, head)

    assert (change.change, change.enforced) == ("regression", False)
    assert "not enforced" in change.note and "reward 1" in change.note
    assert compare.exit_code(changes) == replay.EXIT_UNDETERMINED


def test_a_regression_the_head_run_failed_on_is_exit_1() -> None:
    changes = compare.compare(record(row("correct_reject")), record(row("false_accept", status="FAIL")))

    assert changes[0].enforced is True and compare.exit_code(changes) == replay.EXIT_REGRESSION


@pytest.mark.parametrize(
    "setting",
    [{"docker_image": "example/image:2"}, {"settings_sha256": "f" * 64}],
    ids=["another image", "another memory limit or timeout"],
)
def test_a_task_run_in_a_different_environment_is_incompatible(setting: dict) -> None:
    """Without --build Harbor runs the image task.toml names. A new image can change a verdict by itself."""
    base = record(row("correct_reject"), task={"docker_image": "example/image:1", "settings_sha256": "0" * 64})
    head = record(row("false_accept"), task={"docker_image": "example/image:1", "settings_sha256": "0" * 64, **setting})

    (change,) = compare.compare(base, head)

    assert change.change == "incompatible" and "task.toml" in change.note


def test_a_wrong_verdict_at_head_is_not_vouched_for_just_because_the_base_run_gave_none() -> None:
    """A base run lost to an outage used to make compare exit 0 on a head run that failed."""
    base = record(row("infra_failure", status="undetermined"))
    head = record(row("false_accept", status="FAIL", reason="reward 1, 3 of 3 tests reported"))

    (change,) = compare.compare(base, head)

    assert (change.change, compare.exit_code([change])) == ("wrong_at_head", replay.EXIT_UNDETERMINED)
    assert "reward 1" in change.note


# What 0.1.0 let through.


def test_two_records_with_no_results_are_refused() -> None:
    with pytest.raises(compare.CompareError, match="lists no result"):
        compare.compare(record(), record())


def test_a_comparison_in_which_no_case_is_in_both_records_is_never_a_pass() -> None:
    changes = compare.compare(record(row("correct_reject", "task/old")), record(row("correct_reject", "task/new")))

    assert [change.change for change in changes] == ["added", "removed"]
    assert compare.summary(changes)["comparable"] == 0
    assert compare.exit_code([change for change in changes if change.change == "added"]) == replay.EXIT_UNDETERMINED


def test_a_new_enforced_case_the_head_run_fails_on_is_shown_and_is_not_a_pass() -> None:
    """The head replay exits 1 on it. 0.1.0 called it `added` and the comparison exited 0."""
    kept = row("correct_reject", "task/kept", enforced=True)
    new = row("false_accept", "task/new", status="FAIL", reason="reward 1", enforced=True)

    changes = compare.compare(record(kept), record(kept, new))

    assert [(change.case_id, change.change) for change in changes] == [
        ("task/kept", "stable_correct"),
        ("task/new", "added_failing"),
    ]
    assert changes[1].note == "reward 1"
    assert compare.exit_code(changes) == replay.EXIT_UNDETERMINED
    assert compare.exit_code(changes, require_head_pass=True) == replay.EXIT_REGRESSION
    assert "ADDED FAILING: task/new" in report.render_comparison(changes, compare.summary(changes))


@pytest.mark.parametrize("status", ["suspect", "known"])
def test_a_new_case_that_is_graded_wrongly_but_not_enforced_is_only_added(status: str) -> None:
    kept = row("correct_reject", "task/kept")

    changes = compare.compare(record(kept), record(kept, row("false_accept", "task/new", status=status)))

    assert changes[1].change == "added" and compare.exit_code(changes) == replay.EXIT_OK


@pytest.mark.parametrize(
    ("head_changes", "named"),
    [
        ({"harbor": {"command": "harbor", "args": [], "version": "0.99.0"}}, "Harbor version (0.31.0 at base, 0.99.0"),
        ({"gradelock": {"version": "0.2.0", "verdict_engine": 2}}, "verdict engine) (1 at base, 2 at head)"),
        ({"execution": {"require_complete_reports": True}}, "--require-complete-reports (False at base, True"),
    ],
)
def test_runs_made_or_judged_differently_are_never_set_side_by_side(head_changes: dict, named: str) -> None:
    base = record(row("correct_reject"), harbor={"command": "harbor", "args": [], "version": "0.31.0"})
    head = record(
        row("correct_reject"), **{"harbor": {"command": "harbor", "args": [], "version": "0.31.0"}, **head_changes}
    )

    (change,) = changes = compare.compare(base, head)

    assert change.change == "incompatible" and named in change.note
    assert compare.exit_code(changes) == replay.EXIT_UNDETERMINED


def test_a_newer_package_version_judging_by_the_same_rules_is_comparable() -> None:
    """Not every version bump: only the verdict engine says whether the same trial could come out differently."""
    base = record(row("correct_reject"), gradelock={"version": "0.2.0", "verdict_engine": 2}, started_at="2026-12-26")
    head = record(row("correct_reject"), gradelock={"version": "0.2.1", "verdict_engine": 2}, started_at="2027-01-05")

    (change,) = compare.compare(base, head, strict=True)

    assert change.change == "stable_correct"


@pytest.mark.parametrize(
    ("execution", "host", "named"),
    [
        ({"repeat": 5, "confirm": 2}, {}, "--repeat (1 at base, 5 at head)"),
        ({"repeat": 1, "confirm": 1}, {}, "--confirm (2 at base, 1 at head)"),
        ({"repeat": 1, "confirm": 2, "enforce_all": True}, {}, "--enforce-all (not recorded at base, True at head)"),
        ({"repeat": 1, "confirm": 2}, {"machine": "x86_64"}, "machine architecture (arm64 at base, x86_64 at head)"),
    ],
)
def test_how_often_and_where_a_run_was_made_is_noted_and_only_incompatible_when_strict(
    execution: dict, host: dict, named: str
) -> None:
    base = record(row("correct_reject"), execution={"repeat": 1, "confirm": 2}, host={"machine": "arm64"})
    head = record(row("correct_reject"), execution=execution, host={"machine": "arm64", **host})

    (advisory,) = compare.compare(base, head)
    (strict,) = compare.compare(base, head, strict=True)

    assert advisory.change == "stable_correct"
    assert named in compare.notes(base, head)[0]
    assert strict.change == "incompatible" and named in strict.note
    assert compare.notes(base, base) == ()


def test_a_reference_solution_that_differs_spoils_every_case_of_the_task_when_strict() -> None:
    reference = "task/(reference)"
    base = record(row("correct_accept", reference, state="control"), row("correct_reject"))
    head = record(
        row("correct_accept", reference, state="control"), row("correct_reject"), task={"solution_sha256": "x"}
    )

    assert [change.change for change in compare.compare(base, head, strict=True)] == ["incompatible", "incompatible"]


def test_a_case_enforced_at_base_and_not_at_head_is_named_and_is_not_a_pass() -> None:
    base = record(row("correct_reject", enforced=True))
    head = record(row("correct_reject", state="unreviewed", enforced=False))

    (change,) = changes = compare.compare(base, head)

    assert change.change == "newly_unenforced" and "enforced in the base run" in change.note
    assert compare.exit_code(changes) == replay.EXIT_UNDETERMINED
    assert "enforced at base and not at head: task/the-case" in compare.violations(changes, True)[1]


@pytest.mark.parametrize(
    ("spoil", "problem"),
    [
        (lambda r: r["results"].append(dict(r["results"][0])), "more than once"),
        (lambda r: r.update(results="rows"), "lists no result"),
        (lambda r: r["results"].append("a row"), "result 2 is not a table"),
        (lambda r: r["results"][0].update(case_id=7), "no case id"),
        (lambda r: r["results"][0].update(outcome="splendid"), "not one a replay gives"),
        (lambda r: r["results"][0].update(outcome=["correct_reject"]), "not one a replay gives"),
        (lambda r: r["results"][0].update(status="FAIL"), "does not go with its outcome"),
        (lambda r: r["results"][0].update(outcome="false_accept"), "does not go with its outcome"),
        (lambda r: r["results"][0].update(review="fine"), "review is not a table"),
        (lambda r: r["results"][0].update(runs="three"), "runs are not a list"),
        (lambda r: r["results"][0].update(runs=[{}], distribution={"runs": 3}), "counts 3 runs and lists 1"),
        (lambda r: r.update(tasks=[]), "tasks is not a table"),
        (lambda r: r.update(tasks={"task": "digests"}), "task task is not a table"),
        (lambda r: r.pop("harbor"), "no 'harbor'"),
        (lambda r: r.update(harbor={"command": 7, "args": []}), "how Harbor was run"),
        (lambda r: r.update(execution=None), "execution is not a table"),
        (lambda r: r.update(exit_code=1), "exit code (1) does not go with its results"),
        (lambda r: (r["results"][0].update(runs=[{}]), r["execution"].update(runs_made=4)), "4 Harbor runs"),
        (lambda r: r.update(schema_version=True), "results schema True"),
    ],
)
def test_a_record_that_is_malformed_or_contradicts_itself_is_refused(spoil: object, problem: str) -> None:
    bad = record(row("correct_reject"))
    spoil(bad)

    with pytest.raises(compare.CompareError) as refused:
        compare.compare(record(row("correct_reject")), bad)

    assert problem in str(refused.value) and "the head record" in str(refused.value)


def test_require_head_pass_fails_on_a_defect_that_was_already_there() -> None:
    wrong = row("false_accept", status="FAIL", enforced=True)
    excused = row("false_accept", status="known", enforced=False)

    failing = compare.compare(record(wrong), record(wrong))
    known = compare.compare(record(excused), record(excused))

    assert failing[0].change == "stable_defect" and compare.exit_code(failing) == replay.EXIT_OK
    assert compare.head_failures(failing) == (CASE,)
    assert compare.exit_code(failing, require_head_pass=True) == replay.EXIT_REGRESSION
    assert compare.exit_code(known, require_head_pass=True) == replay.EXIT_OK


def test_require_comparable_cases_names_everything_that_was_not_compared() -> None:
    kept = row("correct_reject", "task/kept", enforced=True)
    base = record(kept, row("correct_reject", "task/gone", enforced=True), row("correct_reject", "task/edited"))
    head = record(kept, row("correct_reject", "task/edited", content="d" * 64))

    changes = compare.compare(base, head)
    unmet = compare.violations(changes, require_comparable=True)

    assert compare.violations(changes) == ()
    assert unmet == (
        "1 cannot be compared: task/edited",
        "1 in the base record and not in the head record: task/gone",
    )
    assert compare.exit_code(changes, unmet) == replay.EXIT_UNDETERMINED
    drafts = compare.compare(
        record(row("correct_reject", enforced=False)), record(row("correct_reject", enforced=False))
    )
    assert "no enforced case is in both records" in compare.violations(drafts, require_comparable=True)[0]


def test_the_summary_counts_each_kind_of_change_once() -> None:
    base = record(
        row("correct_reject", "t/stable", enforced=True),
        row("correct_reject", "t/regressed", enforced=True),
        row("correct_reject", "t/draft-regressed", enforced=False),
        row("false_accept", "t/defect", status="FAIL", enforced=True),
        row("false_accept", "t/fixed", status="FAIL", enforced=True),
        row("inconclusive", "t/now-known", enforced=True),
        row("correct_reject", "t/lost-verdict", enforced=True),
        row("correct_reject", "t/gone", enforced=True),
        row("correct_reject", "t/edited", enforced=True),
    )
    head = record(
        row("correct_reject", "t/stable", enforced=True),
        row("false_accept", "t/regressed", status="FAIL", enforced=True),
        row("false_accept", "t/draft-regressed", status="suspect", enforced=False),
        row("false_accept", "t/defect", status="FAIL", enforced=True),
        row("correct_reject", "t/fixed", enforced=True),
        row("correct_reject", "t/now-known", enforced=True),
        row("inconclusive", "t/lost-verdict", enforced=True),
        row("correct_reject", "t/edited", content="d" * 64, enforced=True),
        row("false_accept", "t/new-failing", status="FAIL", enforced=True),
        row("correct_reject", "t/new", enforced=True),
    )

    changes = compare.compare(base, head)
    counts = compare.summary(changes, ("one thing",))

    assert counts == {
        "comparable": 7,
        "enforced_comparable": 6,
        "regressions": 1,
        "unenforced_regressions": 1,
        "existing_defects": 1,
        "added_failing": 1,
        "fixed": 1,
        "stable_correct": 1,
        "previously_inconclusive": 1,
        "added": 1,
        "removed": 1,
        "newly_unenforced": 0,
        "incompatible": 1,
        "inconclusive": 1,
        "policy_violations": 1,
    }
    assert tuple(counts) == compare.SUMMARY_KEYS  # the same order every time
    line = report.comparison_line(counts)
    assert line.startswith("summary: comparable 7, enforced comparable 6, regressions 1,") and "unenforced" in line
    assert "newly unenforced" not in line  # a count of zero is left out
    assert line in report.render_comparison(changes, counts) and line in report.markdown_comparison(
        "t", changes, 1, counts
    )


# Records written by an earlier version.


def test_a_record_written_by_0_1_0_is_still_read_and_compared_with_another_of_its_kind() -> None:
    old = json.loads(FROM_0_1_0.read_text())

    changes = compare.compare(old, old, strict=True)

    assert (old["schema_version"], records.engine(old)) == (2, 1)
    assert {change.case_id: change.change for change in changes} == {
        "two-files/(reference)": "stable_correct",
        "two-files/draft": "stable_defect",
        "two-files/no-newline": "stable_correct",
        "two-files/only-a": "stable_defect",
    }
    assert compare.exit_code(changes, require_head_pass=True) == replay.EXIT_OK  # a draft and a known defect


def test_a_record_written_by_0_1_0_is_not_set_beside_one_judged_by_newer_rules() -> None:
    old = json.loads(FROM_0_1_0.read_text())
    new = {**old, "schema_version": 3, "gradelock": {**old["gradelock"], "verdict_engine": replay.VERDICT_ENGINE}}

    changes = compare.compare(old, new)

    assert {change.change for change in changes} == {"incompatible"}
    assert "verdict engine" in changes[0].note


def test_a_failing_case_that_stops_being_enforced_is_never_a_quiet_existing_defect() -> None:
    """Seen in review: record a known defect against a case the base run fails, and the comparison exited 0."""
    base = record(row("false_accept", enforced=True))
    head = record(row("false_accept", status="known", enforced=False))

    changes = compare.compare(base, head, strict=True)

    assert [change.change for change in changes] == ["newly_unenforced"]
    assert compare.exit_code(changes, compare.violations(changes, True), True) == replay.EXIT_UNDETERMINED
    assert compare.exit_code(changes) == replay.EXIT_UNDETERMINED


def test_a_case_the_head_run_could_not_judge_is_inconclusive_and_not_called_unenforced() -> None:
    """Seen in the workflow harness: under a grader that ran no test no case is judged, and none counts as
    enforced. That is a run without evidence. Nobody took the case out of enforcement."""
    base = record(row("correct_reject", enforced=True))
    head = record(row("inconclusive", status="undetermined", enforced=False))

    changes = compare.compare(base, head, strict=True)

    assert [change.change for change in changes] == ["newly_inconclusive"]
    assert compare.exit_code(changes, compare.violations(changes, True), True) == replay.EXIT_UNDETERMINED


def test_a_reference_solution_alone_is_not_a_case_that_was_compared() -> None:
    """Seen in review: only the control was in both records, and that counted as something compared."""
    control = row("correct_accept", "task/(reference)")
    changes = compare.compare(record(control), record(control, row("correct_reject", "task/new")))

    assert [change.change for change in changes] == ["stable_correct", "added"]
    assert compare.exit_code(changes) == replay.EXIT_UNDETERMINED


@pytest.mark.parametrize(
    "case_id",
    ["task/a\n| **PASS** |", "task/a\x1b[2J", "no-slash", "task/a/b", "../x", "task/(other)", "task/", " task/a"],
)
def test_a_record_with_an_id_no_case_could_have_is_refused(case_id: str) -> None:
    """Seen in review: an id is printed in a terminal and in a Markdown table, and a made-up one could forge a line."""
    with pytest.raises(records.RecordError, match="is not the id of a case"):
        records.check(record(row("correct_accept", case_id)))


def test_what_a_record_says_of_its_run_is_printed_on_one_line_with_nothing_unprintable() -> None:
    base = record(row("correct_accept"), execution={"repeat": 1})
    head = record(row("correct_accept"), execution={"repeat": "2\x1b[2J\n--> as expected"})

    (note,) = compare.notes(base, head)

    assert "\x1b" not in note and "\n" not in note and "--repeat" in note
