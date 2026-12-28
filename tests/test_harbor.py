"""Tests for reading a Harbor trial and judging it. No Docker needed: trial folders are written by hand."""

import dataclasses
import json
import os
import sys
import warnings
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import TASK_NAME

from gradelock import harbor
from gradelock.evidence import EvidencePolicy

PASSED_BOTH = (("test.sh::a", "passed"), ("test.sh::b", "passed"))


def write_trial(
    job_dir: Path,
    reward: object = 1.0,
    exception: str | None = None,
    tests: tuple[tuple[str, str], ...] | None = PASSED_BOTH,
    exit_code: int | None = None,
    reward_valid: bool = True,
) -> Path:
    trial = job_dir / f"{TASK_NAME}__abc123"
    (trial / "verifier").mkdir(parents=True)
    (trial / "agent").mkdir()
    result = {
        "verifier_result": None if reward is None else {"rewards": {"reward": reward}},
        "exception_info": exception and {"exception_type": exception, "exception_message": "it broke"},
        "reward_valid": reward_valid,
    }
    (trial / "result.json").write_text(json.dumps(result))
    if tests is not None:
        report = {"results": {"tests": [{"name": name, "status": status} for name, status in tests]}}
        (trial / "verifier" / "ctrf.json").write_text(json.dumps(report))
    if exit_code is not None:
        (trial / "agent" / "exit-code.txt").write_text(str(exit_code))
    return trial


def observation(
    reward: float | None, tests: tuple[tuple[str, str], ...] = (), error: str = "", exit_code: int = 0
) -> harbor.Observation:
    return harbor.Observation(
        reward=reward, error=error, tests=tests, solution_exit_code=exit_code, seconds=1.0, trial_dir=""
    )


def test_read_trial_returns_the_reward_and_each_test_status(tmp_path: Path) -> None:
    trial = write_trial(tmp_path)

    seen = harbor.read_trial(tmp_path, seconds=2.5, harbor_output="")

    assert seen.reward == 1.0
    assert seen.error == ""
    assert seen.tests == PASSED_BOTH
    assert seen.solution_exit_code == 0
    assert seen.seconds == 2.5
    assert seen.trial_dir == str(trial)


def test_read_trial_without_a_result_is_an_error_that_quotes_harbor(tmp_path: Path) -> None:
    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="docker daemon is not running")

    assert seen.reward is None
    assert "docker daemon is not running" in seen.error


def test_read_trial_reports_the_harbor_exception_when_there_is_no_reward(tmp_path: Path) -> None:
    write_trial(tmp_path, reward=None, exception="VerifierTimeoutError", tests=None)

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.reward is None
    assert "VerifierTimeoutError" in seen.error


def test_a_solution_that_exits_non_zero_is_still_graded(tmp_path: Path) -> None:
    write_trial(tmp_path, reward=0.0, exception="NonZeroAgentExitCodeError", exit_code=3)

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.reward == 0.0
    assert seen.error == ""
    assert seen.solution_exit_code == 3


@pytest.mark.parametrize("reward", ["1", True, float("nan"), float("inf"), None, 2, -1, 10**400])
def test_a_reward_that_is_not_a_number_from_0_to_1_is_an_error(tmp_path: Path, reward: object) -> None:
    write_trial(tmp_path, reward=reward)

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.reward is None
    assert "reward" in seen.error


def test_a_test_report_that_is_a_symlink_is_never_followed(tmp_path: Path) -> None:
    trial = write_trial(tmp_path, tests=None)
    outside = tmp_path / "host-file.json"
    outside.write_text(json.dumps({"results": {"tests": [{"name": "planted", "status": "passed"}]}}))
    (trial / "verifier" / "ctrf.json").symlink_to(outside)

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.tests == () and seen.reward is None
    assert "cannot be trusted" in seen.error


@pytest.mark.parametrize(
    "report", ['{"results": {"tests": "not a list"}}', "not json", "x" * (harbor.MAX_REPORT_BYTES + 1)]
)
def test_a_test_report_that_cannot_be_read_makes_the_whole_trial_unusable(tmp_path: Path, report: str) -> None:
    trial = write_trial(tmp_path, tests=None)
    (trial / "verifier" / "ctrf.json").write_text(report)

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.reward is None
    assert "cannot be trusted" in seen.error


def test_a_trial_with_no_test_report_keeps_its_reward(tmp_path: Path) -> None:
    write_trial(tmp_path, reward=0.0, tests=None)

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.reward == 0.0 and seen.tests == ()


@pytest.mark.parametrize("exception", ["RuntimeError", "AgentTimeoutError", "NetworkConnectionError"])
def test_a_reward_from_a_trial_that_did_not_run_cleanly_is_not_used(tmp_path: Path, exception: str) -> None:
    # Harbor grades the container even when the solution was never run in it.
    write_trial(tmp_path, reward=0.0, exception=exception, tests=(("test.sh::a", "failed"),))

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.reward is None
    assert exception in seen.error


def test_a_reward_harbor_itself_marks_as_not_valid_is_not_used(tmp_path: Path) -> None:
    write_trial(tmp_path, reward=1.0, reward_valid=False)

    assert harbor.read_trial(tmp_path, seconds=1.0, harbor_output="").reward is None


def test_a_failed_solution_with_no_exit_code_file_still_counts_as_failed(tmp_path: Path) -> None:
    write_trial(tmp_path, reward=0.0, exception="NonZeroAgentExitCodeError")

    assert harbor.read_trial(tmp_path, seconds=1.0, harbor_output="").solution_exit_code != 0


def test_a_test_id_from_the_container_is_kept_whole_and_only_shown_safely(tmp_path: Path) -> None:
    raw = "a\n::error::gotcha\x1b[2J" + "x" * 500
    write_trial(tmp_path, tests=((raw, "passed"),))

    ((name, _),) = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="").tests

    assert name == raw  # identity is what the grader wrote
    shown = harbor.shown(name)
    assert shown.isprintable() and "\n" not in shown
    assert len(shown) < harbor.MAX_TEST_NAME_CHARS + 16


def test_two_long_ids_that_differ_only_at_the_end_stay_two_tests(tmp_path: Path) -> None:
    first, second = "t::" + "x" * 250 + "A", "t::" + "x" * 250 + "B"
    write_trial(tmp_path, reward=0.0, tests=((first, "passed"), (second, "failed")))

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert harbor.statuses(seen.tests) == {first: "passed", second: "failed"}
    assert harbor.shown(first) != harbor.shown(second)  # the cut is replaced by a digest of the whole id
    assert harbor.shown("t::short") == "t::short"


@pytest.mark.parametrize(
    ("entry", "problem"),
    [
        ({"name": {"nested": 1}, "status": "passed"}, "name"),
        ({"name": None, "status": "passed"}, "name"),
        ({"name": 7, "status": "passed"}, "name"),
        ({"name": "", "status": "passed"}, "name"),
        ({"name": "   ", "status": "passed"}, "name"),
        ({"name": "t::" + "x" * 5000, "status": "passed"}, "name"),
        ({"status": "passed"}, "name"),
        ({"name": "t::a", "status": None}, "status"),
        ({"name": "t::a", "status": ["passed"]}, "status"),
        ({"name": "t::a", "status": "banana"}, "status"),
        ({"name": "t::a", "status": "PASSED"}, "status"),
        ({"name": "t::a"}, "status"),
        ("t::a passed", "entry"),
    ],
)
def test_an_entry_that_is_not_a_named_test_with_a_known_status_spoils_the_report(
    tmp_path: Path, entry: object, problem: str
) -> None:
    trial = write_trial(tmp_path, tests=None)
    good = {"name": "t::fine", "status": "passed"}
    (trial / "verifier" / "ctrf.json").write_text(json.dumps({"results": {"tests": [good, entry]}}))

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.reward is None and seen.error_kind == harbor.REPORT_ERROR
    assert problem in seen.error and "test 2" in seen.error
    assert harbor.judge(seen, None).verdict == harbor.UNDETERMINED


@pytest.mark.parametrize("status", harbor.TEST_STATUSES)
def test_every_status_the_report_format_defines_is_read(tmp_path: Path, status: str) -> None:
    write_trial(tmp_path, tests=(("t::a", "passed"), ("t::b", status)))

    assert harbor.read_trial(tmp_path, seconds=1.0, harbor_output="").tests[1] == ("t::b", status)


def test_an_id_listed_twice_keeps_its_worst_status_and_is_named_as_repeated() -> None:
    tests = (("t::a", "passed"), ("t::a", "skipped"), ("t::b", "skipped"), ("t::b", "failed"), ("t::c", "passed"))

    assert harbor.statuses(tests) == {"t::a": "skipped", "t::b": "failed", "t::c": "passed"}
    assert harbor.repeated(tests) == ("t::a", "t::b")


def test_the_reason_for_a_partial_report_says_what_did_not_run_and_what_repeats() -> None:
    tests = (("t::a", "passed"), ("t::a", "passed"), ("t::b", "skipped"), ("t::c", "pending"))

    verdict, reason, evidence = harbor.judge(observation(1.0, tests), reference_tests=None)

    assert (verdict, evidence) == (harbor.ACCEPT, harbor.PARTIAL)
    assert "1 of 3 tests passed" in reason
    assert "did not run: t::b (skipped), t::c (pending)" in reason
    assert "listed more than once: t::a" in reason


def test_the_reference_is_accepted_on_full_marks_with_no_failing_test() -> None:
    verdict, reason, _ = harbor.judge(observation(1.0, PASSED_BOTH), reference_tests=None)

    assert verdict == harbor.ACCEPT
    assert "2 of 2" in reason


def test_full_marks_with_a_failing_test_is_not_trusted() -> None:
    tests = (("test.sh::a", "passed"), ("test.sh::b", "failed"))

    verdict, reason, _ = harbor.judge(observation(1.0, tests), reference_tests=None)

    assert verdict == harbor.UNDETERMINED
    assert "test.sh::b" in reason


def test_full_marks_count_only_when_the_same_tests_passed_as_for_the_reference() -> None:
    reference = dict(PASSED_BOTH)

    assert harbor.judge(observation(1.0, PASSED_BOTH), reference)[0] == harbor.ACCEPT
    verdict, reason, _ = harbor.judge(observation(1.0, PASSED_BOTH[:1]), reference)
    assert verdict == harbor.UNDETERMINED
    assert "test.sh::b" in reason


def test_zero_counts_as_a_rejection_only_when_a_test_ran_and_failed() -> None:
    reference = dict(PASSED_BOTH)
    one_failed = (("test.sh::a", "passed"), ("test.sh::b", "failed"))

    verdict, reason, _ = harbor.judge(observation(0.0, one_failed), reference)
    assert verdict == harbor.REJECT
    assert "test.sh::b" in reason
    assert harbor.judge(observation(0.0, PASSED_BOTH), reference)[0] == harbor.UNDETERMINED
    assert harbor.judge(observation(0.0, ()), reference)[0] == harbor.UNDETERMINED


REWARD_ONLY_GRADERS = EvidencePolicy(require_tests=False)  # the compatibility mode: --allow-reward-only


def test_a_grader_that_writes_no_test_report_shows_nothing_unless_a_bare_reward_is_allowed() -> None:
    verdict, reason, evidence = harbor.judge(observation(1.0), reference_tests=None)

    assert (verdict, evidence) == (harbor.UNDETERMINED, harbor.REWARD_ONLY)
    assert "wrote no test report" in reason and "--allow-reward-only" in reason


def test_with_a_bare_reward_allowed_such_a_grader_can_show_an_acceptance_but_never_a_rejection() -> None:
    assert harbor.judge(observation(1.0), None, rules=REWARD_ONLY_GRADERS)[0] == harbor.ACCEPT
    assert harbor.judge(observation(1.0), {}, rules=REWARD_ONLY_GRADERS)[0] == harbor.ACCEPT
    # Reward 0 with no report is also what a grader writes when its tools failed to install.
    verdict, reason, _ = harbor.judge(observation(0.0), {}, rules=REWARD_ONLY_GRADERS)
    assert verdict == harbor.UNDETERMINED
    assert "may not have run" in reason


def test_a_test_missing_from_a_report_is_never_better_evidence_than_one_the_report_calls_skipped() -> None:
    """A grader that stops at its first failure lists nothing after it. Before 0.3.0 such a report counted as
    `verified`, while the same report with the remaining tests listed as skipped counted as `partial`."""
    reference = {"t::a": "passed", "t::b": "passed", "t::c": "passed"}
    stopped_early = (("t::a", "failed"),)
    said_skipped = (("t::a", "failed"), ("t::b", "skipped"), ("t::c", "skipped"))

    missing = harbor.judge(observation(0.0, stopped_early), reference)
    skipped = harbor.judge(observation(0.0, said_skipped), reference)

    assert (missing.verdict, missing.evidence) == (skipped.verdict, skipped.evidence) == (harbor.REJECT, harbor.PARTIAL)
    assert "not in this report, though the reference solution's report lists them: t::b, t::c" in missing.reason
    complete = EvidencePolicy(require_complete=True)
    assert harbor.judge(observation(0.0, stopped_early), reference, rules=complete).verdict == harbor.UNDETERMINED
    assert harbor.judge(observation(0.0, said_skipped), reference, rules=complete).verdict == harbor.UNDETERMINED


def test_a_test_the_reference_solutions_report_never_listed_makes_the_report_partial() -> None:
    """Parameterised tests made from the solution's own output, or a second report only this run wrote."""
    reference = dict(PASSED_BOTH)
    one_more = (*PASSED_BOTH, ("extra-ctrf: checks.py::test_made_up[3]", "passed"))

    verdict, reason, evidence = harbor.judge(observation(1.0, one_more), reference)

    assert (verdict, evidence) == (harbor.ACCEPT, harbor.PARTIAL)
    assert "not in the reference solution's report: extra-ctrf: checks.py::test_made_up[3]" in reason


def test_a_failure_in_a_test_the_reference_skipped_is_not_a_rejection() -> None:
    reference = {"test.sh::a": "passed", "test.sh::net": "skipped"}
    only_the_skipped_one_failed = (("test.sh::a", "passed"), ("test.sh::net", "failed"))

    verdict, reason, _ = harbor.judge(observation(0.0, only_the_skipped_one_failed), reference)

    assert verdict == harbor.UNDETERMINED
    assert "did not pass" in reason


@pytest.mark.parametrize("tests", ["[]", "{}", '""', "null"])
def test_a_report_that_lists_no_test_is_not_a_report_of_anything(tmp_path: Path, tests: str) -> None:
    # A grader that ran no test still writes reward 0. Read as "no report", that would look like a rejection.
    trial = write_trial(tmp_path, reward=0.0, tests=None)
    (trial / "verifier" / "ctrf.json").write_text(f'{{"results": {{"tests": {tests}}}}}')

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.reward is None
    assert "lists no test" in seen.error
    assert harbor.judge(seen, {"test.sh::a": "passed"})[0] == harbor.UNDETERMINED


def test_a_failure_in_a_second_test_report_is_a_rejection(tmp_path: Path) -> None:
    # Seen on fix-code-vulnerability: its grader runs two test sessions and zeroes the reward if either fails.
    trial = write_trial(tmp_path, reward=0.0)
    second = {"results": {"tests": [{"name": "test/test_x.py::t", "status": "failed"}]}}
    (trial / "verifier" / "original-repo-ctrf.json").write_text(json.dumps(second))
    reference = {**dict(PASSED_BOTH), "original-repo-ctrf: test/test_x.py::t": "passed"}

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.tests == (*PASSED_BOTH, ("original-repo-ctrf: test/test_x.py::t", "failed"))
    assert harbor.judge(seen, reference)[0] == harbor.REJECT


def test_a_second_test_report_that_cannot_be_trusted_spoils_the_trial(tmp_path: Path) -> None:
    trial = write_trial(tmp_path, reward=0.0)
    outside = tmp_path / "host-file.json"
    outside.write_text(json.dumps({"results": {"tests": [{"name": "planted", "status": "failed"}]}}))
    (trial / "verifier" / "extra-ctrf.json").symlink_to(outside)

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.reward is None and "cannot be trusted" in seen.error
    assert harbor.judge(seen, dict(PASSED_BOTH))[0] == harbor.UNDETERMINED


def test_extra_test_reports_are_read_in_name_order_and_only_so_many(tmp_path: Path) -> None:
    trial = write_trial(tmp_path)
    one_test = json.dumps({"results": {"tests": [{"name": "t", "status": "passed"}]}})
    for name in ("b-ctrf.json", "a-ctrf.json"):
        (trial / "verifier" / name).write_text(one_test)

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")
    assert seen.tests == (*PASSED_BOTH, ("a-ctrf: t", "passed"), ("b-ctrf: t", "passed"))

    # A container could leave thousands of reports to fill this machine's memory.
    for number in range(harbor.MAX_EXTRA_REPORTS):
        (trial / "verifier" / f"n{number}-ctrf.json").write_text(one_test)
    assert harbor.read_trial(tmp_path, seconds=1.0, harbor_output="").reward is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any folder")
def test_a_verifier_folder_that_cannot_be_read_is_an_error_not_a_crash(tmp_path: Path) -> None:
    trial = write_trial(tmp_path, reward=0.0)
    (trial / "verifier").chmod(0)
    try:
        seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")
    finally:
        (trial / "verifier").chmod(0o755)

    assert seen.reward is None and "cannot be trusted" in seen.error


def test_unexecuted_tests_understands_names_from_a_second_report(tmp_path: Path) -> None:
    (tmp_path / "test_x.py").write_text("def test_a(): pass\ndef test_b(): pass\n")

    missing = harbor.unexecuted_tests(tmp_path, ["r-ctrf: test_x.py::test_a", "test_x.py::test_b[x: y]"])

    assert missing == ()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_a_pipe_in_place_of_the_report_is_not_read(tmp_path: Path) -> None:
    trial = write_trial(tmp_path, tests=None)
    os.mkfifo(trial / "verifier" / "ctrf.json")  # reading this would block for ever

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert seen.reward is None
    assert "cannot be trusted" in seen.error


def test_what_harbor_printed_is_made_safe_to_show(tmp_path: Path) -> None:
    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="line one\n\x1b[31mline two\x07")

    assert "\x1b" not in seen.error and "\x07" not in seen.error and "\n" not in seen.error
    assert "line one" in seen.error and "line two" in seen.error


def test_no_trial_folder_means_harbor_never_started_and_a_dead_trial_does_not(tmp_path: Path) -> None:
    nothing_written = harbor.read_trial(tmp_path / "job-a", seconds=1.0, harbor_output="")
    (tmp_path / "job-b" / "task__abc").mkdir(parents=True)  # a trial began, and left no result

    began_then_died = harbor.read_trial(tmp_path / "job-b", seconds=1.0, harbor_output="")

    assert nothing_written.never_started
    assert began_then_died.reward is None and not began_then_died.never_started


def test_the_reference_is_rejected_only_when_a_test_ran_and_failed() -> None:
    one_failed = (("test.sh::a", "passed"), ("test.sh::b", "failed"))

    assert harbor.judge(observation(0.0, one_failed), reference_tests=None)[0] == harbor.REJECT
    # A grader whose tools failed to install writes 0 and no report. That is not a rejection.
    verdict, reason, _ = harbor.judge(observation(0.0), reference_tests=None)
    assert verdict == harbor.UNDETERMINED
    assert "may not have run" in reason


def test_a_solution_script_that_failed_shows_nothing_about_the_grader() -> None:
    one_failed = (("test.sh::a", "passed"), ("test.sh::b", "failed"))
    crashed = observation(0.0, one_failed, exit_code=127)

    verdict, reason, _ = harbor.judge(crashed, dict(PASSED_BOTH))
    assert verdict == harbor.UNDETERMINED
    assert "exit code 127" in reason
    # The step-removal probe expects shortened scripts to fail, and still wants the grader's answer.
    assert harbor.judge(crashed, dict(PASSED_BOTH), solution_may_fail=True)[0] == harbor.REJECT


@pytest.mark.parametrize("status", ["skipped", "other", "pending"])
def test_full_marks_with_no_test_that_passed_is_not_trusted(status: str) -> None:
    tests = (("test.sh::a", status), ("test.sh::b", status))

    verdict, reason, _ = harbor.judge(observation(1.0, tests), reference_tests=None)

    assert verdict == harbor.UNDETERMINED
    assert "no test that passed" in reason


def test_a_failure_in_a_test_the_reference_never_ran_is_not_a_rejection() -> None:
    crashed_on_collection = (("pytest::collect", "failed"),)

    verdict, reason, _ = harbor.judge(observation(0.0, crashed_on_collection), dict(PASSED_BOTH))

    assert verdict == harbor.UNDETERMINED
    assert "pytest::collect" in reason


def test_a_test_reported_as_both_failed_and_passed_is_evidence_of_neither_verdict() -> None:
    """Regression: the failure was believed, and a rejection rested on it; the same test skipped showed nothing.

    A report that contradicts itself is never worth more than one that says a test did not run.
    """
    twice = (("test.sh::a", "failed"), ("test.sh::a", "passed"), ("test.sh::b", "passed"))
    skipped = (("test.sh::a", "skipped"), ("test.sh::b", "passed"))

    assert harbor.judge(observation(1.0, twice), reference_tests=None)[::2] == (
        harbor.UNDETERMINED,
        harbor.INCONSISTENT,
    )
    for reference in (None, dict(PASSED_BOTH)):
        verdict, reason, evidence = harbor.judge(observation(0.0, twice), reference)
        assert (verdict, evidence) == (harbor.UNDETERMINED, harbor.INCONSISTENT)
        assert "listed with another status too: test.sh::a" in reason
        assert harbor.judge(observation(0.0, skipped), reference)[0] == harbor.UNDETERMINED


def test_a_test_that_did_fail_is_still_a_rejection_beside_one_reported_both_ways() -> None:
    tests = (("test.sh::a", "failed"), ("test.sh::a", "passed"), ("test.sh::b", "failed"))

    verdict, reason, evidence = harbor.judge(observation(0.0, tests), dict(PASSED_BOTH))

    assert (verdict, evidence) == (harbor.REJECT, harbor.PARTIAL)  # partial: an id is listed more than once
    assert "failed tests: test.sh::b;" in reason and "listed more than once: test.sh::a" in reason


def test_a_partial_reward_is_no_verdict_either_way() -> None:
    """A claim is "valid" or "invalid". A grader that awards half marks answers a different question."""
    half_failed = (("test.sh::a", "passed"), ("test.sh::b", "failed"))

    verdict, reason, evidence = harbor.judge(observation(0.5, half_failed), reference_tests=dict(PASSED_BOTH))

    assert (verdict, evidence) == (harbor.UNDETERMINED, harbor.UNSUPPORTED_REWARD)
    assert "0.5" in reason


def test_a_run_without_a_reward_is_undetermined() -> None:
    verdict, reason, _ = harbor.judge(observation(None, error="Harbor failed"), reference_tests={})

    assert verdict == harbor.UNDETERMINED
    assert reason == "Harbor failed"


def test_assemble_task_swaps_in_the_given_solution(make_task: Callable, tmp_path: Path) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    solution = tmp_path / "case"
    solution.mkdir()
    (solution / "solve.sh").write_text("#!/bin/bash\necho from the case\n")
    (solution / "case.toml").write_text("schema_version = 1\n")

    work = harbor.assemble_task(task_dir, solution, tmp_path / "work")

    assert work.name == TASK_NAME
    assert (work / "solution" / "solve.sh").read_text() == "#!/bin/bash\necho from the case\n"
    assert not (work / "solution" / "case.toml").exists()
    assert (work / "tests" / "test.sh").read_text() == (task_dir / "tests" / "test.sh").read_text()
    assert (work / "instruction.md").exists()
    assert "from the case" not in (task_dir / "solution" / "solve.sh").read_text()


def test_unexecuted_tests_lists_test_functions_the_report_never_mentions(tmp_path: Path) -> None:
    (tmp_path / "test_outputs.py").write_text(
        "def test_ran(): pass\n\ndef test_never_ran(): pass\n\ndef helper(): pass\n\n"
        "class TestGroup:\n    def test_in_class(self): pass\n"
    )
    reported = ("test_outputs.py::test_ran[case0]", "test_outputs.py::TestGroup::test_in_class")

    assert harbor.unexecuted_tests(tmp_path, reported) == ("test_outputs.py::test_never_ran",)


def test_unexecuted_tests_ignores_reports_that_are_not_from_python_files(tmp_path: Path) -> None:
    assert harbor.unexecuted_tests(tmp_path, ("test.sh::a", "no-separator")) == ()


def test_a_graders_own_careless_string_is_neither_reported_nor_a_reason_to_stop_reading(tmp_path: Path) -> None:
    """Seen on a real task: Python warns about "\\." in the grader's file. That is the grader's business."""
    (tmp_path / "test_outputs.py").write_text('PATTERN = "\\."\n\ndef test_ran(): pass\n\ndef test_never_ran(): pass\n')

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        missing = harbor.unexecuted_tests(tmp_path, ["test_outputs.py::test_ran"])

    assert missing == ("test_outputs.py::test_never_ran",)


def test_unexecuted_tests_never_reads_a_file_outside_the_grader_folder(tmp_path: Path) -> None:
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tmp_path / "secret.py").write_text("def test_private_name(): pass\n")
    reported = ["../secret.py::test_other", f"{tmp_path / 'secret.py'}::test_other"]

    assert harbor.unexecuted_tests(tests_dir, reported) == ()


def test_assemble_task_copies_a_link_as_a_link_and_never_its_target(make_task: Callable, tmp_path: Path) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    secret = tmp_path / "host-secret.txt"
    secret.write_text("private")
    solution = tmp_path / "solution"
    solution.mkdir()
    (solution / "solve.sh").write_text("#!/bin/bash\n")
    (solution / "leak").symlink_to(secret)

    work = harbor.assemble_task(task_dir, solution, tmp_path / "work")

    assert (work / "solution" / "leak").is_symlink()


def test_harbor_that_cannot_be_started_is_an_error_not_a_verdict(make_task: Callable, tmp_path: Path) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME

    seen = harbor.run_solution(task_dir, task_dir / "solution", tmp_path / "run", "x-1", "no-such-harbor-cmd", ())

    assert seen.reward is None
    assert "could not be started" in seen.error
    assert seen.never_started  # the harness failing, not the task


def test_harbor_exiting_before_it_starts_a_trial_is_tried_again(
    make_task: Callable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Harbor's own start-up check gives up when Docker is slow to answer. No trial means no evidence.
    task_dir = make_task() / "tasks" / TASK_NAME
    flaky_start = tmp_path / "flaky_harbor.py"
    flaky_start.write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "job = Path(args[args.index('-o') + 1]) / args[args.index('--job-name') + 1]\n"
        "if not job.name.endswith('-start2'):\n"
        "    sys.exit('Docker daemon is not running.')\n"
        "(job / 't__x' / 'verifier').mkdir(parents=True)\n"
        "(job / 't__x' / 'result.json').write_text(json.dumps({'verifier_result': {'rewards': {'reward': 1.0}}}))\n"
    )
    monkeypatch.setattr(harbor, "START_RETRY_PAUSE_SEC", 0.0)

    seen = harbor.run_solution(
        task_dir, task_dir / "solution", tmp_path / "run", "x-1", f"{sys.executable} {flaky_start}", ()
    )

    assert seen.reward == 1.0
    assert seen.start_attempts == 2


def test_harbor_that_never_starts_a_trial_gives_up_as_an_error(
    make_task: Callable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    monkeypatch.setattr(harbor, "START_RETRY_PAUSE_SEC", 0.0)

    seen = harbor.run_solution(task_dir, task_dir / "solution", tmp_path / "run", "x-1", "false", ())

    assert seen.reward is None
    assert seen.start_attempts == harbor.START_ATTEMPTS
    assert seen.never_started
    assert "0 trial results" in seen.error


def test_a_trial_that_started_and_then_died_is_not_started_again(
    make_task: Callable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Starting it again could hide a real failure of the task behind a later, luckier run.
    task_dir = make_task() / "tasks" / TASK_NAME
    dies = tmp_path / "dying_harbor.py"
    dies.write_text(
        "import sys\nfrom pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "job = Path(args[args.index('-o') + 1]) / args[args.index('--job-name') + 1]\n"
        "(job / 't__x').mkdir(parents=True)\n"
        "sys.exit('the build ran out of memory')\n"
    )
    monkeypatch.setattr(harbor, "START_RETRY_PAUSE_SEC", 0.0)

    seen = harbor.run_solution(task_dir, task_dir / "solution", tmp_path / "run", "x-1", f"{sys.executable} {dies}", ())

    assert seen.reward is None
    assert seen.start_attempts == 1 and not seen.never_started
    assert "ran out of memory" in seen.error


FAILED_B = (("test.sh::a", "passed"), ("test.sh::b", "failed"))
SKIPPED_BOTH = (("test.sh::a", "skipped"), ("test.sh::b", "skipped"))
ONE_SKIPPED = (("test.sh::a", "passed"), ("test.sh::b", "skipped"))
ONE_PENDING = (("test.sh::a", "passed"), ("test.sh::b", "pending"))
ONE_OTHER = (("test.sh::a", "passed"), ("test.sh::b", "other"))
LISTED_TWICE = (*PASSED_BOTH, ("test.sh::a", "passed"))
ONE_MORE = (("test.sh::c", "passed"),)
REFERENCE = dict(PASSED_BOTH)
NO_REPORT: dict[str, str] = {}  # the reference solution's run wrote no test report either
ITSELF = None  # judging the reference solution itself


@pytest.mark.parametrize(
    ("reward", "tests", "reference", "options", "verdict", "evidence"),
    [
        # Full marks.
        (1.0, PASSED_BOTH, REFERENCE, {}, harbor.ACCEPT, harbor.VERIFIED),
        (1.0, PASSED_BOTH, ITSELF, {}, harbor.ACCEPT, harbor.VERIFIED),
        (1.0, PASSED_BOTH, REFERENCE, {"reward_only": True}, harbor.ACCEPT, harbor.VERIFIED),
        (1.0, (), NO_REPORT, {"reward_only": True}, harbor.ACCEPT, harbor.REWARD_ONLY),
        (1.0, (), ITSELF, {"reward_only": True}, harbor.ACCEPT, harbor.REWARD_ONLY),
        (1.0, (), NO_REPORT, {}, harbor.UNDETERMINED, harbor.REWARD_ONLY),
        (1.0, (), ITSELF, {}, harbor.UNDETERMINED, harbor.REWARD_ONLY),
        # The reference solution's run wrote no report and this one did: full marks stand, as partial evidence.
        (1.0, PASSED_BOTH, NO_REPORT, {"reward_only": True}, harbor.ACCEPT, harbor.PARTIAL),
        (
            1.0,
            (),
            REFERENCE,
            {},
            harbor.UNDETERMINED,
            harbor.INCONSISTENT,
        ),  # the reference reported tests; this did not
        (1.0, FAILED_B, REFERENCE, {}, harbor.UNDETERMINED, harbor.INCONSISTENT),
        (1.0, SKIPPED_BOTH, NO_REPORT, {}, harbor.UNDETERMINED, harbor.INCONSISTENT),
        (1.0, PASSED_BOTH[:1], REFERENCE, {}, harbor.UNDETERMINED, harbor.INCONSISTENT),  # one test went missing
        # Full marks from a report in which a test did not run, or an id is listed twice: believed, never "verified".
        (1.0, ONE_SKIPPED, ITSELF, {}, harbor.ACCEPT, harbor.PARTIAL),
        (1.0, ONE_SKIPPED, dict(ONE_SKIPPED), {}, harbor.ACCEPT, harbor.PARTIAL),
        (1.0, ONE_SKIPPED, ITSELF, {"reward_only": True}, harbor.ACCEPT, harbor.PARTIAL),
        (1.0, ONE_SKIPPED, ITSELF, {"complete": True}, harbor.UNDETERMINED, harbor.PARTIAL),
        (1.0, ONE_PENDING, ITSELF, {}, harbor.ACCEPT, harbor.PARTIAL),
        (1.0, ONE_OTHER, ITSELF, {}, harbor.ACCEPT, harbor.PARTIAL),
        (1.0, LISTED_TWICE, ITSELF, {}, harbor.ACCEPT, harbor.PARTIAL),
        (1.0, LISTED_TWICE, REFERENCE, {}, harbor.ACCEPT, harbor.PARTIAL),
        (1.0, LISTED_TWICE, ITSELF, {"complete": True}, harbor.UNDETERMINED, harbor.PARTIAL),
        # A test the reference solution's report never listed.
        (1.0, PASSED_BOTH + ONE_MORE, REFERENCE, {}, harbor.ACCEPT, harbor.PARTIAL),
        (1.0, PASSED_BOTH + ONE_MORE, REFERENCE, {"complete": True}, harbor.UNDETERMINED, harbor.PARTIAL),
        (1.0, PASSED_BOTH + ONE_MORE, ITSELF, {"complete": True}, harbor.ACCEPT, harbor.VERIFIED),
        (1.0, ONE_SKIPPED, REFERENCE, {}, harbor.UNDETERMINED, harbor.INCONSISTENT),  # the reference ran that test
        (1.0, PASSED_BOTH, REFERENCE, {"complete": True}, harbor.ACCEPT, harbor.VERIFIED),
        # No marks.
        (0.0, FAILED_B + (("test.sh::c", "skipped"),), REFERENCE, {}, harbor.REJECT, harbor.PARTIAL),
        (0.0, FAILED_B + FAILED_B, REFERENCE, {}, harbor.REJECT, harbor.PARTIAL),
        (0.0, FAILED_B + FAILED_B, REFERENCE, {"complete": True}, harbor.UNDETERMINED, harbor.PARTIAL),
        (0.0, FAILED_B, REFERENCE, {"complete": True}, harbor.REJECT, harbor.VERIFIED),
        # A test the reference solution's report lists is not in this one: the grader stopped early, or lost it.
        (0.0, FAILED_B[1:], REFERENCE, {}, harbor.REJECT, harbor.PARTIAL),
        (0.0, FAILED_B[1:], REFERENCE, {"complete": True}, harbor.UNDETERMINED, harbor.PARTIAL),
        (0.0, FAILED_B + ONE_MORE, REFERENCE, {}, harbor.REJECT, harbor.PARTIAL),
        (0.0, FAILED_B, REFERENCE, {}, harbor.REJECT, harbor.VERIFIED),
        (0.0, FAILED_B, ITSELF, {}, harbor.REJECT, harbor.VERIFIED),
        (0.0, FAILED_B, REFERENCE, {"reward_only": True}, harbor.REJECT, harbor.VERIFIED),
        (0.0, (), REFERENCE, {}, harbor.UNDETERMINED, harbor.REWARD_ONLY),  # the grader may not have run at all
        (0.0, (), NO_REPORT, {}, harbor.UNDETERMINED, harbor.REWARD_ONLY),
        (0.0, PASSED_BOTH, REFERENCE, {}, harbor.UNDETERMINED, harbor.INCONSISTENT),
        (0.0, FAILED_B, {"test.sh::a": "passed", "test.sh::b": "failed"}, {}, harbor.UNDETERMINED, harbor.INCONSISTENT),
        (0.0, FAILED_B, NO_REPORT, {}, harbor.UNDETERMINED, harbor.INCONSISTENT),
        # Partial credit is neither.
        (0.5, FAILED_B, REFERENCE, {}, harbor.UNDETERMINED, harbor.UNSUPPORTED_REWARD),
        (0.999, PASSED_BOTH, REFERENCE, {}, harbor.UNDETERMINED, harbor.UNSUPPORTED_REWARD),
        (0.001, FAILED_B, REFERENCE, {}, harbor.UNDETERMINED, harbor.UNSUPPORTED_REWARD),
        # The solution script itself failed.
        (1.0, PASSED_BOTH, REFERENCE, {"exit_code": 3}, harbor.UNDETERMINED, harbor.SOLUTION_FAILED),
        (0.0, FAILED_B, REFERENCE, {"exit_code": 3}, harbor.UNDETERMINED, harbor.SOLUTION_FAILED),
        (0.0, FAILED_B, REFERENCE, {"exit_code": 3, "solution_may_fail": True}, harbor.REJECT, harbor.VERIFIED),
    ],
)
def test_the_decision_table_for_one_trial(
    reward: float, tests: tuple, reference: dict | None, options: dict, verdict: str, evidence: str
) -> None:
    """Every row: what one trial showed, and the verdict and evidence class it earns. Nothing here is a guess."""
    seen = observation(reward, tests, exit_code=options.pop("exit_code", 0))
    rules = EvidencePolicy(
        require_tests=not options.pop("reward_only", False), require_complete=options.pop("complete", False)
    )

    judged = harbor.judge(seen, reference, rules=rules, **options)

    assert (judged.verdict, judged.evidence) == (verdict, evidence)
    assert judged.reason


@pytest.mark.parametrize(
    ("kind", "evidence"),
    [
        (harbor.HARNESS_ERROR, harbor.INFRASTRUCTURE_FAILURE),
        (harbor.TRIAL_ERROR, harbor.INFRASTRUCTURE_FAILURE),
        (harbor.NO_REWARD, harbor.MISSING),
        (harbor.REPORT_ERROR, harbor.INCONSISTENT),
        ("", harbor.INFRASTRUCTURE_FAILURE),
    ],
)
def test_a_trial_with_no_reward_is_never_a_verdict_whatever_went_wrong(kind: str, evidence: str) -> None:
    seen = dataclasses.replace(observation(None, error="it broke"), error_kind=kind)

    assert harbor.judge(seen, REFERENCE) == (harbor.UNDETERMINED, "it broke", evidence)
    assert harbor.judge(seen, ITSELF, solution_may_fail=True, rules=REWARD_ONLY_GRADERS).verdict == harbor.UNDETERMINED


@pytest.mark.parametrize(
    ("trial", "kind"),
    [
        ({"reward": None, "exception": "VerifierTimeoutError", "tests": None}, harbor.TRIAL_ERROR),
        ({"reward": 1.0, "exception": "RuntimeError"}, harbor.TRIAL_ERROR),
        ({"reward": None, "tests": None}, harbor.NO_REWARD),
        ({"reward": 2}, harbor.NO_REWARD),
        ({"reward": 1.0, "reward_valid": False}, harbor.TRIAL_ERROR),  # Harbor itself says not to use it
        ({"reward": 1.0}, ""),
    ],
)
def test_read_trial_says_which_kind_of_failure_left_no_reward(tmp_path: Path, trial: dict, kind: str) -> None:
    write_trial(tmp_path, **trial)

    seen = harbor.read_trial(tmp_path, seconds=1.0, harbor_output="")

    assert (seen.error_kind, seen.reward is None) == (kind, bool(kind))


def test_read_trial_marks_a_missing_trial_and_a_bad_report_differently(tmp_path: Path) -> None:
    never_ran = harbor.read_trial(tmp_path / "nothing", seconds=1.0, harbor_output="")
    trial = write_trial(tmp_path)
    (trial / "verifier" / "ctrf.json").write_text("{ not json")

    assert never_ran.error_kind == harbor.HARNESS_ERROR
    assert harbor.read_trial(tmp_path, seconds=1.0, harbor_output="").error_kind == harbor.REPORT_ERROR


@pytest.mark.parametrize("part", ["solution", "tests", "environment", "instruction.md", "task.toml"])
def test_a_task_with_a_linked_part_is_never_copied(make_task: Callable, tmp_path: Path, part: str) -> None:
    """Copying follows a link at the top of what it copies. `solution -> ~/.ssh` put host files in the container."""
    task_dir = make_task() / "tasks" / TASK_NAME
    moved = tmp_path / f"elsewhere-{part}"
    (task_dir / part).rename(moved)
    (task_dir / part).symlink_to(moved)

    with pytest.raises(OSError, match="is a link"):
        harbor.assemble_task(task_dir, tmp_path / "case", tmp_path / "work")
    seen = harbor.run_solution(task_dir, task_dir / "solution", tmp_path / "run", "x-1", "true", ())

    assert not (tmp_path / "work").exists()
    assert seen.reward is None and "is a link" in seen.error


def test_a_linked_task_folder_or_solution_folder_is_never_copied(make_task: Callable, tmp_path: Path) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    (tmp_path / "task-link").symlink_to(task_dir)
    (tmp_path / "solution-link").symlink_to(task_dir / "solution")

    with pytest.raises(OSError, match="is a link"):
        harbor.assemble_task(tmp_path / "task-link", task_dir / "solution", tmp_path / "work")
    with pytest.raises(OSError, match="is a link"):
        harbor.assemble_task(task_dir, tmp_path / "solution-link", tmp_path / "work")


def test_a_trial_is_never_read_from_a_job_folder_that_was_already_there(
    make_task: Callable, tmp_path: Path, fake_harbor: str
) -> None:
    """Harbor refuses a job name it has seen and writes nothing. The old result must not be read as this run's."""
    task_dir = make_task() / "tasks" / TASK_NAME
    first = harbor.run_solution(task_dir, task_dir / "solution", tmp_path / "run", "a--b--c-1", fake_harbor, ())

    again = harbor.run_solution(task_dir, task_dir / "solution", tmp_path / "run", "a--b--c-1", fake_harbor, ())

    assert first.reward == 1.0
    assert again.reward is None and "already" in again.error


def test_an_exit_code_file_of_any_size_is_read_without_loading_it(tmp_path: Path) -> None:
    huge = tmp_path / "exit-code.txt"
    with huge.open("wb") as file:
        file.truncate(50_000_000)

    assert harbor._read_exit_code(huge, solution_failed=False) == 0
    assert harbor._read_exit_code(huge, solution_failed=True) == harbor.UNKNOWN_EXIT_CODE


def test_many_tests_are_counted_in_one_pass() -> None:
    tests = [(f"t::{number}", "passed") for number in range(200_000)] + [("t::7", "failed")]

    statuses = harbor.statuses(tests)

    assert len(statuses) == 200_000 and statuses["t::7"] == "failed"


def test_a_task_that_can_reach_the_host_is_pointed_out(make_task: Callable) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    assert harbor.host_reach(task_dir) == ()

    (task_dir / "environment" / "docker-compose.yaml").write_text("services: {}\n")
    (task_dir / "task.toml").write_text((task_dir / "task.toml").read_text() + '\n[environment.env]\nKEY = "${HOME}"\n')

    assert harbor.host_reach(task_dir) == (
        "it brings its own docker-compose file, which can mount folders of this machine",
        "its task.toml reads this machine's environment variables (${...})",
    )


def test_harbor_is_started_in_an_empty_folder_and_never_where_gradelock_was_run(
    make_task: Callable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: Harbor loads `.env.local` from the folder it is started in. In a CI job that folder is
    the pull request's checkout, and a DOCKER_CONFIG set there points Docker at the pull request's own plugins."""
    task_dir = make_task() / "tasks" / TASK_NAME
    stand_in = tmp_path / "where.py"
    stand_in.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "seen = {'cwd': os.getcwd(), 'files': os.listdir('.'), 'args': sys.argv[2:]}\n"
        "Path(sys.argv[1]).write_text(json.dumps(seen))\n"
    )
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".env.local").write_text("DOCKER_CONFIG=planted\n")
    monkeypatch.chdir(checkout)
    command = f"{sys.executable} {stand_in} {tmp_path / 'seen.json'}"

    # One attempt: the stand-in writes no trial, which would be tried again.
    harbor.run_solution(task_dir, task_dir / "solution", Path("run"), "x-1", command, (), start_attempts=1)

    seen = json.loads((tmp_path / "seen.json").read_text())
    args = seen["args"]
    assert seen["files"] == [] and Path(seen["cwd"]).resolve() != checkout.resolve()
    # A folder given relative to where Gradelock was run still means that folder.
    assert Path(args[args.index("-p") + 1]).resolve() == (checkout / "run" / "work" / "x-1" / TASK_NAME).resolve()
    assert Path(args[args.index("-o") + 1]).resolve() == (checkout / "run" / "harbor").resolve()
    assert Path(args[args.index("-p") + 1]).is_absolute() and Path(args[args.index("-o") + 1]).is_absolute()


def test_only_what_pytest_would_collect_is_a_test_function_of_the_grader(tmp_path: Path) -> None:
    """A function inside another, and a method of a class that is no test class, are never run by pytest. Calling
    them tests that did not run would make a gap of a grader's own helper."""
    (tmp_path / "test_outputs.py").write_text(
        "def test_ran():\n"
        "    def test_inner():\n        pass\n\n\n"
        "def test_left_out():\n    pass\n\n\n"
        "class TestGroup:\n"
        "    def test_in_a_class(self):\n        pass\n\n\n"
        "class Helper:\n"
        "    def test_connection(self):\n        pass\n"
    )

    missing = harbor.unexecuted_tests(tmp_path, ["test_outputs.py::test_ran"])

    assert missing == ("test_outputs.py::test_left_out", "test_outputs.py::test_in_a_class")


@pytest.mark.parametrize(
    ("result", "recorded"),
    [
        ('{"recorded_trial": true}', True),
        ('{"recorded_trial": "true"}', True),  # before: read as a trial run now
        ('{"recorded_trial": 1}', True),  # before: read as a trial run now
        ('{"recorded_trial": false}', False),
        ('{"recorded_trial": null}', False),
        ("{}", False),
    ],
)
def test_a_trial_that_says_in_any_way_that_it_is_a_recording_is_one(
    tmp_path: Path, result: str, recorded: bool
) -> None:
    """The mark is a stand-in's word about itself. One written as text or as a number must not read as "fresh"."""
    (tmp_path / "trial").mkdir()
    (tmp_path / "trial" / "result.json").write_text(result)

    assert harbor._played_back(tmp_path) is recorded


# What pytest does and does not collect from a file by its default rules, and what a report calls a test.
A_GRADER_PYTEST_COLLECTS_PART_OF = """\
import unittest

import pytest


@pytest.fixture
def test_data():
    return 1


def test_helper():
    pass


test_helper.__test__ = False


def test_addresses(test_data):
    pass


class TestWithItsOwnStart:
    def __init__(self):
        pass

    def test_never_collected(self):
        pass


class TestSwitchedOff:
    __test__ = False

    def test_never_collected_either(self):
        pass


class TestSwitchedOffWithAType:
    __test__: bool = False

    def test_nor_this(self):
        pass
"""
A_GRADER_WITH_TESTS_IN_UNUSUAL_PLACES = """\
import sys
import unittest


def test_ran():
    pass


class Checks(unittest.TestCase):
    def test_in_a_test_case(self):
        pass


if sys.platform != "nowhere":

    def test_under_a_condition():
        pass


class TestOuter:
    class TestInner:
        def test_in_a_class_in_a_class(self):
            pass


match sys.platform:
    case _:

        def test_under_a_case():
            pass
"""


def test_a_healthy_report_is_never_called_incomplete_for_what_pytest_does_not_collect(tmp_path: Path) -> None:
    """Regression: a fixture named test_data, a function or a class switched off with `__test__ = False`, and a
    class with its own `__init__` were listed as tests that never ran. So was `test_addresses`, because the id of
    its parameter holds "::". With a complete report required, each would have cost the reference its verdict."""
    (tmp_path / "test_outputs.py").write_text(A_GRADER_PYTEST_COLLECTS_PART_OF)

    assert harbor.unexecuted_tests(tmp_path, ["test_outputs.py::test_addresses[::1]"]) == ()


def test_a_test_pytest_collects_is_listed_wherever_in_the_file_it_is_defined(tmp_path: Path) -> None:
    """Regression: only the top of a file and `Test*` classes there were read, so these three were never missed."""
    (tmp_path / "test_outputs.py").write_text(A_GRADER_WITH_TESTS_IN_UNUSUAL_PLACES)

    assert harbor.unexecuted_tests(tmp_path, ["test_outputs.py::test_ran"]) == (
        "test_outputs.py::test_in_a_test_case",
        "test_outputs.py::test_under_a_condition",
        "test_outputs.py::test_in_a_class_in_a_class",
        "test_outputs.py::test_under_a_case",
    )


def test_a_file_of_the_same_name_that_is_not_the_graders_is_not_read_as_the_graders(tmp_path: Path) -> None:
    """Regression: a grader that also runs the application's own tests reports `../app/tests/test_utils.py::...`.
    Leading folders were dropped until a file of that name turned up in the grader's folder, and a test of the
    grader's own `test_utils.py` was then asked of a file that is not the grader's."""
    (tmp_path / "test_utils.py").write_text("def test_of_the_grader():\n    pass\n")

    assert harbor.unexecuted_tests(tmp_path, ["../app/tests/test_utils.py::test_of_the_application"]) == ()


@pytest.mark.parametrize("above", ["tests/", "../tests/", "/tests/", "./"])
def test_one_file_reported_under_two_names_is_one_file(above: str, tmp_path: Path) -> None:
    """Regression: each name was held to all of the file's tests, so each test was missing under the other name."""
    (tmp_path / "test_outputs.py").write_text("def test_one():\n    pass\n\n\ndef test_two():\n    pass\n")
    reported = ["test_outputs.py::test_one", f"{above}test_outputs.py::test_two"]

    assert harbor.unexecuted_tests(tmp_path, reported) == ()


@pytest.mark.parametrize("named", ["x" * 300 + ".py", "a\0b.py"], ids=["longer than a file name may be", "a NUL"])
def test_a_file_name_no_file_can_have_ends_no_replay(named: str, tmp_path: Path) -> None:
    """Regression: the name comes from the container, and looking for such a file raised an error nothing caught."""
    assert harbor.unexecuted_tests(tmp_path, [f"{named}::test_a"]) == ()


def test_a_grader_file_nested_too_deep_to_walk_ends_no_replay(tmp_path: Path) -> None:
    """Regression: an `elif` chain is one `if` inside another, and 1500 of them is deeper than Python will go."""
    chain = "if a == 0:\n    pass\n" + "".join(f"elif a == {number}:\n    pass\n" for number in range(1, 1500))
    (tmp_path / "test_outputs.py").write_text(f"a = 0\n{chain}\n\ndef test_left_out():\n    pass\n")

    assert harbor.unexecuted_tests(tmp_path, ["test_outputs.py::test_ran"]) == ()  # skipped, as a file nobody can read


def test_a_report_that_names_its_files_from_above_the_grader_folder_is_still_read(tmp_path: Path) -> None:
    """Regression: pytest started one folder up reports `tests/test_outputs.py::...`. No such file is in the
    grader's folder, so the file was skipped and nothing in it could be missed."""
    (tmp_path / "test_outputs.py").write_text("def test_ran():\n    pass\n\n\ndef test_left_out():\n    pass\n")

    assert harbor.unexecuted_tests(tmp_path, ["tests/test_outputs.py::test_ran"]) == (
        "tests/test_outputs.py::test_left_out",
    )
