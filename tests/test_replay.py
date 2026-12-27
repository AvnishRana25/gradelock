"""Tests for judging cases: scripted runs for the logic, then real Harbor runs on the fixture task."""

import dataclasses
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from conftest import (
    ACCEPTED,
    BOTH_PASSED,
    BROKEN,
    GRADE_NEEDS_NEWLINE,
    GRADE_ONLY_A,
    ONE_FAILED,
    REJECTED,
    SOLVE_NO_NEWLINE,
    SOLVE_ONLY_A,
    TASK_NAME,
    scripted,
    seen,
)

from gradelock import casefile, cases, cli, evidence, harbor, replay
from gradelock.evidence import EvidencePolicy

CONFIRM = 2


@pytest.fixture
def judge_case(make_task: Callable, make_case: Callable) -> Callable[..., tuple[replay.CaseResult, list[str]]]:
    """Replay one case called "the-case" with scripted results; return its result and the list of runs made."""

    def _judge(
        validity: str,
        case_runs: list[harbor.Observation],
        reference_runs: tuple[harbor.Observation, ...] = (ACCEPTED,),
        **case_options: str,
    ) -> tuple[replay.CaseResult, list[str]]:
        taskset = make_task()
        loaded = cases.load_cases(make_case("the-case", validity, SOLVE_ONLY_A, taskset, **case_options))
        run, calls = scripted({"solution": list(reference_runs), "the-case": case_runs})
        results = replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM)
        return results[-1], calls

    return _judge


def test_a_valid_case_that_is_accepted_passes_on_a_single_run(judge_case: Callable) -> None:
    result, calls = judge_case("valid", [ACCEPTED])

    assert (result.outcome, result.status) == (replay.CORRECT_ACCEPT, replay.PASS)
    assert calls == ["solution", "the-case"]


def test_an_invalid_case_that_is_rejected_passes(judge_case: Callable) -> None:
    result, _ = judge_case("invalid", [REJECTED])

    assert (result.outcome, result.status) == (replay.CORRECT_REJECT, replay.PASS)
    assert result.expected == harbor.REJECT


def test_a_reviewed_invalid_case_that_is_accepted_fails_once_confirmed(judge_case: Callable) -> None:
    result, calls = judge_case("invalid", [ACCEPTED])

    assert (result.outcome, result.status) == (replay.FALSE_ACCEPT, replay.FAIL)
    assert calls.count("the-case") == 1 + CONFIRM


def test_a_valid_case_that_is_rejected_is_a_false_reject(judge_case: Callable) -> None:
    result, _ = judge_case("valid", [REJECTED])

    assert (result.outcome, result.status) == (replay.FALSE_REJECT, replay.FAIL)


def test_a_mismatch_on_an_unreviewed_case_is_a_suspect_not_a_failure(judge_case: Callable) -> None:
    result, _ = judge_case("invalid", [ACCEPTED], status="proposed")

    assert (result.outcome, result.status) == (replay.FALSE_ACCEPT, replay.SUSPECT)


def test_a_known_defect_that_is_still_present_does_not_fail(judge_case: Callable) -> None:
    result, calls = judge_case("invalid", [ACCEPTED], known_defect="https://example.com/issue/1")

    assert (result.outcome, result.status) == (replay.FALSE_ACCEPT, replay.KNOWN)
    assert calls.count("the-case") == 1


def test_a_known_defect_that_is_gone_is_reported_as_fixed_once_confirmed(judge_case: Callable) -> None:
    result, calls = judge_case("invalid", [REJECTED], known_defect="https://example.com/issue/1")

    assert (result.outcome, result.status) == (replay.CORRECT_REJECT, replay.FIXED)
    assert calls.count("the-case") == 1 + CONFIRM


def test_runs_that_disagree_are_flaky(judge_case: Callable) -> None:
    result, _ = judge_case("invalid", [ACCEPTED, REJECTED, ACCEPTED])

    assert (result.outcome, result.status) == (replay.FLAKY, replay.FLAKY)


def test_a_mismatch_seen_only_once_is_inconclusive(judge_case: Callable) -> None:
    result, _ = judge_case("invalid", [ACCEPTED, BROKEN])

    assert (result.outcome, result.status) == (replay.INCONCLUSIVE, replay.UNDETERMINED)


def test_a_transient_failure_is_retried(judge_case: Callable) -> None:
    result, calls = judge_case("invalid", [BROKEN, REJECTED, BROKEN])

    assert (result.outcome, result.status) == (replay.CORRECT_REJECT, replay.PASS)
    assert calls.count("the-case") == 1 + CONFIRM


def test_runs_that_never_produce_a_reward_are_an_infrastructure_failure(judge_case: Callable) -> None:
    result, _ = judge_case("invalid", [BROKEN])

    assert (result.outcome, result.status) == (replay.INFRA_FAILURE, replay.UNDETERMINED)
    assert "Harbor failed" in result.reason


def test_zero_marks_without_a_failed_test_never_counts_as_a_correct_rejection(judge_case: Callable) -> None:
    result, _ = judge_case("invalid", [seen(0.0, ())])

    assert (result.outcome, result.status) == (replay.INCONCLUSIVE, replay.UNDETERMINED)


def test_a_case_judged_against_a_different_instruction_is_stale_and_never_run(
    make_task: Callable, make_case: Callable
) -> None:
    taskset = make_task()
    loaded = cases.load_cases(make_case("the-case", "invalid", SOLVE_ONLY_A, taskset))
    (taskset / "tasks" / TASK_NAME / "instruction.md").write_text("Create three files.\n")
    run, calls = scripted({})

    (result,) = replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM)

    assert (result.outcome, result.status) == (replay.STALE, replay.UNDETERMINED)
    assert "instruction" in result.reason
    assert calls == []


def test_a_changed_environment_also_makes_a_case_stale(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    loaded = cases.load_cases(make_case("the-case", "invalid", SOLVE_ONLY_A, taskset))
    (taskset / "tasks" / TASK_NAME / "environment" / "Dockerfile").write_text("FROM ubuntu:24.04\n")

    (result,) = replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, scripted({})[0], CONFIRM)

    assert result.outcome == replay.STALE
    assert "environment" in result.reason


def test_when_the_reference_solution_is_rejected_no_case_is_judged(judge_case: Callable) -> None:
    result, calls = judge_case("invalid", [REJECTED], reference_runs=(REJECTED,))

    assert (result.outcome, result.status) == (replay.INCONCLUSIVE, replay.UNDETERMINED)
    assert "reference" in result.reason
    assert "the-case" not in calls


def test_a_grader_that_rejects_the_reference_solution_is_a_failure(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    loaded = cases.load_cases(make_case("the-case", "invalid", SOLVE_ONLY_A, taskset))
    run, _ = scripted({"solution": [REJECTED]})

    reference, _ = replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM)

    assert reference.case_id == f"{TASK_NAME}/(reference)"
    assert (reference.outcome, reference.status) == (replay.FALSE_REJECT, replay.FAIL)


def test_retired_cases_are_left_out(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    loaded = cases.load_cases(make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, status="retired"))

    assert replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, scripted({})[0], CONFIRM) == ()


def result_with(status: str) -> replay.CaseResult:
    return replay.CaseResult(
        case_id="t/c",
        claim="invalid",
        expected=harbor.REJECT,
        outcome="",
        status=status,
        reason="",
        known_defect="",
        review_status="reviewed",
        runs=(),
    )


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ([replay.PASS, replay.KNOWN, replay.FIXED, replay.SUSPECT], replay.EXIT_OK),
        ([replay.PASS, replay.FAIL, replay.UNDETERMINED], replay.EXIT_REGRESSION),
        ([replay.PASS, replay.UNDETERMINED], replay.EXIT_UNDETERMINED),
        ([replay.PASS, replay.FLAKY], replay.EXIT_UNDETERMINED),
        ([], replay.EXIT_OK),
    ],
)
def test_exit_code_fails_only_on_confirmed_wrong_verdicts(statuses: list[str], expected: int) -> None:
    assert replay.exit_code([result_with(status) for status in statuses]) == expected


@pytest.mark.parametrize(
    ("case_runs", "case_options", "expected_status"),
    [
        ([ACCEPTED], {"known_defect": "https://example.com/issue/1"}, replay.FAIL),
        ([ACCEPTED], {"status": "proposed"}, replay.FAIL),
        ([REJECTED], {"known_defect": "https://example.com/issue/1"}, replay.PASS),
    ],
)
def test_enforce_all_judges_every_case_as_reviewed_and_without_a_known_defect(
    make_task: Callable,
    make_case: Callable,
    case_runs: list[harbor.Observation],
    case_options: dict[str, str],
    expected_status: str,
) -> None:
    taskset = make_task()
    loaded = cases.load_cases(make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, **case_options))
    run, _ = scripted({"solution": [ACCEPTED], "the-case": case_runs})

    _, result = replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM, enforce_all=True)

    assert result.status == expected_status
    assert result.known_defect == case_options.get("known_defect", "")


def test_one_surprising_run_is_never_believed_whatever_the_confirm_setting() -> None:
    surprise = replay.Run(verdict=harbor.ACCEPT, reason="", observation=ACCEPTED)

    assert replay.settle((surprise,), anticipated=harbor.REJECT) == harbor.UNDETERMINED
    assert replay.settle((surprise, surprise), anticipated=harbor.REJECT) == harbor.ACCEPT


def test_a_case_whose_own_script_failed_is_not_a_correct_rejection(judge_case: Callable) -> None:
    # A wrong solution that crashed (say, a failed download) did not test the grader at all.
    result, calls = judge_case("invalid", [seen(0.0, ONE_FAILED, exit_code=100)])

    assert result.outcome == replay.INCONCLUSIVE and result.status == replay.UNDETERMINED
    assert "exit code 100" in result.reason
    assert calls.count("the-case") == 1 + CONFIRM


def test_a_grader_that_did_not_run_for_the_reference_is_not_a_failure(judge_case: Callable) -> None:
    grader_tools_failed_to_install = seen(0.0)

    result, _ = judge_case("invalid", [REJECTED], reference_runs=(grader_tools_failed_to_install,))

    assert result.outcome == replay.INCONCLUSIVE
    assert replay.exit_code([result]) == replay.EXIT_UNDETERMINED


def test_a_reference_whose_test_report_changes_between_runs_blocks_every_case(judge_case: Callable) -> None:
    fewer_tests = seen(1.0, BOTH_PASSED[:1])

    result, calls = judge_case("invalid", [REJECTED], reference_runs=(BROKEN, ACCEPTED, fewer_tests))

    assert result.outcome == replay.INCONCLUSIVE
    assert "differed between its own runs" in result.reason
    assert "the-case" not in calls


@pytest.mark.docker
def test_replay_under_harbor_catches_a_weak_and_an_over_strict_grader(
    make_task: Callable, make_case: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sound = make_task(taskset="sound")
    weak = make_task(grader=GRADE_ONLY_A, taskset="weak")
    strict = make_task(grader=GRADE_NEEDS_NEWLINE, taskset="strict")
    make_case("only-a", "invalid", SOLVE_ONLY_A, sound)
    cases_dir = make_case("no-newline", "valid", SOLVE_NO_NEWLINE, sound)
    options = [str(cases_dir), "--runs-dir", str(tmp_path / "runs"), "--confirm", "1"]

    assert cli.main(["replay", *options, "--taskset", str(sound)]) == replay.EXIT_OK
    sound_report = capsys.readouterr().out
    assert cli.main(["replay", *options, "--taskset", str(weak)]) == replay.EXIT_REGRESSION
    weak_report = capsys.readouterr().out
    assert cli.main(["replay", *options, "--taskset", str(strict)]) == replay.EXIT_REGRESSION
    strict_report = capsys.readouterr().out

    assert "false_" not in sound_report
    assert "false_accept" in weak_report and "only-a" in weak_report
    assert "false_reject" in strict_report and "no-newline" in strict_report
    saved = [json.loads(path.read_text()) for path in sorted((tmp_path / "runs").glob("*/results.json"))]
    assert len(saved) == 3
    assert [row["case_id"] for row in saved[0]["results"]] == [
        f"{TASK_NAME}/(reference)",
        f"{TASK_NAME}/no-newline",
        f"{TASK_NAME}/only-a",
    ]
    assert saved[0]["results"][0]["runs"][0]["observation"]["reward"] == 1.0


@pytest.mark.docker
def test_under_harbor_a_wrong_solution_that_crashes_is_never_read_as_a_correct_rejection(
    make_task: Callable, make_case: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Harbor still grades after the solution exits with an error. The grader then rejects, and
    # without the exit-code check that rejection would report this "known defect" as fixed.
    taskset = make_task()
    crashes = "#!/bin/bash\nmkdir -p /app\necho alpha > /app/a.txt\nexit 3\n"
    cases_dir = make_case("crashes", "invalid", crashes, taskset, known_defect="https://example.com/issue/1")
    options = [str(cases_dir), "--runs-dir", str(tmp_path / "runs"), "--confirm", "1", "--taskset", str(taskset)]

    assert cli.main(["replay", *options]) == replay.EXIT_UNDETERMINED

    assert "exit code 3" in capsys.readouterr().out
    (saved_file,) = (tmp_path / "runs").glob("*/results.json")
    crashed = json.loads(saved_file.read_text())["results"][-1]
    assert crashed["status"] == replay.UNDETERMINED
    assert [run["observation"]["reward"] for run in crashed["runs"]] == [0.0, 0.0]


TODAY = date(2026, 12, 25)
DEFECT = "https://example.test/issues/1"
NO_REPORT = seen(1.0)  # full marks from a grader that wrote no test report


@pytest.fixture
def replayed(
    make_task: Callable, make_case: Callable
) -> Callable[..., tuple[tuple[replay.CaseResult, ...], list[str]]]:
    """Replay one case called "the-case" with scripted results and the given options for the replay itself."""

    def _replayed(
        validity: str,
        case_runs: list[harbor.Observation],
        reference_runs: tuple[harbor.Observation, ...] = (ACCEPTED,),
        budget: int = 0,
        case_options: dict[str, object] | None = None,
        **options: object,
    ) -> tuple[tuple[replay.CaseResult, ...], list[str]]:
        taskset = make_task()
        loaded = cases.load_cases(make_case("the-case", validity, SOLVE_ONLY_A, taskset, **(case_options or {})))
        scripted_run, calls = scripted({"solution": list(reference_runs), "the-case": case_runs})

        def run(solution_dir: Path, name: str) -> harbor.Observation:
            if budget and len(calls) >= budget:
                raise replay.BudgetExhausted
            return scripted_run(solution_dir, name)

        return replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM, **options), calls

    return _replayed


def test_repeat_runs_every_solution_that_many_times_even_when_nothing_is_surprising(replayed: Callable) -> None:
    (reference, result), calls = replayed("invalid", [REJECTED], repeat=3)

    assert calls == ["solution"] * 3 + ["the-case"] * 3
    assert (result.outcome, result.status) == (replay.CORRECT_REJECT, replay.PASS)
    assert replay.distribution(result.runs) == {
        "runs": 3,
        "accepted": 0,
        "rejected": 3,
        "undetermined": 0,
        "infrastructure_failures": 0,
        "recorded": 0,
        "fresh": 3,
    }
    assert replay.distribution(reference.runs)["accepted"] == 3


def test_one_disagreeing_run_among_the_repeats_is_flaky_and_counted(replayed: Callable) -> None:
    """Run 2 of 3 disagrees. The surprise also earns the confirming runs, and the disagreement stands."""
    (_, result), calls = replayed("invalid", [REJECTED, ACCEPTED, REJECTED], repeat=3)

    assert calls.count("the-case") == 3 + CONFIRM
    assert (result.outcome, result.status) == (replay.FLAKY, replay.FLAKY)
    assert replay.distribution(result.runs) == {
        "runs": 5,
        "accepted": 1,
        "rejected": 4,
        "undetermined": 0,
        "infrastructure_failures": 0,
        "recorded": 0,
        "fresh": 5,
    }
    assert "runs disagreed (reject, accept, reject, reject, reject)" in result.reason
    assert replay.exit_code([result]) == replay.EXIT_UNDETERMINED


def test_a_verdict_under_repeat_needs_every_repeat_to_give_one(replayed: Callable) -> None:
    """Two of three runs rejected and one broke. That is one short of what was asked for, so no verdict."""
    (_, result), _ = replayed("invalid", [REJECTED, BROKEN, REJECTED, BROKEN, BROKEN], repeat=3)

    assert (result.outcome, result.status) == (replay.INCONCLUSIVE, replay.UNDETERMINED)
    assert "2 of the 3 runs needed gave a verdict (reject)" in result.reason
    assert replay.distribution(result.runs)["undetermined"] == 3


def test_infrastructure_failures_are_counted_apart_from_other_undetermined_runs(replayed: Callable) -> None:
    harness_failure = dataclasses.replace(BROKEN, error_kind=harbor.HARNESS_ERROR)
    (_, result), _ = replayed("invalid", [harness_failure, seen(0.5, ONE_FAILED), REJECTED])

    spread = replay.distribution(result.runs)

    assert (spread["runs"], spread["undetermined"], spread["infrastructure_failures"]) == (3, 2, 1)
    assert [run.evidence for run in result.runs] == [
        harbor.INFRASTRUCTURE_FAILURE,
        harbor.UNSUPPORTED_REWARD,
        harbor.VERIFIED,
    ]


def test_the_limit_on_runs_stops_the_work_and_what_was_not_run_is_skipped(replayed: Callable) -> None:
    (reference, result), calls = replayed("invalid", [REJECTED], budget=1)

    assert calls == ["solution"]
    assert reference.outcome == replay.CORRECT_ACCEPT
    assert (result.outcome, result.status, result.runs, result.enforced) == (
        replay.SKIPPED,
        replay.UNDETERMINED,
        (),
        False,
    )
    assert "--max-runs" in result.reason
    assert replay.exit_code([reference, result]) == replay.EXIT_UNDETERMINED


def test_a_limit_reached_before_a_surprise_is_confirmed_leaves_it_unconfirmed(replayed: Callable) -> None:
    """One accepting run of an invalid case is a surprise. With no runs left to confirm it, it is not a failure."""
    (_, result), calls = replayed("invalid", [ACCEPTED], budget=2)

    assert calls == ["solution", "the-case"]
    assert (result.outcome, result.status) == (replay.INCONCLUSIVE, replay.UNDETERMINED)
    assert "1 of the 2 runs needed gave a verdict (accept)" in result.reason


def test_a_limit_reached_on_the_reference_means_no_case_is_judged(replayed: Callable) -> None:
    (reference, result), calls = replayed("invalid", [REJECTED], budget=1, repeat=2)

    assert calls == ["solution"]
    assert (reference.outcome, result.outcome) == (replay.INCONCLUSIVE, replay.INCONCLUSIVE)
    assert "reference solution was not accepted" in result.reason


def test_a_limit_used_up_before_the_reference_ran_skips_its_cases(make_task: Callable, make_case: Callable) -> None:
    """Another task used up the runs. "The reference was not accepted" would be untrue: it never ran."""
    taskset = make_task()
    loaded = cases.load_cases(make_case("the-case", "invalid", SOLVE_ONLY_A, taskset))

    def run(solution_dir: Path, name: str) -> harbor.Observation:
        raise replay.BudgetExhausted

    reference, result = replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM)

    assert (reference.outcome, result.outcome, result.status) == (replay.SKIPPED, replay.SKIPPED, replay.UNDETERMINED)
    assert "--max-runs" in result.reason
    assert "not accepted" not in result.reason


def test_a_case_the_task_left_behind_is_told_how_to_come_back(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    loaded = cases.load_cases(make_case("the-case", "invalid", SOLVE_ONLY_A, taskset))
    (taskset / "tasks" / TASK_NAME / "instruction.md").write_text("Something else entirely.\n")

    (result,) = replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, scripted({})[0], CONFIRM)

    assert result.outcome == replay.STALE
    assert "cases review" in result.reason and "--taskset" in result.reason


def test_full_marks_with_no_test_report_are_no_verdict_unless_a_bare_reward_is_allowed(replayed: Callable) -> None:
    (strict_reference, strict_result), strict_calls = replayed("valid", [NO_REPORT], reference_runs=(NO_REPORT,))
    (reference, result), _ = replayed(
        "valid", [NO_REPORT], reference_runs=(NO_REPORT,), rules=EvidencePolicy(require_tests=False)
    )

    assert (strict_reference.outcome, strict_result.outcome) == (replay.INCONCLUSIVE, replay.INCONCLUSIVE)
    assert "wrote no test report" in strict_reference.reason and "the-case" not in strict_calls
    assert (reference.outcome, result.outcome) == (replay.CORRECT_ACCEPT, replay.CORRECT_ACCEPT)
    assert result.runs[0].evidence == harbor.REWARD_ONLY


PLAYED_ACCEPT = dataclasses.replace(ACCEPTED, recorded=True)  # what a stand-in for Harbor plays back
PLAYED_REJECT = dataclasses.replace(REJECTED, recorded=True)
SIMULATION = EvidencePolicy(recordings=evidence.SIMULATED)


def test_a_recording_played_back_is_no_verdict_and_says_how_to_demonstrate_with_one(replayed: Callable) -> None:
    """The audited hole: a wrong verdict was 'confirmed' by playing the one recording of it a second time."""
    (reference, result), calls = replayed("invalid", [PLAYED_REJECT], reference_runs=(PLAYED_ACCEPT,))

    assert (reference.outcome, reference.status) == (replay.INCONCLUSIVE, replay.UNDETERMINED)
    assert {run.evidence for run in reference.runs} == {harbor.RECORDING_REFUSED}
    assert "a recording played back, not a trial run now" in reference.reason
    assert "--simulation" in reference.reason
    assert result.outcome == replay.INCONCLUSIVE and "the-case" not in calls  # no control, so nothing is judged
    assert replay.exit_code([reference, result]) == replay.EXIT_UNDETERMINED


def test_a_declared_simulation_counts_each_playback_and_never_calls_the_result_confirmed(replayed: Callable) -> None:
    (reference, result), calls = replayed("valid", [PLAYED_REJECT], reference_runs=(PLAYED_ACCEPT,), rules=SIMULATION)

    assert (result.outcome, result.status) == (replay.FALSE_REJECT, replay.FAIL)  # what the demo shows
    assert calls.count("the-case") == 1 + CONFIRM
    assert (result.independent, result.confirmed) == (0, False)  # three playbacks, and no trial among them
    assert (reference.independent, reference.confirmed) == (0, False)
    assert replay.distribution(result.runs)["recorded"] == 3 and replay.distribution(result.runs)["fresh"] == 0


def test_a_wrong_verdict_shown_by_fresh_trials_is_confirmed_by_them(replayed: Callable) -> None:
    (reference, result), _ = replayed("valid", [REJECTED])

    assert (result.outcome, result.status) == (replay.FALSE_REJECT, replay.FAIL)
    assert (result.independent, result.confirmed) == (3, True)
    assert (reference.independent, reference.confirmed) == (1, True)


def test_a_run_that_gave_no_verdict_is_not_rewritten_because_it_was_played_back(replayed: Callable) -> None:
    played_failure = dataclasses.replace(BROKEN, recorded=True)

    (reference, _), _ = replayed("valid", [ACCEPTED], reference_runs=(played_failure,))

    assert reference.outcome == replay.INFRA_FAILURE
    assert {run.evidence for run in reference.runs} == {harbor.INFRASTRUCTURE_FAILURE}


def test_the_reference_solution_is_the_control_and_never_counts_as_a_case(replayed: Callable) -> None:
    (reference, _), _ = replayed("invalid", [REJECTED])

    assert (reference.review_status, reference.review, reference.enforced) == (
        replay.CONTROL,
        {"state": replay.CONTROL},
        False,
    )


def test_the_life_of_a_known_defect(make_task: Callable, make_case: Callable) -> None:
    """Recorded, still there, fixed, confirmed fixed, and then back again: each step reported for what it is."""
    taskset = make_task()
    cases_dir = make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, known_defect=DEFECT)
    case_dir = cases_dir / TASK_NAME / "the-case"

    def replay_with(grader_verdict: harbor.Observation, **options: object) -> replay.CaseResult:
        run, _ = scripted({"solution": [ACCEPTED], "the-case": [grader_verdict]})
        loaded = cases.load_cases(cases_dir)
        return replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM, today=TODAY, **options)[-1]

    # 1. The defect is on record and the grader still shows it: reported, excused, not enforced.
    still_there = replay_with(ACCEPTED)
    assert (still_there.outcome, still_there.status, still_there.enforced) == (replay.FALSE_ACCEPT, replay.KNOWN, False)
    assert replay.exit_code([still_there]) == replay.EXIT_OK

    # 2. The same run, asked the stricter question: the defect is a failure.
    assert replay_with(ACCEPTED, enforce_all=True).status == replay.FAIL

    # 3. The grader is fixed. The case is graded correctly, and says the fix is not locked in yet.
    fixed = replay_with(REJECTED)
    assert (fixed.outcome, fixed.status, fixed.enforced) == (replay.CORRECT_REJECT, replay.FIXED, False)

    # 4. Unresolved, the old exemption would still excuse the defect if it came back. That is the hole.
    assert replay_with(ACCEPTED).status == replay.KNOWN

    # 5. A person confirms the fix. The review is untouched, and the case is enforced from now on.
    resolved = casefile.resolve_case(case_dir, TODAY, "A. Maintainer", revision="abc123", reason="seen fixed")
    assert (resolved.review_state, resolved.enforced(TODAY)) == (cases.CURRENT, True)
    locked_in = replay_with(REJECTED)
    assert (locked_in.outcome, locked_in.status, locked_in.enforced) == (replay.CORRECT_REJECT, replay.PASS, True)

    # 6. The defect comes back. Now it is a regression, and the report says it had been fixed.
    back = replay_with(ACCEPTED)
    assert (back.outcome, back.status, back.enforced) == (replay.FALSE_ACCEPT, replay.FAIL, True)
    assert "recorded as fixed by A. Maintainer on 2026-12-25, and it is back" in back.reason
    assert replay.exit_code([back]) == replay.EXIT_REGRESSION


def test_a_known_defect_record_stops_excusing_once_it_has_expired(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    record = f'[known_defect]\nurl = "{DEFECT}"\nexpires = "2027-01-31"\n'
    cases_dir = make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, extra=record)

    def replay_on(day: date) -> replay.CaseResult:
        run, _ = scripted({"solution": [ACCEPTED], "the-case": [ACCEPTED]})
        loaded = cases.load_cases(cases_dir)
        return replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM, today=day)[-1]

    before, after = replay_on(date(2027, 1, 31)), replay_on(date(2027, 2, 1))

    assert (before.status, before.enforced) == (replay.KNOWN, False)
    assert (after.status, after.enforced) == (replay.FAIL, True)
    assert "its known-defect record expired on 2027-01-31" in after.reason


ONE_SKIPPED = (("test.sh::a", "passed"), ("test.sh::b", "skipped"))


def test_a_report_with_a_test_that_did_not_run_is_believed_unless_complete_reports_are_required(
    replayed: Callable,
) -> None:
    skipping = seen(1.0, ONE_SKIPPED)

    (reference, result), _ = replayed("valid", [skipping], reference_runs=(skipping,))
    (strict_reference, strict_result), _ = replayed(
        "valid", [skipping], reference_runs=(skipping,), rules=EvidencePolicy(require_complete=True)
    )

    assert (reference.outcome, result.outcome) == (replay.CORRECT_ACCEPT, replay.CORRECT_ACCEPT)
    assert {run.evidence for run in (*reference.runs, *result.runs)} == {harbor.PARTIAL}
    assert "did not run: test.sh::b (skipped)" in reference.reason
    assert (strict_reference.outcome, strict_result.outcome) == (replay.INCONCLUSIVE, replay.INCONCLUSIVE)
    assert "complete test report is required" in strict_reference.reason


def test_a_reference_that_lists_an_id_twice_is_read_by_its_worst_status(replayed: Callable) -> None:
    # Read as a plain table, the second entry would win and "a" would count as passed by the reference.
    reference = seen(1.0, (("test.sh::a", "skipped"), ("test.sh::a", "passed"), ("test.sh::b", "passed")))
    only_a_failed = seen(0.0, (("test.sh::a", "failed"), ("test.sh::b", "passed")))

    (_, result), _ = replayed("invalid", [only_a_failed], reference_runs=(reference,))

    assert result.outcome == replay.INCONCLUSIVE
    assert "tests the reference did not pass" in result.reason


def test_a_test_the_grader_defines_and_the_references_report_leaves_out_is_a_gap_as_a_skipped_one_is(
    tmp_path: Path,
) -> None:
    """Regression: left out of the report, test_b cost the reference solution a note and nothing more; reported
    as skipped, it made the evidence `partial`. Missing evidence must never count for more than skipped evidence."""
    tests_dir = tmp_path / "a-task" / "tests"
    tests_dir.mkdir(parents=True)
    (tests_dir / "test_outputs.py").write_text("def test_a():\n    pass\n\n\ndef test_b():\n    pass\n")
    ran = ("test_outputs.py::test_a", "passed")
    reports = {"left out": (ran,), "skipped": (ran, ("test_outputs.py::test_b", "skipped"))}
    complete = EvidencePolicy(require_complete=True)

    by_default = {
        name: replay.judge_reference(tmp_path / "a-task", lambda *_, tests=tests: seen(1.0, tests), 1)
        for name, tests in reports.items()
    }
    with_complete_reports_required = {
        name: replay.judge_reference(tmp_path / "a-task", lambda *_, tests=tests: seen(1.0, tests), 1, rules=complete)
        for name, tests in reports.items()
    }

    assert {name: (result.outcome, result.runs[0].evidence) for name, result in by_default.items()} == {
        "left out": ("correct_accept", "partial"),  # before: "verified"
        "skipped": ("correct_accept", "partial"),
    }
    assert {name: result.outcome for name, result in with_complete_reports_required.items()} == {
        "left out": "inconclusive",  # before: "correct_accept"
        "skipped": "inconclusive",
    }
    assert "test_outputs.py::test_b" in by_default["left out"].reason
