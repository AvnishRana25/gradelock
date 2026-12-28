"""The demonstration: small tasks written for Gradelock, each graded by sound, weak, over-strict and other graders.

Two modes share every line here except how a trial is made:

- By default the trials are played back from `examples/recordings.json`: real Harbor runs
  of exactly these tasks and solutions, recorded once. No Docker, no network, and nothing
  is graded afresh. Every command then carries `--simulation`, the one option that lets a
  recording count as a trial, and one scenario shows what happens without it.
- With `docker=True` every trial is a real Harbor run, and `--simulation` is never passed.

Either way the demo is a sequence of ordinary `gradelock` commands. It passes only if each
one exits with the code written down for it below, and every case comes out as the task's
file of literals, `examples/expected/<task>.json`, says.
Some of those commands are meant to fail: a weak grader should exit 1. What the demo's own
exit code reports is whether anything came out differently from what was expected.
"""

from __future__ import annotations

import contextlib
import io
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from gradelock import compare, harbor, meta, playback, records, replay
from gradelock.cases import INVALID, load_cases, tree_digest
from gradelock.cli_replay import PARTIAL_RESULTS

EXAMPLES = Path(__file__).parent / "examples"
RECORDINGS = EXAMPLES / "recordings.json"
SOUND, WEAK, STRICT, BROKEN = "sound", "weak", "strict", "broken"
UNRELATED, MERGED, REWORDED, FORMER = "unrelated", "merged", "reworded", "former"
VARIANTS = (SOUND, WEAK, STRICT, BROKEN)  # every task has these graders
# A task has one of these only when graders/<task>/<name>.py exists. Each is shown on the first task that has it.
EXTRA_VARIANTS = (UNRELATED, MERGED, REWORDED, FORMER)
STRICT_EVIDENCE = "strict-evidence"
EXIT_AS_EXPECTED = 0
EXIT_UNEXPECTED = 1
EXIT_COULD_NOT_RUN = 2
DOCKER_CHECK_TIMEOUT_SEC = 30
CONFIRM = "1"  # one extra run for a surprise keeps a real demo near a quarter of an hour; played back the same
EDITED_LINE = "\n# edited after the review\n"
SHOWS = {
    SOUND: "The grader checks what the instruction asks. Every valid solution is accepted, every invalid one rejected.",
    WEAK: "The grader checks less than the instruction asks, so a wrong solution gets full marks: a false accept.",
    STRICT: "The grader insists on something the instruction leaves open, so a correct solution fails: a false reject.",
    BROKEN: "The grader gave up before running a test and still wrote reward 0. That is no verdict, never a rejection.",
    UNRELATED: "A wrong solution is rejected, but by a check that has nothing to do with what is wrong with it. Its "
    "case names the test that should have failed. That test passed, so the rejection is not counted as evidence.",
    MERGED: "The grader was tidied and one test is gone. Every reward is the same, but the case that named that "
    "test has lost what it relied on. It says so, and does not pass.",
    REWORDED: "The grader was rewritten without changing what it checks. Every verdict stays where it was.",
    FORMER: "The grader Gradelock 0.2.0 shipped as sound. It checked three accounts one by one and never the answer "
    "as a whole, so an answer with a made-up row gets full marks, and so does one with an account missing.",
}
TITLES = {
    UNRELATED: "a rejection for another reason",
    MERGED: "a test a case relies on is gone",
    REWORDED: "a grader rewritten, checking the same things",
    FORMER: "the grader this project shipped as sound, and was not",
}

# What each command must exit with, whichever tasks are chosen. These are written down, and so is every outcome
# in examples/expected/: nothing here is worked out by the code the demo shows, which would only agree with itself.
REPLAY_EXIT = {SOUND: 0, WEAK: 1, STRICT: 1, BROKEN: 2, UNRELATED: 2, MERGED: 2, REWORDED: 0, FORMER: 1}
COMPARISONS = {
    (SOUND, WEAK): (
        1,
        "The same cases, before and after a grader was weakened. Only what it now gets wrong is a regression.",
    ),
    (WEAK, SOUND): (
        0,
        "The other way round: the grader was corrected. What it used to get wrong is reported as fixed.",
    ),
    (FORMER, SOUND): (
        0,
        "This project's own grader before and after its correction. The two answers it gave full marks to are "
        "reported as fixed, and no solution it was right about has changed.",
    ),
}
EXIT_NOTHING_COMPARED = 2
EXIT_STALE_CASE = 2
EXIT_REVIEW_REQUIRED = 2
EXIT_RECORDINGS_REFUSED = 2
SIMULATION = "--simulation"
DOCKER_TASK = "csv-dedupe"  # the one task `demo --docker` runs when none is named: it has every kind of grader

Invoke = Callable[[list[str]], int]


@dataclass(frozen=True)
class Scenario:
    title: str
    shows: str
    arguments: tuple[str, ...]
    expected_exit: int
    expected: Mapping[str, str]  # case id to its outcome, or to its change for a comparison
    artifact: Path  # a runs folder for a replay, or the comparison file


def task_names() -> list[str]:
    return sorted(path.name for path in (EXAMPLES / "tasks").iterdir() if path.is_dir())


def tasks_with(variant: str, tasks: Sequence[str]) -> list[str]:
    """The tasks that have this grader. Every task has the four in VARIANTS."""
    return [task for task in tasks if variant in VARIANTS or (EXAMPLES / "graders" / task / f"{variant}.py").is_file()]


def build(out: Path, tasks: Sequence[str]) -> None:
    """Lay out one task set per grader under `out/tasksets`, and a copy of the cases under `out/cases`."""
    # An installer may have compiled the example graders. Those files are not part of any task.
    compiled = shutil.ignore_patterns("__pycache__")
    for variant in (*VARIANTS, *EXTRA_VARIANTS):
        for task in tasks_with(variant, tasks):
            target = out / "tasksets" / variant / "tasks" / task
            shutil.copytree(EXAMPLES / "tasks" / task, target, ignore=compiled)
            if variant == BROKEN:
                shutil.copyfile(EXAMPLES / "graders" / "broken.sh", target / "tests" / "test.sh")
            elif variant != SOUND:
                shutil.copyfile(EXAMPLES / "graders" / task / f"{variant}.py", target / "tests" / "checks.py")
    for task in tasks:
        shutil.copytree(EXAMPLES / "cases" / task, out / "cases" / task)


def _written_down(tasks: Sequence[str], table: str, name: str) -> dict[str, str]:
    """One table of `examples/expected/<task>.json` for each task, as case id to what is expected of it."""
    found = {}
    for task in tasks:
        rows = json.loads((EXAMPLES / "expected" / f"{task}.json").read_text())[table].get(name, {})
        found.update({f"{task}/{case}": expected for case, expected in rows.items()})
    return found


def expected_outcomes(variant: str, tasks: Sequence[str]) -> dict[str, str]:
    return _written_down(tasks, "outcomes", variant)


def _replay_scenario(out: Path, tasks: Sequence[str], variant: str, run_options: Sequence[str]) -> Scenario:
    if variant in EXTRA_VARIANTS:  # shown on one task, the only one whose cases its task set can grade
        tasks = tasks_with(variant, tasks)[:1]
        run_options = [*run_options, "--only", f"{tasks[0]}/*"]
    outcomes = expected_outcomes(variant, tasks)
    runs = out / "runs" / variant
    taskset = out / "tasksets" / variant
    arguments = ("replay", str(out / "cases"), "--taskset", str(taskset), "--runs-dir", str(runs), "--ci", *run_options)
    title = TITLES.get(variant, f"a {variant} grader")
    return Scenario(title, SHOWS[variant], arguments, REPLAY_EXIT[variant], outcomes, runs)


def _evidence_scenario(out: Path, tasks: Sequence[str], run_options: Sequence[str]) -> Scenario:
    outcomes = expected_outcomes(SOUND, tasks)
    runs = out / "runs" / STRICT_EVIDENCE
    arguments = ("replay", str(out / "cases"), "--taskset", str(out / "tasksets" / SOUND), "--runs-dir", str(runs))
    rules = ("--ci", "--require-complete-reports")
    shows = (
        "The sound grader again, under the strictest evidence rules: no verdict may rest on a test report with a "
        "gap in it (a test that did not run, is listed twice, or is missing beside the reference solution's)."
    )
    return Scenario(
        "the strictest evidence rules", shows, (*arguments, *rules, *run_options), REPLAY_EXIT[SOUND], outcomes, runs
    )


def _comparison(
    out: Path,
    base: str,
    head: str,
    title: str,
    shows: str,
    changes: Mapping[str, str],
    expected_exit: int,
    simulation: Sequence[str],
) -> Scenario:
    """Two records set side by side. `simulation` is `--simulation` when they were made from recordings."""
    output = out / f"comparison-{base}-to-{head}.json"
    arguments = (
        "compare",
        "--base-results",
        str(_results_file(out / "runs" / base)),
        "--head-results",
        str(_results_file(out / "runs" / head)),
        "--output",
        str(output),
        *simulation,
    )
    return Scenario(title, shows, arguments, expected_exit, changes, output)


def _comparison_scenario(out: Path, tasks: Sequence[str], base: str, head: str, simulation: Sequence[str]) -> Scenario:
    expected_exit, shows = COMPARISONS[base, head]
    # A grader only one task has was replayed on that task alone. The other tasks' cases are new to the head record.
    compared = tasks_with(base, tasks)[:1] if base in EXTRA_VARIANTS else tasks
    changes = {
        **dict.fromkeys(expected_outcomes(head, tasks), compare.ADDED),
        **_written_down(compared, "changes", f"{base}-to-{head}"),
    }
    title = f"{base} grader against {head} grader"
    return _comparison(out, base, head, title, shows, changes, expected_exit, simulation)


def _incompatible_scenario(out: Path, tasks: Sequence[str], simulation: Sequence[str]) -> Scenario:
    changes = dict.fromkeys(expected_outcomes(SOUND, tasks), compare.INCOMPATIBLE)
    shows = (
        "Two runs of the same grader, judged under different evidence rules. No pair of verdicts is set side by "
        "side, and a comparison that compared nothing is never a pass."
    )
    title = "two runs that cannot be compared"
    return _comparison(out, SOUND, STRICT_EVIDENCE, title, shows, changes, EXIT_NOTHING_COMPARED, simulation)


def _edited_scenario(out: Path, tasks: Sequence[str], run_options: Sequence[str]) -> Scenario:
    """Edit one solution after its review. The review signed the old content, so the case must not be trusted."""
    task = tasks[0]
    edited = out / "cases-edited"
    shutil.copytree(out / "cases" / task, edited / task)
    victim = next(case for case in load_cases(edited) if case.validity == INVALID)
    with (victim.path / "solve.sh").open("a") as script:
        script.write(EDITED_LINE)
    outcomes = {**expected_outcomes(SOUND, [task]), victim.id: replay.STALE}
    runs = out / "runs" / "edited"
    arguments = ("replay", str(edited), "--taskset", str(out / "tasksets" / SOUND), "--runs-dir", str(runs), "--ci")
    shows = f"{victim.id} was edited after its review. It is reported as stale and is not run; its old review is void."
    return Scenario(
        "a case edited after its review", shows, (*arguments, *run_options), EXIT_STALE_CASE, outcomes, runs
    )


def _unreviewed_scenario(out: Path, tasks: Sequence[str], run_options: Sequence[str]) -> Scenario:
    outcomes = expected_outcomes(SOUND, tasks)
    runs = out / "runs" / "require-reviewed"
    taskset = out / "tasksets" / SOUND
    arguments = ("replay", str(out / "cases"), "--taskset", str(taskset), "--runs-dir", str(runs), "--ci")
    shows = (
        "Every verdict is right, and the run still exits 2: --require-reviewed asks for a person's review, "
        "and these bundled cases are marked synthetic. Nothing can pass as reviewed that was not."
    )
    return Scenario(
        "correct verdicts that are still not enough",
        shows,
        (*arguments, "--require-reviewed", *run_options),
        EXIT_REVIEW_REQUIRED,
        outcomes,
        runs,
    )


def _refused_scenario(out: Path, tasks: Sequence[str], run_options: Sequence[str]) -> Scenario:
    """The same recordings with no --simulation, in a run that gates a merge. Nothing may come of them."""
    outcomes = dict.fromkeys(expected_outcomes(SOUND, tasks), replay.INCONCLUSIVE)
    runs = out / "runs" / "recordings-refused"
    arguments = ("replay", str(out / "cases"), "--taskset", str(out / "tasksets" / SOUND), "--runs-dir", str(runs))
    shows = (
        "The sound grader once more, as a CI job would run it: --ci and no --simulation. A recording played back "
        "is not a trial, so no verdict is given and the run exits 2. A check cannot go green on recordings."
    )
    honest = [option for option in run_options if option != SIMULATION]
    return Scenario(
        "recordings where fresh trials are required",
        shows,
        (*arguments, "--ci", *honest),
        EXIT_RECORDINGS_REFUSED,
        outcomes,
        runs,
    )


def _was_interrupted(scenario: Scenario) -> bool:
    """An interrupted replay exits 2, as some scenarios should, and leaves a partial record, as none should.

    An interrupt that lands between two commands, or before a replay has loaded its cases, leaves no such
    record and stops only that command: the demo goes on, and the next interrupt stops it.
    """
    return scenario.artifact.is_dir() and any(scenario.artifact.glob(f"*/{PARTIAL_RESULTS}"))


def _results_file(runs: Path) -> Path:
    found = sorted(runs.glob("*/results.json"))
    return found[-1] if found else runs / "missing" / "results.json"


def _actual(scenario: Scenario) -> dict[str, str]:
    """What the command really produced, read from the file it wrote."""
    try:
        if scenario.artifact.suffix == ".json":
            return {
                change["case_id"]: change["change"] for change in json.loads(scenario.artifact.read_text())["changes"]
            }
        record = json.loads(_results_file(scenario.artifact).read_text())
        return {row["case_id"]: row["outcome"] for row in record["results"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def differences(scenario: Scenario, code: int) -> list[str]:
    """Everything about the command's result that is not what the scenario expects. Empty when all is as expected."""
    actual = _actual(scenario)
    found = [] if code == scenario.expected_exit else [f"exit code {code}, expected {scenario.expected_exit}"]
    found += [
        f"{case_id}: {actual.get(case_id, 'no result')}, expected {scenario.expected.get(case_id, 'no result')}"
        for case_id in sorted(set(actual) | set(scenario.expected))
        if actual.get(case_id) != scenario.expected.get(case_id)
    ]
    return found


def harvest(run_dir: Path) -> dict[str, dict[str, object]]:
    """Recordings of every Harbor trial under one results folder, keyed by the digest of the task it graded.

    A trial Harbor marked as failed (a time limit hit on a busy machine, Docker not answering) is
    left out: played back, it would stand for the grader's answer for ever, and it is not one.
    A solution script that exited with an error is kept: that is what the trial showed.
    """
    trials = {}
    for result_file in sorted(run_dir.glob("harbor/*/*/result.json")):
        job = result_file.parent.parent.name
        (work,) = (path for path in (run_dir / "work" / job).iterdir() if path.is_dir())
        trial = result_file.parent
        result = json.loads(result_file.read_text())
        failure = (result.get("exception_info") or {}).get("exception_type")
        if failure and failure != harbor.SOLUTION_EXIT_EXCEPTION:  # the same line `harbor.read_trial` draws
            continue
        kept = playback.trial_record(result, trial / "verifier", trial / "agent" / "exit-code.txt")
        trials[tree_digest(work)] = {"task": work.name, "run": job, **kept}
    return trials


def _save_recordings(out: Path, tasks: Sequence[str]) -> None:
    """Keep the trials just made. A task recorded again loses its earlier recordings: nothing could play them back."""
    stored = json.loads(RECORDINGS.read_text())["trials"] if RECORDINGS.is_file() else {}
    earlier = {key: trial for key, trial in stored.items() if trial["task"] not in tasks}
    new = {key: trial for runs in sorted((out / "runs").glob("*/*")) for key, trial in harvest(runs).items()}
    record = {
        "about": "Harbor trials of the bundled example tasks, kept for `gradelock demo` without Docker. "
        "Made by `gradelock demo --docker --record`. Each is found by the digest of the task folder it graded.",
        "harbor": meta.harbor_version(harbor.DEFAULT_HARBOR),
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": meta.host(),
        "trials": dict(sorted({**earlier, **new}.items())),
    }
    records.write_whole(RECORDINGS, json.dumps(record, indent=1) + "\n")
    made = len(list((out / "runs").glob("*/*/harbor/*/*/result.json")))
    left_out = f"; {made - len(new)} left out (a failed trial, or a second trial of the same solution)" * (
        made > len(new)
    )
    print(f"recordings: {len(new)} trials saved to {RECORDINGS}{left_out}")


def _docker_is_running() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=DOCKER_CHECK_TIMEOUT_SEC).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _introduce(docker: bool, tasks: Sequence[str]) -> None:
    if docker:
        print(f"REAL TRIALS: every run below is a Harbor trial in Docker. Tasks: {', '.join(tasks)}.")
        return
    about = json.loads(RECORDINGS.read_text())
    print(
        f"RECORDED TRIALS: this plays back Harbor {about['harbor']} runs of the bundled tasks, recorded on "
        f"{about['recorded_at'][:10]}.\nNothing is graded afresh and Docker is not used. One recording is kept for "
        "each solution, so a\nrun that is repeated plays the same one back. That is why every command below says "
        "--simulation:\nwithout it a recording is never counted as a trial. "
        "For real trials run `gradelock demo --docker`."
    )


def _quietly(invoke: Invoke, arguments: list[str]) -> int:
    """Run one command and keep what it prints to itself."""
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return invoke(arguments)


def _recap(shown: Sequence[tuple[Scenario, int, bool]]) -> str:
    """One line for each scenario: what it was, how its command exited, and whether that was expected."""
    width = max(len(scenario.title) for scenario, _, _ in shown)
    lines = [
        f"{number:>4}  {scenario.title.ljust(width)}  exit {code}  {'as expected' if ok else 'NOT AS EXPECTED'}"
        for number, (scenario, code, ok) in enumerate(shown, start=1)
    ]
    return "\n".join(
        ["", "what each scenario's command did (exit 1: a wrong verdict; 2: no verdict, or not enough):", *lines]
    )


def _scenarios(
    out: Path, chosen: Sequence[str], run_options: Sequence[str], docker: bool
) -> list[Callable[[], Scenario]]:
    """The scenarios in order. Later ones read what earlier ones wrote, so each is made only when its turn comes."""
    simulation = () if docker else (SIMULATION,)  # a comparison of records made from recordings has to say so too
    graders = [*VARIANTS, *(variant for variant in EXTRA_VARIANTS if tasks_with(variant, chosen))]
    makers: list[Callable[[], Scenario]] = [
        *(lambda variant=variant: _replay_scenario(out, chosen, variant, run_options) for variant in graders),
        lambda: _comparison_scenario(out, chosen, SOUND, WEAK, simulation),
        lambda: _comparison_scenario(out, chosen, WEAK, SOUND, simulation),
        *([lambda: _comparison_scenario(out, chosen, FORMER, SOUND, simulation)] if FORMER in graders else []),
    ]
    if not docker:  # these are about records, case files and requirements, not about Harbor
        makers += [
            lambda: _evidence_scenario(out, chosen, run_options),
            lambda: _incompatible_scenario(out, chosen, simulation),
            lambda: _edited_scenario(out, chosen, run_options),
            lambda: _unreviewed_scenario(out, chosen, run_options),
            lambda: _refused_scenario(out, chosen, run_options),
        ]
    return makers


def _cannot_run(docker: bool, tasks: Sequence[str], out: Path, record: bool) -> str:
    """Why the demo cannot start, or nothing."""
    unknown = sorted(set(tasks) - set(task_names()))
    if unknown or (record and not docker):
        problem = f"no such bundled task: {', '.join(unknown)}" if unknown else "--record needs --docker"
        return f"{problem}. The bundled tasks are {', '.join(task_names())}"
    if docker and not _docker_is_running():
        return "Docker is not running, so no real trial can be made"
    if not docker and not RECORDINGS.is_file():
        return "this copy has no recorded trials; run `gradelock demo --docker`"
    if (out / "tasksets").exists():
        return f"{out} already holds a demo; give --out a new folder"
    return ""


def run(
    invoke: Invoke,
    docker: bool = False,
    tasks: Sequence[str] = (),
    out: Path | None = None,
    record: bool = False,
    brief: bool = False,
) -> int:
    """Run the demo through `invoke`, which is the `gradelock` command line itself.

    `brief` keeps each command's own report off the screen and shows only what it proved.
    """
    out = out or Path(tempfile.mkdtemp(prefix="gradelock-demo-"))
    problem = _cannot_run(docker, tasks, out, record)
    if problem:
        print(f"gradelock: {problem}", file=sys.stderr)
        return EXIT_COULD_NOT_RUN
    # A real demo uses one task unless more are named: each task adds a dozen Harbor trials or more.
    chosen = list(tasks) or ([DOCKER_TASK] if docker else task_names())
    build(out, chosen)
    # -P: never import from the folder the demo happens to be run in.
    played_back = f"{shlex.quote(sys.executable)} -P -m gradelock.playback {shlex.quote(str(RECORDINGS))}"
    run_options = ["--confirm", CONFIRM, *(["--build"] if docker else ["--harbor", played_back, SIMULATION])]
    _introduce(docker, chosen)
    makers = _scenarios(out, chosen, run_options, docker)
    shown: list[tuple[Scenario, int, bool]] = []
    for number, make in enumerate(makers, start=1):
        scenario = make()
        print(f"\n=== {number} of {len(makers)}: {scenario.title} ===\n{scenario.shows}")
        print("$ gradelock " + " ".join(shlex.quote(argument) for argument in scenario.arguments) + "\n", flush=True)
        code = _quietly(invoke, list(scenario.arguments)) if brief else invoke(list(scenario.arguments))
        if _was_interrupted(scenario):
            print("gradelock: the demo was interrupted. It stops here, and records nothing", file=sys.stderr)
            return EXIT_COULD_NOT_RUN
        found = differences(scenario, code)
        shown.append((scenario, code, not found))
        verdict = (
            "NOT AS EXPECTED: " + "; ".join(found) if found else f"as expected: exit code {scenario.expected_exit}"
        )
        print(f"--> {verdict}")
    unexpected = sum(not ok for _, _, ok in shown)
    if record:
        _save_recordings(out, chosen)
    print(_recap(shown))
    print(f"\ndemo: {len(makers) - unexpected} of {len(makers)} scenarios came out as expected. Files: {out}")
    return EXIT_UNEXPECTED if unexpected else EXIT_AS_EXPECTED
