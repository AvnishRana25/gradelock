"""Tests for resolving a known defect: what evidence is accepted, and what the case file keeps of it."""

import hashlib
import json
import tomllib
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import (
    ACCEPTED,
    GRADE_BOTH_FILES,
    GRADE_ONLY_A,
    SOLVE_ONLY_A,
    TASK_NAME,
    results_files,
    saved_results,
    scripted,
    seen,
)

from gradelock import casefile, cases, replay
from gradelock.cli import main

DEFECT = "https://example.test/issues/1"
CASE_ID = f"{TASK_NAME}/only-a"
STILL_ONLY_A = SOLVE_ONLY_A + "# written out again, differently\n"
MUST_FAIL_B = '[expectation]\nrequired_fail = ["test.sh::b"]\n'


@pytest.fixture
def known_defect(make_task: Callable, make_case: Callable, tmp_path: Path) -> tuple[Path, Path, list[str]]:
    """A weak grader, a reviewed case it gets wrong, and the known-defect record that excuses it."""
    taskset = make_task(grader=GRADE_ONLY_A)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, known_defect=DEFECT)
    resolve = ["cases", "resolve", str(cases_dir), CASE_ID, "--by", "A. Maintainer"]
    return taskset, cases_dir, resolve


def fix_the_grader(taskset: Path) -> None:
    (taskset / "tasks" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_BOTH_FILES)


def resolution(cases_dir: Path) -> dict[str, str]:
    return tomllib.loads((cases_dir / TASK_NAME / "only-a" / "case.toml").read_text()).get("resolution", {})


def test_the_whole_life_of_a_known_defect_when_the_case_changes_on_the_way(
    known_defect: tuple[Path, Path, list[str]],
    replay_args: Callable,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    taskset, cases_dir, resolve = known_defect
    case_dir = cases_dir / TASK_NAME / "only-a"

    # 1. The defect is there, and excused.
    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_OK
    assert saved_results(tmp_path)["results"][-1]["status"] == replay.KNOWN

    # 2. The grader is fixed, and a run shows it.
    fix_the_grader(taskset)
    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_OK
    old_evidence = results_files(tmp_path)[-1]
    assert saved_results(tmp_path)["results"][-1]["status"] == replay.FIXED

    # 3. The case changes and is reviewed again: another solution now stands behind the same name.
    (case_dir / "solve.sh").write_text(STILL_ONLY_A)
    assert main(["cases", "review", str(cases_dir), CASE_ID, "--reviewer", "A. Reviewer"]) == replay.EXIT_OK

    # 4. The old run is evidence about the old solution. It is refused, and nothing is written.
    capsys.readouterr()
    assert main([*resolve, "--results", str(old_evidence)]) == 2
    assert "a different revision of this case" in capsys.readouterr().err
    assert resolution(cases_dir) == {}

    # 5. A new run of the case as it is now is accepted, and the case file says what it rested on.
    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_OK
    new_evidence = results_files(tmp_path)[-1]
    assert main([*resolve, "--results", str(new_evidence)]) == replay.EXIT_OK
    kept = resolution(cases_dir)
    case = cases.load_case(case_dir)
    assert kept == {
        "resolved_by": "A. Maintainer",
        "resolved_at": date.today().isoformat(),
        "kind": "evidence",
        "known_defect": DEFECT,
        "content_sha256": case.content_sha256,
        "results_sha256": hashlib.sha256(new_evidence.read_bytes()).hexdigest(),
        "tests_sha256": json.loads(new_evidence.read_text())["tasks"][TASK_NAME]["tests_sha256"],
        "context_sha256": json.loads(new_evidence.read_text())["tasks"][TASK_NAME]["context_sha256"],
        "target_evidence": "outcome_verified",
        "verdict_engine": str(replay.VERDICT_ENGINE),
    }
    assert case.review_state == cases.CURRENT  # recording the fix did not undo the review

    # 6. The defect comes back. It is a regression now, and the record of the fix cannot be written over.
    (taskset / "tasks" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_ONLY_A)
    capsys.readouterr()
    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_REGRESSION
    assert "recorded as fixed by A. Maintainer" in capsys.readouterr().out
    assert main([*resolve, "--results", str(new_evidence)]) == 2
    assert main([*resolve, "--manual", "--reason", "trying to hide it"]) == 2
    assert resolution(cases_dir) == kept


def test_a_resolution_must_say_what_it_rests_on(
    known_defect: tuple[Path, Path, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    _, cases_dir, resolve = known_defect

    assert main(resolve) == 2
    assert "--results" in capsys.readouterr().err
    assert main([*resolve, "--manual"]) == 2
    assert "--reason" in capsys.readouterr().err
    assert main([*resolve, "--manual", "--reason", "x", "--results", "any.json"]) == 2
    assert resolution(cases_dir) == {}


def test_a_manual_resolution_is_recorded_as_a_persons_word_and_nothing_more(
    known_defect: tuple[Path, Path, list[str]],
) -> None:
    _, cases_dir, resolve = known_defect

    code = main(
        [*resolve, "--manual", "--reason", "fixed upstream in release 2, checked by hand", "--revision", "abc123"]
    )

    assert code == replay.EXIT_OK
    assert resolution(cases_dir) == {
        "resolved_by": "A. Maintainer",
        "resolved_at": date.today().isoformat(),
        "revision": "abc123",
        "kind": "manual",
        "known_defect": DEFECT,
        "content_sha256": cases.load_case(cases_dir / TASK_NAME / "only-a").content_sha256,
        "reason": "fixed upstream in release 2, checked by hand",
    }


def played_back(run: dict) -> dict:
    return {**run, "observation": {**run["observation"], "recorded": True}}


def recounted(record: dict) -> dict:
    """The record with every count of its runs set to what it lists, so that only what a test spoiled is wrong."""

    def recounted_row(row: dict) -> dict:
        marks = [run["observation"]["recorded"] for run in row["runs"]]
        spread = {**row["distribution"], "runs": len(marks), "recorded": marks.count(True), "fresh": marks.count(False)}
        independent = min(row["independent"], marks.count(False))
        return {**row, "distribution": spread, "independent": independent, "confirmed": bool(independent)}

    rows = [recounted_row(row) for row in record["results"]]
    marks = [run["observation"]["recorded"] for row in rows for run in row["runs"]]
    counts = {"runs_made": len(marks), "recorded_runs": marks.count(True), "fresh_runs": marks.count(False)}
    return {**record, "results": rows, "execution": {**record["execution"], **counts}}


def spoiled(record: dict, **row_changes: object) -> dict:
    rows = [{**row, **row_changes} if row["case_id"] == CASE_ID else row for row in record["results"]]
    return {**record, "results": rows}


@pytest.mark.parametrize(
    ("spoil", "refused_because"),
    [
        (lambda r: {**r, "results": [row for row in r["results"] if row["case_id"] != CASE_ID]}, "is not in that run"),
        (lambda r: {**r, "results": [*r["results"], r["results"][-1]]}, "more than once"),
        (lambda r: {**r, "schema_version": 9}, "results schema 9"),
        (lambda r: spoiled(r, outcome="false_accept", status="known"), "does not show the defect as fixed"),
        (lambda r: spoiled(r, status="pass"), "does not show the defect as fixed"),
        (lambda r: spoiled(r, known_defect="https://example.test/issues/2"), "another known defect"),
        (lambda r: spoiled(r, review={**r["results"][-1]["review"], "state": "changed"}), "review was changed"),
        (
            lambda r: {**r, "tasks": {TASK_NAME: {**r["tasks"][TASK_NAME], "instruction_sha256": "0" * 64}}},
            "another instruction",
        ),
        (
            lambda r: {**r, "tasks": {TASK_NAME: {**r["tasks"][TASK_NAME], "environment_sha256": "0" * 64}}},
            "another environment",
        ),
        (lambda r: {**r, "tasks": {TASK_NAME: {}}}, "which grader"),
        (lambda r: {**r, "gradelock": {**r["gradelock"], "verdict_engine": 1}}, "verdict rules"),
        (
            lambda r: spoiled(r, runs=[{**run, "evidence": "partial"} for run in r["results"][-1]["runs"]]),
            "complete test report",
        ),
        (lambda r: spoiled(r, runs=r["results"][-1]["runs"][:1], distribution={"runs": 1}), "fewer than 2 runs"),
        (lambda r: spoiled(r, runs=[played_back(run) for run in r["results"][-1]["runs"]]), "recordings played back"),
        (lambda r: spoiled(r, context="changed"), "not the ones this case has on record"),
    ],
    ids=[
        "the case is not in it",
        "the case is in it twice",
        "another schema",
        "still broken",
        "not excused in that run",
        "another defect",
        "review not current",
        "another instruction",
        "another environment",
        "no grader digest",
        "older verdict rules",
        "weak evidence",
        "one run",
        "a recording played back, however often",
        "other run settings",
    ],
)
def test_evidence_that_is_not_about_this_case_as_it_is_now_is_refused(
    known_defect: tuple[Path, Path, list[str]],
    replay_args: Callable,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    spoil: Callable,
    refused_because: str,
) -> None:
    taskset, cases_dir, resolve = known_defect
    fix_the_grader(taskset)
    main(replay_args(cases_dir, taskset))
    good = saved_results(tmp_path)
    doctored = tmp_path / "doctored.json"
    doctored.write_text(json.dumps(recounted(spoil(good))))
    capsys.readouterr()

    assert main([*resolve, "--results", str(doctored)]) == 2

    assert refused_because in capsys.readouterr().err
    assert resolution(cases_dir) == {}


def test_no_run_speaks_for_a_case_whose_review_does_not_stand(
    known_defect: tuple[Path, Path, list[str]],
    replay_args: Callable,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    taskset, cases_dir, resolve = known_defect
    fix_the_grader(taskset)
    main(replay_args(cases_dir, taskset))
    evidence = results_files(tmp_path)[-1]
    (cases_dir / TASK_NAME / "only-a" / "solve.sh").write_text(STILL_ONLY_A)  # edited, and not reviewed again
    capsys.readouterr()

    assert main([*resolve, "--results", str(evidence)]) == 2

    assert "its review is changed" in capsys.readouterr().err
    assert resolution(cases_dir) == {}


def test_evidence_made_under_run_settings_the_case_has_since_left_is_refused(
    known_defect: tuple[Path, Path, list[str]],
    replay_args: Callable,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Not recorded is not held against a run; settings known to differ are."""
    taskset, cases_dir, resolve = known_defect
    fix_the_grader(taskset)
    acknowledge = ["cases", "revalidate", str(cases_dir), "--taskset", str(taskset), "--by", "A. Maintainer"]
    main(replay_args(cases_dir, taskset))  # the case records no run settings yet
    before = results_files(tmp_path)[-1]
    task_toml = taskset / "tasks" / TASK_NAME / "task.toml"
    task_toml.write_text(task_toml.read_text().replace("memory_mb = 256", "memory_mb = 64"))
    assert main(acknowledge) == replay.EXIT_OK
    capsys.readouterr()

    assert main([*resolve, "--results", str(before)]) == 2
    assert "not the ones this case has on record" in capsys.readouterr().err
    main(replay_args(cases_dir, taskset))
    assert main([*resolve, "--results", str(results_files(tmp_path)[-1])]) == replay.EXIT_OK
    assert len(resolution(cases_dir)["context_sha256"]) == 64


def test_a_case_that_names_tests_is_resolved_only_on_evidence_through_those_tests(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task(grader=GRADE_ONLY_A)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, known_defect=DEFECT, extra=MUST_FAIL_B)
    resolve = ["cases", "resolve", str(cases_dir), CASE_ID, "--by", "A. Maintainer"]
    fix_the_grader(taskset)
    main(replay_args(cases_dir, taskset))
    record = saved_results(tmp_path)
    outcome_only = tmp_path / "outcome-only.json"
    outcome_only.write_text(json.dumps(spoiled(record, target_evidence="outcome_verified")))
    capsys.readouterr()

    assert main([*resolve, "--results", str(outcome_only)]) == 2
    assert "through the tests the case names" in capsys.readouterr().err
    assert main([*resolve, "--results", str(results_files(tmp_path)[-1])]) == replay.EXIT_OK
    assert resolution(cases_dir)["target_evidence"] == "requirement_verified"


def test_a_record_from_a_checkout_with_a_known_commit_gives_the_revision(
    known_defect: tuple[Path, Path, list[str]], replay_args: Callable, tmp_path: Path
) -> None:
    taskset, cases_dir, resolve = known_defect
    fix_the_grader(taskset)
    main(replay_args(cases_dir, taskset))
    record = saved_results(tmp_path)
    committed, dirty = tmp_path / "committed.json", tmp_path / "dirty.json"
    committed.write_text(json.dumps({**record, "taskset": {**record["taskset"], "commit": "abc123", "dirty": False}}))
    dirty.write_text(json.dumps({**record, "taskset": {**record["taskset"], "commit": "abc123", "dirty": True}}))

    assert main([*resolve, "--results", str(dirty)]) == replay.EXIT_OK
    assert "revision" not in resolution(cases_dir)  # uncommitted changes: that commit does not name this grader
    case_file = cases_dir / TASK_NAME / "only-a" / "case.toml"
    case_file.write_text(case_file.read_text().split("[resolution]")[0])
    assert main([*resolve, "--results", str(committed)]) == replay.EXIT_OK
    assert resolution(cases_dir)["revision"] == "abc123"


def test_a_resolution_that_is_not_one_this_program_writes_does_not_load(known_defect: tuple) -> None:
    _, cases_dir, _ = known_defect
    case_file = cases_dir / TASK_NAME / "only-a" / "case.toml"
    original = case_file.read_text()

    for table, problem in (
        ('[resolution]\nresolved_by = "A"\nkind = "wishful"\n', "resolution.kind"),
        ('[resolution]\nresolved_by = "A"\ncontent_sha256 = "abc"\n', "resolution.content_sha256"),
    ):
        case_file.write_text(original + "\n" + table)
        with pytest.raises(cases.CaseError, match=problem):
            cases.load_case(case_file.parent)


# Expiry, and what happens after it.


def expiring(make_task: Callable, make_case: Callable, expires: date) -> tuple[Path, cases.Case]:
    taskset = make_task(grader=GRADE_ONLY_A)
    record = f'[known_defect]\nurl = "{DEFECT}"\nexpires = "{expires.isoformat()}"\n'
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, extra=record)
    return taskset, cases.load_cases(cases_dir)[0]


def judge(taskset: Path, case: cases.Case, case_run: object, today: date) -> replay.CaseResult:
    run, _ = scripted({"solution": [ACCEPTED], "only-a": [case_run]})
    return replay.replay_task(taskset / "tasks" / TASK_NAME, [case], run, 2, today=today)[-1]


def test_a_known_defect_excuses_until_its_last_day_and_fails_the_day_after(
    make_task: Callable, make_case: Callable
) -> None:
    last_day = date(2027, 1, 31)
    taskset, case = expiring(make_task, make_case, last_day)

    on_the_day = judge(taskset, case, ACCEPTED, last_day)
    day_after = judge(taskset, case, ACCEPTED, last_day + timedelta(days=1))

    assert (on_the_day.status, on_the_day.enforced) == (replay.KNOWN, False)
    assert (day_after.status, day_after.enforced) == (replay.FAIL, True)
    assert "expired on 2027-01-31" in day_after.reason


def test_an_expired_record_seen_fixed_is_a_plain_pass_and_can_still_be_closed_by_hand(
    make_task: Callable, make_case: Callable
) -> None:
    last_day = date(2027, 1, 31)
    taskset, case = expiring(make_task, make_case, last_day)
    after = last_day + timedelta(days=30)
    rejected = seen(0.0, (("test.sh::a", "passed"), ("test.sh::b", "failed")))

    assert judge(taskset, case, rejected, after).status == replay.PASS  # nothing is excused, so nothing is "fixed"
    closed = casefile.resolve_case(case.path, after, "A. Maintainer", reason="expired; seen fixed since")

    assert (closed.resolved_by, closed.resolved_kind, closed.enforced(after)) == ("A. Maintainer", "manual", True)
    back = judge(taskset, closed, ACCEPTED, after)
    assert back.status == replay.FAIL and "recorded as fixed by A. Maintainer" in back.reason


def test_taking_the_resolution_out_by_hand_is_the_only_way_to_excuse_the_defect_again(
    known_defect: tuple[Path, Path, list[str]],
) -> None:
    """Reactivation is a visible edit to the case file. No command writes over a record of a fix."""
    taskset, cases_dir, resolve = known_defect
    case_file = cases_dir / TASK_NAME / "only-a" / "case.toml"
    today = date.today()
    assert main([*resolve, "--manual", "--reason", "seen fixed"]) == replay.EXIT_OK
    resolved = cases.load_case(case_file.parent)

    case_file.write_text(case_file.read_text().split("[resolution]")[0])
    reopened = cases.load_case(case_file.parent)

    assert (resolved.exemption(today), resolved.enforced(today)) == ("", True)
    assert (reopened.exemption(today), reopened.enforced(today)) == (DEFECT, False)
    assert reopened.review_state == cases.CURRENT  # the claim was not touched, so the review still stands
    assert judge(taskset, reopened, ACCEPTED, today).status == replay.KNOWN
