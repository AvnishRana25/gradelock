"""The `plan` command: which tasks a change touches, why, and how many trials replaying them would take.

It only reads and prints. It runs no trial, and it changes nothing about what `gradelock gate` enforces: the gate
replays every case. A plan is for choosing what to run first, and for seeing what a change reaches.

A task is selected when something under its own folder or its cases' folder differs from the base. Anything else
that differs is not known to be harmless, so then every task is selected: a file beside the tasks, a workflow, the
lock file without any case that changed. Only Markdown outside the tasks and the cases is left out. What no diff
shows, a new Harbor, a new Gradelock or other run options, is a reason for a full replay that a person has to know.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

from gradelock import cli_cases, meta, records, replay
from gradelock.cases import RETIRED, Case, CaseError, load_cases
from gradelock.cli_common import fail

NOTE = "A plan only: no trial was run. `gradelock gate` replays every case, and a plan is no substitute for it."


@dataclass(frozen=True)
class Task:
    name: str
    reasons: tuple[str, ...]  # why it is selected; empty when it is not
    cases: int  # cases a replay would run, the reference solution not counted
    trials: int  # the fewest a replay of this task takes: each solution once per --repeat
    most_trials: int  # if every solution needed its confirmations
    seconds: float | None  # what the named record's trials of this task took; None when it says nothing


@dataclass(frozen=True)
class Plan:
    base: str
    everything_because: tuple[str, ...]  # why every task is selected; empty when impact could be established
    tasks: tuple[Task, ...]


def _under(path: str, folder: str) -> str | None:
    """The first folder or file of `path` below `folder`, or None when it is not below it. Both are from one top."""
    head = PurePosixPath(folder).parts
    parts = PurePosixPath(path).parts
    return parts[len(head)] if len(parts) > len(head) and parts[: len(head)] == head else None


def impact(
    changed: Sequence[str], tasks: Sequence[str], tasks_dir: str, cases_dir: str, lock: str
) -> tuple[dict[str, tuple[str, ...]], tuple[str, ...]]:
    """Sort changed paths into the tasks they touch and the reasons to run everything. All paths share one top."""
    touched: dict[str, list[str]] = {}
    everything: list[str] = []
    for path in changed:
        owner = next((name for name in (_under(path, cases_dir), _under(path, tasks_dir)) if name in tasks), None)
        outside = _under(path, cases_dir) is None and _under(path, tasks_dir) is None
        if owner:
            touched.setdefault(owner, []).append(path)
        elif path == lock or (outside and path.endswith(".md")):
            continue
        else:
            everything.append(f"{path} is not part of one task, so what it reaches is not known")
    if lock in changed and not any(_under(path, cases_dir) in tasks for path in changed):
        everything.append(f"{lock} changed and no case did, so what it covers is not known")
    return {name: tuple(paths) for name, paths in touched.items()}, tuple(everything)


def _git(folder: Path, *arguments: str) -> str:
    done = subprocess.run([*meta.GIT, "-C", str(folder), *arguments], capture_output=True)
    if done.returncode != 0:
        raise ValueError(done.stderr.decode(errors="replace").strip() or f"git exited with {done.returncode}")
    return os.fsdecode(done.stdout)


def _changed(taskset: Path, base: str, folders: Sequence[str]) -> list[str]:
    """Every path, from the repository's top, that differs from `base`: committed, staged, edited or new.

    Under the tasks and the cases a new file counts even when git ignores it, because a replay copies it with the rest.
    """
    top = Path(_git(taskset, "rev-parse", "--show-toplevel").strip())
    commit = _git(top, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}").strip()
    # A repository can tell git to pass over a submodule's changes. Nothing is passed over here.
    edited = _git(top, "diff", "--no-renames", "--ignore-submodules=none", "--name-only", "-z", commit, "--")
    new = _git(top, "ls-files", "--others", "--exclude-standard", "-z")
    copied = _git(top, "--literal-pathspecs", "ls-files", "--others", "-z", "--", *folders)
    return sorted({path for path in (edited + new + copied).split("\0") if path})


def _seconds(record: Path) -> dict[str, float]:
    """For each task, what every trial in a results file took, added up."""
    results = records.check(json.loads(record.read_text()))["results"]
    found: dict[str, float] = {}
    for result in results:
        task = result["case_id"].split("/")[0]
        found[task] = found.get(task, 0.0) + sum(run["observation"]["seconds"] for run in result["runs"])
    return found


def _task(
    name: str, cases: Sequence[Case], reasons: tuple[str, ...], repeat: int, confirm: int, seconds: Mapping
) -> Task:
    active = sum(case.task == name and case.review_status != RETIRED for case in cases)
    solutions = active + 1 if active else 0  # the reference solution is run for every task that has a case to judge
    return Task(name, reasons, active, solutions * repeat, solutions * (repeat + confirm), seconds.get(name))


def make(args: argparse.Namespace) -> Plan:
    cases = load_cases(args.cases_dir)
    tasks = sorted({case.task for case in cases})
    top = Path(_git(args.taskset, "rev-parse", "--show-toplevel").strip()).resolve()

    def from_top(path: Path) -> str:
        if not path.resolve().is_relative_to(top):
            raise ValueError(f"{path} is outside the task set's repository, so git cannot say what changed in it")
        return path.resolve().relative_to(top).as_posix()

    tasks_dir, cases_dir = from_top(args.taskset / args.tasks_dir), from_top(args.cases_dir)
    lock = from_top(args.lock or args.cases_dir / cli_cases.LOCK_FILE)
    if not _git(top, "--literal-pathspecs", "ls-files", "-z", "--", cases_dir):
        raise ValueError(f"git tracks no file under {args.cases_dir}, so what changed in the cases is not known")
    changed = _changed(args.taskset, args.base, (tasks_dir, cases_dir))
    touched, everything = impact(changed, tasks, tasks_dir, cases_dir, lock)
    seconds = _seconds(args.times_from) if args.times_from else {}
    return Plan(
        args.base,
        everything,
        tuple(
            _task(name, cases, touched.get(name, everything[:1]), args.repeat, args.confirm, seconds) for name in tasks
        ),
    )


def told(plan: Plan) -> str:
    selected = [task for task in plan.tasks if task.reasons]
    lines = [f"against {plan.base}: {len(selected)} of {len(plan.tasks)} tasks selected"]
    if plan.everything_because:
        lines += ["every task, because:", *(f"  {reason}" for reason in plan.everything_because[:8])]
    for task in selected:
        took = f", took {task.seconds:.0f}s in the named record" if task.seconds is not None else ""
        lines.append(f"  {task.name}: {task.cases} cases, {task.trials} to {task.most_trials} trials{took}")
        if not plan.everything_because:
            lines += [f"      {path}" for path in task.reasons[:4]]
    low, high = sum(task.trials for task in selected), sum(task.most_trials for task in selected)
    all_low = sum(task.trials for task in plan.tasks)
    lines.append(f"{low} to {high} trials, against at least {all_low} for every case")
    if selected and not plan.everything_because:
        lines.append("to run only these: " + " ".join(f"--only '{task.name}/*'" for task in selected))
    return "\n".join([*lines, NOTE])


def _plan(args: argparse.Namespace) -> int:
    try:
        plan = make(args)
    except (CaseError, OSError, ValueError, KeyError) as error:
        fail(f"no plan: {error}. Replay every case")
        return replay.EXIT_UNDETERMINED
    print(json.dumps({**asdict(plan), "note": NOTE}, indent=1) if args.json else told(plan))
    return replay.EXIT_OK


def add_commands(commands: argparse._SubParsersAction) -> None:
    command = commands.add_parser(
        "plan",
        help="which tasks a change touches and how many trials they take; runs nothing",
        description="Compare the checkout with --base and list the tasks whose own files or cases differ. Any other "
        "change selects every task, except Markdown outside them. It runs no trial and gates nothing: exit code 0 "
        "when a plan was made, 2 when it could not be.",
    )
    command.add_argument("cases_dir", type=Path, help="folder of cases: <cases_dir>/<task>/<case>/case.toml")
    command.add_argument(
        "--taskset", type=Path, default=Path("."), help="the folder that holds the task folders' folder"
    )
    command.add_argument("--tasks-dir", default="tasks", metavar="NAME", help="as for `gate` (default: tasks)")
    command.add_argument("--base", required=True, metavar="REV", help="the commit to compare the checkout with")
    command.add_argument("--lock", type=Path, metavar="FILE", help=f"default: <cases_dir>/{cli_cases.LOCK_FILE}")
    command.add_argument("--repeat", type=int, default=1, metavar="N", help="as for `replay`")
    command.add_argument("--confirm", type=int, default=2, metavar="N", help="as for `replay`")
    command.add_argument(
        "--times-from", type=Path, metavar="RESULTS", help="a results.json of an earlier replay, for how long each took"
    )
    command.add_argument("--json", action="store_true", help="print the plan as JSON")
    command.set_defaults(handler=_plan)
