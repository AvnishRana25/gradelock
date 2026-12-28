"""The results record a replay writes: which versions of it can be read, and whether one can be believed.

A record is evidence. It is read back by `compare`, `cases resolve --results` and `export`,
often on another machine and after a pull request had a chance to edit it, so nothing in
it is taken on trust: its shape is checked, and so is whether it agrees with itself.

A field a newer version added is missing from an older record. Missing means "not
recorded", never "different": the functions here answer None for it.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from gradelock import harbor, replay
from gradelock.cases import SAFE_NAME

# 2 is what Gradelock 0.1.0 wrote and 3 what 0.2.0 wrote. 4 adds how recordings were counted, how many runs were
# fresh, and for each result how many trials run then stand behind it. An older record lacks those: they are
# "not recorded" there, never zero and never false. A record of schema 4 must hold them, and they must agree
# with the runs it lists: whether a record rests on recordings is never left to one number in its header.
SCHEMA_VERSION = 4  # what this version writes
READABLE_SCHEMAS = (2, 3, SCHEMA_VERSION)
FIRST_ENGINE = 1  # the verdict rules of 0.1.0, which did not record a number for them
OUTCOMES = (
    *replay.CORRECT,
    *replay.WRONG,
    replay.FLAKY,
    replay.INCONCLUSIVE,
    replay.INFRA_FAILURE,
    replay.STALE,
    replay.UNSUPPORTED,
    replay.SKIPPED,
)
# Which statuses an outcome can carry. A row that says "pass" beside a wrong verdict was not written by a replay.
STATUSES = {
    **dict.fromkeys(replay.CORRECT, (replay.PASS, replay.FIXED)),
    **dict.fromkeys(replay.WRONG, (replay.FAIL, replay.SUSPECT, replay.KNOWN)),
    replay.FLAKY: (replay.FLAKY,),
}
UNDETERMINED_ONLY = (replay.UNDETERMINED,)

# <task>/<case> as a case folder may be named, or <task>/(reference) for the task's own solution.
CASE_ID = re.compile(rf"{SAFE_NAME.pattern}/(?:{SAFE_NAME.pattern}|{re.escape(replay.REFERENCE)})")


class RecordError(Exception):
    """A results record cannot be read, is not one this version understands, or contradicts itself."""


def _table(value: object, what: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise RecordError(f"{what} is not a table")
    return value


def _checked_runs(case_id: str, row: Mapping[str, object], runs: list, whole: bool) -> None:
    """A row's counts of trials and of recordings against the runs it lists. `whole`: schema 4, where every run says."""
    seen = [_table(_table(run, f"{case_id}: a run").get("observation"), f"{case_id}: what a run saw") for run in runs]
    marks = [observation.get("recorded") for observation in seen]
    if whole and not all(isinstance(mark, bool) for mark in marks):
        raise RecordError(f"{case_id}: a run does not say whether it was a trial run then or a recording played back")
    fresh, spread = sum(mark is False for mark in marks), row.get("distribution")
    for key, counted in (("recorded", sum(mark is True for mark in marks)), ("fresh", fresh)):
        if isinstance(spread, Mapping) and key in spread and (type(spread[key]) is not int or spread[key] != counted):
            raise RecordError(f"{case_id}: it counts {spread[key]!r} {key} runs and lists {counted}")
    independent, confirmed = row.get("independent"), row.get("confirmed")
    typed = type(independent) is int and type(confirmed) is bool
    if whole and not (typed and 0 <= independent <= fresh and (independent or not confirmed)):
        raise RecordError(
            f"{case_id}: it says {independent!r} trials stand behind its verdict (confirmed: {confirmed!r}), "
            f"and lists {fresh} runs that were trials"
        )


def _checked_counts(execution: Mapping[str, object], rows: list, whole: bool) -> None:
    """Each row's counts, then the header's, of trials and of recordings against the runs listed.

    Schema 4 must hold them all. In an older record a count that is there is checked, and one that is not is
    not known.
    """
    for row in rows:
        if isinstance(row.get("runs"), list):
            _checked_runs(row["case_id"], row, row["runs"], whole)
        elif whole:  # with no runs to count, no count could be checked, and a record would vouch for itself
            raise RecordError(f"{row['case_id']}: it does not list its runs")
    if not all("runs" in row for row in rows):
        return
    runs = [run for row in rows for run in row["runs"] or []]
    recorded = sum(run["observation"].get("recorded") is True for run in runs)
    for key, counted in (("recorded_runs", recorded), ("fresh_runs", len(runs) - recorded)):
        said = execution.get(key)
        if (whole or said is not None) and (type(said) is not int or said != counted):
            what = "recordings played back" if key == "recorded_runs" else "trials run then"
            raise RecordError(f"it says {said!r} of its runs were {what} and lists {counted}")


def _checked_row(row: object, number: int) -> None:
    row = _table(row, f"result {number}")
    case_id, outcome, status = row.get("case_id"), row.get("outcome"), row.get("status")
    if not isinstance(case_id, str) or not case_id.strip():
        raise RecordError(f"result {number} has no case id")
    if not CASE_ID.fullmatch(case_id):  # it is printed, in a terminal and in a table: never as someone made it up
        raise RecordError(f"result {number}: {harbor.printable(case_id)!r} is not the id of a case")
    if not isinstance(outcome, str) or outcome not in OUTCOMES:
        raise RecordError(f"{case_id}: its outcome is not one a replay gives")
    if not isinstance(status, str) or status not in STATUSES.get(outcome, UNDETERMINED_ONLY):
        raise RecordError(f"{case_id}: its status does not go with its outcome ({outcome}), so the record is not whole")
    _table(row.get("review"), f"{case_id}: its review")
    runs, spread = row.get("runs"), row.get("distribution")
    if runs is not None and not isinstance(runs, list):
        raise RecordError(f"{case_id}: its runs are not a list")
    if isinstance(runs, list) and isinstance(spread, Mapping) and spread.get("runs") != len(runs):
        raise RecordError(f"{case_id}: it counts {spread.get('runs')!r} runs and lists {len(runs)}")


def check(record: object, name: str = "the") -> Mapping[str, object]:
    """`record` if it is a whole results record of a schema this version reads. Raises RecordError saying why not."""
    version = record.get("schema_version") if isinstance(record, Mapping) else None
    if isinstance(version, bool) or version not in READABLE_SCHEMAS:
        readable = ", ".join(str(schema) for schema in READABLE_SCHEMAS)
        raise RecordError(
            f"{name} record has results schema {version!r}; this version reads schema {readable}. Replay it again"
        )
    if record.get("partial"):
        raise RecordError(
            f"{name} record is marked partial: the run that wrote it was interrupted, so it is not a result. "
            "Replay it again"
        )
    try:
        rows = record["results"]
        harbor, execution = _table(record["harbor"], "harbor"), _table(record["execution"], "execution")
        tasks = _table(record["tasks"], "tasks")
        if not isinstance(rows, list) or not rows:
            raise RecordError("it lists no result, so it is evidence of nothing")
        for number, row in enumerate(rows, start=1):
            _checked_row(row, number)
        for task, digests in tasks.items():
            _table(digests, f"task {task}")
        if not isinstance(harbor.get("command"), str) or not isinstance(harbor.get("args"), list):
            raise RecordError("it does not say how Harbor was run")
        twice = sorted(case_id for case_id, count in Counter(row["case_id"] for row in rows).items() if count > 1)
        if twice:
            raise RecordError(f"it lists {twice[0]} more than once, so it is not known which result is the case's")
        listed = sum(len(row["runs"]) for row in rows if isinstance(row.get("runs"), list))
        made = execution.get("runs_made")
        if made is not None and all("runs" in row for row in rows) and made != listed:
            raise RecordError(f"it says {made!r} Harbor runs were made and lists {listed}")
        _checked_counts(execution, rows, version >= SCHEMA_VERSION)
        failed = any(row["status"] == replay.FAIL for row in rows)
        if "exit_code" in record and failed != (record["exit_code"] == replay.EXIT_REGRESSION):
            raise RecordError(f"its exit code ({record['exit_code']!r}) does not go with its results")
    except KeyError as error:
        raise RecordError(f"{name} record has no {error.args[0]!r}, so it is not a whole results record") from error
    except RecordError as error:
        raise RecordError(f"{name} record cannot be used: {error}") from error
    return record


def write_whole(path: Path, text: str) -> None:
    """Write a file so that it is there whole or not at all. A reader never finds half a record.

    It is written beside the target and then renamed over it, which is one step for the file
    system. If the disk fills up or the program is stopped half way, the target is as it was.
    """
    beside = path.with_name(f".{path.name}.{os.getpid()}.writing")
    try:
        beside.write_text(text)
        os.replace(beside, path)
    finally:
        beside.unlink(missing_ok=True)


def load(path: Path, name: str = "the") -> Mapping[str, object]:
    """Read and check a results file."""
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError, RecursionError) as error:
        raise RecordError(f"{path}: cannot be read as a results file: {error}") from error
    try:
        return check(record, name)
    except RecordError as error:
        raise RecordError(f"{path}: {error}") from error


def engine(record: Mapping[str, object]) -> int:
    """The version of the verdict rules a record was judged by. 0.1.0 wrote none, and is version 1."""
    tool = record.get("gradelock")
    number = tool.get("verdict_engine") if isinstance(tool, Mapping) else None
    return number if isinstance(number, int) and not isinstance(number, bool) else FIRST_ENGINE


def row_for(record: Mapping[str, object], case_id: str) -> Mapping[str, object] | None:
    """The one result for a case, or None when the record has none. A checked record never has two."""
    return next((row for row in record["results"] if row["case_id"] == case_id), None)
