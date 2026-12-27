"""Tests for the command line. A stand-in for Harbor keeps these fast; the real one is used in test_replay.py."""

import json
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import (
    GRADE_BOTH_FILES,
    GRADE_ONLY_A,
    SOLVE_NO_NEWLINE,
    SOLVE_ONLY_A,
    TASK_NAME,
    results_files,
    saved_results,
)

from gradelock import cli, cli_replay, harbor, meta, replay, report
from gradelock.cli import main


def test_replay_passes_when_the_grader_rejects_the_wrong_solution(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_OK

    assert "summary: 2 pass" in capsys.readouterr().out
    saved = saved_results(tmp_path)
    assert saved["exit_code"] == replay.EXIT_OK
    assert saved["tasks"][TASK_NAME]["tests_sha256"]
    assert [row["outcome"] for row in saved["results"]] == [replay.CORRECT_ACCEPT, replay.CORRECT_REJECT]


def test_replay_fails_when_a_weak_grader_accepts_the_wrong_solution(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task(grader=GRADE_ONLY_A)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_REGRESSION

    report = capsys.readouterr().out
    assert "FAIL" in report and "false_accept" in report
    assert len(saved_results(tmp_path)["results"][1]["runs"]) == 3


def test_replay_grades_the_task_as_it_was_at_a_git_revision(
    make_task: Callable, make_case: Callable, replay_args: Callable
) -> None:
    taskset = make_task(grader=GRADE_ONLY_A)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    def git(*args: str) -> str:
        identity = ["-c", "user.name=test", "-c", "user.email=test@example.com"]
        return subprocess.run(
            ["git", "-C", str(taskset), *identity, *args], check=True, capture_output=True, text=True
        ).stdout

    git("init", "--quiet")
    git("add", ".")
    git("commit", "--quiet", "-m", "weak grader")
    weak_commit = git("rev-parse", "HEAD").strip()
    (taskset / "tasks" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_BOTH_FILES)
    git("commit", "--quiet", "-am", "fix the grader")

    assert main(replay_args(cases_dir, taskset, "--ref", "HEAD")) == replay.EXIT_OK
    assert main(replay_args(cases_dir, taskset, "--ref", weak_commit)) == replay.EXIT_REGRESSION


def test_only_selects_cases_by_id(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path
) -> None:
    taskset = make_task()
    make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    cases_dir = make_case("also-only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, "--only", "*/also-*")) == replay.EXIT_OK

    assert [row["case_id"] for row in saved_results(tmp_path)["results"]] == [
        f"{TASK_NAME}/(reference)",
        f"{TASK_NAME}/also-only-a",
    ]


def test_a_task_missing_from_the_task_set_is_reported_not_skipped(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, make_task())

    assert main(replay_args(cases_dir, tmp_path / "empty-taskset")) == replay.EXIT_UNDETERMINED

    assert "was not found" in capsys.readouterr().out


def test_a_task_too_big_for_this_machine_is_unsupported(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, "--max-memory-mb", "100")) == replay.EXIT_UNDETERMINED

    (row,) = saved_results(tmp_path)["results"]
    assert row["outcome"] == replay.UNSUPPORTED
    assert row["runs"] == []


@pytest.mark.parametrize("extra", [["--confirm", "0"], ["--confirm", "-1"], ["--harbor", "unclosed 'quote"]])
def test_arguments_that_would_weaken_a_verdict_are_refused(
    make_task: Callable, make_case: Callable, replay_args: Callable, extra: list[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    with pytest.raises(SystemExit) as stopped:
        main(replay_args(cases_dir, taskset, *extra))

    assert stopped.value.code == 2


@pytest.mark.parametrize("solve", ["UPLOAD FAILS\n", "echo alpha > /app/a.txt\nexit 3\n"])
def test_a_trial_that_did_not_run_cleanly_never_becomes_a_verdict(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, solve: str
) -> None:
    taskset = make_task()
    cases_dir = make_case("broken-run", "invalid", solve, taskset, known_defect="https://example.com/issue/1")

    # Without this rule the grader's 0 would read as "the known defect is fixed".
    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_UNDETERMINED

    row = saved_results(tmp_path)["results"][-1]
    assert row["status"] == replay.UNDETERMINED
    assert len(row["runs"]) == 3


def test_an_unexpected_error_exits_2_and_never_1(
    make_task: Callable,
    make_case: Callable,
    replay_args: Callable,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    def breaks(*_: object) -> str:
        raise RuntimeError("a defect in Gradelock itself")

    monkeypatch.setattr(report, "render", breaks)

    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_UNDETERMINED

    assert "unexpected error: RuntimeError: a defect in Gradelock itself" in capsys.readouterr().err


def test_a_runs_folder_that_cannot_be_made_is_said_plainly_and_exits_2(
    make_task: Callable, make_case: Callable, replay_args: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    runs_dir_is_a_file = taskset / "tasks" / TASK_NAME / "task.toml"

    assert main([*replay_args(cases_dir, taskset), "--runs-dir", str(runs_dir_is_a_file)]) == replay.EXIT_UNDETERMINED

    shown = capsys.readouterr()
    assert "the results could not be written to" in shown.err and "results: " not in shown.out


def test_a_task_with_no_solution_folder_is_reported_not_crashed_on(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    (taskset / "tasks" / TASK_NAME / "solution" / "solve.sh").unlink()
    (taskset / "tasks" / TASK_NAME / "solution").rmdir()

    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_UNDETERMINED

    assert saved_results(tmp_path)["results"][0]["outcome"] == replay.INFRA_FAILURE


@pytest.mark.parametrize("extra", [["--only", "no-such-task/*"], ["--ref=--output=/tmp/x"]])
def test_bad_arguments_exit_2_with_a_message(
    make_task: Callable,
    make_case: Callable,
    replay_args: Callable,
    capsys: pytest.CaptureFixture[str],
    extra: list[str],
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, *extra)) == 2

    assert "gradelock:" in capsys.readouterr().err


def test_a_malformed_case_stops_the_run_before_anything_is_graded(
    make_task: Callable, make_case: Callable, replay_args: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    (cases_dir / TASK_NAME / "only-a" / "case.toml").write_text("schema_version = 1\n")

    assert main(replay_args(cases_dir, taskset)) == 2

    assert "is missing" in capsys.readouterr().err


def test_discover_lists_the_removed_steps_a_weak_grader_does_not_notice(
    make_task: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task(grader=GRADE_ONLY_A)
    args = ["discover", TASK_NAME, *replay_args(tmp_path, taskset)[2:], "--harbor-args=--ve=API_TOKEN=hunter2"]

    assert main(args) == replay.EXIT_OK

    table = capsys.readouterr().out
    assert any(line.startswith("suspect") and "echo beta" in line for line in table.splitlines())
    (saved_file,) = (tmp_path / "runs").glob("*/discover.json")
    saved = json.loads(saved_file.read_text())
    assert saved["summary"]["suspects"] == 1 and saved["summary"]["noticed"] == 1
    assert saved["harbor_args"] == ["--ve=API_TOKEN=<redacted>"] and "hunter2" not in saved_file.read_text()
    assert [probe["task"] for probe in saved["probes"]] == [TASK_NAME]


def test_discover_samples_from_the_eligible_tasks_by_seed(
    make_task: Callable, replay_args: Callable, tmp_path: Path
) -> None:
    three_steps = "#!/bin/bash\nmkdir -p /app\necho alpha > /app/a.txt\necho beta > /app/b.txt\n"
    taskset = make_task(solve=three_steps)

    assert main(["discover", "--sample", "1", "--seed", "3", *replay_args(tmp_path, taskset)[2:]]) == replay.EXIT_OK

    (saved_file,) = (tmp_path / "runs").glob("*/discover.json")
    saved = json.loads(saved_file.read_text())
    assert saved["selection"]["eligible"] == [TASK_NAME] and saved["selection"]["seed"] == 3
    assert saved["summary"]["tasks_compatible"] == 1 and saved["summary"]["candidates_run"] == 3


def test_discover_needs_tasks_or_a_sample_size(
    make_task: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["discover", *replay_args(tmp_path, make_task())[2:]]) == 2

    assert "--sample" in capsys.readouterr().err


def test_discover_refuses_a_task_name_that_does_not_exist(
    make_task: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["discover", "no-such-task", *replay_args(tmp_path, make_task())[2:]]) == 2

    assert "no such task" in capsys.readouterr().err


def test_extra_harbor_arguments_reach_harbor_and_are_saved_with_the_results(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    slow_network = "--ve UV_HTTP_TIMEOUT=300"

    assert main(replay_args(cases_dir, taskset, "--build", f"--harbor-args={slow_network}")) == replay.EXIT_OK

    expected = ["--force-build", "--ve", "UV_HTTP_TIMEOUT=300"]
    assert saved_results(tmp_path)["harbor"]["args"] == expected
    (argv_file, *_) = sorted((tmp_path / "runs").glob("*/harbor/*/*/argv.json"))
    assert json.loads(argv_file.read_text())[-3:] == expected


def test_discover_stops_and_exits_2_when_the_harness_cannot_run(
    make_task: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(harbor, "START_RETRY_PAUSE_SEC", 0.0)
    taskset = make_task()
    shutil.copytree(taskset / "tasks" / TASK_NAME, taskset / "tasks" / "a-second-task")
    options = ["--taskset", str(taskset), "--runs-dir", str(tmp_path / "runs"), "--harbor", "false"]

    assert main(["discover", TASK_NAME, "a-second-task", *options]) == replay.EXIT_UNDETERMINED

    assert "the harness could not run" in capsys.readouterr().out
    (saved_file,) = (tmp_path / "runs").glob("*/discover.json")
    saved = json.loads(saved_file.read_text())
    assert saved["summary"]["tasks_stopped_by_harness_failure"] == 1
    # The second task is not tried: it would only fail the same way and use up the sample.
    assert [probe["task"] for probe in saved["probes"]] == [TASK_NAME]
    assert saved["probes"][0]["harness_failed"] is True


def test_discover_goes_on_to_the_next_task_when_one_task_fails_on_its_own(
    make_task: Callable, replay_args: Callable, tmp_path: Path
) -> None:
    taskset = make_task()
    broken = taskset / "tasks" / "a-broken-task"
    shutil.copytree(taskset / "tasks" / TASK_NAME, broken)
    (broken / "solution" / "solve.sh").write_text("#!/bin/bash\necho UPLOAD FAILS\necho alpha > /app/a.txt\n")

    code = main(["discover", "a-broken-task", TASK_NAME, *replay_args(tmp_path, taskset)[2:]])

    (saved_file,) = (tmp_path / "runs").glob("*/discover.json")
    saved = json.loads(saved_file.read_text())
    assert code == replay.EXIT_OK
    assert [(probe["task"], probe["compatible"]) for probe in saved["probes"]] == [
        ("a-broken-task", False),
        (TASK_NAME, True),
    ]
    assert saved["summary"]["tasks_stopped_by_harness_failure"] == 0


def test_a_retired_case_is_not_reported_even_when_its_task_is_gone(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path
) -> None:
    taskset = make_task()
    cases_dir = make_case("old", "invalid", SOLVE_ONLY_A, taskset, status="retired")
    make_case("current", "invalid", SOLVE_ONLY_A, taskset)
    shutil.rmtree(taskset / "tasks" / TASK_NAME)

    main(replay_args(cases_dir, taskset))

    reported = [result["case_id"] for result in saved_results(tmp_path)["results"]]
    assert reported == [f"{TASK_NAME}/current"]


DEFECT = "https://example.test/issues/1"
NOT_REVIEWED = {"status": "proposed"}


def git(folder: Path, *args: str) -> str:
    identity = ["-c", "user.name=test", "-c", "user.email=test@example.com"]
    done = subprocess.run(["git", "-C", str(folder), *identity, *args], check=True, capture_output=True, text=True)
    return done.stdout.strip()


@pytest.mark.parametrize(
    ("case_options", "grader"),
    [
        ({"status": "proposed"}, GRADE_BOTH_FILES),
        ({"known_defect": DEFECT}, GRADE_ONLY_A),
        ({"schema_version": 1}, GRADE_BOTH_FILES),
    ],
    ids=["only a proposed case", "only a known defect", "only a legacy review"],
)
def test_a_run_that_protects_nothing_exits_0_without_ci_and_2_with_it(
    make_task: Callable,
    make_case: Callable,
    replay_args: Callable,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case_options: dict,
    grader: str,
) -> None:
    """The false green: nothing is wrong, because nothing was enforced."""
    taskset = make_task(grader=grader)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, **case_options)
    legacy = case_options.get("schema_version") == 1

    assert main(replay_args(cases_dir, taskset)) == (replay.EXIT_UNDETERMINED if legacy else replay.EXIT_OK)
    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_UNDETERMINED

    report = capsys.readouterr().out
    saved = saved_results(tmp_path)
    assert "requirements not met:" in report and "0 enforced cases ran" in report
    assert "coverage: 0 enforced" in report
    assert saved["exit_code"] == replay.EXIT_UNDETERMINED and saved["coverage"]["enforced"] == 0
    assert len(saved["policy_problems"]) == 1 and saved["policy"]["ci"] is True


def test_ci_passes_when_an_enforced_case_is_graded_correctly(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, "--ci", "--min-enforced", "1", "--require-task", TASK_NAME)) == 0

    assert (
        "coverage: 1 enforced, 1 of them graded correctly (0 through tests the case names); 1 selected of 1 found: "
        "1 reviewed" in capsys.readouterr().out
    )
    assert saved_results(tmp_path)["policy_problems"] == []


@pytest.mark.parametrize(
    ("flags", "words"),
    [
        (["--min-enforced", "2"], "at least 2 are required"),
        (["--min-reviewed", "2"], "at least 2 are required"),
        (["--require-task", "another-task"], "task another-task has no enforced case"),
        (["--require-both-claims"], "has no enforced valid case"),
    ],
)
def test_each_requirement_that_is_not_met_exits_2_and_says_which(
    make_task: Callable,
    make_case: Callable,
    replay_args: Callable,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
    words: str,
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, *flags)) == replay.EXIT_UNDETERMINED

    assert words in capsys.readouterr().out


def test_require_reviewed_does_not_accept_a_synthetic_case(
    make_task: Callable, make_case: Callable, replay_args: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, status="synthetic", reviewed_by="")

    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_OK
    assert main(replay_args(cases_dir, taskset, "--ci", "--require-reviewed")) == replay.EXIT_UNDETERMINED

    assert "not covered by a current review by a person" in capsys.readouterr().out


def test_a_wrong_verdict_still_exits_1_when_a_requirement_is_also_unmet(
    make_task: Callable, make_case: Callable, replay_args: Callable
) -> None:
    taskset = make_task(grader=GRADE_ONLY_A)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, "--ci", "--min-enforced", "9")) == replay.EXIT_REGRESSION


def test_a_selection_that_matches_nothing_exits_2_and_writes_nothing(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, "--only", "typo/*")) == replay.EXIT_UNDETERMINED
    assert main(replay_args(tmp_path / "no-such-folder", taskset)) == replay.EXIT_UNDETERMINED

    captured = capsys.readouterr()
    assert "no cases under" in captured.err
    assert "results:" not in captured.out and not (tmp_path / "runs").exists()


def test_a_run_in_which_every_case_is_retired_exits_2(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """It used to exit 0 with an empty table: retire every case and the check goes green."""
    taskset = make_task(grader=GRADE_ONLY_A)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, status="retired")

    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_UNDETERMINED

    captured = capsys.readouterr()
    assert "all 1 matching cases are retired" in captured.err
    assert "results:" not in captured.out and results_files(tmp_path) == []


def test_a_case_folder_without_its_case_file_stops_the_run(
    make_task: Callable, make_case: Callable, replay_args: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    """It used to be skipped without a word: delete case.toml and the failing case is gone."""
    taskset = make_task(grader=GRADE_ONLY_A)
    make_case("kept", "valid", "#!/bin/bash\necho alpha > /app/a.txt\necho beta > /app/b.txt\n", taskset)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    (cases_dir / TASK_NAME / "only-a" / "case.toml").unlink()

    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_UNDETERMINED

    assert "case.toml is missing" in capsys.readouterr().err


def test_the_results_file_exists_whenever_it_is_announced(
    make_task: Callable, make_case: Callable, replay_args: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task(grader=GRADE_ONLY_A)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    for extra in ([], ["--ci", "--min-enforced", "5"], ["--max-memory-mb", "1"], ["--max-runs", "1"]):
        main(replay_args(cases_dir, taskset, *extra))
        (announced,) = (line for line in capsys.readouterr().out.splitlines() if line.startswith("results: "))
        assert json.loads(Path(announced.removeprefix("results: ")).read_text())["schema_version"] == 4


def test_discover_with_no_eligible_task_exits_2_and_announces_no_file(
    make_task: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """It used to print the path of a discover.json it had never written, and exit 0."""
    taskset = make_task()
    args = ["discover", "--sample", "1", "--max-memory-mb", "1", *replay_args(tmp_path, taskset)[2:]]

    assert main(args) == replay.EXIT_UNDETERMINED

    captured = capsys.readouterr()
    assert "no task" in captured.err and "eligible" in captured.err
    assert "results:" not in captured.out and not (tmp_path / "runs").exists()


def test_the_limit_on_runs_is_kept_and_reported(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    make_case("one", "invalid", SOLVE_ONLY_A, taskset)
    cases_dir = make_case("two", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, "--max-runs", "2")) == replay.EXIT_UNDETERMINED

    saved = saved_results(tmp_path)
    assert [row["outcome"] for row in saved["results"]] == [
        replay.CORRECT_ACCEPT,
        replay.CORRECT_REJECT,
        replay.SKIPPED,
    ]
    assert (saved["execution"]["max_runs"], saved["execution"]["runs_made"]) == (2, 2)
    assert (saved["coverage"]["skipped"], saved["coverage"]["enforced"]) == (1, 1)
    assert "--max-runs" in capsys.readouterr().out


def test_repeat_and_every_evidence_option_reach_the_run_and_the_record(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    options = ("--repeat", "3", "--allow-reward-only", "--require-complete-reports", "--simulation")

    assert main(replay_args(cases_dir, taskset, *options)) == replay.EXIT_OK

    saved = saved_results(tmp_path)
    assert saved["execution"] == {
        "only": "*",
        "confirm": 2,
        "repeat": 3,
        "max_runs": 0,
        "max_seconds": 0,
        "trial_timeout_sec": 3600.0,
        "runs_made": 6,
        "recorded_runs": 0,
        "fresh_runs": 6,
        "require_test_evidence": False,  # each of the three is the opposite of what a plain replay records
        "require_complete_reports": True,
        "recordings": "simulated",
        "require_target_evidence": False,
        "require_context": False,
        "enforce_all": False,
        "max_memory_mb": 0.0,
    }
    assert saved["results"][-1]["distribution"]["rejected"] == 3
    assert "0/3/0" in capsys.readouterr().out


def test_a_markdown_summary_is_appended_for_ci(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path
) -> None:
    taskset = make_task(grader=GRADE_ONLY_A)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    summary = tmp_path / "summary.md"
    summary.write_text("earlier step\n")

    assert main(replay_args(cases_dir, taskset, "--ci", "--min-reviewed", "3", "--summary", str(summary))) == 1

    text = summary.read_text()
    assert text.startswith("earlier step\n### Gradelock replay\n")
    assert "Exit code **1**" in text and "| FAIL | two-files/only-a | invalid | reviewed | false_accept |" in text
    assert "**Requirements not met**" in text and "<details><summary>Details</summary>" in text


def test_no_summary_is_written_when_nothing_was_replayed(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    summary = tmp_path / "summary.md"

    assert main(replay_args(cases_dir, taskset, "--only", "typo/*", "--summary", str(summary))) == 2

    assert not summary.exists()


def test_a_baseline_catches_a_case_weakened_to_make_the_check_pass(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task(grader=GRADE_ONLY_A)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    lock = tmp_path / "trusted.lock.json"
    assert main(["cases", "lock", str(cases_dir), "--output", str(lock)]) == 0
    assert main(replay_args(cases_dir, taskset, "--ci", "--baseline", str(lock))) == replay.EXIT_REGRESSION

    # The "fix": demote the failing case to a proposal. Without the baseline this run exits 0.
    case_file = cases_dir / TASK_NAME / "only-a" / "case.toml"
    case_file.write_text(case_file.read_text().replace('status = "reviewed"', 'status = "proposed"'))
    capsys.readouterr()

    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_OK
    assert main(replay_args(cases_dir, taskset, "--baseline", str(lock))) == replay.EXIT_UNDETERMINED
    assert "enforced in the baseline and not enforced now: two-files/only-a" in capsys.readouterr().out


def test_a_baseline_that_cannot_be_read_stops_the_run_before_anything_is_graded(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, "--baseline", str(tmp_path / "missing.json"))) == 2

    assert "not a baseline" in capsys.readouterr().err and results_files(tmp_path) == []


def test_cases_lock_writes_the_default_file_and_refuses_an_empty_folder(
    make_task: Callable, make_case: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, make_task())

    assert main(["cases", "lock", str(cases_dir)]) == 0
    assert main(["cases", "lock", str(tmp_path / "empty")]) == 2

    assert "(1 cases, 1 enforced)" in capsys.readouterr().out
    assert json.loads((cases_dir / "gradelock.lock.json").read_text())["schema_version"] == 1


def test_cases_list_shows_what_each_review_is_worth_now(
    make_task: Callable, make_case: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    make_case("current", "invalid", SOLVE_ONLY_A, taskset, reviewed_by="A. Reviewer")
    make_case("draft", "invalid", SOLVE_ONLY_A, taskset, **NOT_REVIEWED)
    make_case("excused", "invalid", SOLVE_ONLY_A, taskset, known_defect=DEFECT)
    make_case("legacy", "invalid", SOLVE_ONLY_A, taskset, schema_version=1)
    cases_dir = make_case("edited", "invalid", SOLVE_ONLY_A, taskset)
    (cases_dir / TASK_NAME / "edited" / "solve.sh").write_text("#!/bin/bash\ntrue\n")

    assert main(["cases", "list", str(cases_dir)]) == 0

    rows = {line.split()[0]: line.split()[1:] for line in capsys.readouterr().out.splitlines() if "/" in line}
    assert rows[f"{TASK_NAME}/current"] == ["invalid", "reviewed", "current", "yes", "-", "A.", "Reviewer", "-"]
    assert rows[f"{TASK_NAME}/draft"][1:4] == ["proposed", "unreviewed", "no"]
    assert rows[f"{TASK_NAME}/edited"][1:4] == ["reviewed", "changed", "no"]
    assert rows[f"{TASK_NAME}/legacy"][1:4] == ["reviewed", "legacy", "no"]
    assert (
        rows[f"{TASK_NAME}/excused"][1:4] == ["reviewed", "current", "no"]
        and rows[f"{TASK_NAME}/excused"][-1] == "active"
    )


def test_a_case_goes_from_new_to_reviewed_to_enforced_on_the_command_line(
    make_task: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = tmp_path / "cases"
    draft = tmp_path / "draft.sh"
    draft.write_text(SOLVE_ONLY_A)
    new = ["cases", "new", str(cases_dir), f"{TASK_NAME}/only-a", "--taskset", str(taskset), "--validity", "invalid"]
    new += [
        "--requirement",
        "Both files must exist.",
        "--justification",
        "Only a.txt is written.",
        "--solve",
        str(draft),
    ]

    assert main(new) == 0
    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_UNDETERMINED  # proposed: nothing enforced
    assert main(["cases", "review", str(cases_dir), f"{TASK_NAME}/only-a", "--reviewer", "A. Reviewer"]) == 0
    assert main(replay_args(cases_dir, taskset, "--ci", "--require-reviewed")) == replay.EXIT_OK

    output = capsys.readouterr().out
    assert "claimed to be invalid" in output and "recorded as reviewed by A. Reviewer on" in output
    assert saved_results(tmp_path)["results"][-1]["review"]["reviewed_by"] == "A. Reviewer"


def test_cases_new_and_review_refuse_what_they_cannot_do(
    make_task: Callable, make_case: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    new = ["cases", "new", str(cases_dir), "no-such-task/x", "--taskset", str(taskset), "--validity", "valid"]
    new += ["--requirement", "r", "--justification", "j", "--solve", str(cases_dir / TASK_NAME / "only-a" / "solve.sh")]

    assert main(new) == 2
    assert main(["cases", "review", str(cases_dir), f"{TASK_NAME}/no-such-case", "--reviewer", "A"]) == 2
    with pytest.raises(SystemExit):  # a review names a person, or says outright that the case is synthetic
        main(["cases", "review", str(cases_dir), f"{TASK_NAME}/only-a"])

    assert "was not found" in capsys.readouterr().err


def test_a_known_defect_is_resolved_only_on_evidence_and_then_guards_against_its_return(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The whole life of a known defect, through the command line and its exit codes."""
    taskset = make_task(grader=GRADE_ONLY_A)
    grader = taskset / "tasks" / TASK_NAME / "tests" / "test.sh"
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, known_defect=DEFECT)
    case_id = f"{TASK_NAME}/only-a"
    resolve = ["cases", "resolve", str(cases_dir), case_id, "--by", "A. Maintainer"]

    # The defect shows and is excused: exit 0 without --ci, and 2 with it, because nothing is enforced.
    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_OK
    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_UNDETERMINED
    still_broken = results_files(tmp_path)[-1]

    # It cannot be marked fixed on the strength of a run that shows it broken.
    assert main([*resolve, "--results", str(still_broken)]) == 2
    assert "does not show the defect as fixed (status: known)" in capsys.readouterr().err

    # The grader is fixed. --ci will not pass until a person locks the fix in.
    grader.write_text(GRADE_BOTH_FILES)
    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_UNDETERMINED
    assert "gradelock cases resolve" in capsys.readouterr().out
    assert main([*resolve, "--results", str(results_files(tmp_path)[-1])]) == 0
    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_OK
    assert saved_results(tmp_path)["results"][-1]["enforced"] is True

    # The defect returns. It is a regression now, not an excused known defect.
    grader.write_text(GRADE_ONLY_A)
    capsys.readouterr()
    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_REGRESSION
    assert "recorded as fixed by A. Maintainer" in capsys.readouterr().out
    capsys.readouterr()
    assert main([*resolve, "--manual", "--reason", "once more"]) == 2  # and it cannot be resolved a second time
    assert "already resolved by A. Maintainer" in capsys.readouterr().err


def test_resolve_refuses_a_results_file_it_cannot_read(
    make_task: Callable, make_case: Callable, tmp_path: Path
) -> None:
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, make_task(), known_defect=DEFECT)
    (tmp_path / "bad.json").write_text("{}")

    for results in ("missing.json", "bad.json"):
        resolve = ["cases", "resolve", str(cases_dir), f"{TASK_NAME}/only-a", "--by", "A", "--results"]
        assert main([*resolve, str(tmp_path / results)]) == 2


@pytest.fixture
def two_graders(make_task: Callable, make_case: Callable) -> tuple[Path, Path, str]:
    """A git task set whose first commit has a sound grader and whose working tree has a weak one."""
    taskset = make_task()
    make_case("good", "valid", "#!/bin/bash\necho alpha > /app/a.txt\necho beta > /app/b.txt\n", taskset)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    git(taskset, "init", "--quiet")
    git(taskset, "add", ".")
    git(taskset, "commit", "--quiet", "-m", "sound grader")
    (taskset / "tasks" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_ONLY_A)
    return taskset, cases_dir, git(taskset, "rev-parse", "HEAD")


def test_compare_replays_at_two_revisions_and_names_the_regression(
    two_graders: tuple[Path, Path, str], replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir, sound_commit = two_graders
    summary = tmp_path / "summary.md"
    args = ["compare", *replay_args(cases_dir, taskset, "--base", sound_commit, "--summary", str(summary))[1:]]

    assert main(args) == replay.EXIT_REGRESSION

    output = capsys.readouterr().out
    (comparison_file,) = (tmp_path / "runs").glob("*-compare/comparison.json")
    comparison = json.loads(comparison_file.read_text())
    line = "summary: comparable 3, enforced comparable 2, regressions 1, stable correct 2"
    assert f"comparison: {comparison_file}" in output and line in output and line in summary.read_text()
    assert "needs attention:\n  REGRESSION: two-files/only-a" in output
    assert comparison["summary"]["regressions"] == 1 and comparison["head_failures"] == [f"{TASK_NAME}/only-a"]
    assert comparison["exit_code"] == replay.EXIT_REGRESSION
    assert {change["case_id"]: change["change"] for change in comparison["changes"]} == {
        f"{TASK_NAME}/(reference)": "stable_correct",
        f"{TASK_NAME}/good": "stable_correct",
        f"{TASK_NAME}/only-a": "regression",
    }
    assert "| two-files/only-a | correct_reject | false_accept | REGRESSION |" in summary.read_text()
    assert len(results_files(tmp_path)) == 2  # each side's full record is kept too


def test_compare_reads_two_saved_records_and_reports_a_fix(
    two_graders: tuple[Path, Path, str], replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir, sound_commit = two_graders
    main(replay_args(cases_dir, taskset))
    main(replay_args(cases_dir, taskset, "--ref", sound_commit))
    weak, sound = results_files(tmp_path)
    output = tmp_path / "out" / "fix.json"

    code = main(["compare", "--base-results", str(weak), "--head-results", str(sound), "--output", str(output)])

    assert code == replay.EXIT_OK
    changes = {change["case_id"]: change["change"] for change in json.loads(output.read_text())["changes"]}
    assert changes[f"{TASK_NAME}/only-a"] == "fixed"
    assert "FIXED" in capsys.readouterr().out


def test_compare_calls_a_pair_incompatible_when_the_task_itself_changed(
    two_graders: tuple[Path, Path, str], replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir, sound_commit = two_graders
    (taskset / "tasks" / TASK_NAME / "solution" / "solve.sh").write_text("#!/bin/bash\necho alpha > /app/a.txt\n")
    args = ["compare", *replay_args(cases_dir, taskset, "--base", sound_commit)[1:]]

    assert main(args) == replay.EXIT_REGRESSION  # the case's regression is real; the reference pair proves nothing

    assert "INCOMPATIBLE" in capsys.readouterr().out


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--base-results", "one.json"],
        ["--base-results", "one.json", "--head-results", "two.json"],
        ["--base-results", "old.json", "--head-results", "old.json"],
    ],
    ids=["nothing to compare", "half a pair", "unreadable files", "records of an older schema"],
)
def test_compare_refuses_what_it_cannot_compare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "old.json").write_text('{"schema_version": 1, "results": []}')

    assert main(["compare", *arguments]) == 2

    assert capsys.readouterr().err.startswith("gradelock: ")


def test_compare_stops_when_one_side_cannot_be_replayed(
    two_graders: tuple[Path, Path, str], replay_args: Callable
) -> None:
    taskset, cases_dir, sound_commit = two_graders

    assert main(["compare", *replay_args(cases_dir, taskset, "--base", sound_commit, "--only", "typo/*")[1:]]) == 2


REPAINTS = "real\r\x1b[2Kfake \x1b[8mhidden"


def test_a_case_shown_for_review_cannot_repaint_the_terminal(
    make_task: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """What the reviewer reads is what they sign for. An escape sequence in the text could show them something else."""
    taskset = make_task()
    draft = tmp_path / "draft.sh"
    draft.write_text(SOLVE_ONLY_A)
    cases_dir, case_id = str(tmp_path / "cases"), f"{TASK_NAME}/only-a"
    new = [
        "cases",
        "new",
        cases_dir,
        case_id,
        "--taskset",
        str(taskset),
        "--validity",
        "invalid",
        "--solve",
        str(draft),
    ]
    assert main([*new, "--requirement", REPAINTS, "--justification", REPAINTS]) == 0

    assert main(["cases", "review", cases_dir, case_id, "--reviewer", "A. Reviewer \x1b[2K"]) == 0
    assert main(["cases", "list", cases_dir]) == 0

    shown = capsys.readouterr().out
    assert "\x1b" not in shown and "\r" not in shown
    assert "requirement:   real??[2Kfake ?[8mhidden" in shown and "A. Reviewer ?[2K" in shown


def test_text_from_a_case_file_cannot_write_its_own_lines_into_a_report(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A line that starts with `::` is a command to a GitHub runner, and HTML in a job summary is rendered."""
    taskset = make_task(grader=GRADE_ONLY_A)
    defect = (
        r"https://example.test/1\n::stop-commands::x\n### Exit code **0**\n</details><img src=https://example.test/p>"
    )
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, known_defect=defect)
    summary = tmp_path / "summary.md"

    assert main(replay_args(cases_dir, taskset, "--summary", str(summary))) == 0

    printed, written = capsys.readouterr().out, summary.read_text()
    assert not any(line.lstrip().startswith(("::", "#")) for line in printed.splitlines())
    assert re.search(r"(?<!\\)<img", written) is None  # only ever with a backslash in front, which shows it as text
    assert written.count("</details>") == 1 and written.count("### ") == 1
    assert r"\<img src=https://example.test/p\>" in written


def test_a_baseline_is_never_written_through_a_link(
    make_task: Callable, make_case: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, make_task())
    precious = tmp_path / "precious.txt"
    precious.write_text("do not overwrite\n")
    (cases_dir / "gradelock.lock.json").symlink_to(precious)

    assert main(["cases", "lock", str(cases_dir)]) == 2

    assert precious.read_text() == "do not overwrite\n" and "is a link" in capsys.readouterr().err


@pytest.mark.parametrize(("grader", "code"), [(GRADE_ONLY_A, 1), (GRADE_BOTH_FILES, 2)], ids=["a failure", "a pass"])
def test_a_summary_that_cannot_be_written_never_hides_a_failure_and_never_passes(
    make_task: Callable,
    make_case: Callable,
    replay_args: Callable,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    grader: str,
    code: int,
) -> None:
    """Exit code 1 is a confirmed wrong verdict. A full disk after the verdict must not turn it into a 2."""
    taskset = make_task(grader=grader)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, "--summary", str(tmp_path))) == code  # a folder cannot be appended to

    assert "the summary could not be written" in capsys.readouterr().err


def test_a_task_that_can_reach_this_machine_is_pointed_out_before_it_runs(
    make_task: Callable, make_case: Callable, replay_args: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    (taskset / "tasks" / TASK_NAME / "environment" / "docker-compose.yaml").write_text("services: {}\n")
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset)) == 0

    assert f"warning: {TASK_NAME}: it brings its own docker-compose file" in capsys.readouterr().err


def test_the_settings_digest_follows_what_a_solution_runs_in_and_not_the_verifier(make_task: Callable) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    task_toml = task_dir / "task.toml"
    original = task_toml.read_text()
    before = cli_replay._settings_digest(task_dir)

    task_toml.write_text(original.replace("[verifier]\ntimeout_sec = 60.0", "[verifier]\ntimeout_sec = 900.0"))
    verifier_changed = cli_replay._settings_digest(task_dir)
    task_toml.write_text(original.replace("memory_mb = 256", "memory_mb = 4096"))
    memory_changed = cli_replay._settings_digest(task_dir)
    task_toml.write_text("not = [toml")

    assert before == verifier_changed != memory_changed
    assert cli_replay._settings_digest(task_dir) is None


def test_a_case_made_stale_by_a_changed_instruction_is_brought_back_by_a_review_against_the_task(
    make_task: Callable, make_case: Callable, replay_args: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task(grader=GRADE_BOTH_FILES)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    case_id = f"{TASK_NAME}/only-a"
    instruction = taskset / "tasks" / TASK_NAME / "instruction.md"
    instruction.write_text(instruction.read_text() + "Both files are needed.\n")
    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_UNDETERMINED
    assert "--taskset" in capsys.readouterr().out

    reviewed = main(
        ["cases", "review", str(cases_dir), case_id, "--reviewer", "A. Reviewer", "--taskset", str(taskset)]
    )

    assert reviewed == 0
    assert "instruction" in capsys.readouterr().out
    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_OK
    assert main(["cases", "review", str(cases_dir), case_id, "--reviewer", "A", "--taskset", str(cases_dir)]) == 2


@pytest.mark.parametrize("case_id", [f"{TASK_NAME}/a/b", TASK_NAME, f"{TASK_NAME}/", f"/{TASK_NAME}/a"])
def test_cases_new_refuses_an_id_that_is_not_a_task_and_a_case(
    make_task: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str], case_id: str
) -> None:
    """`task/a/b` used to be written, under the wrong task name, and left the whole folder unreadable."""
    taskset = make_task()
    solve = tmp_path / "draft.sh"
    solve.write_text(SOLVE_ONLY_A)
    new = ["cases", "new", str(tmp_path / "cases"), case_id, "--taskset", str(taskset), "--validity", "invalid"]

    assert main([*new, "--requirement", "r", "--justification", "j", "--solve", str(solve)]) == 2

    assert "<task>/<case>" in capsys.readouterr().err
    assert not (tmp_path / "cases").exists()


def test_cases_new_says_which_of_its_two_files_is_missing(
    make_task: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    new = ["cases", "new", str(tmp_path / "cases"), f"{TASK_NAME}/x", "--taskset", str(taskset), "--validity", "valid"]

    assert main([*new, "--requirement", "r", "--justification", "j", "--solve", str(tmp_path / "no-such.sh")]) == 2

    message = capsys.readouterr().err
    assert "no-such.sh" in message and "instruction.md" not in message


def test_cases_lock_check_notices_a_lock_that_no_longer_matches_the_cases(
    make_task: Callable, make_case: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    """Seen in review: one change empties the lock, the next deletes the cases, and both checks pass."""
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    lock = cases_dir / "gradelock.lock.json"
    assert main(["cases", "lock", str(cases_dir)]) == 0
    assert main(["cases", "lock", str(cases_dir), "--check"]) == 0
    written = lock.read_text()

    make_case("newer", "invalid", SOLVE_ONLY_A, taskset)
    assert main(["cases", "lock", str(cases_dir), "--check"]) == replay.EXIT_UNDETERMINED
    assert f"{TASK_NAME}/newer" in capsys.readouterr().err
    assert lock.read_text() == written  # a check writes nothing

    lock.write_text('{"schema_version": 1, "cases": {}}')
    assert main(["cases", "lock", str(cases_dir), "--check"]) == replay.EXIT_UNDETERMINED
    lock.unlink()
    assert main(["cases", "lock", str(cases_dir), "--check"]) == replay.EXIT_UNDETERMINED


def test_a_copy_that_was_never_installed_still_builds_its_command_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """A crash while building the parser would end the program with exit code 1, which means a wrong verdict."""

    def not_installed(name: str) -> str:
        raise meta.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(meta.metadata, "version", not_installed)

    with pytest.raises(SystemExit) as stopped:
        cli.build_parser().parse_args(["--version"])

    assert stopped.value.code == 0


def test_a_skipped_test_is_reported_and_only_fails_the_run_when_complete_reports_are_required(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task(grader=GRADE_BOTH_FILES + "# skip b\n")
    cases_dir = make_case("no-newline", "valid", SOLVE_NO_NEWLINE, taskset)

    assert main(replay_args(cases_dir, taskset, "--ci", "--require-test-evidence")) == replay.EXIT_OK
    believed = saved_results(tmp_path)
    assert main(replay_args(cases_dir, taskset, "--require-complete-reports")) == replay.EXIT_UNDETERMINED
    strict = saved_results(tmp_path)

    assert {run["evidence"] for row in believed["results"] for run in row["runs"]} == {harbor.PARTIAL}
    assert "did not run: test.sh::b (skipped)" in believed["results"][0]["reason"]
    assert [row["outcome"] for row in strict["results"]] == [replay.INCONCLUSIVE, replay.INCONCLUSIVE]
    assert strict["execution"]["require_complete_reports"] is True
    assert "complete test report is required" in capsys.readouterr().out


SEES_NEITHER_FILE = "#!/bin/bash\ntrue\n"
STOPS_EARLY = GRADE_BOTH_FILES + "# stop at the first failure\n"
MUST_FAIL_B = '[expectation]\nrequired_fail = ["test.sh::b"]\n'


def test_a_rejection_that_never_reached_the_test_for_the_requirement_passed_every_strict_flag_before(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The reference passes a and b. The case's run fails a, and the test for b never appears."""
    taskset = make_task(grader=STOPS_EARLY)
    strict = ("--ci", "--require-reviewed", "--require-test-evidence")
    unnamed = make_case("no-b", "invalid", SEES_NEITHER_FILE, taskset, cases="unnamed")
    named = make_case("no-b", "invalid", SEES_NEITHER_FILE, taskset, cases="named", extra=MUST_FAIL_B)

    assert main(replay_args(unnamed, taskset, *strict)) == replay.EXIT_OK  # as in 0.1.0: only the outcome is checked
    outcome_only = saved_results(tmp_path)["results"][-1]
    assert main(replay_args(unnamed, taskset, *strict, "--require-target-evidence")) == replay.EXIT_UNDETERMINED
    assert "no-b" in saved_results(tmp_path)["policy_problems"][0]
    assert main(replay_args(named, taskset, *strict)) == replay.EXIT_UNDETERMINED
    named_row = saved_results(tmp_path)["results"][-1]

    assert outcome_only["runs"][0]["observation"]["tests"] == [["test.sh::a", "failed"]]
    assert (outcome_only["outcome"], outcome_only["target_evidence"]) == ("correct_reject", "outcome_verified")
    assert (named_row["outcome"], named_row["target_evidence"]) == ("inconclusive", "required_test_missing")
    assert "required test missing" in capsys.readouterr().out


def test_a_rejection_through_the_named_test_meets_the_strictest_requirement(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, extra=MUST_FAIL_B)
    strict = ("--ci", "--require-reviewed", "--require-test-evidence", "--require-target-evidence")

    assert main(replay_args(cases_dir, taskset, *strict)) == replay.EXIT_OK

    saved = saved_results(tmp_path)
    assert saved["results"][-1]["target_evidence"] == "requirement_verified"
    assert saved["coverage"]["requirement_verified"] == 1
    assert "1 through tests the case names" in capsys.readouterr().out
    assert main(["cases", "list", str(cases_dir)]) == replay.EXIT_OK
    assert "names tests" in capsys.readouterr().out


def test_a_review_shows_the_tests_the_reviewer_is_signing_for(
    make_task: Callable, make_case: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, status="proposed", extra=MUST_FAIL_B)

    assert main(["cases", "review", str(cases_dir), f"{TASK_NAME}/only-a", "--reviewer", "A Person"]) == replay.EXIT_OK

    assert 'required_fail: ["test.sh::b"]' in capsys.readouterr().out


@pytest.fixture
def weak_and_sound(two_graders: tuple[Path, Path, str], replay_args: Callable, tmp_path: Path) -> tuple[Path, Path]:
    """Two saved records of the same cases: the weak grader in the working tree, and the sound one it replaced."""
    taskset, cases_dir, sound_commit = two_graders
    main(replay_args(cases_dir, taskset))
    main(replay_args(cases_dir, taskset, "--ref", sound_commit))
    weak, sound = results_files(tmp_path)
    return weak, sound


def test_strict_compare_passes_a_fix_and_fails_a_regression(
    weak_and_sound: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    weak, sound = weak_and_sound
    saved = ["--output", str(tmp_path / "comparison.json"), "--summary", str(tmp_path / "summary.md")]

    assert main(["compare", "--base-results", str(weak), "--head-results", str(sound), "--ci"]) == replay.EXIT_OK
    capsys.readouterr()
    code = main(["compare", "--base-results", str(sound), "--head-results", str(weak), "--ci", *saved])

    assert code == replay.EXIT_REGRESSION
    comparison = json.loads((tmp_path / "comparison.json").read_text())
    assert comparison["policy"] == {"require_comparable_cases": True, "require_head_pass": True}
    assert (comparison["exit_code"], comparison["policy_violations"]) == (replay.EXIT_REGRESSION, [])
    # The terminal, the Markdown summary and the file say the same thing.
    line = "summary: " + ", ".join(
        f"{key.replace('_', ' ')} {count}"
        for key, count in comparison["summary"].items()
        if count or key == "comparable"
    )
    assert line == "summary: comparable 3, enforced comparable 2, regressions 1, stable correct 2"
    assert line in capsys.readouterr().out and line in (tmp_path / "summary.md").read_text()


def test_a_defect_in_both_records_passes_a_comparison_and_fails_it_when_head_must_pass(
    weak_and_sound: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    weak, _ = weak_and_sound
    same = ["compare", "--base-results", str(weak), "--head-results", str(weak)]

    assert main(same) == replay.EXIT_OK  # nothing got worse: the defect is replay's to report
    assert "existing defects 1" in capsys.readouterr().out
    assert main([*same, "--require-comparable-cases"]) == replay.EXIT_OK
    assert main([*same, "--require-head-pass"]) == replay.EXIT_REGRESSION
    assert main([*same, "--ci"]) == replay.EXIT_REGRESSION


def test_strict_compare_refuses_records_made_with_a_different_number_of_runs(
    two_graders: tuple[Path, Path, str], replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir, sound_commit = two_graders
    main(replay_args(cases_dir, taskset, "--ref", sound_commit))
    main(replay_args(cases_dir, taskset, "--ref", sound_commit, "--repeat", "2"))
    once, twice = results_files(tmp_path)
    pair = ["compare", "--base-results", str(once), "--head-results", str(twice)]
    capsys.readouterr()

    assert main(pair) == replay.EXIT_OK
    assert "notes:\n  the two runs differ in: --repeat (1 at base, 2 at head)" in capsys.readouterr().out
    assert main([*pair, "--require-comparable-cases"]) == replay.EXIT_UNDETERMINED
    told = capsys.readouterr().out
    assert "INCOMPATIBLE" in told and "requirements not met:" in told and "3 cannot be compared" in told


def test_a_results_file_someone_emptied_is_refused_by_compare(
    weak_and_sound: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    weak, sound = weak_and_sound
    emptied = tmp_path / "emptied.json"
    emptied.write_text(json.dumps({**json.loads(sound.read_text()), "results": []}))

    assert main(["compare", "--base-results", str(emptied), "--head-results", str(emptied)]) == 2
    assert main(["compare", "--base-results", str(sound), "--head-results", str(emptied)]) == 2

    assert "lists no result" in capsys.readouterr().err


def test_an_error_message_never_starts_a_line_of_its_own_making(
    make_task: Callable, make_case: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    """Seen in review: a key in a case file was printed raw, and a CI runner obeys a line that starts with ::error::"""
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, make_task())
    case_file = cases_dir / TASK_NAME / "only-a" / "case.toml"
    case_file.write_text(case_file.read_text() + '\n[context]\n"x\\n::error::forged\\u001b[2J" = 1\n')

    assert main(["cases", "list", str(cases_dir)]) == 2

    told = capsys.readouterr().err
    assert told.count("\n") == 1 and "\x1b" not in told and "must be text" in told


def test_a_review_shows_every_test_it_signs_for_and_the_run_settings_it_records(
    make_task: Callable, make_case: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    """Seen in review: a long list of test names was cut without a mark, and the run settings were not shown."""
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, status="proposed")
    case_file = cases_dir / TASK_NAME / "only-a" / "case.toml"
    names = [f"test.sh::check_number_{number:04d}_{'x' * 40}" for number in range(120)]
    listed = f"[expectation]\nrequired_fail = {json.dumps(names)}\n\n[task]\n"
    case_file.write_text(case_file.read_text().replace("[task]\n", listed))
    review = ["cases", "review", str(cases_dir), f"{TASK_NAME}/only-a", "--reviewer", "A. Maintainer"]

    assert main([*review, "--taskset", str(taskset)]) == 0

    shown = capsys.readouterr().out
    assert all(name in shown for name in names)
    assert "run settings:" in shown and "environment_memory_mb=256" in shown
