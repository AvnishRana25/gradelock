"""Did the grader's tests show the verdict for the reason the case names?

A reward of 0 says a solution was rejected. It does not say why. A case may name the tests
that should have shown it (`[expectation]` in case.toml); this module compares those names
with what the grader's report lists, and says what kind of evidence the runs are. That
classification is kept apart from the verdict: a rejection for some other reason is still a
rejection, and it is never evidence that the grader checks what the case is about.

Names are compared with the ids in the report exactly, with one exception: a name also
stands for the parameter sets reported under it, `test_x[1]` and `test_x[2]` for `test_x`
(`harbor.covers`). Whatever is asked about a name is asked of all of them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from gradelock import harbor
from gradelock.cases import Expectation
from gradelock.harbor import ACCEPT, FAILED, NOT_RUN, PASSED, UNDETERMINED, Observation

# What the runs of one case are evidence of. This is not the verdict.
OUTCOME_VERIFIED = "outcome_verified"  # the verdict agrees with the grader's report; no test was named, or it is wrong
REQUIREMENT_VERIFIED = "requirement_verified"  # the expected verdict, shown by the tests the case names
UNEXPECTED_REJECTION = "unexpected_rejection"  # a solution claimed valid was rejected
REQUIRED_TEST_MISSING = "required_test_missing"  # a named test is not in the report: renamed, removed or never reached
UNRELATED_FAILURE = "unrelated_failure"  # rejected, but not through the named tests
INCOMPLETE_EVIDENCE = "incomplete_evidence"  # a named test did not run, or there is a reward and no usable report
INCONSISTENT_EVIDENCE = "inconsistent_evidence"  # the reward, the report or the runs contradict one another
INFRASTRUCTURE_FAILURE = "infrastructure_failure"  # no run produced a reward at all
KINDS = (
    OUTCOME_VERIFIED,
    REQUIREMENT_VERIFIED,
    UNEXPECTED_REJECTION,
    REQUIRED_TEST_MISSING,
    UNRELATED_FAILURE,
    INCOMPLETE_EVIDENCE,
    INCONSISTENT_EVIDENCE,
    INFRASTRUCTURE_FAILURE,
)
MISSING = "missing"
IDLE = "did not run"
Assessment = tuple[str, str]  # the kind of evidence, and what to tell a person about it (may be empty)


class Judged(Protocol):
    """One run with its verdict: replay.Run."""

    verdict: str
    evidence: str
    observation: Observation


def _state(name: str, worst: Mapping[str, str]) -> str:
    """What a report says of a named test: passed, failed, did not run, or missing. Its parameter sets count as it."""
    found = [status for test, status in worst.items() if harbor.covers(name, test)]
    if not found:
        return MISSING
    status = max(found, key=lambda status: harbor.STATUS_RANK[status])
    return IDLE if status in NOT_RUN else status


def _listed(names: Sequence[str]) -> str:
    return ", ".join(harbor.shown(name) for name in sorted(set(names)))


def _reference_problem(expects: Expectation, reference: Mapping[str, str]) -> Assessment | None:
    """Why the named tests could show nothing whatever the case's run did: the reference must have passed them."""
    states = {name: _state(name, reference) for name in expects.names()}
    dead_groups = [group for group in expects.required_fail_any if all(states[name] != PASSED for name in group)]
    alone = (*expects.required_fail, *expects.required_pass, *expects.required_run)
    checked = [*alone, *(name for group in dead_groups for name in group)]
    missing = [name for name in checked if states[name] == MISSING]
    if missing:
        where = "the reference solution's report, so they may have been renamed or removed"
        return REQUIRED_TEST_MISSING, f"these tests the case names are not in {where}: {_listed(missing)}"
    unusable = [name for name in checked if states[name] != PASSED]
    if unusable:
        problem = "the reference solution did not pass these tests the case names, so they can show nothing here"
        return INCOMPLETE_EVIDENCE, f"{problem}: {_listed(unusable)}"
    return None


def _as_expected(expects: Expectation, run: Judged, reference: Mapping[str, str]) -> Assessment:
    """One run that gave the expected verdict: did the named tests show it?"""
    tests = run.observation.tests
    worst = harbor.statuses(tests)
    names = expects.names()
    twice = [test for test in harbor.contradicted(tests) if any(harbor.covers(name, test) for name in names)]
    if twice:
        return (
            INCONSISTENT_EVIDENCE,
            f"these named tests are listed more than once with different statuses: {_listed(twice)}",
        )
    states = {name: _state(name, worst) for name in names}
    # A test the reference did not pass can show nothing by failing, so it cannot stand in for its group.
    groups = [[name for name in group if _state(name, reference) == PASSED] for group in expects.required_fail_any]
    unmet = [name for group in groups if all(states[name] != FAILED for name in group) for name in group]
    looked_at = [*expects.required_fail, *expects.required_pass, *expects.required_run, *unmet]
    verdict = "accepted" if run.verdict == ACCEPT else "rejected"
    # One failed set shows a test failing. To have passed, or run, it takes every set the reference solution ran:
    # the sets that are there say nothing about one that is not.
    whole = (*expects.required_pass, *expects.required_run)
    sets = {name: {worst.get(test, MISSING) for test in reference if harbor.covers(name, test)} for name in whole}
    missing = [name for name in looked_at if states[name] == MISSING or MISSING in sets.get(name, ())]
    if missing:
        return (
            REQUIRED_TEST_MISSING,
            f"{verdict}, but these tests the case names are not in the report: {_listed(missing)}",
        )
    idle = [name for name in looked_at if states[name] == IDLE or sets.get(name, set()) & set(NOT_RUN)]
    if idle:
        return INCOMPLETE_EVIDENCE, f"{verdict}, but these tests the case names did not run: {_listed(idle)}"
    failed = [name for name, status in worst.items() if status == FAILED]
    spared = [name for name in (*expects.required_fail, *unmet) if states[name] == PASSED]
    broken = [name for name in expects.required_pass if states[name] == FAILED]
    if spared or broken:
        found = [f"{_listed(spared)} passed"] if spared else []
        found += [f"{_listed(broken)} failed, which the case expects to pass"] if broken else []
        why = f"rejected, but not for the reason the case names: {'; '.join(found)}"
        return UNRELATED_FAILURE, f"{why}. What failed: {_listed(failed)}"
    others = [test for test in failed if not any(harbor.covers(name, test) for name in names)]
    return REQUIREMENT_VERIFIED, f"also failed: {_listed(others)}" if others else ""


def _one(expects: Expectation, expected: str, run: Judged, reference: Mapping[str, str]) -> Assessment:
    if run.verdict != expected:
        if expected == ACCEPT:
            return UNEXPECTED_REJECTION, ""
        worst = harbor.statuses(run.observation.tests)
        fails = [*expects.required_fail, *(name for group in expects.required_fail_any for name in group)]
        states = {name: _state(name, worst) for name in fails}
        found = [
            f"{state}: {_listed([name for name in fails if states[name] == state])}" for state in (PASSED, MISSING)
        ]
        told = [text for text, state in zip(found, (PASSED, MISSING), strict=True) if state in states.values()]
        return OUTCOME_VERIFIED, f"the tests the case expects to fail: {'; '.join(told)}" if told else ""
    if not expects:
        believed = run.evidence in (harbor.VERIFIED, harbor.PARTIAL)
        return (OUTCOME_VERIFIED if believed else INCOMPLETE_EVIDENCE), ""
    return _reference_problem(expects, reference) or _as_expected(expects, run, reference)


def assess(expects: Expectation, expected: str, runs: Sequence[Judged], reference: Mapping[str, str]) -> Assessment:
    """What the runs of one case are evidence of, and what to say about it. Empty when the case was not run."""
    if not runs:
        return "", ""
    determined = [run for run in runs if run.verdict != UNDETERMINED]
    if not determined:
        if all(run.observation.reward is None for run in runs):
            return INFRASTRUCTURE_FAILURE, ""
        contradicted = any(run.evidence == harbor.INCONSISTENT for run in runs)
        return (INCONSISTENT_EVIDENCE if contradicted else INCOMPLETE_EVIDENCE), ""
    found = [_one(expects, expected, run, reference) for run in determined]
    kinds = list(dict.fromkeys(kind for kind, _ in found))
    if len(kinds) > 1:
        return INCONSISTENT_EVIDENCE, f"the runs are not evidence of the same thing: {', '.join(kinds)}"
    return found[0]
