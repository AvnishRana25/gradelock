"""What a run protected, and whether that is enough to call a check a pass.

A replay can finish without one wrong verdict and still protect nothing: every case
retired, proposed, stale or excused as a known defect. These functions count what was
enforced and compare it with what the caller requires. They read cases and results and
decide; they run nothing and change nothing.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from gradelock import context, expectation, records, replay
from gradelock.cases import CURRENT, INVALID, PROPOSED, RETIRED, REVIEWED, SYNTHETIC, VALID, Case

LOCK_SCHEMA_VERSION = 1
NAMES_SHOWN = 8
UPDATE_HINT = (
    "if that is intended, write a new baseline with `gradelock cases lock` in a change someone reviews; "
    "a baseline taken from the base branch goes on saying this until that change is merged"
)

Inventory = Mapping[str, Mapping[str, object]]
CONTEXT_KEY = "context_sha256"
EXCUSE_KEY = "excused_until"


class PolicyError(Exception):
    """A baseline file cannot be read, or is not one this version understands."""


@dataclass(frozen=True)
class Policy:
    """What a run must show before it may exit 0. Every field left at its default asks for nothing."""

    ci: bool = False  # strict: something must be enforced, and a known defect seen fixed must be resolved
    min_enforced: int = 0
    min_reviewed: int = 0  # cases with a current review by a person; synthetic cases do not count
    require_reviewed: bool = False  # every case that is not retired must have one
    require_tasks: tuple[str, ...] = ()  # each must have an enforced case
    require_both_claims: bool = False  # each task must have an enforced valid case and an enforced invalid one
    baseline: Inventory | None = None  # the trusted inventory to compare the cases with
    # every enforced case must be graded correctly through the tests it names
    require_target_evidence: bool = False
    require_context: bool = False  # every enforced case ran under the run settings it has on record
    require_fresh_trials: bool = False  # no run may be a recording played back by a stand-in for Harbor


def inventory(cases: Sequence[Case], today: date) -> dict[str, dict[str, object]]:
    """What each case claims and how far it can be relied on today. This is what a baseline file holds."""
    return {
        case.id: {
            "validity": case.validity,
            "status": case.review_status,
            "review": case.review_state,
            "content_sha256": case.content_sha256,
            "known_defect": bool(case.exemption(today)),
            "enforced": case.enforced(today),
            # Not signed by the review, so it is watched here: a change can rewrite a case's [context] to match
            # a task it has just altered, and only a baseline someone else approved will notice.
            CONTEXT_KEY: context.fingerprint(case.context) if case.context is not None else None,
            # The last day a known defect excuses this case: a date, "" for no limit, None when nothing is excused.
            EXCUSE_KEY: case.known_defect_expires if case.exemption(today) else None,
        }
        for case in cases
    }


def _excused_for_longer(before: Mapping[str, object], now: Mapping[str, object]) -> bool:
    """Was the last day of a known defect's excuse moved on, or taken away? Dates are written year first."""
    was, to = before.get(EXCUSE_KEY), now[EXCUSE_KEY]
    return bool(was) and to is not None and (to == "" or to > was)


def _excuse_the_baseline_cannot_date(before: Mapping[str, object], now: Mapping[str, object]) -> bool:
    """A lock written before 0.2.0 holds no last day, so it cannot show one being moved on."""
    return EXCUSE_KEY not in before and bool(before.get("known_defect")) and now[EXCUSE_KEY] is not None


def write_lock(path: Path, cases: Sequence[Case], today: date) -> None:
    if path.is_symlink():
        raise PolicyError(f"{path}: is a link, and a baseline is never written through one")
    record = {"schema_version": LOCK_SCHEMA_VERSION, "cases": inventory(cases, today)}
    records.write_whole(path, json.dumps(record, indent=1, sort_keys=True) + "\n")


def read_lock(path: Path) -> Inventory:
    try:
        record = json.loads(path.read_text())
        version, cases = record["schema_version"], record["cases"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise PolicyError(f"{path}: not a baseline written by `gradelock cases lock`: {error}") from error
    if version != LOCK_SCHEMA_VERSION:
        raise PolicyError(f"{path}: baseline schema_version must be {LOCK_SCHEMA_VERSION}, not {version!r}")
    if not isinstance(cases, dict) or not all(isinstance(entry, dict) for entry in cases.values()):
        raise PolicyError(f"{path}: the baseline's cases are not a table of case records")
    if not cases:
        raise PolicyError(f"{path}: the baseline lists no case, so it protects nothing")
    return cases


def lock_drift(path: Path, cases: Sequence[Case], today: date) -> tuple[str, ...]:
    """The cases whose record in the lock file is missing, extra or different from the case as it is now.

    A lock that has drifted from its cases is how a baseline is weakened without a case
    changing: empty the file in one change, and the next change has nothing to answer to.
    """
    locked, current = read_lock(path), inventory(cases, today)
    # Whole entries: a lock that leaves out what this version records (a lock written before 0.2.0 holds no run
    # settings) does not match, or the next change could alter what the lock no longer watches.
    return tuple(sorted(name for name in {*locked, *current} if locked.get(name) != current.get(name)))


def _is_case(result: replay.CaseResult) -> bool:
    return result.review.get("state") != replay.CONTROL


def _listed(names: Sequence[str]) -> str:
    more = f" and {len(names) - NAMES_SHOWN} more" if len(names) > NAMES_SHOWN else ""
    return ", ".join(names[:NAMES_SHOWN]) + more


def _reviewed(case: Case) -> bool:
    """Whether a person's review covers the case as it is now."""
    return case.review_status == REVIEWED and case.trusted


def _unconfirmed_finding(result: replay.CaseResult) -> bool:
    """A verdict against the claim was seen, and trials run now did not confirm it. The reference counts too."""
    against = replay.OPPOSITE.get(result.expected)
    seen = any(run.verdict == against for run in result.runs)
    return seen and not (result.outcome in replay.WRONG and result.confirmed)


def coverage(
    discovered: Sequence[Case], selected: Sequence[Case], results: Sequence[replay.CaseResult], today: date
) -> dict[str, int]:
    """Count what was found, what was run, and what was actually enforced. The reference solution is not a case.

    The counts of runs and of confirmed verdicts take in the reference solutions' runs too: a trial is a trial.
    """
    judged = [result for result in results if _is_case(result)]
    runs = [run for result in results for run in result.runs]
    active = [case for case in selected if case.review_status != RETIRED]
    unsettled = (replay.FLAKY, replay.INCONCLUSIVE, replay.INFRA_FAILURE)
    return {
        "discovered": len(discovered),
        "selected": len(selected),
        "retired": len(selected) - len(active),
        "proposed": sum(case.review_status == PROPOSED for case in active),
        "reviewed": sum(_reviewed(case) for case in active),
        "synthetic": sum(case.review_status == SYNTHETIC and case.trusted for case in active),
        "known_defects": sum(bool(case.exemption(today)) for case in active),
        "stale": sum(result.outcome == replay.STALE for result in judged),
        "skipped": sum(result.outcome in (replay.UNSUPPORTED, replay.SKIPPED) for result in judged),
        "inconclusive": sum(result.outcome in unsettled for result in judged),
        "enforced": sum(result.enforced for result in judged),
        "protected": sum(result.enforced and result.outcome in replay.CORRECT for result in judged),
        "requirement_verified": sum(
            result.enforced and result.target_evidence == expectation.REQUIREMENT_VERIFIED for result in judged
        ),
        "fresh_runs": sum(not run.observation.recorded for run in runs),
        "recorded_runs": sum(run.observation.recorded for run in runs),
        "infrastructure_failures": sum(replay.infrastructure_failed(run) for run in runs),
        # Verdicts that as many trials run now stand behind as they needed. See replay.CaseResult.
        "independent_confirmations": sum(result.confirmed for result in results),
        "unconfirmed_findings": sum(_unconfirmed_finding(result) for result in results),
    }


def _baseline_problems(baseline: Inventory, current: Inventory, selected: set[str]) -> list[str]:
    both = sorted(set(baseline) & set(current))
    changed = [name for name in both if baseline[name].get("content_sha256") != current[name]["content_sha256"]]
    was_enforced = [name for name in both if baseline[name].get("enforced")]
    by_a_person = {"status": REVIEWED, "review": CURRENT}
    was_reviewed = [name for name in both if by_a_person.items() <= baseline[name].items()]
    found = {
        "in the baseline and no longer among the cases": sorted(set(baseline) - set(current)),
        "changed since the baseline": changed,
        "enforced in the baseline and not enforced now": [
            name for name in was_enforced if not current[name]["enforced"] and name not in changed
        ],
        # Still enforced, so nothing above notices: a person's review swapped for a mark nobody stands behind.
        "reviewed by a person in the baseline and not now": [
            name
            for name in was_reviewed
            if current[name]["enforced"] and not by_a_person.items() <= current[name].items() and name not in changed
        ],
        "enforced in the baseline and left out of this run": [name for name in was_enforced if name not in selected],
        # A baseline written before 0.2.0 holds no context: not recorded then, so nothing to set this one against.
        "run settings on record (its [context]) changed since the baseline": [
            name
            for name in both
            if CONTEXT_KEY in baseline[name] and baseline[name][CONTEXT_KEY] != current[name][CONTEXT_KEY]
        ],
        # Moving the last day on keeps a wrong verdict excused. Nothing else in a lock would show it.
        "excused by a known defect for longer than in the baseline": [
            name for name in both if _excused_for_longer(baseline[name], current[name])
        ],
        "excused by a known defect, in a baseline that does not say until when": [
            name for name in both if _excuse_the_baseline_cannot_date(baseline[name], current[name])
        ],
    }
    return [f"{what}: {_listed(names)}; {UPDATE_HINT}" for what, names in found.items() if names]


def _context_problems(judged: Sequence[replay.CaseResult]) -> list[str]:
    """Enforced cases that did not run under the settings they have on record. A review is not what they lack."""
    states = {context.CHANGED: "changed", context.UNRECORDED: "record none", context.UNKNOWN: "cannot be read now"}
    by_state = {
        said: [result.case_id for result in judged if result.enforced and result.context == state]
        for state, said in states.items()
    }
    found = "; ".join(f"{said}: {_listed(names)}" for said, names in by_state.items() if names)
    if not found:
        return []
    return [
        f"enforced cases ran in an execution context that is not the one on record ({found}). Their reviews still "
        "stand; record the task's settings as they are now with `gradelock cases revalidate`"
    ]


def _count_problems(policy: Policy, counts: Mapping[str, int]) -> list[str]:
    found = []
    needed = max(policy.min_enforced, 1 if policy.ci else 0)
    if counts["enforced"] < needed:
        found.append(
            f"{counts['enforced']} enforced cases ran, and at least {needed} are required: "
            "a run that enforces nothing protects nothing"
        )
    if counts["reviewed"] < policy.min_reviewed:
        found.append(
            f"{counts['reviewed']} cases carry a current review by a person, "
            f"and at least {policy.min_reviewed} are required"
        )
    return found


def _task_problems(policy: Policy, active: Sequence[Case], judged: Sequence[replay.CaseResult]) -> list[str]:
    """Tasks left without the enforced cases the policy asks of each."""
    found = []
    tasks = sorted({case.task for case in active} | set(policy.require_tasks))
    claims = {
        task: {result.claim for result in judged if result.enforced and result.case_id.split("/")[0] == task}
        for task in tasks
    }
    for task in tasks:
        absent = sorted({VALID, INVALID} - claims[task])
        if policy.require_both_claims and absent:
            found.append(f"task {task} has no enforced {' and no enforced '.join(absent)} case")
        elif task in policy.require_tasks and not claims[task]:
            found.append(f"task {task} has no enforced case")
    return found


def problems(
    policy: Policy,
    discovered: Sequence[Case],
    selected: Sequence[Case],
    results: Sequence[replay.CaseResult],
    today: date,
) -> tuple[str, ...]:
    """Every requirement of `policy` this run did not meet. Empty means the run protected what was asked of it.

    A requirement about every case or every task looks at all the cases found, not only at
    those selected: leaving a case out of a run must never be a way to meet one.
    """
    judged = [result for result in results if _is_case(result)]
    active = [case for case in discovered if case.review_status != RETIRED]
    excused = {case.id for case in discovered if case.exemption(today)}
    counts = coverage(discovered, selected, results, today)
    found = _count_problems(policy, counts)
    if policy.require_fresh_trials and counts["recorded_runs"]:
        made = counts["recorded_runs"] + counts["fresh_runs"]
        found.append(
            f"fresh trials are required, and {counts['recorded_runs']} of the {made} runs were recordings played "
            "back: a recording shows what a grader did once, not what it does now (a demonstration says --simulation)"
        )
    unreviewed = [case.id for case in active if not _reviewed(case)]
    if policy.require_reviewed and unreviewed:
        found.append(f"not covered by a current review by a person: {_listed(unreviewed)}")
    found += _task_problems(policy, active, judged)
    # Read from the case, not from the status: --enforce-all reports a fixed known defect as a plain pass.
    fixed = [result.case_id for result in judged if result.case_id in excused and result.outcome in replay.CORRECT]
    if policy.ci and fixed:
        found.append(
            "a known defect no longer shows and the fix is not confirmed; "
            f"lock it in with `gradelock cases resolve`: {_listed(fixed)}"
        )
    untargeted = [
        result.case_id
        for result in judged
        if result.enforced and result.target_evidence != expectation.REQUIREMENT_VERIFIED
    ]
    if policy.require_target_evidence and untargeted:
        found.append(
            "not graded correctly through tests the case itself names (an [expectation] in its case.toml): "
            f"{_listed(untargeted)}"
        )
    if policy.require_context:
        found += _context_problems(judged)
    if policy.baseline is not None:
        found += _baseline_problems(policy.baseline, inventory(discovered, today), {case.id for case in selected})
    return tuple(found)


def exit_code(results: Sequence[replay.CaseResult], unmet: Sequence[str]) -> int:
    """A confirmed wrong verdict is still 1. Otherwise an unmet requirement turns a 0 into a 2."""
    code = replay.exit_code(results)
    return replay.EXIT_UNDETERMINED if unmet and code == replay.EXIT_OK else code
