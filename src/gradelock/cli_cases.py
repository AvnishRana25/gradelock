"""The `cases` commands: list, start, import, review, resolve and lock case files."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
from datetime import date
from pathlib import Path

from gradelock import casefile, context, harbor, importers, policy, records, replay, resolution
from gradelock.cases import MAX_TEST_ID_CHARS, load_case, load_cases
from gradelock.cli_common import SHOWN_CHARS, fail

LOCK_FILE = "gradelock.lock.json"
CASE_LIST_HEADERS = ("case", "claim", "status", "review", "enforced", "names tests", "reviewed by", "known defect")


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
            str(len(case.expectation.names())) if case.expectation else "-",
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
        return fail(f"{args.case_id!r} is not a case id: write it as <task>/<case>")
    task_dir = replay.task_at(args.taskset, task, None, Path())
    if task_dir is None:
        return fail(f"task {task} was not found in {args.taskset}: it must hold tasks/{task}/task.toml")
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
    return replay.EXIT_OK if done else fail(f"no <task>/<case>/solve.sh was found under {args.source}")


def _show_tests(key: str, names: list[object]) -> None:
    """The tests a case names, all of them: what is signed is what was shown."""
    whole = json.dumps(names)
    if len(whole) <= SHOWN_CHARS:
        print(f"  {(key + ':').ljust(14)} {harbor.printable(whole, SHOWN_CHARS)}")
        return
    print(f"  {key}: too many to show on one line, so one to a line")
    for group in names:
        for name in [group] if isinstance(group, str) else ["one of:", *group]:
            print(f"      {harbor.printable(str(name), MAX_TEST_ID_CHARS)}")


def _cases_review(args: argparse.Namespace) -> int:
    case = load_case(args.cases_dir / args.case_id)
    task_dir = replay.task_at(args.taskset, case.task, None, Path()) if args.taskset else None
    if args.taskset and task_dir is None:
        return fail(f"task {case.task} was not found in {args.taskset}: it must hold tasks/{case.task}/task.toml")
    files = sorted(path.relative_to(case.path).as_posix() for path in case.path.rglob("*") if path.is_file())
    print(f"{case.id}: this solution is claimed to be {case.validity} for the task's instruction")
    # What is shown is what the reviewer signs for. Text that could repaint the terminal is shown as "?".
    print(f"  requirement:   {harbor.printable(case.requirement, SHOWN_CHARS)}")
    print(f"  justification: {harbor.printable(case.justification.strip(), SHOWN_CHARS)}")
    print(f"  files:         {harbor.printable(', '.join(name for name in files if name != 'case.toml'), SHOWN_CHARS)}")
    for key, names in case.expectation.signed().items():
        _show_tests(key, names)
    settings = context.settings(task_dir) if task_dir else None
    if settings:  # recorded with the review, and no part of what it signs
        told = ", ".join(f"{name}={value}" for name, value in settings.items())
        print(f"  run settings:  {harbor.printable(told, SHOWN_CHARS)}")
    signed = casefile.review_case(case.path, date.today(), args.reviewer or "", args.notes, args.synthetic, task_dir)
    moved = (signed.instruction_sha256, signed.environment_sha256) != (case.instruction_sha256, case.environment_sha256)
    if moved:
        print("  task:          its instruction or environment has changed; this review is of the claim against it now")
    who = "as a synthetic case" if args.synthetic else f"as reviewed by {harbor.printable(signed.reviewed_by)}"
    print(f"  recorded {who} on {signed.reviewed_at}, signing content digest {signed.content_sha256}")
    return replay.EXIT_OK


def _cases_resolve(args: argparse.Namespace) -> int:
    """Record a known defect as fixed: on a replay record that shows it, or on a person's word, said to be that."""
    if bool(args.results) == args.manual:
        return fail(
            "say what the resolution rests on: --results FILE, a replay record that shows the case as fixed, or "
            "--manual with --reason, your own word for it"
        )
    if args.manual and not args.reason.strip():
        return fail("--manual needs --reason: why the defect is taken to be fixed, with no run to show it")
    case = load_case(args.cases_dir / args.case_id)
    proof = None
    if args.results:
        try:
            record = records.load(args.results)
            proof = resolution.evidence(case, record, hashlib.sha256(args.results.read_bytes()).hexdigest())
        except records.RecordError as error:
            return fail(str(error))
    case = casefile.resolve_case(case.path, date.today(), args.by, args.revision, args.reason, proof)
    by = harbor.printable(case.resolved_by)
    on = "a replay record" if proof else "their word, with no run behind it"
    print(f"{case.id}: its known defect is recorded as fixed by {by}, on {on}. It is enforced from now on.")
    return replay.EXIT_OK


def _cases_revalidate(args: argparse.Namespace) -> int:
    """Record each selected case's run settings as its task has them now. Checks every task first, then writes."""
    selected = [case for case in load_cases(args.cases_dir) if fnmatch.fnmatch(case.id, args.only)]
    if not selected:
        return fail(f"no cases under {args.cases_dir} match {args.only!r}")
    task_dirs = {case.task: replay.task_at(args.taskset, case.task, None, Path()) for case in selected}
    unreadable = sorted(task for task, found in task_dirs.items() if found is None or context.settings(found) is None)
    if unreadable:
        names = harbor.printable(", ".join(unreadable), SHOWN_CHARS)
        return fail(f"the task.toml of {names} cannot be read in {args.taskset}, so nothing was recorded")
    for case in selected:
        state, changes = context.state(case.context, context.settings(task_dirs[case.task]))
        casefile.record_context(case.path, date.today(), task_dirs[case.task], args.by)
        told = (
            "; ".join(changes) or {context.SAME: "unchanged", context.UNRECORDED: "recorded for the first time"}[state]
        )
        print(harbor.printable(f"{case.id}: {told}", SHOWN_CHARS))
    by = harbor.printable(args.by)
    print(
        f"\n{len(selected)} cases now record the run settings of their task, acknowledged by {by}. No review changed."
    )
    return replay.EXIT_OK


def _cases_lock(args: argparse.Namespace) -> int:
    cases = load_cases(args.cases_dir)
    if not cases:
        return fail(f"no cases under {args.cases_dir}")
    output = args.output or args.cases_dir / LOCK_FILE
    if args.check:
        drifted = policy.lock_drift(output, cases, date.today())
        if drifted:
            names = harbor.printable(", ".join(drifted), SHOWN_CHARS)
            return fail(f"{output} does not match the cases: {names}. Write it again with `gradelock cases lock`")
        print(f"baseline: {output} matches the {len(cases)} cases")
        return replay.EXIT_OK
    policy.write_lock(output, cases, date.today())
    print(f"baseline: {output} ({len(cases)} cases, {sum(case.enforced(date.today()) for case in cases)} enforced)")
    return replay.EXIT_OK


def add_commands(commands: argparse._SubParsersAction) -> None:
    group = commands.add_parser("cases", help="write and inspect case files").add_subparsers(
        dest="cases_command", required=True
    )
    _add_drafting(group)
    _add_signing(group)
    _add_inventory(group)


def _add_drafting(group: argparse._SubParsersAction) -> None:
    """`cases list`, `new` and `import-kernelmind`: what is there, and how a proposed case starts."""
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


def _add_signing(group: argparse._SubParsersAction) -> None:
    """`cases review` and `resolve`: what a person puts their name to."""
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
    command.add_argument(
        "--results",
        type=Path,
        help="a results.json in which this case, as it is now, shows as fixed; what it rested on is kept in the case",
    )
    command.add_argument(
        "--manual",
        action="store_true",
        help="record the fix on your own word instead, with --reason; it is kept as that and not as evidence",
    )
    command.add_argument("--reason", default="", help="with --manual: why the defect is taken to be fixed")
    command.add_argument(
        "--revision", default="", help="the grader revision the fix was seen at (default: the commit in --results)"
    )
    command.set_defaults(handler=_cases_resolve)


def _add_inventory(group: argparse._SubParsersAction) -> None:
    """`cases revalidate` and `lock`: the run settings on record, and the list a baseline is checked against."""
    command = group.add_parser(
        "revalidate",
        help="record the run settings of each case's task as they are now (its execution context); not a review",
    )
    command.add_argument("cases_dir", type=Path)
    command.add_argument("--taskset", type=Path, required=True, help="the task-set checkout to read task.toml from")
    command.add_argument("--by", required=True, help="the name of the person acknowledging the settings")
    command.add_argument("--only", default="*", help="glob over <task>/<case>")
    command.set_defaults(handler=_cases_revalidate)

    command = group.add_parser("lock", help="write the inventory of cases, for `replay --baseline`")
    command.add_argument("cases_dir", type=Path)
    command.add_argument("--output", type=Path, help=f"default: <cases_dir>/{LOCK_FILE}")
    command.add_argument(
        "--check",
        action="store_true",
        help="write nothing: exit 2 unless the file already lists exactly the cases as they are now",
    )
    command.set_defaults(handler=_cases_lock)
