"""Replay cases against a grader and decide what each result means.

A case claims a solution is valid or invalid. The grader should accept the first kind and
reject the second. Replaying a case gives one of these outcomes:

    correct_accept, correct_reject   the grader agrees with the claim
    false_accept, false_reject       the grader disagrees with the claim
    flaky                            repeated runs disagreed with each other
    inconclusive                     runs finished, but without the evidence needed for a verdict, or the
                                     verdict was not shown by the tests the case names
    infra_failure                    no run produced a reward at all
    stale                            the task, or the case itself, changed since the case was reviewed; not run
    unsupported                      this machine cannot run the task; not run
    skipped                          the limit on runs or on time was used up first, or the run was interrupted

A change in reward is never a failure by itself. What fails is a reviewed case whose
confirmed outcome is wrong and is not already recorded as a known defect.
"""

from __future__ import annotations

import dataclasses
import functools
import io
import subprocess
import tarfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from gradelock import context, evidence, expectation, harbor, meta
from gradelock.cases import RETIRED, VALID, Case, file_digest, tree_digest
from gradelock.evidence import DEFAULT, EvidencePolicy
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
SKIPPED = "skipped"
CORRECT = (CORRECT_ACCEPT, CORRECT_REJECT)
WRONG = (FALSE_ACCEPT, FALSE_REJECT)

# What an outcome means for the person running the check. FLAKY and UNDETERMINED are statuses too.
PASS = "pass"
FIXED = "fixed"  # a known defect no longer shows: confirm it with `gradelock cases resolve` to lock the fix in
KNOWN = "known"  # a known defect still shows
FAIL = "FAIL"  # a trusted case is graded wrongly, confirmed by repeat runs
SUSPECT = "suspect"  # the same, but nobody has reviewed the case yet

# The version of the rules that turn trials into outcomes. It goes up whenever the same trials could be given a
# different outcome, so that two records judged by different rules are never compared as if nothing else differed.
# 1: Gradelock 0.1.0. 2: strict test reports, the `partial` evidence class, and expectations.
# 3: full marks with no test report are no verdict unless a bare reward is allowed; a test missing from a report,
#    or new in it, is a gap; a recording played back is counted by the run's policy, never once per playback.
# 4: a named test's parameter sets are checked together for contradictions, and required_pass and required_run
#    need every one the reference ran; a name ending in `]` stands for itself alone.
VERDICT_ENGINE = 4

EXIT_OK = 0
EXIT_REGRESSION = 1
EXIT_UNDETERMINED = 2

OPPOSITE = {ACCEPT: REJECT, REJECT: ACCEPT}
REFERENCE = "(reference)"
CONTROL = "control"  # the review state shown for a task's own reference solution
RUNS_NEEDED_FOR_A_SURPRISE = 2
NOT_A_TRIAL = (
    "a recording played back, not a trial run now: it shows what a grader did once, not what it does now. "
    "To demonstrate with recordings, say so with --simulation"
)
OUT_OF_RUNS = "the limit on runs (--max-runs) or on time (--max-seconds) was used up before this could be run"
AGAINST_THE_TASK = "judge it against the task as it is now, then run `gradelock cases review` with --taskset"

# Grades the solution in the given folder in a fresh trial with the given name.
RunFunction = Callable[[Path, str], Observation]


class BudgetExhausted(Exception):
    """Raised by a RunFunction when the limit on Harbor runs, or on time, for this invocation is used up."""


@dataclass(frozen=True)
class Run:
    verdict: str
    reason: str
    observation: Observation
    evidence: str = ""  # how good the evidence behind the verdict is; see harbor.judge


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
    enforced: bool = False  # a trusted case with no exemption: a wrong verdict on it fails the run
    # The trials run now that agree with the verdict the result rests on. A recording played back is never
    # one, in a simulation either. 0 when there is no verdict.
    independent: int = 0
    confirmed: bool = False  # whether that is as many as the verdict needed: 1 if it was anticipated, 2 if not
    target_evidence: str = ""  # what the runs are evidence of, apart from the verdict; see `expectation`
    review: Mapping[str, object] = field(default_factory=dict)  # who reviewed it, when, and what that is worth now
    # How the run settings the case has on record stand against the task's now: same, changed, unrecorded or
    # unknown. Empty for the reference solution, which is no case. See `context`.
    context: str = ""
    context_changes: tuple[str, ...] = ()


def provenance(case: Case) -> dict[str, object]:
    """Who stands behind a case's claim, and whether the review still covers what is on disk."""
    return {
        "state": case.review_state,
        "status": case.review_status,
        "reviewed_by": case.reviewed_by,
        "reviewed_at": case.reviewed_at,
        "notes": case.review_notes,
        "reviewed_sha256": case.reviewed_sha256,
        "content_sha256": case.content_sha256,
        "schema_version": case.schema_version,
    }


def distribution(runs: Sequence[Run]) -> dict[str, int]:
    """How the runs of one solution came out. Infrastructure failures are counted among the undetermined."""
    return {
        "runs": len(runs),
        "accepted": sum(run.verdict == ACCEPT for run in runs),
        "rejected": sum(run.verdict == REJECT for run in runs),
        "undetermined": sum(run.verdict == UNDETERMINED for run in runs),
        "infrastructure_failures": sum(infrastructure_failed(run) for run in runs),
        # Recordings played back, not trials run now.
        "recorded": sum(run.observation.recorded for run in runs),
        "fresh": sum(not run.observation.recorded for run in runs),
    }


def infrastructure_failed(run: Run) -> bool:
    """Whether the harness or the trial failed in a trial run now. A recording of a failure is not a failure now."""
    return run.evidence == harbor.INFRASTRUCTURE_FAILURE and not run.observation.recorded


def _as_a_recording(judged: harbor.Judgement, rules: EvidencePolicy) -> harbor.Judgement:
    """What a verdict read from a recording is worth: nothing, outside a simulation. No verdict stays no verdict."""
    if judged.verdict == UNDETERMINED or rules.recordings == evidence.SIMULATED:
        return judged
    return harbor.Judgement(UNDETERMINED, NOT_A_TRIAL, harbor.RECORDING_REFUSED)


def observe(
    run: RunFunction,
    solution_dir: Path,
    label: str,
    anticipated: str,
    reference_tests: dict[str, str] | None,
    confirm: int,
    solution_may_fail: bool = False,
    repeat: int = 1,
    rules: EvidencePolicy = DEFAULT,
) -> tuple[Run, ...]:
    """Run `repeat` times. If any of those was not the anticipated verdict, run `confirm` more times.

    Every run is meant to be a fresh trial. One that a stand-in for Harbor played back from a recording is
    counted as `rules` says. Runs stop early, with what there is, once the limit on runs is used up.
    """

    def once(index: int) -> Run:
        observation = run(solution_dir, f"{label}-{index}")
        judged = harbor.judge(observation, reference_tests, solution_may_fail, rules)
        if observation.recorded:
            judged = _as_a_recording(judged, rules)
        return Run(verdict=judged.verdict, reason=judged.reason, observation=observation, evidence=judged.evidence)

    runs: tuple[Run, ...] = ()
    try:
        for index in range(1, repeat + 1):
            runs = (*runs, once(index))
        if any(seen.verdict != anticipated for seen in runs):
            for index in range(repeat + 1, repeat + confirm + 1):
                runs = (*runs, once(index))
    except BudgetExhausted:
        pass
    return runs


def _runs_needed(verdict: str, anticipated: str, repeat: int) -> int:
    """How many runs must agree: every run asked for, and never fewer than two for a surprise."""
    return max(repeat, 1 if verdict == anticipated else RUNS_NEEDED_FOR_A_SURPRISE)


def settle(runs: Sequence[Run], anticipated: str, repeat: int = 1) -> str:
    """Reduce repeated runs to one verdict: accept, reject, flaky or undetermined."""
    determined = [run.verdict for run in runs if run.verdict != UNDETERMINED]
    if len(set(determined)) > 1:
        return FLAKY
    if not determined or len(determined) < _runs_needed(determined[0], anticipated, repeat):
        return UNDETERMINED
    return determined[0]


def _independent(runs: Sequence[Run], settled: str) -> int:
    """How many trials run now agree with the settled verdict. A recording played back is never one of them."""
    if settled not in (ACCEPT, REJECT):
        return 0
    return sum(run.verdict == settled and not run.observation.recorded for run in runs)


def _outcome(claim: str, settled: str, runs: Sequence[Run]) -> str:
    if not runs:
        return SKIPPED
    if settled == FLAKY:
        return FLAKY
    if settled == UNDETERMINED:
        return INFRA_FAILURE if all(run.observation.reward is None for run in runs) else INCONCLUSIVE
    if settled == ACCEPT:
        return CORRECT_ACCEPT if claim == VALID else FALSE_ACCEPT
    return FALSE_REJECT if claim == VALID else CORRECT_REJECT


def _status(outcome: str, exemption: str, enforce: bool) -> str:
    if outcome in CORRECT:
        return FIXED if exemption else PASS
    if outcome in WRONG:
        if exemption:
            return KNOWN
        return FAIL if enforce else SUSPECT
    return FLAKY if outcome == FLAKY else UNDETERMINED


def _reasons(runs: Sequence[Run], settled: str, anticipated: str, repeat: int) -> str:
    reasons = list(dict.fromkeys(run.reason for run in runs)) or [OUT_OF_RUNS]
    determined = [run.verdict for run in runs if run.verdict != UNDETERMINED]
    if settled == FLAKY:
        reasons = [f"runs disagreed ({', '.join(run.verdict for run in runs)})", *reasons]
    elif settled == UNDETERMINED and determined:
        needed = _runs_needed(determined[0], anticipated, repeat)
        reasons = [f"{len(determined)} of the {needed} runs needed gave a verdict ({determined[0]})", *reasons]
    return "; ".join(reasons)


def _judged(
    case_id: str, claim: str, exemption: str, enforce: bool, runs: tuple[Run, ...], anticipated: str, repeat: int = 1
) -> CaseResult:
    settled = settle(runs, anticipated, repeat)
    outcome = _outcome(claim, settled, runs)
    independent = _independent(runs, settled)
    return CaseResult(
        case_id=case_id,
        claim=claim,
        expected=ACCEPT if claim == VALID else REJECT,
        outcome=outcome,
        status=_status(outcome, exemption, enforce),
        reason=_reasons(runs, settled, anticipated, repeat),
        known_defect=exemption,
        review_status="",
        runs=runs,
        independent=independent,
        confirmed=independent >= _runs_needed(settled, anticipated, repeat),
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
        review=provenance(case),
    )


def _stale_reason(case: Case, instruction_sha256: str, environment_sha256: str) -> str:
    if case.review_problem:
        return f"{case.review_problem}; review it again with `gradelock cases review`"
    if instruction_sha256 != case.instruction_sha256:
        changed = "the task's instruction has changed since this case was reviewed, so its claim may no longer hold"
        return f"{changed}; {AGAINST_THE_TASK}"
    if environment_sha256 != case.environment_sha256:
        changed = "the task's environment has changed since this case was written, so its solution may no longer run"
        return f"{changed}; {AGAINST_THE_TASK}"
    return ""


def judge_reference(
    task_dir: Path,
    run: RunFunction,
    confirm: int,
    repeat: int = 1,
    rules: EvidencePolicy = DEFAULT,
) -> CaseResult:
    """Grade the task's own solution. It is the control: if it is not accepted, nothing else can be judged."""
    label = f"{task_dir.name}--reference"
    observed = observe(run, task_dir / "solution", label, ACCEPT, None, confirm, False, repeat, rules)
    runs = tuple(_with_unreported_tests(seen, task_dir / "tests", rules) for seen in observed)
    return dataclasses.replace(
        _judged(f"{task_dir.name}/{REFERENCE}", VALID, "", True, runs, ACCEPT, repeat),
        review_status=CONTROL,
        review={"state": CONTROL},
    )


def _with_unreported_tests(seen: Run, tests_dir: Path, rules: EvidencePolicy) -> Run:
    """A test the grader defines and the reference solution's report never lists is a gap, as a skipped one is.

    Every case's report is set against the reference solution's. There is nothing to set that one against but
    the grader's own files. A test left out of it must not count for more than one it calls skipped.
    """
    missing = harbor.unexecuted_tests(tests_dir, [name for name, _ in seen.observation.tests])
    if not missing or seen.evidence not in (harbor.VERIFIED, harbor.PARTIAL):
        return seen
    gap = f"these test functions are in the grader and not in the report: {', '.join(missing)}"
    if rules.require_complete:
        reason = f"{seen.reason}; {gap}; and a complete test report is required"
        return dataclasses.replace(seen, verdict=harbor.UNDETERMINED, reason=reason, evidence=harbor.PARTIAL)
    return dataclasses.replace(seen, reason=f"{seen.reason}; {gap}", evidence=harbor.PARTIAL)


def _defect_history(case: Case, exemption: str) -> str:
    """What to say first when a case with a recorded defect, no longer excused, is graded wrongly."""
    if not case.known_defect or exemption:
        return ""
    if case.resolved_by:
        return f"this defect was recorded as fixed by {case.resolved_by} on {case.resolved_at}, and it is back; "
    return f"its known-defect record expired on {case.known_defect_expires}; "


def _judge_case(
    case: Case,
    run: RunFunction,
    reference_tests: dict[str, str],
    confirm: int,
    enforce_all: bool,
    repeat: int,
    today: date,
    rules: EvidencePolicy,
) -> CaseResult:
    expected = ACCEPT if case.validity == VALID else REJECT
    exemption = "" if enforce_all else case.exemption(today)
    anticipated = OPPOSITE[expected] if exemption else expected
    label = case.id.replace("/", "--")
    runs = observe(run, case.path, label, anticipated, reference_tests, confirm, False, repeat, rules)
    result = _judged(case.id, case.validity, exemption, enforce_all or case.trusted, runs, anticipated, repeat)
    history = _defect_history(case, exemption) if result.outcome in WRONG and not enforce_all else ""
    target, told = expectation.assess(case.expectation, expected, runs, reference_tests)
    # The grader agreed with the claim, but not through the tests the case names. That is no evidence that it
    # checks what the case is about, and it is not a wrong verdict either.
    if case.expectation and result.outcome in CORRECT and target != expectation.REQUIREMENT_VERIFIED:
        result = dataclasses.replace(result, outcome=INCONCLUSIVE, status=UNDETERMINED, independent=0, confirmed=False)
    return dataclasses.replace(
        result,
        reason="; ".join(part for part in (told, history + result.reason) if part),
        known_defect=case.known_defect,
        review_status=case.review_status,
        enforced=case.enforced(today) and bool(runs),
        review=provenance(case),
        target_evidence=target,
    )


def _with_context(
    results: Iterable[CaseResult], cases: Sequence[Case], settings: Mapping[str, str] | None
) -> tuple[CaseResult, ...]:
    """Each case's result with how its recorded run settings stand against the task's now."""
    on_record = {case.id: case.context for case in cases}

    def one(result: CaseResult) -> CaseResult:
        if result.case_id not in on_record:  # the reference solution, which is no case
            return result
        state, changes = context.state(on_record[result.case_id], settings)
        return dataclasses.replace(result, context=state, context_changes=changes)

    return tuple(one(result) for result in results)


def _control_problem(reference: CaseResult) -> tuple[str, str] | None:
    """Why no case can be judged behind this run of the reference solution: an outcome and a reason, or None."""
    if not reference.runs:  # another task used up the runs: the control never started, and was not refused
        return SKIPPED, OUT_OF_RUNS
    if reference.outcome != CORRECT_ACCEPT:
        return INCONCLUSIVE, (
            "the reference solution was not accepted by this grader in this session, so no case can be judged"
        )
    accepted = [run_ for run_ in reference.runs if run_.verdict == ACCEPT]
    if len({run_.observation.tests for run_ in accepted}) > 1:
        return INCONCLUSIVE, (
            "the reference solution's test report differed between its own runs, so no case can be judged"
        )
    return None


def replay_task(
    task_dir: Path,
    cases: Sequence[Case],
    run: RunFunction,
    confirm: int,
    enforce_all: bool = False,
    repeat: int = 1,
    today: date | None = None,
    rules: EvidencePolicy = DEFAULT,
) -> tuple[CaseResult, ...]:
    """Judge every case for one task against the grader in `task_dir`.

    The reference solution is graded first and its result comes first. Retired cases are left
    out, and stale cases are reported without being run. A case is stale when the task's
    instruction or environment changed, or when the case itself changed after its review.

    `enforce_all` asks a stricter question: does this grader get every case right? Each case
    is then judged as if it were reviewed and had no known defect. Use it on a proposed fix.
    It does not make an unreviewed case count as reviewed anywhere else.

    `rules` is the run's evidence policy: what a trial must show before its verdict is believed.
    """
    today = today or date.today()
    active = [case for case in cases if case.review_status != RETIRED]
    placed = functools.partial(_with_context, cases=active, settings=context.settings(task_dir))
    instruction = task_dir / "instruction.md"
    instruction_sha256 = file_digest(instruction) if instruction.is_file() else ""
    environment_sha256 = tree_digest(task_dir / "environment")
    stale = {case.id: _stale_reason(case, instruction_sha256, environment_sha256) for case in active}
    if all(stale.values()):
        return placed(not_run(case, STALE, stale[case.id]) for case in active)
    reference = judge_reference(task_dir, run, confirm, repeat, rules)
    blocked = _control_problem(reference)
    if blocked:
        outcome, why = blocked
        unjudged = (not_run(case, STALE if stale[case.id] else outcome, stale[case.id] or why) for case in active)
        return placed((reference, *unjudged))
    accepted = next(run_ for run_ in reference.runs if run_.verdict == ACCEPT)
    # One status per id, by the same rule every report is read with: an id listed twice keeps its worst.
    reference_tests = harbor.statuses(accepted.observation.tests)
    judged = (
        not_run(case, STALE, stale[case.id])
        if stale[case.id]
        else _judge_case(case, run, reference_tests, confirm, enforce_all, repeat, today, rules)
        for case in active
    )
    return placed((reference, *judged))


def exit_code(results: Sequence[CaseResult]) -> int:
    """0: nothing wrong. 1: a confirmed wrong verdict. 2: something could not be determined."""
    statuses = {result.status for result in results}
    if FAIL in statuses:
        return EXIT_REGRESSION
    if statuses & {FLAKY, UNDETERMINED}:
        return EXIT_UNDETERMINED
    return EXIT_OK


def task_places(task: str) -> tuple[str, str]:
    """Where a task's folder is looked for in a task set, in this order: under `tasks/`, then at the top.

    `gradelock gate` reads this too. What it watches must be what a replay runs, by one rule and not by two.
    """
    return f"tasks/{task}", task


def task_at(taskset: Path, task: str, ref: str | None, dest: Path) -> Path | None:
    """Find a task's folder: in the working tree, or extracted from the git revision `ref` into `dest`."""
    for relative in task_places(task):
        if ref is None:
            if (taskset / relative / "task.toml").is_file():
                return taskset / relative
            continue
        # "--" ends git's options, so a task name can never be read as one.
        archive = subprocess.run(
            [*meta.GIT, "-C", str(taskset), "archive", "--format=tar", ref, "--", relative], capture_output=True
        )
        if archive.returncode == 0:
            with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
                tar.extractall(dest, filter="data")  # raises tarfile.TarError on an unsafe member
            return dest / relative
    return None
