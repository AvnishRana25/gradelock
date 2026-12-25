"""Experimental: look for grader gaps by removing one step at a time from the reference solution.

This is a way to propose candidates, not a way to find defects. A removal the grader does
not notice is a *suspect*. Published measurements say most such suspects are still correct
solutions, because the removed step was never required. A person has to read each one.

It also cannot find the commonest kind of gap: a grader that is satisfied by output that
was already there. That takes a different wrong solution, not a shorter right one.

Needs the optional parser: install with `gradelock[discover]`.
"""

from __future__ import annotations

import random
import shutil
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from gradelock import replay
from gradelock.cases import SOLVE_SCRIPT
from gradelock.harbor import ACCEPT, REJECT

SUSPECT = "suspect"  # the grader gave full marks without this step
NOTICED = "noticed"  # the grader rejected the solution without this step
BROKEN = "broke-script"  # rejected, but the shortened script itself failed: not a meaningful unfinished solution
SKIPPED = "skipped"  # not run: the step only prints a message
MIN_STEPS = 3
MAX_STEPS = 15
MESSAGE_COMMANDS = ("echo", "printf")
TEXT_SHOWN = 60
TABLE_ROW = "{:<12} {:>4}  {:<62} {:>4} {:>6}  {}"


class DiscoverError(Exception):
    """The reference solution cannot be split into steps."""


@dataclass(frozen=True)
class Step:
    index: int  # position among the script's statements, from 1
    line: int
    text: str
    start: int  # byte offsets in the script
    end: int
    output_only: bool  # a plain echo or printf: removing it cannot change what the grader sees


@dataclass(frozen=True)
class Candidate:
    step: Step
    result: str
    reason: str
    ran_like_reference: bool  # the shortened script exited with the same code as the full one
    runs: tuple[replay.Run, ...]
    solution_dir: str


@dataclass(frozen=True)
class TaskProbe:
    task: str
    compatible: bool
    reason: str
    reference_seconds: float  # every run of the reference solution, added up
    reference_runs: int
    candidates: tuple[Candidate, ...]
    harness_failed: bool = False  # Harbor stopped starting trials here, at the reference or part-way through


@dataclass(frozen=True)
class _Reference:
    """What the reference solution's accepted run showed; every shortened script is compared with it."""

    tests: dict[str, str]
    exit_code: int


def _only_prints(node: object, source: bytes) -> bool:
    if node.type != "command":  # redirections, pipelines and lists can all change state
        return False
    name = node.child_by_field_name("name")
    prints = name is not None and source[name.start_byte : name.end_byte].decode() in MESSAGE_COMMANDS
    return (
        prints
        and b"$(" not in source[node.start_byte : node.end_byte]
        and b"`" not in source[node.start_byte : node.end_byte]
    )


def steps(script: str) -> tuple[Step, ...]:
    """Split a bash script into its top-level statements, using a real bash parser."""
    try:
        import tree_sitter_bash
        from tree_sitter import Language, Parser
    except ImportError as error:
        raise DiscoverError("the bash parser is not installed; install gradelock[discover]") from error
    source = script.encode()
    root = Parser(Language(tree_sitter_bash.language())).parse(source).root_node
    if root.has_error:
        raise DiscoverError("the script does not parse as bash")
    statements = [node for node in root.named_children if node.type != "comment"]
    return tuple(
        Step(
            index=index,
            line=node.start_point[0] + 1,
            text=source[node.start_byte : node.end_byte].decode(),
            start=node.start_byte,
            end=node.end_byte,
            output_only=_only_prints(node, source),
        )
        for index, node in enumerate(statements, start=1)
    )


def without_step(script: str, step: Step) -> str:
    source = script.encode()
    return (source[: step.start] + source[step.end :]).decode()


def _candidate(
    task_dir: Path, script: str, step: Step, run: replay.RunFunction, mutants_dir: Path, confirm: int, ref: _Reference
) -> Candidate:
    solution_dir = mutants_dir / task_dir.name / f"without-step-{step.index:02d}"
    if step.output_only:
        return Candidate(step, SKIPPED, "only prints a message", True, (), "")
    shutil.copytree(task_dir / "solution", solution_dir, symlinks=True)
    shortened = solution_dir / SOLVE_SCRIPT
    shortened.unlink(missing_ok=True)  # never write through a link the task may have put in its place
    shortened.write_text(without_step(script, step))
    label = f"{task_dir.name}--without-step-{step.index:02d}"
    # A shortened script may well fail; whether the grader notices is still worth knowing.
    runs = replay.observe(run, solution_dir, label, REJECT, ref.tests, confirm, solution_may_fail=True)
    settled = replay.settle(runs, REJECT)
    observations = [run_.observation for run_ in runs]
    # A run that never happened did not run like anything.
    ran_like_reference = all(
        seen.reward is not None and seen.solution_exit_code == ref.exit_code for seen in observations
    )
    result = {ACCEPT: SUSPECT, REJECT: NOTICED if ran_like_reference else BROKEN}.get(settled, settled)
    return Candidate(
        step=step,
        result=result,
        reason="; ".join(dict.fromkeys(run_.reason for run_ in runs)),
        ran_like_reference=ran_like_reference,
        runs=runs,
        solution_dir=str(solution_dir),
    )


def _never_started(runs: Sequence[replay.Run]) -> bool:
    """True when Harbor started no trial in any of these runs: the machine's trouble, not the task's."""
    return bool(runs) and all(run_.observation.never_started for run_ in runs)


def probe_task(
    task_dir: Path, run: replay.RunFunction, mutants_dir: Path, confirm: int, max_seconds: float
) -> TaskProbe:
    """Grade the reference solution, then the solution with each step removed in turn.

    Stops as soon as the harness can no longer start a trial, and says so in `harness_failed`.
    """
    solve = task_dir / "solution" / SOLVE_SCRIPT
    try:
        if solve.is_symlink():
            raise DiscoverError(f"{SOLVE_SCRIPT} is a link to another file")
        script = solve.read_text()
        found = steps(script)
    except (OSError, ValueError, DiscoverError) as error:
        reason = f"the reference solution cannot be split into steps: {error}"
        return TaskProbe(task_dir.name, False, reason, 0.0, 0, ())
    reference = replay.judge_reference(task_dir, run, confirm)
    accepted = [run_ for run_ in reference.runs if run_.verdict == ACCEPT]
    spent = sum(run_.observation.seconds for run_ in reference.runs)
    if reference.outcome != replay.CORRECT_ACCEPT:
        reason = f"the reference solution was not accepted here: {reference.reason}"
        # A build that fails or a solution that times out is this task's own trouble, and the next
        # task may be fine. Harbor starting no trial at all is the machine's, and going on is pointless.
        return TaskProbe(task_dir.name, False, reason, spent, len(reference.runs), (), _never_started(reference.runs))
    observation = accepted[0].observation
    if observation.seconds > max_seconds:
        reason = f"too slow for this machine: one run took {observation.seconds:.0f}s"
        return TaskProbe(task_dir.name, False, reason, spent, len(reference.runs), ())
    ref = _Reference(tests=dict(observation.tests), exit_code=observation.solution_exit_code)
    candidates: tuple[Candidate, ...] = ()
    for step in found:
        candidates = (*candidates, _candidate(task_dir, script, step, run, mutants_dir, confirm, ref))
        if _never_started(candidates[-1].runs):
            reason = (
                f"the harness stopped starting trials at step {step.index} of {len(found)}; the rest were not tried"
            )
            return TaskProbe(task_dir.name, True, reason, spent, len(reference.runs), candidates, True)
    return TaskProbe(task_dir.name, True, "", spent, len(reference.runs), candidates)


def _removable_steps(task_dir: Path) -> int:
    try:
        return sum(not step.output_only for step in steps((task_dir / "solution" / SOLVE_SCRIPT).read_text()))
    except (OSError, ValueError, DiscoverError):
        return 0


def eligible_tasks(taskset: Path, max_memory_mb: float, exclude: Sequence[str]) -> tuple[str, ...]:
    """Tasks this probe can sensibly try: within the memory limit, with a parseable, multi-step solution."""

    def fits(task_dir: Path) -> bool:
        try:
            memory_mb = float(tomllib.loads((task_dir / "task.toml").read_text())["environment"]["memory_mb"])
        except (OSError, ValueError, KeyError, TypeError):
            return False
        return memory_mb <= max_memory_mb and MIN_STEPS <= _removable_steps(task_dir) <= MAX_STEPS

    folders = sorted(path for path in (taskset / "tasks").iterdir() if path.is_dir() and path.name not in exclude)
    return tuple(path.name for path in folders if fits(path))


def sample_order(names: Sequence[str], seed: int) -> tuple[str, ...]:
    """A shuffled order that depends only on the seed, so the choice of tasks can be checked by anyone."""
    return tuple(random.Random(seed).sample(sorted(names), len(names)))


def summary(probes: Sequence[TaskProbe]) -> dict[str, float]:
    candidates = [candidate for probe in probes for candidate in probe.candidates]
    ran = [candidate for candidate in candidates if candidate.result != SKIPPED]
    run_seconds = [run_.observation.seconds for candidate in ran for run_ in candidate.runs]
    return {
        "tasks_attempted": len(probes),
        "tasks_stopped_by_harness_failure": sum(probe.harness_failed for probe in probes),
        "tasks_compatible": sum(probe.compatible for probe in probes),
        "candidates_generated": len(candidates),
        "candidates_skipped_output_only": len(candidates) - len(ran),
        "candidates_run": len(ran),
        "candidates_ran_like_reference": sum(candidate.ran_like_reference for candidate in ran),
        "noticed": sum(candidate.result == NOTICED for candidate in ran),
        "broke_script": sum(candidate.result == BROKEN for candidate in ran),
        "suspects": sum(candidate.result == SUSPECT for candidate in ran),
        "flaky_or_undetermined": sum(candidate.result not in (NOTICED, BROKEN, SUSPECT) for candidate in ran),
        "harbor_runs": len(run_seconds) + sum(probe.reference_runs for probe in probes),
        "seconds_per_run": round(sum(run_seconds) / len(run_seconds), 1) if run_seconds else 0.0,
        "total_seconds": round(sum(run_seconds) + sum(probe.reference_seconds for probe in probes), 1),
    }


def render(probes: Sequence[TaskProbe]) -> str:
    lines: list[str] = []
    for probe in probes:
        if not probe.compatible:
            lines += [f"{probe.task}: not probed ({probe.reason})", ""]
            continue
        lines += [
            f"{probe.task}:",
            TABLE_ROW.format("result", "line", "step removed", "runs", "time", "script still ran"),
        ]
        lines += [
            TABLE_ROW.format(
                candidate.result,
                candidate.step.line,
                candidate.step.text.splitlines()[0][:TEXT_SHOWN],
                len(candidate.runs),
                f"{sum(run_.observation.seconds for run_ in candidate.runs):.0f}s",
                "-" if candidate.result == SKIPPED else ("yes" if candidate.ran_like_reference else "no"),
            )
            for candidate in probe.candidates
        ]
        lines += [f"  stopped early: {probe.reason}"] if probe.harness_failed else []
        lines += [
            f"  to reproduce a suspect: harbor run -a oracle -p <copy of the task with {SOLVE_SCRIPT} from its folder>",
            "",
        ]
    totals = ", ".join(f"{key.replace('_', ' ')}: {value:g}" for key, value in summary(probes).items())
    return "\n".join([*lines, f"totals: {totals}", "suspects are candidates for a person to review, not findings"])
