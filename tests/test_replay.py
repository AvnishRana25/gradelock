"""Tests for judging cases: scripted runs for the logic, then real Harbor runs on the fixture task."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import GRADE_NEEDS_NEWLINE, GRADE_ONLY_A, SOLVE_NO_NEWLINE, SOLVE_ONLY_A, TASK_NAME

from gradelock import cases, cli, harbor, replay

BOTH_PASSED = (("test.sh::a", "passed"), ("test.sh::b", "passed"))
ONE_FAILED = (("test.sh::a", "passed"), ("test.sh::b", "failed"))
CONFIRM = 2


def seen(
    reward: float | None, tests: tuple[tuple[str, str], ...] = (), error: str = "", exit_code: int = 0
) -> harbor.Observation:
    return harbor.Observation(
        reward=reward, error=error, tests=tests, solution_exit_code=exit_code, seconds=1.0, trial_dir=""
    )


ACCEPTED = seen(1.0, BOTH_PASSED)
REJECTED = seen(0.0, ONE_FAILED)
BROKEN = seen(None, error="Harbor failed")


def scripted(script: dict[str, list[harbor.Observation]]) -> tuple[replay.RunFunction, list[str]]:
    """A stand-in for Harbor: each solution folder name gets its scripted results in turn, the last one repeating."""
    calls: list[str] = []

    def run(solution_dir: Path, name: str) -> harbor.Observation:
        calls.append(solution_dir.name)
        results = script[solution_dir.name]
        return results[min(calls.count(solution_dir.name), len(results)) - 1]

    return run, calls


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
