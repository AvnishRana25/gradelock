"""The `gate` command: a pull request's whole check, in one command a workflow calls once.

In a checkout of the pull request it finds the base commit, decides whether a task or a
case changed at all, checks that the lock file lists exactly the cases, chooses a baseline
the pull request could not have edited, lists the tasks the pull request adds, and replays
every case strictly. On request it also reports what changed since the base. Each of these
was a shell script in the example workflow. Here each is a function with a test.

It judges nothing itself. The lock check, the replay and the comparison are the commands a
person would run, started with the Namespace their own parser gives them.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import re
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from gradelock import cli_cases, cli_replay, harbor, meta, policy, records, replay
from gradelock.cases import RETIRED, CaseError, case_dirs, load_case
from gradelock.cli_common import SHOWN_CHARS, add_run_options, append, fail

GATE_SCHEMA_VERSION = 1
GATE_FILE = "gate.json"
COMPARISON_FILE = "comparison.json"
TRUSTED_LOCK = "trusted.lock.json"
DEFAULT_OUT = Path(".gradelock/gate")
DEFAULT_TASKS_DIR = "tasks"
APPROVAL_PREFIX = "gradelock-baseline:"
APPROVAL_DIGEST_CHARS = 24  # of the lock file's SHA-256: enough to name one file, short enough for a label
FILE_MODE = "100"  # how git's modes for a plain file start; a link is 120000 and a submodule 160000
FOLDER_MODE = "040000"
MINIMUM_GIT = (2, 38)  # the first git that knows `safe.bareRepository`: see meta.GIT
ATTRIBUTES = ":(top,glob)**/.gitattributes"  # every .gitattributes of the repository, at its top and below
TASK_FILE = "task.toml"  # what makes a folder a Harbor task

# Where the baseline came from, as gate.json says it.
BASE = "base"
NO_LOCK_ON_BASE = "own (no lock on base)"
IDENTICAL = "own (identical)"
APPROVED = "own (approved)"

# What the gate carries over to every replay it starts: the options `replay` has under the same names.
RUN_OPTIONS = (
    "build",
    "harbor",
    "harbor_args",
    "confirm",
    "repeat",
    "max_runs",
    "max_seconds",
    "trial_timeout",
    "simulation",
)

NOT_RELEVANT = "Gradelock gate: no task and no case differs from the base commit, so nothing was replayed."
STOPPED = "Gradelock gate: stopped with exit code 2 before a replay gave a verdict. The log of this step says why."
NO_TIME_LEFT = "no time is left of --max-seconds for the comparison with the base, so it was not made"
# What the job summary is told about the baseline. `{label}` is made here from a digest, never taken from a label.
BASELINE_NOTES = {
    BASE: "This pull request changes the inventory of cases, and is checked against the base branch's. Adding a "
    "case passes. If the run fails because a case was changed, retired or removed, and that is intended, a "
    "maintainer who has read the change adds the label `{label}`. The label names this exact inventory: after "
    "any further change to a case it approves nothing.",
    NO_LOCK_ON_BASE: "The base branch has no lock file yet: this pull request's own is the baseline.",
    IDENTICAL: "",
    APPROVED: "A maintainer approved exactly this inventory of cases (label `{label}`): this pull request's own "
    "lock file is the baseline.",
}


class GateError(Exception):
    """A step before the replay could not be done. Nothing is replayed, and the gate exits 2."""


@dataclass(frozen=True)
class Outcome:
    """What the gate found, as gate.json holds it. A field no step reached is None."""

    exit_code: int = replay.EXIT_UNDETERMINED
    relevant: bool | None = None  # does anything under the tasks or the cases differ from the base?
    base: str | None = None  # the commit the pull request was judged against
    baseline: str | None = None  # BASE, or why the checkout's own lock file was trusted
    approval_label: str | None = None  # the label that approves the checkout's own lock file, given or not
    required_tasks: tuple[str, ...] = ()  # tasks the pull request adds: each must have an enforced case
    complete_reports_required: bool = True  # False under --allow-incomplete-reports
    head_results: Path | None = None  # the record of the replay that is the gate; None when it left none
    base_results: Path | None = None
    comparison: Path | None = None


@dataclass(frozen=True)
class Baseline:
    source: str  # BASE, NO_LOCK_ON_BASE, IDENTICAL or APPROVED
    lock: bytes  # the lock file the cases answer to
    label: str  # the label that approves the checkout's own lock file


def base_of(parents: Sequence[str], named: str) -> str:
    """The commit a pull request is judged against.

    GitHub checks out its merge of the pull request into the base branch. The first parent of that merge is
    the base commit it was made on, which can be newer than the one the event names. Anything else checked
    out has one parent or none: then the base is the one named.
    """
    return parents[0] if len(parents) > 1 else named


def approval_label(lock: bytes) -> str:
    """The label a maintainer adds to approve exactly this lock file. A change to any case gives another."""
    return APPROVAL_PREFIX + hashlib.sha256(lock).hexdigest()[:APPROVAL_DIGEST_CHARS]


def labels_from(text: str) -> tuple[str, ...]:
    """The pull request's labels, from the JSON list `toJSON(github.event.pull_request.labels.*.name)` gives.

    They are data: read as JSON and compared, never run and never printed. Nothing and `null` are no labels.
    """
    if not text.strip():
        return ()
    try:
        labels = json.loads(text)
    except (ValueError, RecursionError) as error:
        raise GateError(f"--labels-json is not JSON: {error}") from error
    if labels is None:
        return ()
    if not isinstance(labels, list) or not all(isinstance(label, str) for label in labels):
        raise GateError("--labels-json must be a JSON list of label names")
    return tuple(labels)


def choose_baseline(own: bytes, base: bytes | None, labels: Sequence[str]) -> Baseline:
    """The lock file the cases must answer to: the base revision's, unless the checkout's own can be trusted.

    It can when the base has none yet, when the two are the same file, and when a maintainer's label names
    exactly the file in the checkout. What is checked out is the pull request merged into the base branch, so
    an approval is of the inventory as it would be once merged.
    """
    label = approval_label(own)
    if base is None:
        return Baseline(NO_LOCK_ON_BASE, own, label)
    if base == own:
        return Baseline(IDENTICAL, own, label)
    if label in labels:
        return Baseline(APPROVED, own, label)
    return Baseline(BASE, base, label)


def _git(taskset: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    """Run git in the task set's folder. A path given to it is that path, never a pattern."""
    return subprocess.run([*meta.GIT, "--literal-pathspecs", "-C", str(taskset), *arguments], capture_output=True)


def git_is_too_old(said: str) -> bool:
    """Whether the git that answers `git version` with `said` would ignore meta.GIT's setting."""
    found = re.search(r"\bgit version (\d+)\.(\d+)", said)
    return found is None or (int(found[1]), int(found[2])) < MINIMUM_GIT


def _must_have_a_git_that_refuses_a_planted_repository() -> None:
    said = subprocess.run(["git", "version"], capture_output=True, text=True).stdout.strip()
    if git_is_too_old(said):
        needed = ".".join(str(part) for part in MINIMUM_GIT)
        raise GateError(
            f"git {needed} or newer is needed, and this one says {said!r}. An older git would take the files "
            "of a repository that a pull request committed into a folder for the repository itself"
        )


def _said(done: subprocess.CompletedProcess[bytes]) -> str:
    return done.stderr.decode(errors="replace").strip() or f"git exited with {done.returncode}"


def _from(taskset: Path, path: Path) -> str:
    """`path` as git is given it in the task set's folder. Nothing is resolved: a link is named, not followed."""
    return os.path.relpath(os.path.abspath(path), os.path.abspath(taskset))


def _must_be_a_folder(path: Path, option: str) -> None:
    """A folder the gate is pointed at must be there. One that is not would read as 'nothing in it changed'."""
    if not path.is_dir():
        raise GateError(f"{path} is not a folder: {option}")


def _base_commit(taskset: Path, named: str) -> str:
    """The base commit's full name. A base that is not in the checkout stops the gate: it is never 'no change'."""
    head = _git(taskset, "rev-list", "--parents", "-n", "1", "HEAD")
    if head.returncode != 0:
        raise GateError(f"{taskset} is not a git checkout with a commit to judge: {_said(head)}")
    base = base_of(head.stdout.decode().split()[1:], named)
    found = None if base.startswith("-") else _git(taskset, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    if found is None or found.returncode != 0:
        raise GateError(
            f"the base revision {base!r} is not a commit in this checkout. A workflow must check out the whole "
            "history (`fetch-depth: 0`)"
        )
    return found.stdout.decode().strip()


def _mode(taskset: Path, revision: str, path: str) -> str | None:
    """git's mode for what `revision` holds at `path`, or None when it holds nothing there.

    git follows no link. A path that goes through one holds nothing, whatever the link leads to.
    """
    listed = _git(taskset, "ls-tree", revision, "--", path)
    if listed.returncode != 0:
        raise GateError(f"{path} could not be looked up in the commit {revision}: {_said(listed)}")
    return listed.stdout.split(None, 1)[0].decode() if listed.stdout.strip() else None


def _must_be_reached_through_folders(taskset: Path) -> None:
    """The task set's folder must be, name for name, the folders git finds between the repository's top and it.

    git is started in that folder and follows a link there, while the paths it is asked about are worked out
    from the names on the command line. With a link on the way, git would compare one folder and the replay
    would run another.
    """
    shown = _git(taskset, "rev-parse", "--show-toplevel", "--show-prefix")
    if shown.returncode != 0:
        raise GateError(f"where {taskset} lies in its repository could not be read: {_said(shown)}")
    top, prefix = (os.fsdecode(line) for line in shown.stdout.split(b"\n")[:2])
    parts = Path(os.path.abspath(taskset)).parts
    # The first folder on the way down that is the repository. A link above it is none of the gate's business.
    depth = next((depth for depth in range(1, len(parts) + 1) if os.path.samefile(Path(*parts[:depth]), top)), 0)
    below = [Path(*parts[: end + 1]) for end in range(depth, len(parts))]
    if depth and [folder.name for folder in below] == [part for part in prefix.split("/") if part]:
        if not any(folder.is_symlink() for folder in below):
            return
    raise GateError(
        f"the task set ({taskset}) is reached through a link, or under another name than git has for it: git "
        f"finds {prefix or '.'} of {top} there. The gate must be given the folder itself"
    )


def _is_retired(case_dir: Path) -> bool:
    """Whether a replay would leave this case out: a retired case is never run, whatever happens to its task.

    A case that cannot be read is not called retired here. It stops the gate where the cases are loaded.
    """
    try:
        return load_case(case_dir).review_status == RETIRED
    except CaseError:
        return False


def _tasks_must_be_where_the_gate_watches(taskset: Path, tasks_dir: str, cases_dir: Path) -> None:
    """Every task that has a case must be replayed from the folder the gate watches, and from no other.

    Where a replay finds a task is asked of the replay's own rule (replay.task_places) and of the files on
    disk, links followed, as the replay follows them. Watching `tasks/`, the gate needs the task found there:
    one found at the top would be replayed and never watched. Watching the whole task set, it needs the task
    in one place only: a second copy would be replayed in place of the first, or be left unreplayed. In both,
    the task.toml that was found must be a file of the commit, which git says only of a path that goes
    through no link.
    """
    if tasks_dir not in (DEFAULT_TASKS_DIR, "."):
        raise GateError(
            f"--tasks-dir is `{DEFAULT_TASKS_DIR}` or `.`: a replay looks for a task in {DEFAULT_TASKS_DIR}/<task> "
            "and then at the top of the task set, and nowhere else"
        )
    for task in sorted({case.parent.name for case in case_dirs(cases_dir) if not _is_retired(case)}):
        shown = harbor.printable(task, SHOWN_CHARS)
        nested, top = replay.task_places(task)
        found = [place for place in (nested, top) if (taskset / place / TASK_FILE).is_file()]
        if found[:1] != [nested] and tasks_dir == DEFAULT_TASKS_DIR:
            raise GateError(
                f"the task {shown} has cases and is not a task under {tasks_dir}/: {tasks_dir}/{shown}/{TASK_FILE} "
                "is not a file there. A replay would look for it at the top of the task set, which the gate does "
                f"not watch: move it under {tasks_dir}/, or pass --tasks-dir ."
            )
        if len(found) != 1 and tasks_dir == ".":
            raise GateError(
                f"the task {shown} has cases and must be in one place: at the top of the task set or under "
                f"{DEFAULT_TASKS_DIR}/. A replay takes the one under {DEFAULT_TASKS_DIR}/ when it is in both, so "
                "the other would never be run" + ("" if found else ". It is in neither")
            )
        if not (_mode(taskset, "HEAD", f"{found[0]}/{TASK_FILE}") or "").startswith(FILE_MODE):
            raise GateError(
                f"the task {shown} is found at {harbor.printable(found[0], SHOWN_CHARS)}, and its {TASK_FILE} is "
                "not a file of the commit that is checked out: it is not tracked, or is reached through a link. "
                "The gate watches what git tracks, and git follows no link"
            )


def _must_be_in_the_commit(taskset: Path, tasks_dir: str, cases: str, lock: str) -> None:
    """The task folders, the cases and the lock file must be in the commit that is checked out, each reached
    through folders only.

    git compares what a commit holds. Cases it does not track never differ from the base. Of a link it holds
    the link, not what the link leads to: a pull request could change every case behind it and change nothing
    the gate asks git about.
    """
    folders = [(cases, "the folder of cases"), *([(tasks_dir, "the folder of tasks")] if tasks_dir != "." else [])]
    for path, name in folders:
        if _mode(taskset, "HEAD", path) != FOLDER_MODE:
            raise GateError(
                f"{name} ({path}) is not a folder of the commit that is checked out: it is missing from it, or "
                "is reached through a link. The gate watches what git tracks, and git follows no link"
            )
    if not (_mode(taskset, "HEAD", lock) or "").startswith(FILE_MODE):
        raise GateError(
            f"the lock file ({lock}) is not a file of the commit that is checked out: it is missing from it, or "
            "is reached through a link. Write it with `gradelock cases lock` and commit it"
        )


def _differs(taskset: Path, base: str, paths: Sequence[str]) -> bool:
    """Whether anything under `paths` differs between the base and HEAD. No answer is an error, never a no.

    A submodule counts whatever a .gitmodules says: that file is the pull request's to write.
    """
    done = _git(taskset, "diff", "--quiet", "--ignore-submodules=none", base, "HEAD", "--", *paths)
    if done.returncode not in (0, 1):
        raise GateError(f"what differs from the base commit could not be read: {_said(done)}")
    return done.returncode == 1 or _attributes_differ(taskset, base)


def _attributes_differ(taskset: Path, base: str) -> bool:
    """Whether a .gitattributes anywhere in the repository differs. Such a file changes what git writes into a
    checkout (line endings, encodings, `ident`), the graders among it, without a change to one in a commit."""
    command = [*meta.GIT, "-C", str(taskset), "diff", "--quiet", base, "HEAD", "--", ATTRIBUTES]
    done = subprocess.run(command, capture_output=True)  # not _git: this one path is a pattern
    if done.returncode not in (0, 1):
        raise GateError(f"whether a .gitattributes differs from the base commit could not be read: {_said(done)}")
    return done.returncode == 1


def _lock_at(taskset: Path, base: str, lock: str) -> bytes | None:
    """The lock file as the base revision has it, or None when it has none.

    It has none when a folder on the way to it, or the file itself, is not in that commit. Anything else
    there that is not a folder, or not a file, stops the gate: git answers for a link as it does for nothing,
    and "the base has no lock file" makes the pull request's own lock file the baseline.
    """
    parts = Path(lock).parts
    below = next(index for index, part in enumerate(parts) if part != os.pardir)  # `..` names no entry
    for depth in range(below + 1, len(parts) + 1):
        mode = _mode(taskset, base, os.path.join(*parts[:depth]))
        if mode is None:
            return None
        if not (mode.startswith(FILE_MODE) if depth == len(parts) else mode == FOLDER_MODE):
            raise GateError(
                f"the base revision reaches its lock file through a link, or has something other than a file "
                f"there ({os.path.join(*parts[:depth])}): its inventory of cases cannot be read, so nothing can "
                "be held to it. Make the path real folders and a real file on the base branch first"
            )
    name = f"{base}:./{lock}"
    blob = _git(taskset, "cat-file", "blob", name)
    if blob.returncode != 0:
        raise GateError(f"the base revision's lock file could not be read: {_said(blob)}")
    return blob.stdout


def _task_of(path: str, tasks_dir: str) -> tuple[str, bool]:
    """The task folder an added path belongs to, and whether the path is that name itself, beside the folders."""
    task, _, rest = (path if tasks_dir == "." else path.removeprefix(f"{tasks_dir}/")).partition("/")
    return task, not rest


def _is_a_file(taskset: Path, path: str) -> bool:
    """Whether HEAD holds a plain file at `path`. A link or a submodule there could be a task."""
    return _git(taskset, "ls-tree", "HEAD", "--", path).stdout.startswith(FILE_MODE.encode())


def _was_a_folder(taskset: Path, base: str, path: str) -> bool:
    return _git(taskset, "cat-file", "-t", f"{base}:./{path}").stdout.strip() == b"tree"


def _is_a_task_at_the_top(taskset: Path, name: str) -> bool:
    """Whether a new name at the top of a task set is a task: a folder that holds a task.toml.

    `docs` and `.github` are added there too, and are no tasks. A link or a submodule still counts: what it
    brings in cannot be read from the commit, and a task that came in unseen is what this step is for.
    """
    is_a_folder = _git(taskset, "ls-tree", "HEAD", "--", name).stdout.startswith(FOLDER_MODE.encode())
    return not is_a_folder or _git(taskset, "cat-file", "-e", f"HEAD:./{name}/{TASK_FILE}").returncode == 0


def new_tasks(taskset: Path, base: str, tasks_dir: str = DEFAULT_TASKS_DIR) -> tuple[str, ...]:
    """The task folders HEAD has that were not folders at `base`. Each must come with an enforced case.

    A task the base already had is left alone: requiring a case for every task would fail every pull request
    in a repository that is adding cases a few at a time. A renamed task is a new task (--no-renames). A file
    beside the task folders is not a task; a link or a submodule there could be one. A folder where the base
    had a file is new. With the task folders at the top of the task set (`.`), a new folder is a task only
    if it holds a task.toml. A new task's name goes into the replay's reports, so one that cannot be printed
    as it is, a line break above all, stops the gate: there it could pass for something else.
    """
    added = _git(
        taskset,
        "diff",
        "--relative",
        "--no-renames",
        "--ignore-submodules=none",  # whatever a .gitmodules of the pull request's says
        "-z",
        "--name-only",
        "--diff-filter=AT",  # added, or changed in kind: a file that became a link or a submodule
        base,
        "HEAD",
        "--",
        tasks_dir,
    )
    if added.returncode != 0:
        raise GateError(f"the tasks this pull request adds could not be listed: {_said(added)}")
    within = "" if tasks_dir == "." else f"{tasks_dir}/"
    touched = {_task_of(os.fsdecode(path), tasks_dir) for path in added.stdout.split(b"\0") if path}
    named = {task for task, beside in touched if not (beside and _is_a_file(taskset, within + task))}
    named = {task for task in named if within or _is_a_task_at_the_top(taskset, task)}
    new = sorted(task for task in named if not _was_a_folder(taskset, base, within + task))
    if not all(task.isprintable() for task in new):
        raise GateError(
            "a new task folder's name holds a line break or another character that cannot be printed. Rename it"
        )
    return tuple(new)


def _parsed(command: Sequence[str], **given: object) -> argparse.Namespace:
    """The Namespace one of Gradelock's own commands would have parsed, with `given` in place of what it read.

    It starts from the command's own parser, so an option that command gains later has its default here.
    """
    parser = argparse.ArgumentParser(prog="gradelock")
    commands = parser.add_subparsers()
    cli_replay.add_commands(commands)
    cli_cases.add_commands(commands)
    return argparse.Namespace(**{**vars(parser.parse_args(list(command))), **given})


def _run(asked: argparse.Namespace) -> int:
    """Run a command as the command line would: through the handler its parser names."""
    return asked.handler(asked)


def _lock_lists_the_cases(cases_dir: Path, lock: Path) -> None:
    """What `gradelock cases lock --check` does. Without it, one change could empty the lock file and a later
    one delete the cases, each passing. It also catches a new case that was not added to the lock."""
    if _run(_parsed(["cases", "lock", str(cases_dir)], output=lock, check=True)) != replay.EXIT_OK:
        raise GateError("the lock file must list exactly the cases before a baseline can be trusted")


def _replayed(args: argparse.Namespace, side: str, **rules: object) -> tuple[int, Path | None, bool]:
    """Replay every case into `<out>/<side>` under the gate's evidence rules and `rules`.

    Returns the exit code, the record when one was written, and whether the replay was interrupted. A replay
    hears an interrupt itself: it ends with exit code 2 and leaves a partial record, never a whole one.
    """
    runs_dir = args.out / side
    before = set(runs_dir.glob("*/*.json"))
    asked = _parsed(
        ["replay", str(args.cases_dir), "--taskset", str(args.taskset)],
        **{
            **{name: getattr(args, name) for name in RUN_OPTIONS},
            # Both replays are made under this, and must be: two runs judged under different evidence rules
            # cannot be compared. A simulation is one only when the gate itself was told so (RUN_OPTIONS).
            "require_complete_reports": not args.allow_incomplete_reports,
            "runs_dir": runs_dir,
            **rules,
        },
    )
    code = _run(asked)
    written = {file.name: file for file in sorted(set(runs_dir.glob("*/*.json")) - before, reverse=True)}
    return code, written.get("results.json"), cli_replay.PARTIAL_RESULTS in written


def _compared(
    args: argparse.Namespace, base: str, head_results: Path, left: float | None
) -> tuple[Path | None, Path | None]:
    """Replay the same cases against the base revision's graders, and report what changed between the two.

    `left` is what the gate has left of --max-seconds, which is for both replays together, or None when there
    is no limit. Were each replay given the whole of it, a job whose time limit allows for one would be
    stopped during the second, before gate.json is written.
    """
    if left is not None and left <= 0:
        print(f"gate: {NO_TIME_LEFT}")
        append(args.summary, NO_TIME_LEFT, replay.EXIT_OK)  # a report: it changes no exit code, written or not
        return None, None
    print(f"\nbase: the graders at {base}")
    _, base_results, interrupted = _replayed(args, "base", ref=base, **({} if left is None else {"max_seconds": left}))
    if interrupted:  # heard by the replay, which ended with a 2 of its own: the gate must end the same way
        raise KeyboardInterrupt
    if base_results is None:  # nothing to set the head against
        return None, None
    comparison = args.out / COMPARISON_FILE
    _run(
        _parsed(
            ["compare"],
            base_results=base_results,
            head_results=head_results,
            strict=True,
            simulation=args.simulation,  # a comparison of simulated runs must be told that it is one
            output=comparison,
            summary=args.summary,
        )
    )
    return base_results, comparison if comparison.is_file() else None


def _judged(args: argparse.Namespace, known: Outcome, chosen: Baseline) -> Outcome:
    """Replay the head strictly against the chosen baseline. This is the gate, and its exit code is the gate's."""
    trusted = args.out / TRUSTED_LOCK
    trusted.unlink(missing_ok=True)  # a link left there would be followed, to a file that is not the gate's
    trusted.write_bytes(chosen.lock)
    note = BASELINE_NOTES[chosen.source].format(label=chosen.label)
    noted = append(args.summary, note, replay.EXIT_OK) if note else replay.EXIT_OK
    print("\nhead: the graders in this checkout")
    code, head_results, _ = _replayed(
        args,
        "head",
        ci=True,
        require_reviewed=not args.allow_unreviewed,
        require_both_claims=True,
        require_context=True,
        baseline=trusted,
        require_task=list(known.required_tasks),
        summary=args.summary,
    )
    return dataclasses.replace(known, exit_code=code or noted, head_results=head_results)


def _reported(args: argparse.Namespace, known: Outcome, base: str, started: float) -> Outcome:
    """Add the comparison with the base, if it was asked for. A report, never the gate: whatever it finds
    and whatever fails in it, the exit code stays the head replay's. Only an interrupt changes a 0, to 2."""
    head_results = known.head_results
    if not args.compare_base or head_results is None:  # with no record of the head there is nothing to compare
        return known
    try:
        left = args.max_seconds - (time.monotonic() - started) if args.max_seconds else None
        base_results, comparison = _compared(args, base, head_results, left)
    except KeyboardInterrupt:  # an interrupted command exits 2, as everywhere else; a 1 is never hidden behind it
        fail("interrupted: the comparison with the base was not made")
        return dataclasses.replace(known, exit_code=known.exit_code or replay.EXIT_UNDETERMINED)
    except Exception as error:  # noqa: BLE001
        fail(f"the comparison with the base was not made: {type(error).__name__}: {error}")
        return known
    return dataclasses.replace(known, base_results=base_results, comparison=comparison)


def _published(out: Path, outcome: Outcome) -> int:
    """Write gate.json, whole or not at all, and return the exit code.

    A file that cannot be written turns a 0 into a 2. It never hides a 1 behind a 2.
    """
    target = out / GATE_FILE
    record = {"schema_version": GATE_SCHEMA_VERSION, **dataclasses.asdict(outcome)}
    try:
        records.write_whole(target, json.dumps(record, indent=1, default=str) + "\n")  # a path as its text
    except OSError as error:
        fail(f"the gate's outcome could not be written to {target}: {error}")
        return outcome.exit_code or replay.EXIT_UNDETERMINED
    print(f"gate: {target}")
    return outcome.exit_code


def _told(known: Outcome, chosen: Baseline) -> None:
    """Say on the terminal what the replay is about to be held to."""
    print(f"gate: baseline: {chosen.source}; the label that approves this checkout's lock file is {chosen.label}")
    if not known.complete_reports_required:
        print("gate: a verdict may rest on a test report with a gap (--allow-incomplete-reports)")
    if known.required_tasks:
        names = harbor.printable(", ".join(known.required_tasks), SHOWN_CHARS)
        print(f"gate: tasks this pull request adds, each of which must have an enforced case: {names}")


def _gate(args: argparse.Namespace) -> int:
    started = time.monotonic()  # --max-seconds is counted from here, for everything the gate does
    known = Outcome(complete_reports_required=not args.allow_incomplete_reports)
    lock = args.lock or args.cases_dir / cli_cases.LOCK_FILE
    tasks_dir = args.tasks_dir.rstrip("/") or "."
    try:
        args.out.mkdir(parents=True, exist_ok=True)
        for stale in (GATE_FILE, COMPARISON_FILE):  # of an earlier run in this folder: not this run's outcome
            (args.out / stale).unlink(missing_ok=True)
        labels = labels_from(args.labels_json)
        _must_be_a_folder(args.cases_dir, "name the folder of cases")
        _must_be_a_folder(args.taskset / tasks_dir, "name the folder that holds the task folders with --tasks-dir")
        _must_have_a_git_that_refuses_a_planted_repository()
        base = _base_commit(args.taskset, args.base)
        print(f"gate: judged against the base commit {base}")
        _must_be_reached_through_folders(args.taskset)
        paths = (tasks_dir, _from(args.taskset, args.cases_dir), _from(args.taskset, lock))
        _must_be_in_the_commit(args.taskset, *paths)
        _tasks_must_be_where_the_gate_watches(args.taskset, tasks_dir, args.cases_dir)
        known = dataclasses.replace(known, base=base, relevant=_differs(args.taskset, base, paths))
        if not known.relevant:
            print(NOT_RELEVANT)
            known = dataclasses.replace(known, exit_code=append(args.summary, NOT_RELEVANT, replay.EXIT_OK))
            return _published(args.out, known)
        _lock_lists_the_cases(args.cases_dir, lock)
        chosen = choose_baseline(lock.read_bytes(), _lock_at(args.taskset, base, paths[2]), labels)
        known = dataclasses.replace(known, baseline=chosen.source, approval_label=chosen.label)
        known = dataclasses.replace(known, required_tasks=new_tasks(args.taskset, base, tasks_dir))
        _told(known, chosen)
        known = _judged(args, known, chosen)
        known = _reported(args, known, base, started)
    except (GateError, CaseError, policy.PolicyError, OSError) as error:
        fail(str(error))
        known = dataclasses.replace(known, exit_code=append(args.summary, STOPPED, replay.EXIT_UNDETERMINED))
    return _published(args.out, known)


def _add_gate_options(command: argparse.ArgumentParser) -> None:
    """The options that are the gate's own. The rest are `replay`'s, under the names they have there."""
    command.add_argument(
        "--base",
        required=True,
        metavar="REV",
        help="the base commit, used when what is checked out is not a merge commit. Of a merge commit, such as "
        "the one GitHub checks out for a pull request, the first parent is the base",
    )
    command.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        metavar="DIR",
        help=f"where everything it writes is kept: gate.json, the runs, comparison.json (default: {DEFAULT_OUT})",
    )
    command.add_argument(
        "--summary", type=Path, metavar="FILE", help="append a Markdown report to this file ($GITHUB_STEP_SUMMARY)"
    )
    command.add_argument(
        "--labels-json",
        default="",
        metavar="TEXT",
        help="the pull request's labels as a JSON list of names. The label `gradelock-baseline:<first "
        f"{APPROVAL_DIGEST_CHARS} hex digits of the lock file's SHA-256>` approves the lock file in the checkout",
    )
    command.add_argument(
        "--tasks-dir",
        default=DEFAULT_TASKS_DIR,
        metavar="NAME",
        help=f"the folder of the task set that holds the task folders (default: {DEFAULT_TASKS_DIR}). "
        "`.` when they are at the top of the task set: a folder added there is then a new task if it holds a task.toml",
    )
    command.add_argument(
        "--lock", type=Path, metavar="FILE", help=f"the lock file (default: <cases_dir>/{cli_cases.LOCK_FILE})"
    )
    _add_what_a_repository_may_choose(command)


def _add_what_a_repository_may_choose(command: argparse.ArgumentParser) -> None:
    """A report on top of the gate, and the two requirements a repository may leave out."""
    command.add_argument(
        "--compare-base",
        action="store_true",
        help="also replay the cases against the base commit's graders and report what changed. It doubles the "
        "Harbor runs, and it is a report: it never changes the exit code",
    )
    command.add_argument(
        "--allow-unreviewed",
        action="store_true",
        help="do not require a current review by a person of every case: for a repository of synthetic examples",
    )
    command.add_argument(
        "--allow-incomplete-reports",
        action="store_true",
        help="leave out --require-complete-reports: for graders that stop at their first failed test, whose report "
        "of a rejected solution then lacks the tests after it. A verdict may then rest on a report with a gap, and "
        "the record marks its evidence `partial`",
    )


def add_commands(commands: argparse._SubParsersAction) -> None:
    command = commands.add_parser(
        "gate",
        help="a pull request's whole check in one command: the lock file, the baseline, new tasks, a strict replay",
        description="Run it in a checkout of the pull request. It stops with exit code 0 when no task and no case "
        "differs from the base commit. Otherwise it checks the lock file, takes the baseline from the base commit "
        "(or from the checkout when a maintainer's label approves exactly that lock file), requires an enforced "
        "case for every task the pull request adds, and replays every case with --ci --require-reviewed "
        "--require-both-claims --require-context --require-complete-reports (--allow-unreviewed and "
        "--allow-incomplete-reports each leave one of those out). Exit code: the replay's (0, 1 or 2), "
        "or 2 when an earlier step could not be done. What it found is written to <out>/gate.json.",
    )
    command.add_argument("cases_dir", type=Path, help="folder of cases: <cases_dir>/<task>/<case>/case.toml")
    _add_gate_options(command)
    command.add_argument(
        "--simulation",
        action="store_true",
        help="count every recording played back as if it were a trial run now. For demonstrations and for testing "
        "Gradelock itself: without it the gate requires fresh trials",
    )
    cli_replay.add_budget_options(command)
    add_run_options(command, cli_replay.DEFAULT_CONFIRM, runs_dir=False)
    command.set_defaults(handler=_gate)
