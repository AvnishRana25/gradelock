"""What may close a known defect: a replay record that shows this case, as it is now, graded correctly.

A results file is evidence about the case it was made with, the task it ran against and
the rules it was judged by. `cases resolve --results` used to look only at the status in
the file, so a run of an earlier revision of the case could close the defect for a later
one. Everything the file says is now set against the case on disk, and what the
resolution rested on is written into the case file.

A person may still close a defect on their own word (`cases resolve --manual --reason`).
That is recorded as exactly that: an attestation, with no run behind it.
"""

from __future__ import annotations

from collections.abc import Mapping

from gradelock import context, expectation, harbor, records, replay
from gradelock.cases import CURRENT, Case, CaseError


def _task_problem(case: Case, record: Mapping[str, object], row: Mapping[str, object]) -> str:
    task = record["tasks"].get(case.task, {})
    if not task.get("tests_sha256"):
        return "that run does not record which grader it ran (no digest of the task's tests)"
    for key, part in (("instruction_sha256", "instruction"), ("environment_sha256", "environment")):
        if task.get(key) != getattr(case, key):
            return f"that run was of a task with another {part} than the one this case records"
    # Run settings that were not on record, or cannot be known, are not held against the run: only a known change.
    ran_under, on_record = task.get("context_sha256"), case.context
    moved_on = ran_under and on_record is not None and context.fingerprint(on_record) != ran_under
    if row.get("context") == context.CHANGED or moved_on:
        return (
            "that run was made under run settings that are not the ones this case has on record. Acknowledge "
            "them with `gradelock cases revalidate` and replay the case again"
        )
    return ""


def _quality_problem(case: Case, row: Mapping[str, object]) -> str:
    """Why the runs behind the row are too weak to close a defect on; empty when they are not."""
    runs = row.get("runs") or []
    # Only a run that says it was a trial run then counts: a recording confirms nothing, and neither does a
    # run that does not say which it was.
    marks = [(run.get("observation") or {}).get("recorded") for run in runs]
    fresh, recorded = [mark for mark in marks if mark is False], [mark for mark in marks if mark is True]
    if len(fresh) < replay.RUNS_NEEDED_FOR_A_SURPRISE:
        played = f" ({len(recorded)} were recordings played back)" if recorded else ""
        return f"that run holds fewer than {replay.RUNS_NEEDED_FOR_A_SURPRISE} runs of the case made afresh{played}"
    weak = sorted({str(run.get("evidence")) for run in runs} - {harbor.VERIFIED})
    if weak:
        return f"its verdict does not rest on a complete test report in every run (evidence: {', '.join(weak)})"
    if case.expectation and row.get("target_evidence") != expectation.REQUIREMENT_VERIFIED:
        seen = row.get("target_evidence") or "not recorded"
        return f"that run does not show the verdict through the tests the case names (evidence of: {seen})"
    return ""


def _problem(case: Case, record: Mapping[str, object], row: Mapping[str, object] | None) -> str:
    """The first reason the record is not evidence that this case's known defect is fixed; empty when it is."""
    if row is None:
        return "it is not in that run"
    judged_by = records.engine(record)
    if judged_by != replay.VERDICT_ENGINE:
        return (
            f"that run was judged by other verdict rules (verdict engine {judged_by}; this version's is "
            f"{replay.VERDICT_ENGINE}). Replay the case again"
        )
    if row["status"] != replay.FIXED:
        return (
            f"that run does not show the defect as fixed (status: {row['status']}). A run shows that while "
            "the known-defect record still excuses the case, and without --enforce-all"
        )
    if row.get("known_defect") != case.known_defect:
        return f"that run was made while the case recorded another known defect ({row.get('known_defect')})"
    review = row["review"]
    if review.get("state") != CURRENT:
        return f"in that run the case's review was {review.get('state')}, not current"
    if review.get("content_sha256") != case.content_sha256:
        return (
            "that run is of a different revision of this case: its solution, its files or its claim have changed "
            "since. Replay the case as it is now"
        )
    return _task_problem(case, record, row) or _quality_problem(case, row)


def evidence(case: Case, record: Mapping[str, object], results_sha256: str) -> dict[str, str]:
    """What to keep in the case file of a record that shows the known defect fixed. CaseError when it does not."""
    row = records.row_for(record, case.id)
    if not case.trusted:
        raise CaseError(f"{case.id}: its review is {case.review_state}, so no run can speak for it yet")
    problem = _problem(case, record, row)
    if problem:
        raise CaseError(f"{case.id}: {harbor.printable(problem)}")
    taskset = record.get("taskset")
    taskset = taskset if isinstance(taskset, Mapping) else {}
    # A commit names the grader only when nothing in the checkout differed from it.
    commit = taskset.get("commit") if taskset.get("dirty") is not True else None
    return {
        "revision": commit if isinstance(commit, str) else "",
        "results_sha256": results_sha256,
        "tests_sha256": str(record["tasks"][case.task]["tests_sha256"]),
        "context_sha256": str(record["tasks"][case.task].get("context_sha256") or ""),
        "target_evidence": str(row.get("target_evidence") or ""),
        "verdict_engine": str(replay.VERDICT_ENGINE),
    }
