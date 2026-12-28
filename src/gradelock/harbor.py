"""Run one solution against one grader under Harbor, the official harness, and judge what came back.

Gradelock never grades anything itself. It hands Harbor a copy of the task with a chosen
solution swapped in, then reads Harbor's own record of the trial. What it adds is caution
about that record: a verdict needs evidence that the grader's tests really ran.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import json
import os
import shlex
import shutil
import tempfile
import time
import warnings
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import NamedTuple

from gradelock import leftovers, process
from gradelock.cases import CASE_FILE, MAX_TEST_ID_CHARS
from gradelock.evidence import DEFAULT, EvidencePolicy

DEFAULT_HARBOR = "uvx --from harbor==0.31.0 harbor"
RECORDED_MARK = "recorded_trial"  # the key a stand-in sets to true in result.json when it plays a recording back
# Harbor enforces each task's own build, solution and grader timeouts. This only stops a hung harness.
HARBOR_TIMEOUT_SEC = 3600.0  # for one Harbor run, unless --trial-timeout says otherwise
STOP_GRACE_SEC = process.GRACE_SEC  # what Harbor gets to take its containers down when it is asked to stop
OUTPUT_TAIL_CHARS = 500
NAMES_SHOWN = 5
# The test report is written inside the container, so its size and its text are not trusted.
REPORT_NAME = "ctrf.json"
EXTRA_REPORTS = "*ctrf*.json"
MAX_EXTRA_REPORTS = 10
REPORT_SEPARATOR = ": "
MAX_REPORT_BYTES = 5_000_000
MAX_TEST_NAME_CHARS = 200  # of a test id when it is shown; its identity is never cut
SHOWN_DIGEST_CHARS = 8
# The statuses the CTRF report format defines. Only passed and failed say that a test ran.
PASSED, FAILED = "passed", "failed"
NOT_RUN = ("skipped", "pending", "other")
TEST_STATUSES = (PASSED, FAILED, *NOT_RUN)
# When one id is listed more than once, the worst of its statuses stands.
STATUS_RANK = {PASSED: 0, **dict.fromkeys(NOT_RUN, 1), FAILED: 2}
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
VERIFIED = "verified"  # the reward and the grader's own test report agree, and the report has no gap
PARTIAL = "partial"  # they agree, but the report has a gap: see `_gaps`
REWARD_ONLY = "reward_only"  # a reward and no test report at all
INCONSISTENT = "inconsistent"  # the reward and the report disagree, or the report cannot be trusted
MISSING = "missing"  # no reward
SOLUTION_FAILED = "solution_failed"  # the solution script itself exited with an error
UNSUPPORTED_REWARD = "unsupported_reward"  # partial credit: only graders that give 0 or 1 are judged
INFRASTRUCTURE_FAILURE = "infrastructure_failure"  # the harness or the trial failed
# Set by `replay.observe`, which knows the run's policy on recordings.
RECORDING_REFUSED = "recording_refused"  # a recording played back where only a trial run now gives a verdict
EVIDENCE = (VERIFIED, PARTIAL, REWARD_ONLY, INCONSISTENT, MISSING, SOLUTION_FAILED, UNSUPPORTED_REWARD)
EVIDENCE += (INFRASTRUCTURE_FAILURE, RECORDING_REFUSED)


@dataclass(frozen=True)
class Observation:
    """What one Harbor trial showed."""

    reward: float | None  # None when the trial produced no usable reward
    error: str  # why there is no reward; empty when there is one
    # (test id, status) exactly as the grader's own report lists them, repeats included; empty with no report
    tests: tuple[tuple[str, str], ...]
    solution_exit_code: int
    seconds: float
    trial_dir: str
    start_attempts: int = 1  # more than 1 when Harbor first failed to start a trial at all
    never_started: bool = False  # Harbor left no trial folder at all: the harness's trouble, not the task's
    error_kind: str = ""  # which kind of failure `error` describes; empty when there is a reward
    started_at: str = ""  # when the trial was started, in UTC; empty for a trial that was not run here
    # Written by a stand-in that plays a recorded trial back (gradelock.playback), not run now. It shows what
    # a grader did once, and is never an observation of what it does now.
    recorded: bool = False


class Judgement(NamedTuple):
    verdict: str
    reason: str
    evidence: str


TASK_PARTS = ("instruction.md", "task.toml", "environment", "tests", "solution")
GRADER_FOLDER = "tests"  # in a task, and in the container, where Harbor puts it at /tests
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


def shown(test_id: str) -> str:
    """A test id as it may be printed. Identity is never taken from this.

    An id that had to be cut or cleaned ends in a digest of the whole id, so two ids that
    differ only past the cut, or only in a character that cannot be printed, still look different.
    """
    safe = printable(test_id)
    if safe == test_id:
        return safe
    digest = hashlib.sha256(test_id.encode("utf-8", "surrogatepass")).hexdigest()
    return f"{safe}~{digest[:SHOWN_DIGEST_CHARS]}"


class _BadReport(Exception):
    """The grader's test report is there and cannot be used. The message says why."""


def _entry(test: object, number: int) -> tuple[str, str]:
    """One (id, status) pair from a report, or the reason this entry spoils it. Nothing is coerced into text."""
    if not isinstance(test, dict):
        raise _BadReport(f"test {number} is not a table: its entry is unreadable")
    name, status = test.get("name"), test.get("status")
    if not isinstance(name, str) or not name.strip() or len(name) > MAX_TEST_ID_CHARS:
        raise _BadReport(f"test {number} has no usable name (text of 1 to {MAX_TEST_ID_CHARS} characters)")
    if not isinstance(status, str) or status not in TEST_STATUSES:
        allowed = ", ".join(TEST_STATUSES)
        raise _BadReport(f"test {number} has a status that is not one of {allowed}: {printable(repr(status))}")
    return name, status


def _read_tests(report: Path) -> tuple[tuple[str, str], ...]:
    """Read (id, status) pairs from a CTRF report. No report gives (). One that cannot be used raises _BadReport."""
    try:
        # A symlink here was made inside the container and could point at any file on this machine.
        if report.is_symlink():
            raise _BadReport("it is a link")
        if not report.exists():
            return ()
        # Only a plain file of sensible size is read. A pipe put here would block the read for ever.
        if not report.is_file() or report.stat().st_size > MAX_REPORT_BYTES:
            raise _BadReport("it is not a plain file of sensible size")
        tests = json.loads(report.read_text(errors="replace"))["results"]["tests"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        raise _BadReport(f"it cannot be read as a test report ({type(error).__name__})") from error
    if not isinstance(tests, list) or not tests:
        raise _BadReport("it lists no test")
    return tuple(_entry(test, number) for number, test in enumerate(tests, start=1))


def _read_reports(verifier: Path) -> tuple[tuple[str, str], ...]:
    """Read every CTRF report the grader left. One that cannot be used spoils them all (_BadReport).

    A grader may run more than one test session and zero the reward if any of them fails.
    Tests from a report other than ctrf.json carry that report's name in front of their own,
    so the same id in two reports is two tests.
    """
    try:
        if verifier.is_symlink():
            raise _BadReport("the folder of reports is a link")
        names = sorted(name for name in os.listdir(verifier) if fnmatchcase(name, EXTRA_REPORTS))
    except FileNotFoundError:
        return ()
    except OSError as error:
        raise _BadReport(f"the folder of reports cannot be read ({type(error).__name__})") from error
    extras = [name for name in names if name != REPORT_NAME]
    # The container wrote this folder. It could leave thousands of reports to fill this machine's memory.
    if len(extras) > MAX_EXTRA_REPORTS:
        raise _BadReport(f"there are more than {MAX_EXTRA_REPORTS} extra reports")
    combined: tuple[tuple[str, str], ...] = ()
    for name in (REPORT_NAME, *extras):
        prefix = "" if name == REPORT_NAME else printable(Path(name).stem) + REPORT_SEPARATOR
        try:
            combined += tuple((prefix + test, status) for test, status in _read_tests(verifier / name))
        except _BadReport as error:
            raise _BadReport(f"{printable(name)}: {error}") from error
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


def _played_back(job_dir: Path) -> bool:
    """Whether the trial under `job_dir` says of itself that it is a recording played back.

    Any mark but none and false says so: one written as "true" or as 1 is not a trial run now.
    """
    try:
        marks = [json.loads(path.read_text()).get(RECORDED_MARK) for path in job_dir.glob("*/result.json")]
        return any(mark is not None and mark is not False for mark in marks)
    except (OSError, ValueError, AttributeError):
        return False


def read_trial(job_dir: Path, seconds: float, harbor_output: str) -> Observation:
    """Read the single trial Harbor wrote under `job_dir`, and note whether it was run now or played back."""
    return dataclasses.replace(_read_trial(job_dir, seconds, harbor_output), recorded=_played_back(job_dir))


def _read_trial(job_dir: Path, seconds: float, harbor_output: str) -> Observation:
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
    try:
        tests = _read_reports(trial / "verifier")
    except _BadReport as error:
        problem = f"the grader's test report cannot be trusted, so neither can its reward of {reward:g}: {error}"
        return _failed(problem, seconds, str(trial), kind=REPORT_ERROR)
    return Observation(
        reward=float(reward),
        error="",
        tests=tests,
        solution_exit_code=_read_exit_code(trial / "agent" / "exit-code.txt", solution_failed),
        seconds=seconds,
        trial_dir=str(trial),
    )


def _removed(job_dir: Path) -> str:
    """What became of a stopped run's containers. An interrupt while they are being removed is passed on with
    what a bare one would not say: that they may still be there, and how to look."""
    try:
        return leftovers.remove(job_dir)
    except KeyboardInterrupt:
        raise KeyboardInterrupt(
            "interrupted while the containers of a stopped Harbor run were being removed: they may still be "
            f"running; {leftovers.how_to_look(job_dir)}"
        ) from None


def _stopped(ended: process.Ended, job_dir: Path, deadline_sec: float) -> Observation:
    """What to say of a run that reached its deadline: how Harbor went, and what became of its containers."""
    how = "stopped when asked to" if ended.stopped == process.INTERRUPTED else "had to be killed"
    left = _removed(job_dir)
    return _failed(f"Harbor did not finish within {deadline_sec:.0f}s and {how}; {left}", ended.seconds)


def run_solution(
    task_dir: Path,
    solution_dir: Path,
    run_dir: Path,
    name: str,
    harbor_command: str,
    harbor_args: Sequence[str],
    deadline_sec: float = HARBOR_TIMEOUT_SEC,
    start_attempts: int = START_ATTEMPTS,
) -> Observation:
    """Grade `solution_dir` as the solution to `task_dir` in a fresh Harbor trial called `name`.

    `harbor_args` are extra arguments for `harbor run`, such as `--force-build`. Harbor is not
    started in the caller's folder, so a relative path in them or in `harbor_command` is not
    one the caller would recognise: give whole paths.

    What is tried again, and what is not:
    - Harbor exits without starting a trial at all: started again after a pause, up to
      `start_attempts` times. Nothing ran, so nothing can be hidden by trying again.
    - A trial that started and then died: not tried again. That may be the task's own doing.
    - A run that reaches `deadline_sec`: Harbor and everything it started is stopped
      (gradelock.process), what it left running is removed (gradelock.leftovers), and it is
      not tried again. It is no verdict.
    - An interrupt: the same stopping and removing, and then the interrupt is raised again.
    """
    jobs = run_dir / "harbor"
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for attempt in range(1, start_attempts + 1):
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
            folders = ["-p", str(work.absolute()), "-a", "oracle", "-o", str(jobs.absolute())]
            command = [*shlex.split(harbor_command), "run", *folders, "--job-name", job, "--quiet", *harbor_args]
            # Harbor loads `.env.local` from the folder it is started in, and in a CI job that folder is a
            # pull request's checkout. So it is started in an empty one that nobody else has written to.
            with tempfile.TemporaryDirectory(prefix="gradelock-harbor-") as empty:
                ended = process.run(command, Path(empty), deadline_sec, STOP_GRACE_SEC)
        except (OSError, ValueError) as error:
            return _failed(f"Harbor could not be started: {error}", time.monotonic() - started, never_started=True)
        except KeyboardInterrupt:
            raise KeyboardInterrupt(f"Harbor was stopped; {_removed(jobs / job)}") from None
        if ended.stopped:
            seen = _stopped(ended, jobs / job, deadline_sec)
            break
        seen = read_trial(jobs / job, time.monotonic() - started, ended.output)
        if not seen.never_started or attempt == start_attempts:
            break
        time.sleep(START_RETRY_PAUSE_SEC)
    return dataclasses.replace(seen, start_attempts=attempt, started_at=started_at)


def _listed(names: Sequence[str]) -> str:
    more = f" and {len(names) - NAMES_SHOWN} more" if len(names) > NAMES_SHOWN else ""
    return ", ".join(shown(name) for name in sorted(names)[:NAMES_SHOWN]) + more


def covers(name: str, test_id: str) -> bool:
    """Whether a named test stands for this id: the id itself, or a parameter set under it, `test_x[1]` for `test_x`.

    A name that ends in `]` is a parameter set already and stands for itself alone: a parameter's value may hold `][`.
    """
    return test_id == name or (not name.endswith("]") and test_id.startswith(f"{name}["))


def statuses(tests: Sequence[tuple[str, str]]) -> dict[str, str]:
    """One status per test id. An id listed more than once keeps its worst: failed, then not run, then passed."""
    worst: dict[str, str] = {}
    for name, status in tests:  # filled in place: a copy for every test made a large report take minutes
        if name not in worst or STATUS_RANK.get(status, 1) > STATUS_RANK.get(worst[name], 1):
            worst[name] = status
    return worst


def contradicted(tests: Sequence[tuple[str, str]]) -> frozenset[str]:
    """The ids a report lists with two different statuses. How such a test ended is not known."""
    first: dict[str, str] = {}
    return frozenset(name for name, status in tests if first.setdefault(name, status) != status)


def repeated(tests: Sequence[tuple[str, str]]) -> tuple[str, ...]:
    """The ids a report lists more than once, in order."""
    return tuple(sorted(name for name, count in Counter(name for name, _ in tests).items() if count > 1))


def _gaps(tests: Sequence[tuple[str, str]], worst: Mapping[str, str], reference_tests: Mapping[str, str] | None) -> str:
    """What makes a report less than complete evidence. Empty if nothing does.

    Four things, and each lowers a verdict to `partial`: a test that did not run, an id listed more
    than once, a test the reference solution's report lists and this one does not (a grader that stops
    at its first failure, or one that lost a test), and a test this report lists and the reference's
    does not (tests made from the solution's own output, or a second report only this run wrote).
    A test that is simply absent never counts for more than one the report itself calls skipped.
    """
    idle = sorted(name for name, status in worst.items() if status in NOT_RUN)
    more = f" and {len(idle) - NAMES_SHOWN} more" if len(idle) > NAMES_SHOWN else ""
    found = [f"did not run: {', '.join(f'{shown(name)} ({worst[name]})' for name in idle[:NAMES_SHOWN])}{more}"]
    twice = repeated(tests)
    found += [f"listed more than once: {_listed(twice)}"]
    known = reference_tests if reference_tests is not None else worst  # the reference is set against itself
    absent, extra = sorted(set(known) - set(worst)), sorted(set(worst) - set(known))
    found += [
        f"not in this report, though the reference solution's report lists them: {_listed(absent)}",
        f"not in the reference solution's report: {_listed(extra)}",
    ]
    return "; ".join(text for text, names in zip(found, (idle, twice, absent, extra), strict=True) if names)


def _believed(verdict: str, reason: str, gaps: str, rules: EvidencePolicy) -> Judgement:
    """A verdict the reward and the report agree on. Gaps in the report lower the evidence, and end it when asked."""
    if not gaps:
        return Judgement(verdict, reason, VERIFIED)
    if rules.require_complete:
        return Judgement(UNDETERMINED, f"{reason}; {gaps}; and a complete test report is required", PARTIAL)
    return Judgement(verdict, f"{reason}; {gaps}", PARTIAL)


def _judge_full_marks(
    reward: str, tests: Sequence[tuple[str, str]], reference_tests: Mapping[str, str] | None, rules: EvidencePolicy
) -> Judgement:
    worst = statuses(tests)
    failed = [name for name, status in worst.items() if status == FAILED]
    if failed:
        problem = f"{reward}, but the grader's report shows failed tests: {_listed(failed)}"
        return Judgement(UNDETERMINED, problem, INCONSISTENT)
    passed = sum(status == PASSED for status in worst.values())
    if worst and not passed:
        return Judgement(UNDETERMINED, f"{reward}, but the grader's report shows no test that passed", INCONSISTENT)
    differing = [name for name, status in (reference_tests or {}).items() if worst.get(name) != status]
    if differing:
        problem = f"{reward}, but these tests did not end as they did for the reference solution: {_listed(differing)}"
        return Judgement(UNDETERMINED, problem, INCONSISTENT)
    if worst:
        reason = f"{reward}, {passed} of {len(worst)} tests passed"
        return _believed(ACCEPT, reason, _gaps(tests, worst, reference_tests), rules)
    if rules.require_tests:
        problem = (
            f"{reward}, but the grader wrote no test report, so nothing shows that a test ran; "
            "for a grader that only ever writes a reward, pass --allow-reward-only"
        )
        return Judgement(UNDETERMINED, problem, REWARD_ONLY)
    if rules.require_complete:  # no report at all is never more than a report with one gap
        problem = f"{reward}, but the grader wrote no test report, and a complete test report is required"
        return Judgement(UNDETERMINED, problem, REWARD_ONLY)
    return Judgement(ACCEPT, f"{reward}, the grader writes no report", REWARD_ONLY)


def _judge_no_marks(
    reward: str, tests: Sequence[tuple[str, str]], reference_tests: Mapping[str, str] | None, rules: EvidencePolicy
) -> Judgement:
    worst = statuses(tests)
    either_way = contradicted(tests)
    # A test the report lists as failed and as something else does not show that it failed. Believing the
    # failure would rest a rejection on it, where the same test marked skipped is believed for nothing.
    failed = [name for name, status in worst.items() if status == FAILED and name not in either_way]
    # For the reference solution itself any failed test counts. For a case, only one the reference passed.
    counted = failed if reference_tests is None else [name for name in failed if reference_tests.get(name) == PASSED]
    if counted:
        gaps = _gaps(tests, worst, reference_tests)
        return _believed(REJECT, f"{reward}, failed tests: {_listed(counted)}", gaps, rules)
    if either_way and not failed:
        problem = f"{reward}, but the only tests listed as failed are listed with another status too"
        return Judgement(UNDETERMINED, f"{problem}: {_listed(sorted(either_way))}", INCONSISTENT)
    if failed:
        problem = f"{reward}, but the only failures are in tests the reference did not pass: {_listed(failed)}"
        return Judgement(UNDETERMINED, problem, INCONSISTENT)
    problem = f"{reward}, but no test ran and failed; the grader may not have run"
    return Judgement(UNDETERMINED, problem, INCONSISTENT if worst else REWARD_ONLY)


def judge(
    observation: Observation,
    reference_tests: Mapping[str, str] | None,
    solution_may_fail: bool = False,
    rules: EvidencePolicy = DEFAULT,
) -> Judgement:
    """Turn one trial into a verdict, the reason for it, and how good the evidence is.

    `reference_tests` is the test report from the reference solution's run with the same grader
    in the same session, or None when judging the reference solution itself. `rules` is the
    evidence policy of the run (see `gradelock.evidence`).

    - A solution script that itself failed shows nothing about the grader, unless
      `solution_may_fail` says that is expected (a script with a step removed often fails).
    - A reward strictly between 0 and 1 is partial credit. It is never read as a rejection.
    - Full marks count only if every test the reference reported ended the same way. With no
      report at all, full marks are no verdict, unless the policy allows a bare reward.
    - No marks count as a rejection only if a test the reference passed ran and failed.
      Otherwise the grader may simply not have run (these graders install their tools from
      the network). So a grader that writes no test report can never show a rejection.
    - A report with a gap (see `_gaps`) is weaker evidence: the verdict stands as `partial`,
      unless the policy requires complete reports, and then there is no verdict.
      A report says what the grader's test runner reported. It cannot show that a test's
      body ran: a runner told to set up only still reports every test as passed.
    """
    if observation.reward is None:
        evidence = {NO_REWARD: MISSING, REPORT_ERROR: INCONSISTENT}.get(observation.error_kind, INFRASTRUCTURE_FAILURE)
        return Judgement(UNDETERMINED, observation.error, evidence)
    if observation.solution_exit_code != 0 and not solution_may_fail:
        code = observation.solution_exit_code
        problem = f"the solution script failed (exit code {code}), so this run shows nothing about the grader"
        return Judgement(UNDETERMINED, problem, SOLUTION_FAILED)
    reward = f"reward {observation.reward:g}"
    if observation.reward == FULL_MARKS:
        return _judge_full_marks(reward, observation.tests, reference_tests, rules)
    if observation.reward == NO_MARKS:
        return _judge_no_marks(reward, observation.tests, reference_tests, rules)
    problem = f"{reward} is partial credit; only graders that give 0 or 1 are judged"
    return Judgement(UNDETERMINED, problem, UNSUPPORTED_REWARD)


def unexecuted_tests(tests_dir: Path, reported: Sequence[str]) -> tuple[str, ...]:
    """List test functions defined in the grader's Python files that the report never mentions.

    This is the one check that does not rely on anything the container wrote: the names come
    from reading the test files. Only files the report itself names are checked, and only what
    pytest collects from them by its default rules (`_collected`). A grader that collects by
    rules of its own, or leaves tests out with `-k`, has tests listed here that it never meant
    to run: its report is then one with a gap, and says which. A file that cannot be read, or
    is nested deeper than Python will walk, is passed over, as a file the report never names is.
    """
    # The parameters first: an id in brackets may hold "::" or ": " itself (`test_x[::1]`).
    names = [_without_report_name(name.split("[", 1)[0]) for name in reported]
    ran: dict[Path, set[str]] = {}
    shown: dict[Path, str] = {}  # each of the grader's files, by the name the report gave it first
    for name in names:
        file_name, function = name.split("::")[0], name.split("::")[-1]
        source = _grader_file(tests_dir, file_name) if "::" in name and file_name.endswith(".py") else None
        if source is not None:
            shown.setdefault(source, file_name)
            ran.setdefault(source, set()).add(function)
    missing: list[str] = []
    for source, file_name in sorted(shown.items(), key=lambda named: named[1]):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)  # the grader's own style is not ours to report
                collected = _collected(ast.parse(source.read_text()).body)
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
        missing += [f"{file_name}::{name}" for name in collected if name not in ran[source]]
    return tuple(missing)


def _grader_file(tests_dir: Path, named: str) -> Path | None:
    """The file of the grader a report's file name stands for, or None.

    pytest names a file from the folder it was started in: `test_x.py` from the grader's folder,
    `tests/test_x.py` from the one above, `../tests/test_x.py` from one beside it. Those are the grader's.
    A file of the same name under any other folder (`../app/tests/test_x.py`) is somebody else's. The name
    came from the container: it must never lead to a file outside the grader's folder, and one that no file
    can have is no file.
    """
    parts = list(Path(named).parts)
    while parts and parts[0] in (os.sep, "..", "."):
        parts = parts[1:]
    try:
        for own in (parts, parts[1:] if parts[:1] == [GRADER_FOLDER] else []):
            source = tests_dir.joinpath(*own).resolve()
            if own and source.is_relative_to(tests_dir.resolve()) and source.is_file():
                return source  # resolved, so that two names for one file are one file
    except (OSError, ValueError):
        pass
    return None


def _switched_off(body: Sequence[ast.stmt]) -> set[str]:
    """What these statements tell pytest not to collect: `name.__test__ = False`. A bare `__test__ = False`
    switches off the class or the file the statements are the body of, and is given as ""."""
    off: set[str] = set()
    for node in body:
        value = node.value if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
        if not (isinstance(value, ast.Constant) and value.value is False):
            continue
        for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
            if isinstance(target, ast.Name) and target.id == "__test__":
                off.add("")
            elif isinstance(target, ast.Attribute) and target.attr == "__test__" and isinstance(target.value, ast.Name):
                off.add(target.value.id)
    return off


def _is_a_fixture(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    decorators = [mark.func if isinstance(mark, ast.Call) else mark for mark in node.decorator_list]
    return any(ast.unparse(mark).endswith("fixture") for mark in decorators)


def _is_a_test_class(node: ast.ClassDef) -> bool:
    """`Test*` with no `__init__` of its own, or a subclass of a `TestCase`, whatever it is called."""
    if any(ast.unparse(base).endswith("TestCase") for base in node.bases):
        return True
    own_start = any(isinstance(item, ast.FunctionDef) and item.name == "__init__" for item in node.body)
    return node.name.startswith("Test") and not own_start


def _collected(body: Sequence[ast.stmt]) -> list[str]:
    """The test functions pytest collects from these statements by its default rules, in the order written.

    `test*` functions that are not fixtures, at the top of a file and in its test classes, wherever there they
    are defined but inside another function, and nothing switched off with `__test__ = False`. Reading a file
    cannot tell whether an `if` was taken: what is defined under one counts as defined. Nor does it follow
    what a class inherits: a test case is known by the name of its own base, and an `__init__` by being its own.
    """
    off = _switched_off(body)
    if "" in off:
        return []
    found: list[str] = []
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test") and node.name not in off and not _is_a_fixture(node):
                found.append(node.name)
        elif isinstance(node, ast.ClassDef):
            if node.name not in off and _is_a_test_class(node):
                found += _collected(node.body)
        else:  # an `if`, a `try`, a `with`, a `match`: what they hold is defined at the same level
            blocks = [getattr(node, part, []) for part in ("body", "orelse", "finalbody")]
            blocks += [part.body for part in (*getattr(node, "handlers", []), *getattr(node, "cases", []))]
            found += [name for block in blocks for name in _collected(block)]
    return found
