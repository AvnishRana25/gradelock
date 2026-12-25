"""Replay cases against a grader and decide what each result means.

A case claims a solution is valid or invalid. The grader should accept the first kind and
reject the second. Replaying a case gives one of these outcomes:

    correct_accept, correct_reject   the grader agrees with the claim
    false_accept, false_reject       the grader disagrees with the claim
    flaky                            repeated runs disagreed with each other
    inconclusive                     runs finished, but without the evidence needed for a verdict
    infra_failure                    no run produced a reward at all
    stale                            the task changed since the case was written; not run
    unsupported                      this machine cannot run the task; not run

A change in reward is never a failure by itself. What fails is a reviewed case whose
confirmed outcome is wrong and is not already recorded as a known defect.
"""

from __future__ import annotations

import dataclasses
import io
import subprocess
import tarfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from gradelock import harbor
from gradelock.cases import RETIRED, REVIEWED, VALID, Case, file_digest, tree_digest
from gradelock.harbor import ACCEPT, REJECT, UNDETERMINED, Observation

CORRECT_ACCEPT = "correct_accept"
CORRECT_REJECT = "correct_reject"
FALSE_ACCEPT = "false_accept"
FALSE_REJECT = "false_reject"
FLAKY = "flaky"
INCONCLUSIVE = "inconclusive"
INFRA_FAILURE = "infra_failure"
STALE = "stale"
UNSUPPORTED = "unsupported"

# What an outcome means for the person running the check. FLAKY and UNDETERMINED are statuses too.
PASS = "pass"
FIXED = "fixed"  # a known defect no longer shows: remove its known_defect line to lock the fix in
KNOWN = "known"  # a known defect still shows
FAIL = "FAIL"  # a reviewed case is graded wrongly, confirmed by repeat runs
SUSPECT = "suspect"  # the same, but nobody has reviewed the case yet

EXIT_OK = 0
EXIT_REGRESSION = 1
EXIT_UNDETERMINED = 2

OPPOSITE = {ACCEPT: REJECT, REJECT: ACCEPT}
REFERENCE = "(reference)"
TABLE_ROW = "{:<13} {:<52} {:<8} {:<8} {:<15} {:>4} {:>7}"

# Grades the solution in the given folder in a fresh trial with the given name.
RunFunction = Callable[[Path, str], Observation]


@dataclass(frozen=True)
class Run:
    verdict: str
    reason: str
    observation: Observation


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    claim: str
    expected: str
    outcome: str
    status: str
    reason: str
    known_defect: str
    review_status: str
    runs: tuple[Run, ...]


def observe(
    run: RunFunction,
    solution_dir: Path,
    label: str,
    anticipated: str,
    reference_tests: dict[str, str] | None,
    confirm: int,
    solution_may_fail: bool = False,
) -> tuple[Run, ...]:
    """Run once. Anything other than the anticipated verdict is run `confirm` more times, each in a fresh trial."""

    def once(index: int) -> Run:
        observation = run(solution_dir, f"{label}-{index}")
        verdict, reason = harbor.judge(observation, reference_tests, solution_may_fail)
        return Run(verdict=verdict, reason=reason, observation=observation)

    first = once(1)
    if first.verdict == anticipated:
        return (first,)
    return (first, *(once(index) for index in range(2, confirm + 2)))


def settle(runs: Sequence[Run], anticipated: str) -> str:
    """Reduce repeated runs to one verdict: accept, reject, flaky or undetermined."""
    determined = [run.verdict for run in runs if run.verdict != UNDETERMINED]
    if len(set(determined)) > 1:
        return FLAKY
    if not determined:
        return UNDETERMINED
    if determined[0] != anticipated and len(determined) < 2:
        return UNDETERMINED  # a surprise has to be seen twice before it is believed
    return determined[0]


def _outcome(claim: str, settled: str, runs: Sequence[Run]) -> str:
    if settled == FLAKY:
        return FLAKY
    if settled == UNDETERMINED:
        return INFRA_FAILURE if all(run.observation.reward is None for run in runs) else INCONCLUSIVE
    if settled == ACCEPT:
        return CORRECT_ACCEPT if claim == VALID else FALSE_ACCEPT
    return FALSE_REJECT if claim == VALID else CORRECT_REJECT


def _status(outcome: str, known_defect: str, review_status: str) -> str:
    if outcome in (CORRECT_ACCEPT, CORRECT_REJECT):
        return FIXED if known_defect else PASS
    if outcome in (FALSE_ACCEPT, FALSE_REJECT):
        if known_defect:
            return KNOWN
        return FAIL if review_status == REVIEWED else SUSPECT
    return FLAKY if outcome == FLAKY else UNDETERMINED


def _judged(
    case_id: str, claim: str, known_defect: str, review_status: str, runs: tuple[Run, ...], anticipated: str
) -> CaseResult:
    settled = settle(runs, anticipated)
    outcome = _outcome(claim, settled, runs)
    reasons = list(dict.fromkeys(run.reason for run in runs))
    if settled == FLAKY:
        reasons = [f"runs disagreed ({', '.join(run.verdict for run in runs)})", *reasons]
    return CaseResult(
        case_id=case_id,
        claim=claim,
        expected=ACCEPT if claim == VALID else REJECT,
        outcome=outcome,
        status=_status(outcome, known_defect, review_status),
        reason="; ".join(reasons),
        known_defect=known_defect,
        review_status=review_status,
        runs=runs,
    )


def not_run(case: Case, outcome: str, reason: str) -> CaseResult:
    """The result for a case that was not run, and why."""
    return CaseResult(
        case_id=case.id,
        claim=case.validity,
        expected=ACCEPT if case.validity == VALID else REJECT,
        outcome=outcome,
        status=UNDETERMINED,
        reason=reason,
        known_defect=case.known_defect,
        review_status=case.review_status,
        runs=(),
    )


def _stale_reason(case: Case, instruction_sha256: str, environment_sha256: str) -> str:
    if instruction_sha256 != case.instruction_sha256:
        return "the task's instruction has changed since this case was reviewed, so its claim may no longer hold"
    if environment_sha256 != case.environment_sha256:
        return "the task's environment has changed since this case was written, so its solution may no longer run"
    return ""


def judge_reference(task_dir: Path, run: RunFunction, confirm: int) -> CaseResult:
    """Grade the task's own solution. It is the control: if it is not accepted, nothing else can be judged."""
    runs = observe(run, task_dir / "solution", f"{task_dir.name}--reference", ACCEPT, None, confirm)
    result = _judged(f"{task_dir.name}/{REFERENCE}", VALID, "", REVIEWED, runs, ACCEPT)
    reported = [name for run_ in runs for name, _ in run_.observation.tests]
    never_ran = harbor.unexecuted_tests(task_dir / "tests", reported)
    if not never_ran:
        return result
    note = f"note: these test functions exist in the grader but never ran: {', '.join(never_ran)}"
    return dataclasses.replace(result, reason=f"{result.reason}; {note}")


def _judge_case(
    case: Case, run: RunFunction, reference_tests: dict[str, str], confirm: int, enforce_all: bool
) -> CaseResult:
    expected = ACCEPT if case.validity == VALID else REJECT
    known_defect = "" if enforce_all else case.known_defect
    review_status = REVIEWED if enforce_all else case.review_status
    anticipated = OPPOSITE[expected] if known_defect else expected
    runs = observe(run, case.path, case.id.replace("/", "--"), anticipated, reference_tests, confirm)
    result = _judged(case.id, case.validity, known_defect, review_status, runs, anticipated)
    return dataclasses.replace(result, known_defect=case.known_defect, review_status=case.review_status)


def replay_task(
    task_dir: Path, cases: Sequence[Case], run: RunFunction, confirm: int, enforce_all: bool = False
) -> tuple[CaseResult, ...]:
    """Judge every case for one task against the grader in `task_dir`.

    The reference solution is graded first and its result comes first. Retired cases are left
    out, and stale cases are reported without being run.

    `enforce_all` asks a stricter question: does this grader get every case right? Each case
    is then judged as if it were reviewed and had no known defect. Use it on a proposed fix.
    """
    active = [case for case in cases if case.review_status != RETIRED]
    instruction = task_dir / "instruction.md"
    instruction_sha256 = file_digest(instruction) if instruction.is_file() else ""
    environment_sha256 = tree_digest(task_dir / "environment")
    stale = {case.id: _stale_reason(case, instruction_sha256, environment_sha256) for case in active}
    if all(stale.values()):
        return tuple(not_run(case, STALE, stale[case.id]) for case in active)
    reference = judge_reference(task_dir, run, confirm)
    accepted = [run_ for run_ in reference.runs if run_.verdict == ACCEPT]
    if reference.outcome != CORRECT_ACCEPT:
        blocked = "the reference solution was not accepted by this grader in this session, so no case can be judged"
        return (
            reference,
            *(not_run(case, STALE if stale[case.id] else INCONCLUSIVE, stale[case.id] or blocked) for case in active),
        )
    if len({run_.observation.tests for run_ in accepted}) > 1:
        unsteady = "the reference solution's test report differed between its own runs, so no case can be judged"
        return (
            reference,
            *(not_run(case, STALE if stale[case.id] else INCONCLUSIVE, stale[case.id] or unsteady) for case in active),
        )
    reference_tests = dict(accepted[0].observation.tests)
    judged = (
        not_run(case, STALE, stale[case.id])
        if stale[case.id]
        else _judge_case(case, run, reference_tests, confirm, enforce_all)
        for case in active
    )
    return (reference, *judged)


def exit_code(results: Sequence[CaseResult]) -> int:
    """0: nothing wrong. 1: a confirmed wrong verdict. 2: something could not be determined."""
    statuses = {result.status for result in results}
    if FAIL in statuses:
        return EXIT_REGRESSION
    if statuses & {FLAKY, UNDETERMINED}:
        return EXIT_UNDETERMINED
    return EXIT_OK


def render(results: Sequence[CaseResult]) -> str:
    """A table of results, then the reason for every row that is not a plain pass."""
    rows = [TABLE_ROW.format("status", "case", "claim", "expected", "outcome", "runs", "time")]
    rows += [
        TABLE_ROW.format(
            result.status,
            result.case_id,
            result.claim,
            result.expected,
            result.outcome,
            len(result.runs),
            f"{sum(run.observation.seconds for run in result.runs):.0f}s",
        )
        for result in results
    ]
    notes = [
        f"  {result.case_id}: {result.reason}" + (f" [{result.known_defect}]" if result.known_defect else "")
        for result in results
        if result.status != PASS or "note:" in result.reason
    ]
    counts = {
        status: sum(result.status == status for result in results)
        for status in dict.fromkeys(r.status for r in results)
    }
    summary = ", ".join(f"{count} {status}" for status, count in counts.items()) or "no cases"
    return "\n".join([*rows, *(["", "details:", *notes] if notes else []), "", f"summary: {summary}"])


def task_at(taskset: Path, task: str, ref: str | None, dest: Path) -> Path | None:
    """Find a task's folder: in the working tree, or extracted from the git revision `ref` into `dest`."""
    for relative in (f"tasks/{task}", task):
        if ref is None:
            if (taskset / relative / "task.toml").is_file():
                return taskset / relative
            continue
        # "--" ends git's options, so a task name can never be read as one.
        archive = subprocess.run(
            ["git", "-C", str(taskset), "archive", "--format=tar", ref, "--", relative], capture_output=True
        )
        if archive.returncode == 0:
            with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
                tar.extractall(dest, filter="data")  # raises tarfile.TarError on an unsafe member
            return dest / relative
    return None
