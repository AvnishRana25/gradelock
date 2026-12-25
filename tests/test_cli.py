"""Tests for the command line. A stand-in for Harbor keeps these fast; the real one is used in test_replay.py."""

import json
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import GRADE_BOTH_FILES, GRADE_ONLY_A, SOLVE_ONLY_A, TASK_NAME

from gradelock import harbor, replay
from gradelock.cli import main

# Writes the trial folder Harbor would write. Each grader check passes when the solution mentions that file.
FAKE_HARBOR = """\
import json
import sys
from pathlib import Path

args = sys.argv[1:]
work = Path(args[args.index("-p") + 1])
trial = Path(args[args.index("-o") + 1]) / args[args.index("--job-name") + 1] / (work.name + "__fake")
solve = (work / "solution" / "solve.sh").read_text()
grader = (work / "tests" / "test.sh").read_text()
checked = [name for name in ("a", "b") if name.upper() + "=$(status" in grader]
tests = [{"name": "test.sh::" + name, "status": "passed" if name + ".txt" in solve else "failed"} for name in checked]
reward = 1.0 if all(test["status"] == "passed" for test in tests) else 0.0
exception = None
if "exit 3" in solve:
    exception = {"exception_type": "NonZeroAgentExitCodeError", "exception_message": "exit 3"}
    (trial / "agent").mkdir(parents=True)
    (trial / "agent" / "exit-code.txt").write_text("3")
if "UPLOAD FAILS" in solve:
    exception = {"exception_type": "RuntimeError", "exception_message": "could not copy the solution in"}
(trial / "verifier").mkdir(parents=True)
(trial / "argv.json").write_text(json.dumps(args))
(trial / "verifier" / "ctrf.json").write_text(json.dumps({"results": {"tests": tests}}))
result = {"verifier_result": {"rewards": {"reward": reward}}, "exception_info": exception, "reward_valid": True}
(trial / "result.json").write_text(json.dumps(result))
"""


@pytest.fixture
def replay_args(tmp_path: Path) -> Callable[..., list[str]]:
    """Arguments for `gradelock replay` that use the stand-in Harbor."""
    script = tmp_path / "fake_harbor.py"
    script.write_text(FAKE_HARBOR)
    fake = f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"

    def _args(cases_dir: Path, taskset: Path, *extra: str) -> list[str]:
        return [
            "replay",
            str(cases_dir),
            "--taskset",
            str(taskset),
            "--runs-dir",
            str(tmp_path / "runs"),
            "--harbor",
            fake,
            *extra,
        ]

    return _args


def saved_results(tmp_path: Path) -> dict:
    (results_file,) = (tmp_path / "runs").glob("*/results.json")
    return json.loads(results_file.read_text())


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
    make_task: Callable, make_case: Callable, replay_args: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    runs_dir_is_a_file = taskset / "tasks" / TASK_NAME / "task.toml"

    assert main([*replay_args(cases_dir, taskset), "--runs-dir", str(runs_dir_is_a_file)]) == replay.EXIT_UNDETERMINED

    assert "unexpected error" in capsys.readouterr().err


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
    args = ["discover", TASK_NAME, *replay_args(tmp_path, taskset)[2:]]

    assert main(args) == replay.EXIT_OK

    table = capsys.readouterr().out
    assert any(line.startswith("suspect") and "echo beta" in line for line in table.splitlines())
    (saved_file,) = (tmp_path / "runs").glob("*/discover.json")
    saved = json.loads(saved_file.read_text())
    assert saved["summary"]["suspects"] == 1 and saved["summary"]["noticed"] == 1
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
    assert saved_results(tmp_path)["harbor_args"] == expected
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
