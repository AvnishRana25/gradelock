"""Tests for what happens when a Harbor run goes wrong in time: it hangs, is interrupted, or cannot start.

The stand-ins for Harbor and for `docker` are real programs, and elapsed times are measured.
None of this ran a container: what the real `docker compose` and the real Harbor do when
they are stopped is shown by the Docker tests, and only by them.
"""

import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import SOLVE_ONLY_A, TASK_NAME

from gradelock import harbor, leftovers, records, replay
from gradelock.cli import main
from gradelock.records import write_whole

SLACK = 5.0  # what a busy machine may add to a measured time
DEADLINE = 3.0  # long enough for a stand-in to have started, on a busy machine too
TRIAL = "two-files__AbC1234"  # a trial folder as Harbor names one: the task, then seven random characters
PROJECT = "two-files__abc1234__env"  # and the Compose project Harbor 0.31.0 runs that trial as

# Stands in for `docker`. It knows containers by Compose project, answers `ps` for one project, takes one
# project down, and refuses everything else with exit 64. Every call is written down.
FAKE_DOCKER = """\
#!{python}
import json, sys
from pathlib import Path
state, log = Path({state!r}), Path({log!r})
args = sys.argv[1:]
with log.open("a") as calls:
    calls.write(json.dumps(args) + "\\n")
running = json.loads(state.read_text())
label = "label=com.docker.compose.project="
if args[:2] == ["ps", "-aq"] and args[2] == "--filter" and args[3].startswith(label):
    print("\\n".join(running.get(args[3].removeprefix(label), [])))
elif args[0] == "compose" and args[1] == "-p" and args[3:] == ["down"]:
    if running.get("down fails"):
        sys.exit("error while removing network: it has active endpoints")
    running[args[2]] = []
    state.write_text(json.dumps(running))
else:
    sys.exit(64)
"""

# Stands in for Harbor: makes the trial folder Harbor makes before it starts a container, then hangs.
HANGS = """\
import signal, sys, time
from pathlib import Path
args = sys.argv[1:]
(Path(args[args.index("-o") + 1]) / args[args.index("--job-name") + 1] / "{trial}").mkdir(parents=True)
{before_sleeping}
time.sleep(120)
"""


@pytest.fixture
def docker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[Path, Path]]:
    """Put a stand-in `docker` first on PATH. Returns its state file and the log of how it was called."""

    def _docker(running: dict[str, object]) -> tuple[Path, Path]:
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        state, log = tmp_path / "docker-state.json", tmp_path / "docker-calls.log"
        state.write_text(json.dumps(running))
        log.write_text("")
        fake = bin_dir / "docker"
        fake.write_text(FAKE_DOCKER.format(python=sys.executable, state=str(state), log=str(log)))
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        return state, log

    return _docker


def calls(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text().splitlines()]


def hanging_harbor(tmp_path: Path, before_sleeping: str = "") -> str:
    script = tmp_path / "hanging_harbor.py"
    script.write_text(HANGS.format(trial=TRIAL, before_sleeping=before_sleeping))
    return f"{sys.executable} {script}"


@pytest.mark.parametrize(
    ("trial", "project"),
    [
        ("csv-dedupe__Ab3dEfG", "csv-dedupe__ab3defg__env"),
        ("Task.With Dots__ZZZZZZZ", "task-with-dots__zzzzzzz__env"),
        ("_starts-oddly__aaaaaaa", "0_starts-oddly__aaaaaaa__env"),
    ],
)
def test_a_trial_folder_gives_the_compose_project_harbor_ran_it_as(trial: str, project: str) -> None:
    """Written out from Harbor 0.31.0's source, not computed: lower case, a leading 0, other characters to `-`."""
    assert leftovers.compose_project(trial) == project


def test_what_a_stopped_trial_left_running_is_taken_down_and_nothing_else_is_touched(
    tmp_path: Path, docker: Callable
) -> None:
    state, log = docker({PROJECT: ["c1", "c2"], "the-owners-database": ["d1"], "two-files__zzzzzzz__env": ["x1"]})
    (tmp_path / "job" / TRIAL).mkdir(parents=True)
    (tmp_path / "job" / "config.json").write_text("{}")  # a file Harbor keeps beside the trial: not a trial

    said = leftovers.remove(tmp_path / "job")

    assert json.loads(state.read_text()) == {
        PROJECT: [],
        "the-owners-database": ["d1"],  # never asked about, never touched
        "two-files__zzzzzzz__env": ["x1"],  # another trial of the same task, from some other run
    }
    assert calls(log) == [
        ["ps", "-aq", "--filter", f"label=com.docker.compose.project={PROJECT}"],
        ["compose", "-p", PROJECT, "down"],
    ]
    assert "2 containers" in said and PROJECT in said


def test_a_trial_that_left_nothing_running_is_only_asked_about(tmp_path: Path, docker: Callable) -> None:
    _, log = docker({PROJECT: []})
    (tmp_path / "job" / TRIAL).mkdir(parents=True)

    said = leftovers.remove(tmp_path / "job")

    assert [call[0] for call in calls(log)] == ["ps"] and "no container" in said


def test_with_no_trial_folder_there_is_nothing_to_look_for_and_docker_is_not_called(
    tmp_path: Path, docker: Callable
) -> None:
    _, log = docker({})

    said = leftovers.remove(tmp_path / "no-such-job")

    assert calls(log) == [] and "no trial" in said


def test_without_docker_a_person_is_told_how_to_look_and_nothing_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "job" / TRIAL).mkdir(parents=True)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    said = leftovers.remove(tmp_path / "job")

    assert "could not be looked for" in said and f"label=com.docker.compose.project={PROJECT}" in said


def test_containers_that_cannot_be_taken_down_are_reported_and_not_called_gone(
    tmp_path: Path, docker: Callable
) -> None:
    state, _ = docker({PROJECT: ["c1"], "down fails": True})
    (tmp_path / "job" / TRIAL).mkdir(parents=True)

    said = leftovers.remove(tmp_path / "job")

    assert json.loads(state.read_text())[PROJECT] == ["c1"]
    assert "could not be removed" in said and "active endpoints" in said and "docker ps" in said


def test_a_trial_that_runs_past_its_deadline_is_stopped_and_is_no_verdict(
    make_task: Callable, tmp_path: Path, docker: Callable
) -> None:
    _, log = docker({PROJECT: []})
    task_dir = make_task() / "tasks" / TASK_NAME

    started = time.monotonic()
    seen = harbor.run_solution(
        task_dir, task_dir / "solution", tmp_path / "run", "x-1", hanging_harbor(tmp_path), (), deadline_sec=DEADLINE
    )
    elapsed = time.monotonic() - started

    assert DEADLINE <= elapsed < DEADLINE + SLACK  # it went when asked: the grace period was not sat out
    assert seen.reward is None and "did not finish within 3s and stopped when asked" in seen.error
    assert (seen.start_attempts, seen.never_started) == (1, False)  # a run that hung is not started again
    judged = harbor.judge(seen, None)
    assert (judged.verdict, judged.evidence) == (harbor.UNDETERMINED, harbor.INFRASTRUCTURE_FAILURE)
    assert [call[0] for call in calls(log)] == ["ps"] and "no container" in seen.error


def test_a_harbor_that_will_not_stop_is_killed_and_what_it_left_is_removed(
    make_task: Callable, tmp_path: Path, docker: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, _ = docker({PROJECT: ["c1"], "the-owners-database": ["d1"]})
    task_dir = make_task() / "tasks" / TASK_NAME
    stubborn = hanging_harbor(tmp_path, "signal.signal(signal.SIGINT, signal.SIG_IGN)")
    monkeypatch.setattr(harbor, "STOP_GRACE_SEC", 1.0)

    started = time.monotonic()
    seen = harbor.run_solution(
        task_dir, task_dir / "solution", tmp_path / "run", "x-1", stubborn, (), deadline_sec=DEADLINE
    )
    elapsed = time.monotonic() - started

    assert DEADLINE + 1.0 <= elapsed < DEADLINE + 1.0 + SLACK  # the deadline, then the grace period, no longer
    assert "had to be killed" in seen.error and "1 container" in seen.error
    assert json.loads(state.read_text()) == {PROJECT: [], "the-owners-database": ["d1"]}


def test_an_interrupt_during_a_trial_stops_harbor_and_says_what_it_left(
    make_task: Callable, tmp_path: Path, docker: Callable
) -> None:
    state, _ = docker({PROJECT: ["c1"]})
    task_dir = make_task() / "tasks" / TASK_NAME
    pid_file = tmp_path / "harbor.pid"
    interrupts_us = hanging_harbor(
        tmp_path,
        f"import os\nPath({str(pid_file)!r}).write_text(str(os.getpid()))\nos.kill(os.getppid(), signal.SIGINT)",
    )

    with pytest.raises(KeyboardInterrupt, match="1 container"):
        harbor.run_solution(task_dir, task_dir / "solution", tmp_path / "run", "x-1", interrupts_us, ())

    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)  # the stand-in is gone: nothing was orphaned
    assert json.loads(state.read_text())[PROJECT] == []


def test_a_second_interrupt_while_containers_are_being_removed_says_they_may_still_be_running(
    make_task: Callable, tmp_path: Path, docker: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seen in review: the second interrupt carried no words, and the record then said that no Harbor run was
    being made, with the first run's containers still up."""
    docker({PROJECT: ["c1"]})
    task_dir = make_task() / "tasks" / TASK_NAME
    interrupts_us = hanging_harbor(tmp_path, "import os\nos.kill(os.getppid(), signal.SIGINT)")

    def interrupted_again(*_: str) -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr(leftovers, "_docker", interrupted_again)

    with pytest.raises(KeyboardInterrupt, match=f"may still be running.*label=com.docker.compose.project={PROJECT}"):
        harbor.run_solution(task_dir, task_dir / "solution", tmp_path / "run", "x-1", interrupts_us, ())


def test_a_hung_run_costs_its_deadline_and_the_replay_ends_with_no_verdict(
    make_task: Callable, make_case: Callable, tmp_path: Path, docker: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    docker({PROJECT: []})
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    arguments = ["replay", str(cases_dir), "--taskset", str(taskset), "--runs-dir", str(tmp_path / "runs")]

    started = time.monotonic()
    code = main([*arguments, "--harbor", hanging_harbor(tmp_path), "--trial-timeout", "3", "--max-runs", "1"])
    elapsed = time.monotonic() - started

    (results,) = (tmp_path / "runs").glob("*/results.json")
    record = json.loads(results.read_text())
    assert code == replay.EXIT_UNDETERMINED and elapsed < DEADLINE + SLACK
    assert (record["execution"]["trial_timeout_sec"], record["execution"]["max_seconds"]) == (3.0, 0)
    assert record["coverage"]["infrastructure_failures"] == 1
    assert {row["status"] for row in record["results"]} == {replay.UNDETERMINED}
    assert "did not finish within 3s" in capsys.readouterr().out


def test_when_the_time_for_the_whole_run_is_used_up_no_further_run_is_started(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    clock = iter([0.0, 0.0, 100.0, 100.0, 100.0, 100.0])  # the budget is read once, then before each run
    monkeypatch.setattr("gradelock.cli_replay.monotonic", lambda: next(clock))

    code = main(replay_args(cases_dir, taskset, "--max-seconds", "50"))

    (results,) = (tmp_path / "runs").glob("*/results.json")
    record = json.loads(results.read_text())
    by_case = {row["case_id"].split("/")[1]: row for row in record["results"]}
    assert code == replay.EXIT_UNDETERMINED and record["execution"]["max_seconds"] == 50.0
    assert by_case["(reference)"]["outcome"] == replay.CORRECT_ACCEPT  # it ran while there was time
    assert by_case["only-a"]["runs"] == [] and "--max-seconds" in by_case["only-a"]["reason"]


def test_a_run_never_gets_longer_than_what_is_left_of_the_whole_runs_time(
    make_task: Callable, make_case: Callable, tmp_path: Path, docker: Callable
) -> None:
    docker({PROJECT: []})
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    arguments = ["replay", str(cases_dir), "--taskset", str(taskset), "--runs-dir", str(tmp_path / "runs")]

    started = time.monotonic()
    code = main([*arguments, "--harbor", hanging_harbor(tmp_path), "--trial-timeout", "600", "--max-seconds", "3"])
    elapsed = time.monotonic() - started

    assert code == replay.EXIT_UNDETERMINED and elapsed < 3.0 + SLACK  # not 600 s, and no second run


def test_once_harbor_has_failed_to_start_a_trial_three_times_later_runs_are_not_each_tried_three_times(
    make_task: Callable, make_case: Callable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the Docker daemon down every run fails this way. Measured: 3 starts and 2 pauses, about 88 s each."""
    monkeypatch.setattr(harbor, "START_RETRY_PAUSE_SEC", 0.0)
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    arguments = ["replay", str(cases_dir), "--taskset", str(taskset), "--runs-dir", str(tmp_path / "runs")]

    assert main([*arguments, "--harbor", "false", "--confirm", "2"]) == replay.EXIT_UNDETERMINED

    (results,) = (tmp_path / "runs").glob("*/results.json")
    (reference,) = (row for row in json.loads(results.read_text())["results"] if row["runs"])
    attempts = [run["observation"]["start_attempts"] for run in reference["runs"]]
    assert attempts == [harbor.START_ATTEMPTS, 1, 1]  # the first run, then the two that were to confirm it


def test_a_file_is_written_whole_or_left_as_it_was(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "results.json"
    write_whole(target, "first")

    def no_room(*_: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", no_room)
    with pytest.raises(OSError, match="No space left"):
        write_whole(target, "second, and only half of it would have fit")

    assert target.read_text() == "first" and [path.name for path in tmp_path.iterdir()] == ["results.json"]


def test_results_that_cannot_be_written_are_an_error_and_the_report_is_still_shown(
    make_task: Callable,
    make_case: Callable,
    replay_args: Callable,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    def no_room(*_: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("gradelock.cli_replay.write_whole", no_room)

    code = main(replay_args(cases_dir, taskset))

    shown = capsys.readouterr()
    assert code == replay.EXIT_UNDETERMINED and not list((tmp_path / "runs").glob("*/results*.json"))
    assert "correct_reject" in shown.out  # what was found is not thrown away
    assert "could not be written" in shown.err and "No space left" in shown.err and "results:" not in shown.out


INTERRUPTS_ON_ITS_SECOND_RUN = """\
import os, signal, sys, time
from pathlib import Path
counter = Path({counter!r})
runs = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(runs))
if runs == 2:
    os.kill(os.getppid(), signal.SIGINT)
    time.sleep(30)
exec(Path({fake!r}).read_text())
"""


def test_an_interrupted_replay_leaves_a_record_marked_partial_that_nothing_will_take_for_a_whole_one(
    make_task: Callable,
    make_case: Callable,
    fake_harbor: str,
    tmp_path: Path,
    docker: Callable,
    capsys: pytest.CaptureFixture[str],
) -> None:
    docker({})
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    script = tmp_path / "interrupting_harbor.py"
    fake = fake_harbor.split()[-1].strip("'")
    script.write_text(INTERRUPTS_ON_ITS_SECOND_RUN.format(counter=str(tmp_path / "runs-made"), fake=fake))
    arguments = ["replay", str(cases_dir), "--taskset", str(taskset), "--runs-dir", str(tmp_path / "runs")]

    code = main([*arguments, "--harbor", f"{sys.executable} {script}"])

    shown = capsys.readouterr()
    (partial,) = (tmp_path / "runs").glob("*/results.partial.json")
    record = json.loads(partial.read_text())
    assert code == replay.EXIT_UNDETERMINED and not list((tmp_path / "runs").glob("*/results.json"))
    assert record["partial"] is True and record["exit_code"] == replay.EXIT_UNDETERMINED
    assert {row["case_id"].split("/")[1]: row["status"] for row in record["results"]} == {
        "only-a": replay.UNDETERMINED,
    }
    assert "interrupted" in record["results"][0]["reason"]
    assert "interrupted" in shown.err and str(partial) in shown.err and "results: " not in shown.out
    with pytest.raises(records.RecordError, match="partial"):
        records.load(partial)
    assert main(["compare", "--base-results", str(partial), "--head-results", str(partial)]) == replay.EXIT_UNDETERMINED


AS_A_PROGRAM = "import sys; from gradelock.cli import main; sys.exit(main())"


@pytest.mark.parametrize("stop", [signal.SIGTERM, signal.SIGHUP], ids=["terminated", "hung-up"])
def test_a_replay_that_is_terminated_stops_harbor_and_leaves_a_partial_record(
    make_task: Callable, make_case: Callable, docker: Callable, tmp_path: Path, stop: int
) -> None:
    """`kill`, `timeout` and a cancelled CI job end a program with these, not with an interrupt.

    Harbor runs in a session of its own, so it never hears them. Left alone, ending Gradelock would leave
    Harbor and its containers running with nothing to say so.
    """
    docker({})
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    pid_file, runs = tmp_path / "harbor.pid", tmp_path / "runs"
    stand_in = hanging_harbor(tmp_path, f"import os\nPath({str(pid_file)!r}).write_text(str(os.getpid()))")
    arguments = ["replay", str(cases_dir), "--taskset", str(taskset), "--runs-dir", str(runs), "--harbor", stand_in]
    gradelock = subprocess.Popen(
        [sys.executable, "-c", AS_A_PROGRAM, *arguments], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    while not pid_file.exists() and gradelock.poll() is None:
        time.sleep(0.05)

    time.sleep(0.2)  # the pid is written a moment before the stand-in sleeps
    gradelock.send_signal(stop)
    _, said = gradelock.communicate(timeout=60)

    assert gradelock.returncode == replay.EXIT_UNDETERMINED, said
    (partial,) = runs.glob("*/results.partial.json")
    assert json.loads(partial.read_text())["partial"] is True and "interrupted" in said
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)  # the stand-in is gone: nothing was orphaned


SLEEPS = "#!/bin/bash\nsleep 600\n"  # a solution that never finishes by itself
LABEL = "com.docker.compose.project"
AGENT_LIMIT = "[agent]\ntimeout_sec = 60.0\n"  # what the fixture task gives its solution


def projects_running() -> set[str]:
    """The Compose project of every container Docker knows of, running or not. Asked of the real Docker."""
    listed = subprocess.run(
        ["docker", "ps", "-a", "--format", f'{{{{.Label "{LABEL}"}}}}'], capture_output=True, text=True, timeout=60
    )
    return set(listed.stdout.split())


def watch_projects(seen: set[str], done: threading.Event) -> None:
    while not done.wait(1.0):
        seen.update(projects_running())


@pytest.mark.docker
@pytest.mark.parametrize(("grace", "how"), [(90.0, "stopped when asked"), (0.0, "had to be killed")])
def test_under_real_harbor_a_trial_stopped_at_its_deadline_leaves_no_container(
    make_task: Callable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, grace: float, how: str
) -> None:
    """With a grace period Harbor takes its own containers down. With none it is killed, and Gradelock does.

    The task gives its solution ten minutes, far more than the deadline here. With the fixture's own 60 seconds
    Harbor ended the trial itself a few seconds before the deadline, and nothing was stopped: seen on the first
    run of this test.
    """
    task_dir = make_task(solve=SLEEPS) / "tasks" / TASK_NAME
    settings = (task_dir / "task.toml").read_text()
    assert settings.count(AGENT_LIMIT) == 1
    (task_dir / "task.toml").write_text(settings.replace(AGENT_LIMIT, "[agent]\ntimeout_sec = 600.0\n"))
    monkeypatch.setattr(harbor, "STOP_GRACE_SEC", grace)
    before = projects_running()
    during: set[str] = set()
    done = threading.Event()
    watcher = threading.Thread(target=watch_projects, args=(during, done))
    watcher.start()

    started = time.monotonic()
    try:
        seen = harbor.run_solution(
            task_dir, task_dir / "solution", tmp_path / "run", "x-1", harbor.DEFAULT_HARBOR, ["--force-build"], 75.0
        )
    finally:
        done.set()
        watcher.join()
    elapsed = time.monotonic() - started

    (trial,) = (path.name for path in (tmp_path / "run" / "harbor" / "x-1").iterdir() if path.is_dir())
    project = f"{trial.lower()}__env"  # written out from Harbor 0.31.0's source: this test is what checks it
    after = projects_running()
    assert project in during - before  # the trial really had a container, under the name Gradelock looks for
    assert project not in after  # and nothing of it is left
    assert before <= after  # nothing that was there before is gone
    assert how in seen.error and seen.reward is None
    assert 75.0 <= elapsed < 75.0 + grace + 60.0
