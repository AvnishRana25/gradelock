"""The demonstration: small tasks written for Gradelock, each graded by a sound, a weak and an over-strict grader.

Two modes share every line here except how a trial is made:

- By default the trials are played back from `examples/recordings.json`: real Harbor runs
  of exactly these tasks and solutions, recorded once. No Docker, no network, and nothing
  is graded afresh.
- With `docker=True` every trial is a real Harbor run.

Either way the demo is a sequence of ordinary `gradelock` commands. It passes only if each
one exits with the expected code and every case comes out as `examples/expected.json` says.
Some of those commands are meant to fail: a weak grader should exit 1. What the demo's own
exit code reports is whether anything came out differently from what was expected.
"""

from __future__ import annotations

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

from gradelock import compare, harbor, meta, playback, replay
from gradelock.cases import INVALID, load_cases, tree_digest

EXAMPLES = Path(__file__).parent / "examples"
RECORDINGS = EXAMPLES / "recordings.json"
SOUND, WEAK, STRICT, BROKEN = "sound", "weak", "strict", "broken"
VARIANTS = (SOUND, WEAK, STRICT, BROKEN)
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
}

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


def build(out: Path, tasks: Sequence[str]) -> None:
    """Lay out one task set per grader under `out/tasksets`, and a copy of the cases under `out/cases`."""
    # An installer may have compiled the example graders. Those files are not part of any task.
    compiled = shutil.ignore_patterns("__pycache__")
    for variant in VARIANTS:
        for task in tasks:
            target = out / "tasksets" / variant / "tasks" / task
            shutil.copytree(EXAMPLES / "tasks" / task, target, ignore=compiled)
            if variant == BROKEN:
                shutil.copyfile(EXAMPLES / "graders" / "broken.sh", target / "tests" / "test.sh")
            elif variant != SOUND:
                shutil.copyfile(EXAMPLES / "graders" / task / f"{variant}.py", target / "tests" / "checks.py")
    for task in tasks:
        shutil.copytree(EXAMPLES / "cases" / task, out / "cases" / task)


def expected_outcomes(variant: str, tasks: Sequence[str]) -> dict[str, str]:
    table = json.loads((EXAMPLES / "expected.json").read_text())[variant]
    return {case_id: outcome for case_id, outcome in table.items() if case_id.split("/")[0] in tasks}


def _exit_for(outcomes: Mapping[str, str]) -> int:
    if set(outcomes.values()) & set(replay.WRONG):
        return replay.EXIT_REGRESSION
    return replay.EXIT_OK if set(outcomes.values()) <= set(replay.CORRECT) else replay.EXIT_UNDETERMINED


def _replay_scenario(out: Path, tasks: Sequence[str], variant: str, run_options: Sequence[str]) -> Scenario:
    outcomes = expected_outcomes(variant, tasks)
    runs = out / "runs" / variant
    taskset = out / "tasksets" / variant
    arguments = ("replay", str(out / "cases"), "--taskset", str(taskset), "--runs-dir", str(runs), "--ci", *run_options)
    return Scenario(f"a {variant} grader", SHOWS[variant], arguments, _exit_for(outcomes), outcomes, runs)


def _comparison_scenario(out: Path, tasks: Sequence[str]) -> Scenario:
    base, head = expected_outcomes(SOUND, tasks), expected_outcomes(WEAK, tasks)
    changes = {case_id: compare.transition(base[case_id], head[case_id]) for case_id in base}
    output = out / "comparison.json"
    arguments = (
        "compare",
        "--base-results",
        str(_results_file(out / "runs" / SOUND)),
        "--head-results",
        str(_results_file(out / "runs" / WEAK)),
        "--output",
        str(output),
    )
    shows = "The same cases, before and after a grader was weakened. Only the cases it now gets wrong are regressions."
    return Scenario("sound grader against weak grader", shows, arguments, replay.EXIT_REGRESSION, changes, output)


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
        "a case edited after its review", shows, (*arguments, *run_options), _exit_for(outcomes), outcomes, runs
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
        replay.EXIT_UNDETERMINED,
        outcomes,
        runs,
    )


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
    """Recordings of every Harbor trial under one results folder, keyed by the digest of the task it graded."""
    trials = {}
    for result_file in sorted(run_dir.glob("harbor/*/*/result.json")):
        job = result_file.parent.parent.name
        (work,) = (path for path in (run_dir / "work" / job).iterdir() if path.is_dir())
        trial = result_file.parent
        kept = playback.trial_record(
            json.loads(result_file.read_text()), trial / "verifier", trial / "agent" / "exit-code.txt"
        )
        trials[tree_digest(work)] = {"task": work.name, "run": job, **kept}
    return trials


def _save_recordings(out: Path) -> None:
    earlier = json.loads(RECORDINGS.read_text())["trials"] if RECORDINGS.is_file() else {}
    new = {key: trial for runs in sorted((out / "runs").glob("*/*")) for key, trial in harvest(runs).items()}
    record = {
        "about": "Harbor trials of the bundled example tasks, kept for `gradelock demo` without Docker. "
        "Made by `gradelock demo --docker --record`. Each is found by the digest of the task folder it graded.",
        "harbor": meta.harbor_version(harbor.DEFAULT_HARBOR),
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": meta.host(),
        "trials": dict(sorted({**earlier, **new}.items())),
    }
    RECORDINGS.write_text(json.dumps(record, indent=1) + "\n")
    print(f"recordings: {len(new)} trials saved to {RECORDINGS}")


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
        "each solution, so a\nrun that is repeated plays the same one back. "
        "For real trials run `gradelock demo --docker`."
    )


def run(
    invoke: Invoke, docker: bool = False, tasks: Sequence[str] = (), out: Path | None = None, record: bool = False
) -> int:
    """Run the demo through `invoke`, which is the `gradelock` command line itself."""
    unknown = sorted(set(tasks) - set(task_names()))
    if unknown or (record and not docker):
        problem = f"no such bundled task: {', '.join(unknown)}" if unknown else "--record needs --docker"
        print(f"gradelock: {problem}. The bundled tasks are {', '.join(task_names())}", file=sys.stderr)
        return EXIT_COULD_NOT_RUN
    if docker and not _docker_is_running():
        print("gradelock: Docker is not running, so no real trial can be made", file=sys.stderr)
        return EXIT_COULD_NOT_RUN
    if not docker and not RECORDINGS.is_file():
        print("gradelock: this copy has no recorded trials; run `gradelock demo --docker`", file=sys.stderr)
        return EXIT_COULD_NOT_RUN
    out = out or Path(tempfile.mkdtemp(prefix="gradelock-demo-"))
    if (out / "tasksets").exists():
        print(f"gradelock: {out} already holds a demo; give --out a new folder", file=sys.stderr)
        return EXIT_COULD_NOT_RUN
    # A real demo uses one task unless more are named: each task adds about fifteen Harbor trials.
    chosen = list(tasks) or (task_names()[:1] if docker else task_names())
    build(out, chosen)
    # -P: never import from the folder the demo happens to be run in.
    played_back = f"{shlex.quote(sys.executable)} -P -m gradelock.playback {shlex.quote(str(RECORDINGS))}"
    run_options = ["--confirm", CONFIRM, *(["--build"] if docker else ["--harbor", played_back])]
    _introduce(docker, chosen)
    # Later scenarios read what earlier ones wrote, so each is made only when its turn comes.
    makers: list[Callable[[], Scenario]] = [
        *(lambda variant=variant: _replay_scenario(out, chosen, variant, run_options) for variant in VARIANTS),
        lambda: _comparison_scenario(out, chosen),
    ]
    if not docker:  # these two are about case files and requirements, not about Harbor
        makers += [
            lambda: _edited_scenario(out, chosen, run_options),
            lambda: _unreviewed_scenario(out, chosen, run_options),
        ]
    unexpected = 0
    for number, make in enumerate(makers, start=1):
        scenario = make()
        print(f"\n=== {number} of {len(makers)}: {scenario.title} ===\n{scenario.shows}")
        print("$ gradelock " + " ".join(shlex.quote(argument) for argument in scenario.arguments) + "\n", flush=True)
        found = differences(scenario, invoke(list(scenario.arguments)))
        unexpected += bool(found)
        verdict = (
            "NOT AS EXPECTED: " + "; ".join(found) if found else f"as expected: exit code {scenario.expected_exit}"
        )
        print(f"--> {verdict}")
    if record:
        _save_recordings(out)
    print(f"\ndemo: {len(makers) - unexpected} of {len(makers)} scenarios came out as expected. Files: {out}")
    return EXIT_UNEXPECTED if unexpected else EXIT_AS_EXPECTED
