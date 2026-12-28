"""The `replay` and `compare` commands: run the cases, save the record, and report what changed."""

from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import hashlib
import json
import shlex
import sys
import time
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from time import monotonic

from gradelock import compare, context, evidence, harbor, meta, policy, records, replay, report
from gradelock.cases import RETIRED, Case, CaseError, file_digest, load_cases, tree_digest
from gradelock.cli_common import (
    EXIT_USAGE_ERROR,
    add_run_options,
    append,
    at_least_one,
    fail,
    harbor_args,
    new_run_dir,
    not_negative,
    seconds,
    seconds_above_zero,
)
from gradelock.evidence import EvidencePolicy
from gradelock.policy import Policy
from gradelock.records import write_whole

DEFAULT_CONFIRM = 2
RESULTS_SCHEMA_VERSION = records.SCHEMA_VERSION
NO_POLICY = {
    "ci": False,
    "min_enforced": 0,
    "min_reviewed": 0,
    "require_reviewed": False,
    "require_task": [],
    "require_both_claims": False,
    "baseline": None,
    "require_target_evidence": False,
    "require_context": False,
}
PARTIAL_RESULTS = "results.partial.json"  # never `results.json`: nothing that looks for a result finds it
INTERRUPTED = "the run was interrupted before this case was judged"
# What only a replay can obey, and what each is when nobody gave it. With two saved records the replays are over.
REPLAY_ONLY = {
    "allow_reward_only": False,
    "require_test_evidence": False,
    "require_complete_reports": False,
    "enforce_all": False,
    "repeat": 1,
    "only": "*",
    "max_runs": 0,
    "max_seconds": 0,
    "max_memory_mb": 0,
    "build": False,
}
CONTRADICTIONS = (
    (
        "allow_reward_only",
        "require_test_evidence",
        "--allow-reward-only and --require-test-evidence ask for opposite things",
    ),
)
NOT_THE_SOLUTIONS_SETTINGS = ("verifier", "metadata")  # tables of task.toml that say nothing about how a solution runs


def _utc(seconds: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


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
    image = str(_task_environment(task_dir).get("docker_image", ""))
    settings = context.settings(task_dir)
    return {
        "instruction_sha256": file_digest(task_dir / "instruction.md"),
        "environment_sha256": tree_digest(task_dir / "environment"),
        "tests_sha256": tree_digest(task_dir / "tests"),
        "solution_sha256": tree_digest(task_dir / "solution"),
        "task_toml_sha256": file_digest(task_toml) if task_toml.is_file() else None,
        "settings_sha256": _settings_digest(task_dir),
        # Without --build Harbor pulls this image. Its tag can be moved, so it is recorded, not trusted.
        "docker_image": image,
        # Named by tag, the image can be replaced under the same name without anything here changing.
        "docker_image_pinned": context.image_is_pinned(image),
        # Harbor removes the image when a trial ends, so the digest it ran cannot be looked up afterwards.
        "docker_image_digest": None,
        # The run settings by name, and one digest of them: what a case's own [context] is set against.
        "context": settings,
        "context_sha256": context.fingerprint(settings) if settings is not None else None,
    }


def _evidence_policy(args: argparse.Namespace) -> EvidencePolicy:
    """The run's evidence policy, from its flags. Only --simulation gives a recording played back a status."""
    recordings = evidence.SIMULATED if args.simulation else evidence.REFUSED
    return EvidencePolicy(
        require_tests=not args.allow_reward_only, require_complete=args.require_complete_reports, recordings=recordings
    )


@dataclass
class _Spent:
    """What one invocation has used of what it was given. The one thing here that changes as runs are made."""

    ends: float | None  # on the monotonic clock: when --max-seconds runs out. None when there is no limit
    runs: int = 0
    harbor_starts: bool = True  # False once Harbor has failed to start a trial after every attempt


def _allowance(args: argparse.Namespace, spent: _Spent) -> tuple[float, int]:
    """How long the next Harbor run may take, and how often it may be started. BudgetExhausted when it may not be."""
    spent.runs += 1
    left = None if spent.ends is None else spent.ends - monotonic()
    if (args.max_runs and spent.runs > args.max_runs) or (left is not None and left <= 0):
        raise replay.BudgetExhausted
    deadline = args.trial_timeout if left is None else min(args.trial_timeout, left)
    # A harness that could not start a trial in three attempts is down. Trying every later run three times,
    # with the pauses between, is measured at about 88 s a run for nothing.
    return deadline, harbor.START_ATTEMPTS if spent.harbor_starts else 1


TaskResults = tuple[dict[str, object], tuple[replay.CaseResult, ...]]


def _replay_task(
    args: argparse.Namespace, ref: str | None, task: str, cases: list[Case], run_dir: Path, spent: _Spent
) -> TaskResults:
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
        deadline, attempts = _allowance(args, spent)
        print(f"  running {name} ...", file=sys.stderr, flush=True)
        seen = harbor.run_solution(
            task_dir, solution_dir, run_dir, name, args.harbor, harbor_args(args), deadline, attempts
        )
        spent.harbor_starts = spent.harbor_starts and not seen.never_started
        return seen

    results = replay.replay_task(
        task_dir,
        cases,
        run,
        args.confirm,
        args.enforce_all,
        args.repeat,
        rules=_evidence_policy(args),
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
        require_target_evidence=args.require_target_evidence,
        require_context=args.require_context,
        require_fresh_trials=_evidence_policy(args).recordings == evidence.REFUSED,
    )


def _how_it_was_run(
    args: argparse.Namespace, ref: str | None, results: tuple[replay.CaseResult, ...]
) -> dict[str, object]:
    """What someone needs to know to make the same run again."""
    rules = _evidence_policy(args)
    runs = [run for result in results for run in result.runs]
    return {
        "gradelock": {**meta.tool(), "verdict_engine": replay.VERDICT_ENGINE},
        "harbor": {
            "command": shlex.join(meta.redact(shlex.split(args.harbor))),
            "version": meta.harbor_version(args.harbor),
            "args": meta.redact(harbor_args(args)),
        },
        "host": meta.host(),
        "taskset": meta.taskset(args.taskset, ref),
        "execution": {
            "only": args.only,
            "confirm": args.confirm,
            "repeat": args.repeat,
            "max_runs": args.max_runs,
            "max_seconds": args.max_seconds,
            "trial_timeout_sec": args.trial_timeout,
            "runs_made": len(runs),
            # Of those, recordings a stand-in played back. A gate that means anything has none.
            "recorded_runs": sum(run.observation.recorded for run in runs),
            "fresh_runs": sum(not run.observation.recorded for run in runs),
            # The evidence policy (gradelock.evidence). The first two keep the names 0.2.0 gave them.
            "require_test_evidence": rules.require_tests,
            "require_complete_reports": rules.require_complete,
            "recordings": rules.recordings,
            "require_target_evidence": args.require_target_evidence,
            "require_context": args.require_context,
            "enforce_all": args.enforce_all,
            "max_memory_mb": args.max_memory_mb,
        },
    }


def _to_replay(args: argparse.Namespace, ref: str | None) -> tuple[list[Case], list[Case], list[Case], Policy] | str:
    """The cases found, selected and to be run, and the rules for the run; or why nothing can be replayed."""
    if ref and ref.startswith("-"):
        return f"{ref!r} is not a git revision"
    for one, other, why in CONTRADICTIONS:
        if getattr(args, one) and getattr(args, other):
            return f"{why}: give one of them"
    try:
        discovered = load_cases(args.cases_dir)
        rules = _policy(args)
    except (CaseError, policy.PolicyError) as error:
        return str(error)
    selected = [case for case in discovered if fnmatch.fnmatch(case.id, args.only)]
    # A retired case is kept on file but never run or reported, whatever happens to its task.
    active = [case for case in selected if case.review_status != RETIRED]
    if not selected:
        return f"no cases under {args.cases_dir} match {args.only!r}"
    if not active:
        return f"all {len(selected)} matching cases are retired, so there is nothing to replay"
    return discovered, selected, active, rules


def _replay_tasks(
    args: argparse.Namespace, ref: str | None, active: list[Case], run_dir: Path
) -> tuple[dict[str, TaskResults], str]:
    """Replay each task's cases in turn. Returns what each gave, and what an interrupt left, if there was one.

    An interrupt ends the run. What was judged before it is kept. Every case of the task it struck, and
    of the tasks after, is marked as not judged: a task's results are only ever whole.
    """
    spent = _Spent(ends=monotonic() + args.max_seconds if args.max_seconds else None)
    tasks = sorted({case.task for case in active})
    replayed: dict[str, TaskResults] = {}
    for number, task in enumerate(tasks):
        try:
            replayed[task] = _replay_task(
                args, ref, task, [case for case in active if case.task == task], run_dir, spent
            )
        except KeyboardInterrupt as stop:
            for unjudged in tasks[number:]:
                cases = [case for case in active if case.task == unjudged]
                replayed[unjudged] = {}, tuple(replay.not_run(case, replay.SKIPPED, INTERRUPTED) for case in cases)
            return replayed, str(stop) or "no Harbor run was being made"
    return replayed, ""


def _publish(run_dir: Path, record: dict[str, object]) -> tuple[Path, str, str]:
    """Write the record whole or not at all. Returns its path, its text, and why it could not be written."""
    target = run_dir / (PARTIAL_RESULTS if record.get("partial") else "results.json")
    written = json.dumps(record, indent=1)
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        write_whole(target, written)
    except OSError as error:
        return target, written, f"the results could not be written to {target}: {error}"
    return target, written, ""


def _run_replay(args: argparse.Namespace, ref: str | None) -> tuple[int, dict[str, object] | None, str]:
    """Replay the selected cases against the graders at one revision.

    Returns the exit code, the record that was saved, and a Markdown report. The record is
    None when nothing could be replayed, when the run was interrupted, and when the record
    could not be written: then no results file has been announced.
    """
    chosen = _to_replay(args, ref)
    if isinstance(chosen, str):
        return fail(chosen), None, ""
    discovered, selected, active, rules = chosen
    today = date.today()
    started = time.time()
    run_dir = new_run_dir(args.runs_dir)
    replayed, interrupted = _replay_tasks(args, ref, active, run_dir)
    results = tuple(result for _, task_results in replayed.values() for result in task_results)
    coverage = policy.coverage(discovered, selected, results, today)
    unmet = policy.problems(rules, discovered, selected, results, today)
    code = replay.EXIT_UNDETERMINED if interrupted else policy.exit_code(results, unmet)
    finished = time.time()
    record = {
        "schema_version": RESULTS_SCHEMA_VERSION,
        **({"partial": True, "interrupted": interrupted} if interrupted else {}),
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
    target, written, unwritten = _publish(run_dir, record)
    evidence_rules = _evidence_policy(args)
    print(report.render(results, coverage, unmet, evidence_rules))
    by_tag = [task for task, (digests, _) in replayed.items() if digests.get("docker_image_pinned") is False]
    if by_tag and not args.build:  # with --build the image is built here, and the one named is not used
        names = "1 task names its image" if len(by_tag) == 1 else f"{len(by_tag)} tasks name their image"
        print(f"note: {names} by tag, not by digest. If a tag is moved to another image, nothing here can tell.")
    if unwritten:
        return fail(unwritten), None, ""
    if interrupted:
        kept = f"What was judged before that is in {target}, marked partial: nothing reads it as a result"
        return fail(f"interrupted before it finished: no verdict. {interrupted}. {kept}"), None, ""
    print(f"results: {target}")
    title = f"Gradelock replay at {ref}" if ref else "Gradelock replay"
    # What is handed on is what the file holds, read back: the same record whether it is compared now or later.
    return code, json.loads(written), report.markdown(title, results, coverage, unmet, code, evidence_rules)


def _replay(args: argparse.Namespace) -> int:
    code, _, summary = _run_replay(args, args.ref)
    return append(args.summary if summary else None, summary, code)


def _records_to_compare(args: argparse.Namespace) -> tuple[object, object] | int:
    """The base and head records: read from two saved files, or made now by replaying at two revisions."""
    if args.base_results or args.head_results:
        if not (args.base_results and args.head_results):
            return fail("give both --base-results and --head-results")
        ignored = [f"--{name.replace('_', '-')}" for name, unset in REPLAY_ONLY.items() if getattr(args, name) != unset]
        if ignored:
            return fail(
                f"{ignored[0]} changes how a replay is made, and these two records are made already: leave it out"
            )
        try:
            return records.load(args.base_results, "the base"), records.load(args.head_results, "the head")
        except records.RecordError as error:
            return fail(str(error))
    if not (args.cases_dir and args.taskset and args.base):
        return fail("give a cases folder with --taskset and --base, or give --base-results and --head-results")
    print(f"base: the graders at {args.base}")
    _, base, _ = _run_replay(args, args.base)
    if base is None:  # nothing to compare the head with, and an interrupt means stop
        return EXIT_USAGE_ERROR
    print(f"\nhead: the graders {'at ' + args.head if args.head else 'in the working tree'}")
    _, head, _ = _run_replay(args, args.head)
    if head is None:
        return EXIT_USAGE_ERROR
    return base, head


def _compare(args: argparse.Namespace) -> int:
    found = _records_to_compare(args)
    if isinstance(found, int):
        return found
    base, head = found
    strict = args.strict or args.require_comparable_cases
    head_must_pass = args.strict or args.require_head_pass
    simulated = compare.simulations(base, head)
    if simulated and not args.simulation:
        return fail(
            f"{'; '.join(simulated)}. That makes it a simulation: what changed between the two is no evidence of a "
            "regression or of a fix. To compare them as a demonstration, pass --simulation"
        )
    try:
        changes = compare.compare(base, head, strict)
    except compare.CompareError as error:
        return fail(str(error))
    unsaid = compare.unsaid(base, head)  # under --ci a requirement not met; otherwise a note
    unmet = (*compare.violations(changes, strict), *(unsaid if strict else ()))
    code = compare.exit_code(changes, unmet, head_must_pass)
    remarks = () if strict else (*unsaid, *compare.notes(base, head))
    counts = compare.summary(changes, unmet)
    output = args.output or new_run_dir(args.runs_dir, "-compare") / "comparison.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    comparison = {
        "schema_version": RESULTS_SCHEMA_VERSION,
        "exit_code": code,
        "simulation": bool(simulated),  # a verdict in one of the records rests on a recording played back
        "policy": {"require_comparable_cases": strict, "require_head_pass": head_must_pass},
        "summary": counts,
        "notes": list(remarks),
        "policy_violations": list(unmet),
        "head_failures": list(compare.head_failures(changes)),
        "changes": [dataclasses.asdict(change) for change in changes],
    }
    write_whole(output, json.dumps(comparison, indent=1))
    print(
        "\n"
        + (f"{report.SIMULATION}\n\n" if simulated else "")
        + report.render_comparison(changes, counts, remarks, unmet)
    )
    print(f"comparison: {output}")
    title = "Gradelock: base against head" + (
        " (SIMULATION: no evidence about a grader as it is now)" if simulated else ""
    )
    return append(args.summary, report.markdown_comparison(title, changes, code, counts, remarks, unmet), code)


def add_budget_options(command: argparse.ArgumentParser) -> None:
    """How many Harbor runs a command may make, and how long each and all of them may take."""
    command.add_argument(
        "--repeat", type=at_least_one, default=1, help="runs every solution gets, whatever they show (default: 1)"
    )
    command.add_argument(
        "--max-runs",
        type=not_negative,
        default=0,
        help="stop starting Harbor runs after this many (default: no limit)",
    )
    command.add_argument(
        "--max-seconds",
        type=seconds,
        default=0,
        metavar="SECONDS",
        help="start no Harbor run once this much time has gone by, and give the one running then only what is "
        "left of it. Cases not reached are not judged, and the run exits 2 (default: no limit)",
    )
    command.add_argument(
        "--trial-timeout",
        type=seconds_above_zero,
        default=harbor.HARBOR_TIMEOUT_SEC,
        metavar="SECONDS",
        help="stop a Harbor run that has not finished after this long. Harbor is asked to stop, so that it takes "
        "its containers down, and is killed if it has not within a minute; containers it leaves are removed. "
        f"Such a run is no verdict (default: {harbor.HARBOR_TIMEOUT_SEC:.0f})",
    )


def _add_replay_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("--only", default="*", help="only cases whose id matches this pattern, e.g. 'my-task/*'")
    command.add_argument(
        "--enforce-all",
        action="store_true",
        help="judge every case as reviewed and without a known defect: does this grader get them all right? "
        "It does not make a case count as reviewed for --ci or --min-reviewed",
    )
    command.add_argument("--max-memory-mb", type=float, default=0, help="skip tasks that ask for more memory than this")
    add_budget_options(command)
    command.add_argument(
        "--allow-reward-only",
        action="store_true",
        help="compatibility mode for a grader that writes a reward and no test report: believe its full marks on "
        "the reward alone. Such a grader can show a false accept and can never show a rejection",
    )
    command.add_argument(
        "--require-test-evidence",
        action="store_true",
        help="does nothing: full marks have needed a test report since 0.3.0. Kept so older command lines still run",
    )
    command.add_argument(
        "--require-complete-reports",
        action="store_true",
        help="believe no verdict from a test report with a gap: a test that did not run (skipped, pending, other), "
        "an id listed more than once, a test the reference solution's report lists and this one lacks, or one it "
        "lists and the reference's does not. Not for a grader that stops at its first failure",
    )
    command.add_argument(
        "--simulation",
        action="store_true",
        help="for demonstrations and for testing Gradelock itself: give a recording played back by a stand-in for "
        "Harbor a status, as if it were a trial run now. Without this a recording is never a verdict. With it, it "
        "still confirms nothing: the report and the record say so, `compare` reads such a record only with "
        "--simulation, and `cases resolve` refuses it",
    )
    command.add_argument("--summary", type=Path, help="append a Markdown report to this file ($GITHUB_STEP_SUMMARY)")


def _add_policy_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--ci",
        action="store_true",
        help="strict, for a job that gates a merge: exit 2 unless at least one case was enforced, and when a known "
        "defect is seen fixed but not resolved. A recording played back is no verdict with or without this option",
    )
    command.add_argument("--min-enforced", type=not_negative, default=0, help="exit 2 with fewer enforced cases")
    command.add_argument(
        "--min-reviewed", type=not_negative, default=0, help="exit 2 with fewer cases reviewed by a person"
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
        "--require-target-evidence",
        action="store_true",
        help="exit 2 unless every enforced case is graded correctly through tests it names itself: a case with "
        "no [expectation] shows only that the reward came out right, not why",
    )
    command.add_argument(
        "--require-context",
        action="store_true",
        help="exit 2 unless every enforced case ran under the run settings it has on record (image, CPUs, memory, "
        "time limits: its [context]); after a change, a person acknowledges it with `gradelock cases revalidate`",
    )
    command.add_argument(
        "--baseline", type=Path, help="exit 2 if a case in this `gradelock cases lock` file is gone, changed or weaker"
    )


def add_commands(commands: argparse._SubParsersAction) -> None:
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
    add_run_options(command, DEFAULT_CONFIRM)
    command.set_defaults(handler=_replay)

    command = commands.add_parser(
        "compare",
        help="replay at two revisions of the graders, or read two saved results, and report what changed",
        description="Exit code: 1 an enforced case graded correctly at base is graded wrongly at head (with "
        "--require-head-pass: or the head run failed on any case), 2 the comparison cannot vouch for head (no "
        "verdict, flaky, a case that is new and fails, removed or no longer enforced, a regression on a case that "
        "is not enforced, runs that are not comparable, or no case in both records), 0 otherwise.",
    )
    command.add_argument("cases_dir", type=Path, nargs="?", help="folder of cases, when replaying at two revisions")
    command.add_argument("--base", help="git revision of the task set to compare from")
    command.add_argument("--head", help="git revision to compare to (default: the working tree)")
    command.add_argument("--base-results", type=Path, help="a saved results.json to compare from")
    command.add_argument("--head-results", type=Path, help="a saved results.json to compare to")
    command.add_argument("--output", type=Path, help="where to write comparison.json (default: under --runs-dir)")
    command.add_argument(
        "--ci",
        dest="strict",
        action="store_true",
        help="strict: the same as --require-comparable-cases with --require-head-pass, and both records must say "
        "of every run that it was a trial and not a recording played back",
    )
    command.add_argument(
        "--require-comparable-cases",
        action="store_true",
        help="exit 2 unless an enforced case is in both records, and if any case is incompatible, removed or no "
        "longer enforced; runs that differ in --repeat, --confirm, --enforce-all, architecture or operating system, "
        "or in the reference solution, are then incompatible too",
    )
    command.add_argument(
        "--require-head-pass",
        action="store_true",
        help="exit 1 if the head run failed on any case, whether or not the base run did: a defect that was "
        "already there, or a case that is new and fails",
    )
    _add_replay_options(command)
    add_run_options(command, DEFAULT_CONFIRM, taskset_required=False)
    command.set_defaults(handler=_compare, **NO_POLICY)
