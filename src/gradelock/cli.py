"""Command line for Gradelock."""

from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import hashlib
import itertools
import json
import shlex
import sys
import time
import tomllib
import uuid
from collections.abc import Iterator
from datetime import date
from pathlib import Path

from gradelock import casefile, compare, demo, discover, harbor, importers, meta, policy, replay, report
from gradelock.cases import RETIRED, Case, CaseError, file_digest, load_case, load_cases, tree_digest

EXIT_USAGE_ERROR = 2  # the same class as "could not be determined": nothing was shown either way
DEFAULT_RUNS_DIR = Path(".gradelock/runs")
DEFAULT_CONFIRM = 2
RESULTS_SCHEMA_VERSION = compare.RECORD_SCHEMA_VERSION
LOCK_FILE = "gradelock.lock.json"
NO_POLICY = {
    "ci": False,
    "min_enforced": 0,
    "min_reviewed": 0,
    "require_reviewed": False,
    "require_task": [],
    "require_both_claims": False,
    "baseline": None,
}
SHOWN_CHARS = 4000  # of a requirement or a justification, when a case is shown for review
NOT_THE_SOLUTIONS_SETTINGS = ("verifier", "metadata")  # tables of task.toml that say nothing about how a solution runs
CASE_LIST_HEADERS = ("case", "claim", "status", "review", "enforced", "reviewed by", "known defect")


def _fail(message: str) -> int:
    print(f"gradelock: {message}", file=sys.stderr)
    return EXIT_USAGE_ERROR


def _utc(seconds: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def _new_run_dir(runs_dir: Path, suffix: str = "") -> Path:
    return runs_dir / f"{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}{suffix}"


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


def _settings_digest(task_dir: Path) -> str | None:
    """A digest of task.toml without its verifier and metadata tables: what a solution runs in, and for how long."""
    try:
        settings = tomllib.loads((task_dir / "task.toml").read_text())
    except (OSError, ValueError):
        return None
    kept = {key: value for key, value in settings.items() if key not in NOT_THE_SOLUTIONS_SETTINGS}
    return hashlib.sha256(json.dumps(kept, sort_keys=True, default=str).encode()).hexdigest()


def _task_digests(task_dir: Path) -> dict[str, object]:
    """Digests of what was graded. The grader is the thing under test, so its digest goes with every result."""
    task_toml = task_dir / "task.toml"
    return {
        "instruction_sha256": file_digest(task_dir / "instruction.md"),
        "environment_sha256": tree_digest(task_dir / "environment"),
        "tests_sha256": tree_digest(task_dir / "tests"),
        "solution_sha256": tree_digest(task_dir / "solution"),
        "task_toml_sha256": file_digest(task_toml) if task_toml.is_file() else None,
        "settings_sha256": _settings_digest(task_dir),
        # Without --build Harbor pulls this image. Its tag can be moved, so it is recorded, not trusted.
        "docker_image": str(_task_environment(task_dir).get("docker_image", "")),
        # Harbor removes the image when a trial ends, so the digest it ran cannot be looked up afterwards.
        "docker_image_digest": None,
    }


def _replay_task(
    args: argparse.Namespace, ref: str | None, task: str, cases: list[Case], run_dir: Path, made: Iterator[int]
) -> tuple[dict[str, object], tuple[replay.CaseResult, ...]]:
    """Replay one task's cases. Returns the digests of what was graded, and the results."""
    task_dir = replay.task_at(args.taskset, task, ref, run_dir / "tasks")
    if task_dir is None or not (task_dir / "instruction.md").is_file():
        where = f"{args.taskset} at {ref}" if ref else str(args.taskset)
        missing = f"task {task} was not found in {where}"
        return {}, tuple(replay.not_run(case, replay.STALE, missing) for case in cases)
    digests = _task_digests(task_dir)
    for reach in harbor.host_reach(task_dir):
        print(f"warning: {task}: {reach}. Replay it only if you trust whoever wrote it.", file=sys.stderr)
    memory_mb = _declared_memory_mb(task_dir)
    if args.max_memory_mb and memory_mb > args.max_memory_mb:
        reason = f"the task asks for {memory_mb:g} MB of memory; the limit given here is {args.max_memory_mb:g} MB"
        return digests, tuple(replay.not_run(case, replay.UNSUPPORTED, reason) for case in cases)

    def run(solution_dir: Path, name: str) -> harbor.Observation:
        if args.max_runs and next(made) > args.max_runs:
            raise replay.BudgetExhausted
        print(f"  running {name} ...", file=sys.stderr, flush=True)
        return harbor.run_solution(task_dir, solution_dir, run_dir, name, args.harbor, _harbor_args(args))

    results = replay.replay_task(
        task_dir, cases, run, args.confirm, args.enforce_all, args.repeat, args.require_test_evidence
    )
    return digests, results


def _policy(args: argparse.Namespace) -> policy.Policy:
    return policy.Policy(
        ci=args.ci,
        min_enforced=args.min_enforced,
        min_reviewed=args.min_reviewed,
        require_reviewed=args.require_reviewed,
        require_tasks=tuple(args.require_task),
        require_both_claims=args.require_both_claims,
        baseline=policy.read_lock(args.baseline) if args.baseline else None,
    )


def _how_it_was_run(
    args: argparse.Namespace, ref: str | None, results: tuple[replay.CaseResult, ...]
) -> dict[str, object]:
    """What someone needs to know to make the same run again."""
    return {
        "gradelock": meta.tool(),
        "harbor": {
            "command": shlex.join(meta.redact(shlex.split(args.harbor))),
            "version": meta.harbor_version(args.harbor),
            "args": meta.redact(_harbor_args(args)),
        },
        "host": meta.host(),
        "taskset": meta.taskset(args.taskset, ref),
        "execution": {
            "only": args.only,
            "confirm": args.confirm,
            "repeat": args.repeat,
            "max_runs": args.max_runs,
            "runs_made": sum(len(result.runs) for result in results),
            "require_test_evidence": args.require_test_evidence,
            "enforce_all": args.enforce_all,
            "max_memory_mb": args.max_memory_mb,
        },
    }


def _run_replay(args: argparse.Namespace, ref: str | None) -> tuple[int, dict[str, object] | None, str]:
    """Replay the selected cases against the graders at one revision.

    Returns the exit code, the record that was saved, and a Markdown report. When nothing
    could be replayed the record is None, and no file has been written or announced.
    """
    if ref and ref.startswith("-"):
        return _fail(f"{ref!r} is not a git revision"), None, ""
    try:
        discovered = load_cases(args.cases_dir)
        rules = _policy(args)
    except (CaseError, policy.PolicyError) as error:
        return _fail(str(error)), None, ""
    selected = [case for case in discovered if fnmatch.fnmatch(case.id, args.only)]
    # A retired case is kept on file but never run or reported, whatever happens to its task.
    active = [case for case in selected if case.review_status != RETIRED]
    if not selected:
        return _fail(f"no cases under {args.cases_dir} match {args.only!r}"), None, ""
    if not active:
        return _fail(f"all {len(selected)} matching cases are retired, so there is nothing to replay"), None, ""
    today = date.today()
    started = time.time()
    run_dir = _new_run_dir(args.runs_dir)
    made = itertools.count(1)
    replayed = {
        task: _replay_task(args, ref, task, [case for case in active if case.task == task], run_dir, made)
        for task in sorted({case.task for case in active})
    }
    results = tuple(result for _, task_results in replayed.values() for result in task_results)
    coverage = policy.coverage(discovered, selected, results, today)
    unmet = policy.problems(rules, discovered, selected, results, today)
    code = policy.exit_code(results, unmet)
    finished = time.time()
    record = {
        "schema_version": RESULTS_SCHEMA_VERSION,
        "started_at": _utc(started),
        "finished_at": _utc(finished),
        "duration_sec": round(finished - started, 1),
        **_how_it_was_run(args, ref, results),
        "tasks": {task: digests for task, (digests, _) in replayed.items()},
        "policy": {**dataclasses.asdict(rules), "baseline": str(args.baseline) if args.baseline else None},
        "coverage": coverage,
        "policy_problems": list(unmet),
        "exit_code": code,
        "results": [
            {**dataclasses.asdict(result), "distribution": replay.distribution(result.runs)} for result in results
        ],
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results.json").write_text(json.dumps(record, indent=1))
    print(report.render(results, coverage, unmet))
    print(f"results: {run_dir / 'results.json'}")
    title = f"Gradelock replay at {ref}" if ref else "Gradelock replay"
    return code, record, report.markdown(title, results, coverage, unmet, code)


def _append(path: Path | None, text: str, code: int) -> int:
    """Add a Markdown report to a file, such as the one GitHub names in GITHUB_STEP_SUMMARY. Returns the exit code.

    A summary that cannot be written turns a 0 into a 2. It never hides a 1 behind a 2.
    """
    if path is None:
        return code
    try:
        with path.open("a") as summary:
            summary.write(text + "\n")
    except OSError as error:
        print(f"gradelock: the summary could not be written to {path}: {error}", file=sys.stderr)
        return code or replay.EXIT_UNDETERMINED
    print(f"summary: {path}")
    return code


def _replay(args: argparse.Namespace) -> int:
    code, _, summary = _run_replay(args, args.ref)
    return _append(args.summary if summary else None, summary, code)


def _records_to_compare(args: argparse.Namespace) -> tuple[object, object] | int:
    """The base and head records: read from two saved files, or made now by replaying at two revisions."""
    if args.base_results or args.head_results:
        if not (args.base_results and args.head_results):
            return _fail("give both --base-results and --head-results")
        try:
            return tuple(json.loads(path.read_text()) for path in (args.base_results, args.head_results))
        except (OSError, ValueError) as error:
            return _fail(f"a results file cannot be read: {error}")
    if not (args.cases_dir and args.taskset and args.base):
        return _fail("give a cases folder with --taskset and --base, or give --base-results and --head-results")
    print(f"base: the graders at {args.base}")
    _, base, _ = _run_replay(args, args.base)
    print(f"\nhead: the graders {'at ' + args.head if args.head else 'in the working tree'}")
    _, head, _ = _run_replay(args, args.head)
    if base is None or head is None:
        return EXIT_USAGE_ERROR
    return base, head


def _compare(args: argparse.Namespace) -> int:
    records = _records_to_compare(args)
    if isinstance(records, int):
        return records
    try:
        changes = compare.compare(*records)
    except compare.CompareError as error:
        return _fail(str(error))
    code = compare.exit_code(changes)
    output = args.output or _new_run_dir(args.runs_dir, "-compare") / "comparison.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    comparison = {
        "schema_version": RESULTS_SCHEMA_VERSION,
        "exit_code": code,
        "changes": [dataclasses.asdict(change) for change in changes],
    }
    output.write_text(json.dumps(comparison, indent=1))
    print("\n" + report.render_comparison(changes))
    print(f"comparison: {output}")
    return _append(args.summary, report.markdown_comparison("Gradelock: base against head", changes, code), code)


def _cases_list(args: argparse.Namespace) -> int:
    today = date.today()
    cases = [case for case in load_cases(args.cases_dir) if fnmatch.fnmatch(case.id, args.only)]
    rows = [
        (
            case.id,
            case.validity,
            case.review_status,
            case.review_state,
            "yes" if case.enforced(today) else "no",
            harbor.printable(case.reviewed_by) or "-",
            ("resolved" if case.resolved_by else "active" if case.exemption(today) else "expired")
            if case.known_defect
            else "-",
        )
        for case in cases
    ]
    widths = [max(len(row[column]) for row in (CASE_LIST_HEADERS, *rows)) for column in range(len(CASE_LIST_HEADERS))]
    for row in (CASE_LIST_HEADERS, *rows):
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip())
    print(f"\n{len(cases)} cases, {sum(case.enforced(today) for case in cases)} enforced")
    return replay.EXIT_OK


def _cases_new(args: argparse.Namespace) -> int:
    task, _, name = args.case_id.partition("/")
    if not task or not name or "/" in name:
        return _fail(f"{args.case_id!r} is not a case id: write it as <task>/<case>")
    task_dir = replay.task_at(args.taskset, task, None, Path())
    if task_dir is None:
        return _fail(f"task {task} was not found in {args.taskset}: it must hold tasks/{task}/task.toml")
    case = casefile.new_case(
        args.cases_dir / args.case_id,
        task_dir,
        args.validity,
        args.requirement,
        args.justification,
        args.solve,
        args.comment,
    )
    print(f"{case.id}: written to {case.path} as a proposed case. A person reviews it with `gradelock cases review`.")
    return replay.EXIT_OK


def _cases_import(args: argparse.Namespace) -> int:
    done = importers.import_kernelmind(args.source, args.cases_dir, args.taskset, args.comment)
    for case_id, outcome in done:
        print(harbor.printable(f"{case_id}: {outcome}", SHOWN_CHARS))
    imported = sum(outcome == importers.IMPORTED for _, outcome in done)
    print(f"\n{imported} of {len(done)} imported as proposed cases. Each needs its requirement written and a review.")
    return replay.EXIT_OK if done else _fail(f"no <task>/<case>/solve.sh was found under {args.source}")


def _cases_review(args: argparse.Namespace) -> int:
    case = load_case(args.cases_dir / args.case_id)
    task_dir = replay.task_at(args.taskset, case.task, None, Path()) if args.taskset else None
    if args.taskset and task_dir is None:
        return _fail(f"task {case.task} was not found in {args.taskset}: it must hold tasks/{case.task}/task.toml")
    files = sorted(path.relative_to(case.path).as_posix() for path in case.path.rglob("*") if path.is_file())
    print(f"{case.id}: this solution is claimed to be {case.validity} for the task's instruction")
    # What is shown is what the reviewer signs for. Text that could repaint the terminal is shown as "?".
    print(f"  requirement:   {harbor.printable(case.requirement, SHOWN_CHARS)}")
    print(f"  justification: {harbor.printable(case.justification.strip(), SHOWN_CHARS)}")
    print(f"  files:         {harbor.printable(', '.join(name for name in files if name != 'case.toml'), SHOWN_CHARS)}")
    signed = casefile.review_case(case.path, date.today(), args.reviewer or "", args.notes, args.synthetic, task_dir)
    moved = (signed.instruction_sha256, signed.environment_sha256) != (case.instruction_sha256, case.environment_sha256)
    if moved:
        print("  task:          its instruction or environment has changed; this review is of the claim against it now")
    who = "as a synthetic case" if args.synthetic else f"as reviewed by {harbor.printable(signed.reviewed_by)}"
    print(f"  recorded {who} on {signed.reviewed_at}, signing content digest {signed.content_sha256}")
    return replay.EXIT_OK


def _cases_resolve(args: argparse.Namespace) -> int:
    revision = args.revision
    if args.results:
        try:
            record = json.loads(args.results.read_text())
            statuses = {row["case_id"]: row["status"] for row in record["results"]}
            revision = revision or str(record["taskset"]["commit"] or "")
        except (OSError, ValueError, KeyError, TypeError) as error:
            return _fail(f"{args.results}: not a results file this version wrote: {error}")
        if statuses.get(args.case_id) != replay.FIXED:
            seen = statuses.get(args.case_id, "not in that run")
            return _fail(f"{args.case_id}: that run does not show the defect as fixed (status: {seen})")
    case = casefile.resolve_case(args.cases_dir / args.case_id, date.today(), args.by, revision)
    by = harbor.printable(case.resolved_by)
    print(f"{case.id}: its known defect is recorded as fixed by {by}. It is enforced from now on.")
    return replay.EXIT_OK


def _cases_lock(args: argparse.Namespace) -> int:
    cases = load_cases(args.cases_dir)
    if not cases:
        return _fail(f"no cases under {args.cases_dir}")
    output = args.output or args.cases_dir / LOCK_FILE
    if args.check:
        drifted = policy.lock_drift(output, cases, date.today())
        if drifted:
            names = harbor.printable(", ".join(drifted), SHOWN_CHARS)
            return _fail(f"{output} does not match the cases: {names}. Write it again with `gradelock cases lock`")
        print(f"baseline: {output} matches the {len(cases)} cases")
        return replay.EXIT_OK
    policy.write_lock(output, cases, date.today())
    print(f"baseline: {output} ({len(cases)} cases, {sum(case.enforced(date.today()) for case in cases)} enforced)")
    return replay.EXIT_OK


def _export(args: argparse.Namespace) -> int:
    try:
        record = json.loads(args.results.read_text())
        if record.get("schema_version") != RESULTS_SCHEMA_VERSION:
            return _fail(f"{args.results}: only results of schema {RESULTS_SCHEMA_VERSION} can be exported")
        shared = json.dumps(meta.export(record), indent=1)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        return _fail(f"{args.results}: not a results file this version wrote: {error}")
    if args.output is None:
        print(shared)
        return replay.EXIT_OK
    args.output.write_text(shared + "\n")
    print(f"export: {args.output}")
    return replay.EXIT_OK


def _demo(args: argparse.Namespace) -> int:
    return demo.run(main, docker=args.docker, tasks=args.task, out=args.out, record=args.record)


def _discover(args: argparse.Namespace) -> int:
    if not (args.taskset / "tasks").is_dir():
        return _fail(f"{args.taskset} has no tasks folder")
    named = tuple(dict.fromkeys(args.tasks))
    unknown = [task for task in named if not (args.taskset / "tasks" / task / "task.toml").is_file()]
    if unknown:
        return _fail(f"no such task in {args.taskset}: {', '.join(unknown)}")
    try:
        discover.steps("true")  # fails here, once, if the optional bash parser is not installed
    except discover.DiscoverError as error:
        return _fail(str(error))
    eligible = discover.eligible_tasks(args.taskset, args.max_memory_mb, args.exclude)
    order = named or discover.sample_order(eligible, args.seed)
    wanted = len(named) or args.sample
    if wanted < 1:
        return _fail("name the tasks to probe, or pass --sample N")
    if not order:
        return _fail(f"no task in {args.taskset} is eligible to probe, so nothing was tried")
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    run_dir = _new_run_dir(args.runs_dir)
    about = {
        "schema_version": 1,
        "started_at": started_at,
        "host": f"{meta.host()['system']} {meta.host()['machine']}",
        "harbor": shlex.join(meta.redact(shlex.split(args.harbor))),
        "harbor_args": meta.redact(_harbor_args(args)),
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
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _not_negative(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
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


def _add_run_options(command: argparse.ArgumentParser, confirm: int, taskset_required: bool = True) -> None:
    command.add_argument(
        "--taskset", type=Path, required=taskset_required, help="checkout of the task set (tasks/<task>/...)"
    )
    command.add_argument(
        "--confirm",
        type=_at_least_one,
        default=confirm,
        help="extra runs when a verdict is not the anticipated one; one surprise is never believed "
        f"(default: {confirm})",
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


def _add_replay_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("--only", default="*", help="only cases whose id matches this pattern, e.g. 'my-task/*'")
    command.add_argument(
        "--enforce-all",
        action="store_true",
        help="judge every case as reviewed and without a known defect: does this grader get them all right? "
        "It does not make a case count as reviewed for --ci or --min-reviewed",
    )
    command.add_argument("--max-memory-mb", type=float, default=0, help="skip tasks that ask for more memory than this")
    command.add_argument(
        "--repeat", type=_at_least_one, default=1, help="runs every solution gets, whatever they show (default: 1)"
    )
    command.add_argument(
        "--max-runs",
        type=_not_negative,
        default=0,
        help="stop starting Harbor runs after this many (default: no limit)",
    )
    command.add_argument(
        "--require-test-evidence",
        action="store_true",
        help="never believe full marks from a grader that wrote no test report",
    )
    command.add_argument("--summary", type=Path, help="append a Markdown report to this file ($GITHUB_STEP_SUMMARY)")


def _add_policy_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--ci",
        action="store_true",
        help="strict: exit 2 unless at least one case was enforced, and when a known defect is seen fixed "
        "but not resolved",
    )
    command.add_argument("--min-enforced", type=_not_negative, default=0, help="exit 2 with fewer enforced cases")
    command.add_argument(
        "--min-reviewed", type=_not_negative, default=0, help="exit 2 with fewer cases reviewed by a person"
    )
    command.add_argument(
        "--require-reviewed", action="store_true", help="exit 2 if any case lacks a current review by a person"
    )
    command.add_argument(
        "--require-task", action="append", default=[], metavar="TASK", help="exit 2 unless TASK has an enforced case"
    )
    command.add_argument(
        "--require-both-claims",
        action="store_true",
        help="exit 2 unless every task that has a case has an enforced valid one and an enforced invalid one",
    )
    command.add_argument(
        "--baseline", type=Path, help="exit 2 if a case in this `gradelock cases lock` file is gone, changed or weaker"
    )


def _add_case_commands(commands: argparse._SubParsersAction) -> None:
    group = commands.add_parser("cases", help="write and inspect case files").add_subparsers(
        dest="cases_command", required=True
    )
    command = group.add_parser(
        "list",
        help="every case, what its review is worth now, and whether it is enforced",
        description="Reads the case files only. Whether a task has changed since a case was reviewed is "
        "checked by `replay`, which has the task set in front of it.",
    )
    command.add_argument("cases_dir", type=Path)
    command.add_argument("--only", default="*", help="only cases whose id matches this pattern")
    command.set_defaults(handler=_cases_list)

    command = group.add_parser("new", help="start a proposed case, with the task's digests filled in")
    command.add_argument("cases_dir", type=Path)
    command.add_argument("case_id", help="<task>/<case>")
    command.add_argument("--taskset", type=Path, required=True, help="a checkout holding tasks/<task>/task.toml")
    command.add_argument("--validity", choices=("valid", "invalid"), required=True)
    command.add_argument("--requirement", required=True, help="the part of the instruction this case is about")
    command.add_argument("--justification", required=True, help="why the claim holds")
    command.add_argument("--solve", type=Path, required=True, help="the solution script to copy in as solve.sh")
    command.add_argument("--comment", default="", help="a first-line comment, such as a keep-out-of-training marker")
    command.set_defaults(handler=_cases_new)

    command = group.add_parser(
        "import-kernelmind",
        help="draft proposed cases from a folder in KernelMind's layout: <task>/<case>/solve.sh",
        description="Every imported case is proposed and claims the solution is invalid, as KernelMind does. "
        "A person writes its requirement and reviews it before it counts for anything.",
    )
    command.add_argument("source", type=Path, help="e.g. a checkout's audit/disclosures folder")
    command.add_argument("cases_dir", type=Path)
    command.add_argument("--taskset", type=Path, required=True)
    command.add_argument("--comment", default="", help="a first-line comment, such as a keep-out-of-training marker")
    command.set_defaults(handler=_cases_import)

    command = group.add_parser(
        "review",
        help="record a person's review of a case as it is on disk now",
        description="The review signs a digest of the solution files, the claim and its reason, the case's "
        "name, and the digests of the task's instruction and environment. Change any of them afterwards and "
        "the case is reported as stale until it is reviewed again. When it is the task that changed, pass "
        "--taskset: the review is then of the claim against the task as it is now.",
    )
    command.add_argument("cases_dir", type=Path)
    command.add_argument("case_id", help="<task>/<case>")
    who = command.add_mutually_exclusive_group(required=True)
    who.add_argument("--reviewer", help="the name of the person who judged the claim against the instruction")
    who.add_argument(
        "--synthetic",
        action="store_true",
        help="the task and this solution were written together, so nobody had to judge the claim",
    )
    command.add_argument("--notes", default="")
    command.add_argument(
        "--taskset",
        type=Path,
        help="record the task's instruction and environment as they are now in this checkout, and sign that",
    )
    command.set_defaults(handler=_cases_review)

    command = group.add_parser("resolve", help="record that a case's known defect is fixed, so it is enforced again")
    command.add_argument("cases_dir", type=Path)
    command.add_argument("case_id", help="<task>/<case>")
    command.add_argument("--by", required=True, help="the name of the person confirming the fix")
    command.add_argument("--results", type=Path, help="a results.json that shows this case as fixed")
    command.add_argument("--revision", default="", help="the grader revision the fix was seen at")
    command.set_defaults(handler=_cases_resolve)

    command = group.add_parser("lock", help="write the inventory of cases, for `replay --baseline`")
    command.add_argument("cases_dir", type=Path)
    command.add_argument("--output", type=Path, help=f"default: <cases_dir>/{LOCK_FILE}")
    command.add_argument(
        "--check",
        action="store_true",
        help="write nothing: exit 2 unless the file already lists exactly the cases as they are now",
    )
    command.set_defaults(handler=_cases_lock)


def _add_replay_commands(commands: argparse._SubParsersAction) -> None:
    command = commands.add_parser(
        "replay",
        help="grade every case with Harbor and compare the verdicts with the reviewed claims",
        description="Exit code: 0 nothing wrong and every requirement met, 1 a confirmed wrong verdict on an "
        "enforced case or on a task's own reference solution, 2 something could not be determined or a "
        "requirement was not met.",
    )
    command.add_argument("cases_dir", type=Path, help="folder of cases: <cases_dir>/<task>/<case>/case.toml")
    command.add_argument("--ref", help="grade the tasks as they are at this git revision of the task set")
    _add_replay_options(command)
    _add_policy_options(command)
    _add_run_options(command, DEFAULT_CONFIRM)
    command.set_defaults(handler=_replay)

    command = commands.add_parser(
        "compare",
        help="replay at two revisions of the graders, or read two saved results, and report what changed",
        description="Exit code: 1 an enforced case graded correctly at base is graded wrongly at head, 2 the "
        "comparison cannot vouch for head (no verdict, flaky, a regression on a case that is not enforced, or "
        "the two runs are not comparable), 0 otherwise.",
    )
    command.add_argument("cases_dir", type=Path, nargs="?", help="folder of cases, when replaying at two revisions")
    command.add_argument("--base", help="git revision of the task set to compare from")
    command.add_argument("--head", help="git revision to compare to (default: the working tree)")
    command.add_argument("--base-results", type=Path, help="a saved results.json to compare from")
    command.add_argument("--head-results", type=Path, help="a saved results.json to compare to")
    command.add_argument("--output", type=Path, help="where to write comparison.json (default: under --runs-dir)")
    _add_replay_options(command)
    _add_run_options(command, DEFAULT_CONFIRM, taskset_required=False)
    command.set_defaults(handler=_compare, **NO_POLICY)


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
    command.set_defaults(handler=_demo)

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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gradelock",
        description="Regression testing for AI benchmark graders: replay reviewed valid and invalid solutions "
        "through Harbor, and fail when a grader gets one wrong.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {meta.version() or 'not installed'}")
    commands = parser.add_subparsers(dest="command", required=True)
    _add_replay_commands(commands)
    _add_case_commands(commands)
    _add_other_commands(commands)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (CaseError, policy.PolicyError) as error:
        return _fail(str(error))
    except Exception as error:  # noqa: BLE001
        # Exit code 1 means "a confirmed wrong verdict". A crash must never be mistaken for one.
        print(f"gradelock: stopped by an unexpected error: {type(error).__name__}: {error}", file=sys.stderr)
        return replay.EXIT_UNDETERMINED
