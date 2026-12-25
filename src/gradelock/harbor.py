"""Run one solution against one grader under Harbor, the official harness, and judge what came back.

Gradelock never grades anything itself. It hands Harbor a copy of the task with a chosen
solution swapped in, then reads Harbor's own record of the trial. What it adds is caution
about that record: a verdict needs evidence that the grader's tests really ran.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import os
import shlex
import shutil
import subprocess
import time
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import NamedTuple

from gradelock.cases import CASE_FILE

DEFAULT_HARBOR = "uvx --from harbor==0.31.0 harbor"
# Harbor enforces each task's own build, solution and grader timeouts. This only stops a hung harness.
HARBOR_TIMEOUT_SEC = 3600.0
OUTPUT_TAIL_CHARS = 500
NAMES_SHOWN = 5
# The test report is written inside the container, so its size and its text are not trusted.
REPORT_NAME = "ctrf.json"
EXTRA_REPORTS = "*ctrf*.json"
MAX_EXTRA_REPORTS = 10
REPORT_SEPARATOR = ": "
MAX_REPORT_BYTES = 5_000_000
MAX_TEST_NAME_CHARS = 200
# Harbor still grades after these, and a wrong solution is allowed to exit with an error.
SOLUTION_EXIT_EXCEPTION = "NonZeroAgentExitCodeError"
# Harbor gives up before starting a trial if `docker info` takes over 10 seconds, which
# happens on a machine short of memory. That says nothing about any grader, so it is tried again.
START_ATTEMPTS = 3
START_RETRY_PAUSE_SEC = 30.0
UNKNOWN_EXIT_CODE = 1
EXIT_CODE_CHARS = 16
ACCEPT = "accept"
REJECT = "reject"
UNDETERMINED = "undetermined"
FULL_MARKS = 1.0
NO_MARKS = 0.0

# Why a trial gave no reward that can be used (Observation.error_kind).
HARNESS_ERROR = "harness"  # Harbor did not start, did not finish, or left nothing readable
TRIAL_ERROR = "trial"  # Harbor ran the trial and marked it as failed
NO_REWARD = "no_reward"  # the trial finished cleanly and the grader still left no reward between 0 and 1
REPORT_ERROR = "report"  # the grader's test report is there and cannot be trusted

# How good the evidence behind one run's verdict is. This is not the verdict.
VERIFIED = "verified"  # the reward and the grader's own test report agree
REWARD_ONLY = "reward_only"  # a reward and no test report at all
INCONSISTENT = "inconsistent"  # the reward and the report disagree, or the report cannot be trusted
MISSING = "missing"  # no reward
SOLUTION_FAILED = "solution_failed"  # the solution script itself exited with an error
UNSUPPORTED_REWARD = "unsupported_reward"  # partial credit: only graders that give 0 or 1 are judged
INFRASTRUCTURE_FAILURE = "infrastructure_failure"  # the harness or the trial failed


@dataclass(frozen=True)
class Observation:
    """What one Harbor trial showed."""

    reward: float | None  # None when the trial produced no usable reward
    error: str  # why there is no reward; empty when there is one
    tests: tuple[tuple[str, str], ...]  # (test name, status) from the grader's own report, if it wrote one
    solution_exit_code: int
    seconds: float
    trial_dir: str
    start_attempts: int = 1  # more than 1 when Harbor first failed to start a trial at all
    never_started: bool = False  # Harbor left no trial folder at all: the harness's trouble, not the task's
    error_kind: str = ""  # which kind of failure `error` describes; empty when there is a reward
    started_at: str = ""  # when the trial was started, in UTC; empty for a trial that was not run here


class Judgement(NamedTuple):
    verdict: str
    reason: str
    evidence: str


TASK_PARTS = ("instruction.md", "task.toml", "environment", "tests", "solution")
COMPOSE_FILES = ("docker-compose.yaml", "docker-compose.yml")


def host_reach(task_dir: Path) -> tuple[str, ...]:
    """Ways this task can reach beyond its container. Its author's code then runs with more than Docker's usual limits.

    Read from Harbor 0.31.0's source, not measured here: Harbor adds a task's own compose
    file to the one it runs, and fills `${NAME}` in task.toml from this machine's environment.
    """
    found: tuple[str, ...] = ()
    if any((task_dir / "environment" / name).exists() for name in COMPOSE_FILES):
        found += ("it brings its own docker-compose file, which can mount folders of this machine",)
    try:
        reads_environment = "${" in (task_dir / "task.toml").read_text(errors="replace")
    except OSError:
        reads_environment = False
    if reads_environment:
        found += ("its task.toml reads this machine's environment variables (${...})",)
    return found


def assemble_task(task_dir: Path, solution_dir: Path, work_root: Path) -> Path:
    """Copy the task into `work_root` with `solution_dir` as its solution. The task folder is not touched.

    A link is never followed. Links inside the folders are copied as links. A link standing
    in for the task, for the solution or for one of the task's own parts would be followed
    by the copy, and could carry any file of this machine into the container, so it is refused.
    """
    for part in (task_dir, solution_dir, *(task_dir / name for name in TASK_PARTS)):
        if part.is_symlink():
            raise OSError(f"{part} is a link, and a task is never copied through one")
    work = work_root / task_dir.name

    def skip_solution(folder: str, _: list[str]) -> list[str]:
        return ["solution"] if Path(folder) == task_dir else []

    # symlinks=True copies a link as a link. Following one could carry a file from this machine into the container.
    shutil.copytree(task_dir, work, symlinks=True, ignore=skip_solution)
    shutil.copytree(solution_dir, work / "solution", symlinks=True, ignore=shutil.ignore_patterns(CASE_FILE))
    return work


def _failed(
    error: str, seconds: float, trial_dir: str = "", never_started: bool = False, kind: str = HARNESS_ERROR
) -> Observation:
    return Observation(
        reward=None,
        error=error,
        tests=(),
        solution_exit_code=0,
        seconds=seconds,
        trial_dir=trial_dir,
        never_started=never_started,
        error_kind=kind,
    )


def printable(text: str, limit: int = MAX_TEST_NAME_CHARS) -> str:
    """Text someone else wrote, made safe to print in a terminal or a CI log: one line, nothing unprintable.

    It may come from inside a container or from a case file in a pull request. Left as it is, an
    escape sequence could repaint the terminal and a new line could start a command a CI runner obeys.
    """
    return "".join(char if char.isprintable() else "?" for char in text[:limit])


def _read_tests(report: Path) -> tuple[tuple[str, str], ...] | None:
    """Read (name, status) pairs from a CTRF test report.

    No report gives (). A report that cannot be trusted, or that lists no test, gives None.
    """
    try:
        # A symlink here was made inside the container and could point at any file on this machine.
        if report.is_symlink():
            return None
        if not report.exists():
            return ()
        # Only a plain file of sensible size is read. A pipe put here would block the read for ever.
        if not report.is_file() or report.stat().st_size > MAX_REPORT_BYTES:
            return None
        tests = json.loads(report.read_text(errors="replace"))["results"]["tests"]
        if not isinstance(tests, list) or not tests:
            return None
        return tuple((printable(str(test["name"])), printable(str(test["status"]))) for test in tests)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def _read_reports(verifier: Path) -> tuple[tuple[str, str], ...] | None:
    """Read every CTRF report the grader left. One that cannot be trusted spoils them all.

    A grader may run more than one test session and zero the reward if any of them fails.
    Tests from a report other than ctrf.json carry that report's name in front of their own.
    """
    try:
        if verifier.is_symlink():
            return None
        names = sorted(name for name in os.listdir(verifier) if fnmatchcase(name, EXTRA_REPORTS))
    except FileNotFoundError:
        return ()
    except OSError:
        return None
    extras = [name for name in names if name != REPORT_NAME]
    # The container wrote this folder. It could leave thousands of reports to fill this machine's memory.
    if len(extras) > MAX_EXTRA_REPORTS:
        return None
    combined: tuple[tuple[str, str], ...] = ()
    for name in (REPORT_NAME, *extras):
        tests = _read_tests(verifier / name)
        if tests is None:
            return None
        prefix = "" if name == REPORT_NAME else printable(Path(name).stem) + REPORT_SEPARATOR
        combined += tuple((prefix + test, status) for test, status in tests)
    return combined


def _without_report_name(test: str) -> str:
    """Drop the report name `_read_reports` puts in front of a test from a second report."""
    report, separator, name = test.partition(REPORT_SEPARATOR)
    return name if separator and "::" not in report else test


def _read_exit_code(path: Path, solution_failed: bool) -> int:
    code = 0
    try:
        if path.is_file() and not path.is_symlink():
            # The container wrote this file. A few characters are read, however large it is.
            with path.open(errors="replace") as file:
                code = int(file.read(EXIT_CODE_CHARS))
    except (OSError, ValueError):
        code = 0
    return code or (UNKNOWN_EXIT_CODE if solution_failed else 0)


def read_trial(job_dir: Path, seconds: float, harbor_output: str) -> Observation:
    """Read the single trial Harbor wrote under `job_dir`."""
    results = sorted(job_dir.glob("*/result.json"))
    if len(results) != 1:
        tail = printable(" ".join(harbor_output.split())[-OUTPUT_TAIL_CHARS:], OUTPUT_TAIL_CHARS)
        never_started = not any(path.is_dir() for path in job_dir.glob("*"))
        problem = f"Harbor wrote {len(results)} trial results, expected 1. Harbor said: {tail}"
        return _failed(problem, seconds, never_started=never_started)
    trial = results[0].parent
    try:
        data = json.loads(results[0].read_text())
        exception = data.get("exception_info") or {}
        exception_type = exception.get("exception_type")
        reward = ((data.get("verifier_result") or {}).get("rewards") or {}).get("reward")
        reward_valid = data.get("reward_valid", True)
    except (OSError, ValueError, AttributeError) as error:
        return _failed(f"Harbor's trial result cannot be read: {error}", seconds, str(trial))
    cause = f"{exception_type}: {exception.get('exception_message')}" if exception else "no cause"
    cause = printable(cause, OUTPUT_TAIL_CHARS)
    usable = isinstance(reward, (int, float)) and not isinstance(reward, bool) and NO_MARKS <= reward <= FULL_MARKS
    solution_failed = exception_type == SOLUTION_EXIT_EXCEPTION
    trial_failed = bool(exception) and not solution_failed
    if not usable:
        kind = TRIAL_ERROR if trial_failed else NO_REWARD
        return _failed(f"Harbor recorded no usable reward ({reward!r}); {cause}", seconds, str(trial), kind=kind)
    # Harbor grades the container even when the solution never ran in it (a failed upload, a timeout).
    if reward_valid is not True or trial_failed:
        problem = f"the trial did not run cleanly, so its reward of {reward:g} means nothing; {cause}"
        return _failed(problem, seconds, str(trial), kind=TRIAL_ERROR)
    tests = _read_reports(trial / "verifier")
    if tests is None:
        problem = "the grader's test report is there but lists no test, or cannot be trusted or read"
        return _failed(problem, seconds, str(trial), kind=REPORT_ERROR)
    return Observation(
        reward=float(reward),
        error="",
        tests=tests,
        solution_exit_code=_read_exit_code(trial / "agent" / "exit-code.txt", solution_failed),
        seconds=seconds,
        trial_dir=str(trial),
    )


def run_solution(
    task_dir: Path, solution_dir: Path, run_dir: Path, name: str, harbor_command: str, harbor_args: Sequence[str]
) -> Observation:
    """Grade `solution_dir` as the solution to `task_dir` in a fresh Harbor trial called `name`.

    `harbor_args` are extra arguments for `harbor run`, such as `--force-build`. If Harbor
    exits without starting a trial at all, it is started again after a pause. A trial that
    started and then died is not: that may be the task's own doing, and is reported as it is.
    """
    jobs = run_dir / "harbor"
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for attempt in range(1, START_ATTEMPTS + 1):
        job = name if attempt == 1 else f"{name}-start{attempt}"
        started = time.monotonic()  # only the last attempt is timed: a pause is not the task being slow
        if (jobs / job).exists():
            # Harbor refuses a job name it has seen and writes nothing. What is in the folder is another run's result.
            return _failed(f"a Harbor job called {job} is already in {jobs}; its result is not this run's", 0.0)
        try:
            work = assemble_task(task_dir, solution_dir, run_dir / "work" / job)
        except (OSError, shutil.Error) as error:
            return _failed(f"the task could not be copied: {error}", time.monotonic() - started)
        try:
            command = [*shlex.split(harbor_command), "run", "-p", str(work), "-a", "oracle", "-o", str(jobs)]
            command += ["--job-name", job, "--quiet", *harbor_args]
            done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=HARBOR_TIMEOUT_SEC)
        except subprocess.TimeoutExpired:
            # ponytail: Harbor is stopped, but a container it started may live on. Removing it would
            # mean knowing Harbor's own names for its containers; a person is told instead.
            problem = f"Harbor did not finish within {HARBOR_TIMEOUT_SEC:.0f}s and was stopped"
            return _failed(f"{problem}; check for a container left running", time.monotonic() - started)
        except (OSError, ValueError) as error:
            return _failed(f"Harbor could not be started: {error}", time.monotonic() - started, never_started=True)
        seen = read_trial(jobs / job, time.monotonic() - started, done.stdout + done.stderr)
        if not seen.never_started or attempt == START_ATTEMPTS:
            break
        time.sleep(START_RETRY_PAUSE_SEC)
    return dataclasses.replace(seen, start_attempts=attempt, started_at=started_at)


def _listed(names: Sequence[str]) -> str:
    more = f" and {len(names) - NAMES_SHOWN} more" if len(names) > NAMES_SHOWN else ""
    return ", ".join(sorted(names)[:NAMES_SHOWN]) + more


def _statuses(tests: Sequence[tuple[str, str]]) -> dict[str, str]:
    """One status per test name. A name reported twice counts as failed if either report failed."""
    statuses: dict[str, str] = {}
    for name, status in tests:  # filled in place: a copy for every test made a large report take minutes
        statuses[name] = "failed" if "failed" in (status, statuses.get(name)) else status
    return statuses


def _judge_full_marks(
    reward: str, statuses: Mapping[str, str], reference_tests: Mapping[str, str] | None, require_tests: bool
) -> Judgement:
    failed = [name for name, status in statuses.items() if status == "failed"]
    if failed:
        problem = f"{reward}, but the grader's report shows failed tests: {_listed(failed)}"
        return Judgement(UNDETERMINED, problem, INCONSISTENT)
    if statuses and "passed" not in statuses.values():
        return Judgement(UNDETERMINED, f"{reward}, but the grader's report shows no test that passed", INCONSISTENT)
    differing = [name for name, status in (reference_tests or {}).items() if statuses.get(name) != status]
    if differing:
        problem = f"{reward}, but these tests did not end as they did for the reference solution: {_listed(differing)}"
        return Judgement(UNDETERMINED, problem, INCONSISTENT)
    if statuses:
        return Judgement(ACCEPT, f"{reward}, {len(statuses)} of {len(statuses)} tests reported", VERIFIED)
    if require_tests:
        problem = f"{reward}, but the grader wrote no test report, and test evidence is required"
        return Judgement(UNDETERMINED, problem, REWARD_ONLY)
    return Judgement(ACCEPT, f"{reward}, the grader writes no report", REWARD_ONLY)


def _judge_no_marks(reward: str, statuses: Mapping[str, str], reference_tests: Mapping[str, str] | None) -> Judgement:
    failed = [name for name, status in statuses.items() if status == "failed"]
    # For the reference solution itself any failed test counts. For a case, only one the reference passed.
    counted = failed if reference_tests is None else [name for name in failed if reference_tests.get(name) == "passed"]
    if counted:
        return Judgement(REJECT, f"{reward}, failed tests: {_listed(counted)}", VERIFIED)
    if failed:
        problem = f"{reward}, but the only failures are in tests the reference did not pass: {_listed(failed)}"
        return Judgement(UNDETERMINED, problem, INCONSISTENT)
    problem = f"{reward}, but no test ran and failed; the grader may not have run"
    return Judgement(UNDETERMINED, problem, INCONSISTENT if statuses else REWARD_ONLY)


def judge(
    observation: Observation,
    reference_tests: Mapping[str, str] | None,
    solution_may_fail: bool = False,
    require_tests: bool = False,
) -> Judgement:
    """Turn one trial into a verdict, the reason for it, and how good the evidence is.

    `reference_tests` is the test report from the reference solution's run with the same grader
    in the same session, or None when judging the reference solution itself.

    - A solution script that itself failed shows nothing about the grader, unless
      `solution_may_fail` says that is expected (a script with a step removed often fails).
    - A reward strictly between 0 and 1 is partial credit. It is never read as a rejection.
    - Full marks count only if every test the reference reported ended the same way. With no
      report at all, full marks are believed on the reward alone, unless `require_tests`.
    - No marks count as a rejection only if a test the reference passed ran and failed.
      Otherwise the grader may simply not have run (these graders install their tools from
      the network). So a grader that writes no test report can never show a rejection.
    """
    if observation.reward is None:
        evidence = {NO_REWARD: MISSING, REPORT_ERROR: INCONSISTENT}.get(observation.error_kind, INFRASTRUCTURE_FAILURE)
        return Judgement(UNDETERMINED, observation.error, evidence)
    if observation.solution_exit_code != 0 and not solution_may_fail:
        code = observation.solution_exit_code
        problem = f"the solution script failed (exit code {code}), so this run shows nothing about the grader"
        return Judgement(UNDETERMINED, problem, SOLUTION_FAILED)
    reward = f"reward {observation.reward:g}"
    statuses = _statuses(observation.tests)
    if observation.reward == FULL_MARKS:
        return _judge_full_marks(reward, statuses, reference_tests, require_tests)
    if observation.reward == NO_MARKS:
        return _judge_no_marks(reward, statuses, reference_tests)
    problem = f"{reward} is partial credit; only graders that give 0 or 1 are judged"
    return Judgement(UNDETERMINED, problem, UNSUPPORTED_REWARD)


def unexecuted_tests(tests_dir: Path, reported: Sequence[str]) -> tuple[str, ...]:
    """List test functions defined in the grader's Python files that the report never mentions.

    This is the one check that does not rely on anything the container wrote: the names come
    from reading the test files. Only files the report itself names are checked.
    """
    names = [_without_report_name(name) for name in reported]
    ran = {(name.split("::")[0], name.split("::")[-1].split("[")[0]) for name in names if "::" in name}
    missing: list[str] = []
    for file_name in sorted({file_name for file_name, _ in ran if file_name.endswith(".py")}):
        source = tests_dir / file_name
        # The file name came from the container. It must not lead to a file outside the grader's folder.
        if not source.resolve().is_relative_to(tests_dir.resolve()):
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)  # the grader's own style is not ours to report
                tree = ast.parse(source.read_text())
        except (OSError, SyntaxError, ValueError):
            continue
        functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        missing += [
            f"{file_name}::{node.name}"
            for node in functions
            if node.name.startswith("test_") and (file_name, node.name) not in ran
        ]
    return tuple(missing)
