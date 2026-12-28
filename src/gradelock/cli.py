"""Command line for Gradelock."""

from __future__ import annotations

import argparse
import dataclasses
import json
import shlex
import signal
import sys
import threading
import time
from pathlib import Path

from gradelock import cli_cases, cli_replay, demo, discover, gate, harbor, meta, plan, policy, records, replay
from gradelock.cases import CaseError
from gradelock.cli_common import add_run_options, fail, harbor_args, new_run_dir

STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP)


def _export(args: argparse.Namespace) -> int:
    try:
        shared = json.dumps(meta.export(records.load(args.results)), indent=1)
    except records.RecordError as error:
        return fail(str(error))
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        return fail(f"{args.results}: not a results file this version wrote: {error}")
    if args.output is None:
        print(shared)
        return replay.EXIT_OK
    records.write_whole(args.output, shared + "\n")
    print(f"export: {args.output}")
    return replay.EXIT_OK


def _demo(args: argparse.Namespace) -> int:
    return demo.run(main, docker=args.docker, tasks=args.task, out=args.out, record=args.record, brief=args.brief)


def _discover(args: argparse.Namespace) -> int:
    if not (args.taskset / "tasks").is_dir():
        return fail(f"{args.taskset} has no tasks folder")
    named = tuple(dict.fromkeys(args.tasks))
    unknown = [task for task in named if not (args.taskset / "tasks" / task / "task.toml").is_file()]
    if unknown:
        return fail(f"no such task in {args.taskset}: {', '.join(unknown)}")
    try:
        discover.steps("true")  # fails here, once, if the optional bash parser is not installed
    except discover.DiscoverError as error:
        return fail(str(error))
    eligible = discover.eligible_tasks(args.taskset, args.max_memory_mb, args.exclude)
    order = named or discover.sample_order(eligible, args.seed)
    wanted = len(named) or args.sample
    if wanted < 1:
        return fail("name the tasks to probe, or pass --sample N")
    if not order:
        return fail(f"no task in {args.taskset} is eligible to probe, so nothing was tried")
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    run_dir = new_run_dir(args.runs_dir)
    about = {
        "schema_version": 1,
        "started_at": started_at,
        "host": f"{meta.host()['system']} {meta.host()['machine']}",
        "harbor": shlex.join(meta.redact(shlex.split(args.harbor))),
        "harbor_args": meta.redact(harbor_args(args)),
        "taskset_commit": meta.taskset(args.taskset, None)["commit"],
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
            return harbor.run_solution(task_dir, solution_dir, run_dir, name, args.harbor, harbor_args(args))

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


def _add_other_commands(commands: argparse._SubParsersAction) -> None:
    command = commands.add_parser("export", help="print a copy of a results file that is safe to publish")
    command.add_argument("results", type=Path)
    command.add_argument("--output", type=Path)
    command.set_defaults(handler=_export)

    command = commands.add_parser(
        "demo",
        help="show what Gradelock does on three small tasks written for it",
        description="Without --docker this replays recorded Harbor trials of the bundled tasks: no Docker, no "
        "network, nothing is graded afresh. With --docker it runs real Harbor. Exit code: 0 every scenario "
        "came out as expected, 1 one did not, 2 it could not run.",
    )
    command.add_argument("--docker", action="store_true", help="run real Harbor trials in Docker")
    command.add_argument("--task", action="append", default=[], help="a bundled task to use (default: see --help)")
    command.add_argument("--out", type=Path, help="where to keep the demo's files (default: a new temporary folder)")
    command.add_argument("--record", action="store_true", help="with --docker: save the trials as new recordings")
    command.add_argument(
        "--brief", action="store_true", help="show what each scenario proved, and not each command's own report"
    )
    command.set_defaults(handler=_demo)

    command = commands.add_parser(
        "discover",
        help="experimental: remove one step at a time from the reference solution and see what the grader notices",
        description="Proposes suspects for a person to review. Name tasks, or let --sample and --seed choose them. "
        "Measured on six Terminal-Bench 2.1 tasks: 27 suspects from 69 shortened solutions, none judged a grader "
        "defect (an AI-assisted reading no person has checked), and none of the five wrong verdicts already "
        "documented on those tasks was among them. See docs/PLAN.md.",
    )
    command.add_argument("tasks", nargs="*", help="task names; leave out to sample from the eligible tasks")
    command.add_argument("--sample", type=int, default=0, help="how many tasks to probe when none are named")
    command.add_argument("--seed", type=int, default=0, help="seed for the sample order")
    command.add_argument("--exclude", nargs="*", default=[], help="task names to leave out of the sample")
    command.add_argument("--max-memory-mb", type=float, default=2048, help="only sample tasks within this memory")
    command.add_argument("--max-seconds", type=float, default=180, help="skip tasks whose single run takes longer")
    add_run_options(command, 1)
    command.set_defaults(handler=_discover)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gradelock",
        description="Regression testing for AI benchmark graders: replay reviewed valid and invalid solutions "
        "through Harbor, and fail when a grader gets one wrong.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {meta.version() or 'not installed'}")
    commands = parser.add_subparsers(dest="command", required=True)
    cli_replay.add_commands(commands)
    cli_cases.add_commands(commands)
    gate.add_commands(commands)
    plan.add_commands(commands)
    _add_other_commands(commands)
    return parser


def _heard_as_interrupts() -> dict[int, object]:
    """Have a `kill`, a `timeout` or a cancelled CI job stop a replay the way an interrupt does.

    Those end a program with SIGTERM or SIGHUP. Harbor runs in a session of its own and never hears of either:
    measured before this, Gradelock ended and Harbor went on with its containers, and no record said so. A
    signal somebody chose to ignore (`nohup`) stays ignored. Returns what to put back afterwards.
    """
    if threading.current_thread() is not threading.main_thread():
        return {}
    unhandled = [stop for stop in STOP_SIGNALS if signal.getsignal(stop) is signal.SIG_DFL]
    return {stop: signal.signal(stop, signal.default_int_handler) for stop in unhandled}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    put_back = _heard_as_interrupts()
    try:
        return _handled(args)
    finally:
        for stop, handler in put_back.items():
            signal.signal(stop, handler)


def _handled(args: argparse.Namespace) -> int:
    try:
        return args.handler(args)
    except (CaseError, policy.PolicyError) as error:
        return fail(str(error))
    except Exception as error:  # noqa: BLE001
        # Exit code 1 means "a confirmed wrong verdict". A crash must never be mistaken for one.
        fail(f"stopped by an unexpected error: {type(error).__name__}: {error}")
        return replay.EXIT_UNDETERMINED
    except KeyboardInterrupt:
        # A replay catches its own interrupt, stops Harbor and says what was left. This is for everything else.
        fail("interrupted before it finished: no verdict, and no results file")
        return replay.EXIT_UNDETERMINED
