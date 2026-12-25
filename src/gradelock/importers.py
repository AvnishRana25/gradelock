"""Bring in cases kept in KernelMind's layout: `<source>/<task>/<case>/solve.sh`, with `<source>/FILED.txt`.

KernelMind (https://github.com/ishan-nerlekar/KernelMind, Apache-2.0) keeps solutions that
a grader wrongly accepts and replays them through Harbor's oracle agent. A case folder
there holds only the solution script. So what comes in is a draft: the claim "invalid" is
KernelMind's, the requirement is a placeholder for a person to write, and the case is
`proposed` until that person has reviewed it.
"""

from __future__ import annotations

import filecmp
from pathlib import Path

from gradelock import casefile, replay
from gradelock.cases import INVALID, SOLVE_SCRIPT, CaseError

FILED_REPORTS = "FILED.txt"  # lines of `<task> <issue url>`
IMPORTED = "imported"
LINK = "skipped: its solve.sh is a link, and links are not followed"
REQUIREMENT_TO_WRITE = "TO BE WRITTEN BY A PERSON: the part of the task's instruction this solution does not meet."
SOURCE_NOTE = (
    "Imported from KernelMind ({origin}), which keeps it as a solution the grader wrongly accepts. "
    "Nobody has checked that claim here."
)


def filed_reports(source: Path) -> dict[str, str]:
    """The issue filed for each task, from FILED.txt. A line that is not `<task> https://...` is ignored."""
    try:
        lines = (source / FILED_REPORTS).read_text().splitlines()
    except (OSError, ValueError):
        return {}
    pairs = [line.split() for line in lines]
    return {pair[0]: pair[1] for pair in pairs if len(pair) == 2 and pair[1].startswith("https://")}


def _folders(parent: Path) -> list[Path]:
    # KernelMind keeps scratch work in folders such as `_local`. A linked folder could be anywhere, and is passed over.
    folders = (path for path in parent.iterdir() if path.is_dir() and not path.is_symlink())
    return sorted(path for path in folders if path.name[0] not in "._")


def _import_one(solve: Path, case_dir: Path, task_dir: Path | None, report: str, comment: str) -> str:
    if task_dir is None:
        return "skipped: its task is not in the task set"
    if case_dir.exists():
        return "skipped: a case of that name is already there"
    reference = task_dir / "solution" / SOLVE_SCRIPT
    if reference.is_file() and filecmp.cmp(solve, reference, shallow=False):
        return "skipped: it is the task's own reference solution"
    note = SOURCE_NOTE.format(origin=f"{solve.parent.parent.name}/{solve.parent.name}")
    try:
        casefile.new_case(case_dir, task_dir, INVALID, REQUIREMENT_TO_WRITE, note, solve, comment, report)
    except (CaseError, OSError) as error:
        return f"skipped: {error}"
    return IMPORTED


def import_kernelmind(source: Path, cases_dir: Path, taskset: Path, comment: str = "") -> tuple[tuple[str, str], ...]:
    """Write a proposed case for each `<task>/<case>/solve.sh` under `source`. Returns (case id, what happened).

    Nothing already in `cases_dir` is overwritten. `comment` becomes the first line of every
    case file: scripts derived from a benchmark's tasks carry that benchmark's
    keep-out-of-training-data marker, and must stay out of public repositories.
    """
    if not source.is_dir():
        raise CaseError(f"{source}: not a folder")
    reports = filed_reports(source)
    done: tuple[tuple[str, str], ...] = ()
    for task in _folders(source):
        task_dir = replay.task_at(taskset, task.name, None, Path())
        for case in _folders(task):
            solve = case / SOLVE_SCRIPT
            if not solve.is_file():
                continue  # a folder of notes or patches, not a case
            case_dir = cases_dir / task.name / case.name
            # A link could name any file on this machine, and its content would be copied into a case.
            outcome = LINK if solve.is_symlink() else None
            outcome = outcome or _import_one(solve, case_dir, task_dir, reports.get(task.name, ""), comment)
            done = (*done, (f"{task.name}/{case.name}", outcome))
    return done
