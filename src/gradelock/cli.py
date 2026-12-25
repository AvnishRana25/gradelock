"""Command line for Gradelock."""

from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import json
import platform
import shlex
import subprocess
import sys
import time
import tomllib
import uuid
from pathlib import Path

from gradelock import discover, harbor, replay
from gradelock.cases import RETIRED, Case, CaseError, file_digest, load_cases, tree_digest

EXIT_USAGE_ERROR = 2
DEFAULT_RUNS_DIR = Path(".gradelock/runs")
DEFAULT_CONFIRM = 2
RESULTS_SCHEMA_VERSION = 1


def _harbor_args(args: argparse.Namespace) -> list[str]:
    """Extra arguments for every `harbor run`, saved with the results because they change how a run is made."""
    return [*(["--force-build"] if args.build else []), *shlex.split(args.harbor_args)]


def _task_environment(task_dir: Path) -> dict[str, object]:
    try:
        environment = tomllib.loads((task_dir / "task.toml").read_text()).get("environment")
    except (OSError, ValueError):
        return {}
    return environment if isinstance(environment, dict) else {}


def _declared_memory_mb(task_dir: Path) -> float:
    memory_mb = _task_environment(task_dir).get("memory_mb")
    return float(memory_mb) if isinstance(memory_mb, (int, float)) else 0.0


def _replay_task(
    args: argparse.Namespace, task: str, cases: list[Case], run_dir: Path
) -> tuple[dict[str, str], tuple[replay.CaseResult, ...]]:
    """Replay one task's cases. Returns the digests of what was graded, and the results."""
    task_dir = replay.task_at(args.taskset, task, args.ref, run_dir / "tasks")
    if task_dir is None or not (task_dir / "instruction.md").is_file():
        where = f"{args.taskset} at {args.ref}" if args.ref else str(args.taskset)
        missing = f"task {task} was not found in {where}"
        return {}, tuple(replay.not_run(case, replay.STALE, missing) for case in cases)
    # The grader is the thing under test, so its digest is recorded with every result.
    digests = {
        "instruction_sha256": file_digest(task_dir / "instruction.md"),
        "environment_sha256": tree_digest(task_dir / "environment"),
        "tests_sha256": tree_digest(task_dir / "tests"),
        # Without --build Harbor pulls this image. Its tag can be moved, so it is recorded, not trusted.
        "docker_image": str(_task_environment(task_dir).get("docker_image", "")),
    }
    memory_mb = _declared_memory_mb(task_dir)
    if args.max_memory_mb and memory_mb > args.max_memory_mb:
        reason = f"the task asks for {memory_mb:g} MB of memory; the limit given here is {args.max_memory_mb:g} MB"
        return digests, tuple(replay.not_run(case, replay.UNSUPPORTED, reason) for case in cases)

    def run(solution_dir: Path, name: str) -> harbor.Observation:
        print(f"  running {name} ...", file=sys.stderr, flush=True)
        return harbor.run_solution(task_dir, solution_dir, run_dir, name, args.harbor, _harbor_args(args))

    return digests, replay.replay_task(task_dir, cases, run, args.confirm, args.enforce_all)


def _taskset_commit(taskset: Path, ref: str | None) -> str | None:
    revision = f"{ref or 'HEAD'}^{{commit}}"
    done = subprocess.run(
        ["git", "-C", str(taskset), "rev-parse", "--verify", revision], capture_output=True, text=True
    )
    return done.stdout.strip() if done.returncode == 0 else None


def _replay(args: argparse.Namespace) -> int:
    if args.ref and args.ref.startswith("-"):
        print(f"gradelock: {args.ref!r} is not a git revision", file=sys.stderr)
        return EXIT_USAGE_ERROR
    try:
        cases = [case for case in load_cases(args.cases_dir) if fnmatch.fnmatch(case.id, args.only)]
    except CaseError as error:
        print(f"gradelock: {error}", file=sys.stderr)
        return EXIT_USAGE_ERROR
    if not cases:
        print(f"gradelock: no cases under {args.cases_dir} match {args.only!r}", file=sys.stderr)
        return EXIT_USAGE_ERROR
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    run_dir = args.runs_dir / f"{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"
    # A retired case is kept on file but never run or reported, whatever happens to its task.
    active = [case for case in cases if case.review_status != RETIRED]
    tasks = sorted({case.task for case in active})
    replayed = {
        task: _replay_task(args, task, [case for case in active if case.task == task], run_dir) for task in tasks
    }
    results = tuple(result for _, task_results in replayed.values() for result in task_results)
    code = replay.exit_code(results)
    record = {
        "schema_version": RESULTS_SCHEMA_VERSION,
        "started_at": started_at,
        "host": f"{platform.system()} {platform.machine()}",
        "harbor": args.harbor,
        "harbor_args": _harbor_args(args),
        "taskset": str(args.taskset),
        "taskset_commit": _taskset_commit(args.taskset, args.ref),
        "ref": args.ref,
        "tasks": {task: digests for task, (digests, _) in replayed.items()},
        "confirm": args.confirm,
        "enforce_all": args.enforce_all,
        "exit_code": code,
        "results": [dataclasses.asdict(result) for result in results],
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results.json").write_text(json.dumps(record, indent=1))
    print(replay.render(results))
    print(f"results: {run_dir / 'results.json'}")
    return code


def _discover(args: argparse.Namespace) -> int:
    if not (args.taskset / "tasks").is_dir():
        print(f"gradelock: {args.taskset} has no tasks folder", file=sys.stderr)
        return EXIT_USAGE_ERROR
    named = tuple(dict.fromkeys(args.tasks))
    unknown = [task for task in named if not (args.taskset / "tasks" / task / "task.toml").is_file()]
    if unknown:
        print(f"gradelock: no such task in {args.taskset}: {', '.join(unknown)}", file=sys.stderr)
        return EXIT_USAGE_ERROR
    try:
        discover.steps("true")  # fails here, once, if the optional bash parser is not installed
    except discover.DiscoverError as error:
        print(f"gradelock: {error}", file=sys.stderr)
        return EXIT_USAGE_ERROR
    eligible = discover.eligible_tasks(args.taskset, args.max_memory_mb, args.exclude)
    order = named or discover.sample_order(eligible, args.seed)
    wanted = len(named) or args.sample
    if wanted < 1:
        print("gradelock: name the tasks to probe, or pass --sample N", file=sys.stderr)
        return EXIT_USAGE_ERROR
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    run_dir = args.runs_dir / f"{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"
    about = {
        "schema_version": RESULTS_SCHEMA_VERSION,
        "started_at": started_at,
        "host": f"{platform.system()} {platform.machine()}",
        "harbor": args.harbor,
        "harbor_args": _harbor_args(args),
        "taskset_commit": _taskset_commit(args.taskset, None),
        "selection": {"named": named, "seed": args.seed, "eligible": eligible, "order": order, "wanted": wanted},
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    probes: tuple[discover.TaskProbe, ...] = ()
    # Go down the order until enough tasks could be probed here, trying at most twice as many.
    for task in order[: 2 * wanted]:
        if sum(probe.compatible for probe in probes) >= wanted:
            break
        task_dir = args.taskset / "tasks" / task

        def run(solution_dir: Path, name: str, task_dir: Path = task_dir) -> harbor.Observation:
            print(f"  running {name} ...", file=sys.stderr, flush=True)
            return harbor.run_solution(task_dir, solution_dir, run_dir, name, args.harbor, _harbor_args(args))

        probes = (*probes, discover.probe_task(task_dir, run, run_dir / "mutants", args.confirm, args.max_seconds))
        # Saved after every task: a probe of several tasks can run for hours, and may be stopped.
        record = {**about, "summary": discover.summary(probes), "probes": [dataclasses.asdict(p) for p in probes]}
        (run_dir / "discover.json").write_text(json.dumps(record, indent=1))
        if probes[-1].harness_failed:
            break  # going on would only use up the sample without learning anything
    print(discover.render(probes))
    print(f"results: {run_dir / 'discover.json'}")
    if any(probe.harness_failed for probe in probes):
        print("gradelock: stopped early: the harness could not run. What was not reached was not tried.")
        return replay.EXIT_UNDETERMINED
    return replay.EXIT_OK


def _at_least_one(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more: a surprising verdict is never believed from one run")
    return value


def _command_line(text: str) -> str:
    try:
        shlex.split(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"not a command line: {error}") from error
    return text


def _harbor_command(text: str) -> str:
    if not _command_line(text).strip():
        raise argparse.ArgumentTypeError("the command is empty")
    return text


def _add_run_options(command: argparse.ArgumentParser, confirm: int) -> None:
    command.add_argument("--taskset", type=Path, required=True, help="checkout of the task set (tasks/<task>/...)")
    command.add_argument(
        "--confirm",
        type=_at_least_one,
        default=confirm,
        help=f"extra runs before a surprise is believed (default: {confirm})",
    )
    command.add_argument("--build", action="store_true", help="build each image from its Dockerfile (--force-build)")
    command.add_argument(
        "--harbor-args",
        type=_command_line,
        default="",
        metavar="ARGS",
        help="extra arguments for every `harbor run`, e.g. --harbor-args='--ve UV_HTTP_TIMEOUT=300' on a slow network",
    )
    command.add_argument(
        "--harbor",
        type=_harbor_command,
        default=harbor.DEFAULT_HARBOR,
        help=f"how to start Harbor (default: {harbor.DEFAULT_HARBOR})",
    )
    command.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR, help="where results and logs are kept")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gradelock",
        description="Replay reviewed right and wrong solutions against a grader, and fail when a verdict is wrong.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser(
        "replay",
        help="grade every case with Harbor and compare the verdicts with the reviewed claims",
        description="Exit code: 0 nothing wrong, 1 a confirmed wrong verdict on a reviewed case or on the task's "
        "own reference solution, 2 something could not be determined.",
    )
    command.add_argument("cases_dir", type=Path, help="folder of cases: <cases_dir>/<task>/<case>/case.toml")
    command.add_argument("--ref", help="grade the tasks as they are at this git revision of the task set")
    command.add_argument("--only", default="*", help="only cases whose id matches this pattern, e.g. 'my-task/*'")
    command.add_argument(
        "--enforce-all",
        action="store_true",
        help="judge every case as reviewed and without a known defect: does this grader get them all right?",
    )
    command.add_argument("--max-memory-mb", type=float, default=0, help="skip tasks that ask for more memory than this")
    _add_run_options(command, DEFAULT_CONFIRM)
    command.set_defaults(handler=_replay)

    command = commands.add_parser(
        "discover",
        help="experimental: remove one step at a time from the reference solution and see what the grader notices",
        description="Proposes suspects for a person to review. Name tasks, or let --sample and --seed choose them.",
    )
    command.add_argument("tasks", nargs="*", help="task names; leave out to sample from the eligible tasks")
    command.add_argument("--sample", type=int, default=0, help="how many tasks to probe when none are named")
    command.add_argument("--seed", type=int, default=0, help="seed for the sample order")
    command.add_argument("--exclude", nargs="*", default=[], help="task names to leave out of the sample")
    command.add_argument("--max-memory-mb", type=float, default=2048, help="only sample tasks within this memory")
    command.add_argument("--max-seconds", type=float, default=180, help="skip tasks whose single run takes longer")
    _add_run_options(command, 1)
    command.set_defaults(handler=_discover)

    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except Exception as error:  # noqa: BLE001
        # Exit code 1 means "a confirmed wrong verdict". A crash must never be mistaken for one.
        print(f"gradelock: stopped by an unexpected error: {type(error).__name__}: {error}", file=sys.stderr)
        return replay.EXIT_UNDETERMINED
