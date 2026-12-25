"""Tests for the experimental step-removal probe."""

import dataclasses
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import GRADE_ONLY_A, TASK_NAME

from gradelock import discover, harbor

SCRIPT = """\
#!/bin/bash
# a comment is not a step
set -e
mkdir -p /app
cat > /app/hook <<'EOF'
#!/bin/sh
echo inside the heredoc
EOF
echo "progress message"
echo alpha > /app/a.txt
service thing start || echo "could not start"
printf 'done: %s\\n' "$(date)"
"""

BOTH_PASSED = (("test.sh::a", "passed"), ("test.sh::b", "passed"))


def seen(reward: float | None, tests: tuple[tuple[str, str], ...] = (), exit_code: int = 0) -> harbor.Observation:
    error = "" if reward is not None else "Harbor failed"
    return harbor.Observation(
        reward=reward, error=error, tests=tests, solution_exit_code=exit_code, seconds=1.0, trial_dir=""
    )


NEVER_STARTED = dataclasses.replace(seen(None), never_started=True)


def test_steps_are_the_top_level_statements_with_heredocs_kept_whole() -> None:
    found = discover.steps(SCRIPT)

    assert [step.text.splitlines()[0] for step in found] == [
        "set -e",
        "mkdir -p /app",
        "cat > /app/hook <<'EOF'",
        'echo "progress message"',
        "echo alpha > /app/a.txt",
        'service thing start || echo "could not start"',
        "printf 'done: %s\\n' \"$(date)\"",
    ]
    assert found[2].text.endswith("EOF")
    assert [step.line for step in found] == [3, 4, 5, 9, 10, 11, 12]


def test_only_plain_messages_count_as_output_only() -> None:
    output_only = [step.text.splitlines()[0] for step in discover.steps(SCRIPT) if step.output_only]

    assert output_only == ['echo "progress message"']


def test_without_step_removes_exactly_that_statement() -> None:
    heredoc = discover.steps(SCRIPT)[2]

    shorter = discover.without_step(SCRIPT, heredoc)

    assert "inside the heredoc" not in shorter
    assert "mkdir -p /app\n" in shorter and "echo alpha > /app/a.txt" in shorter
    assert len(discover.steps(shorter)) == len(discover.steps(SCRIPT)) - 1


def test_a_script_that_does_not_parse_is_refused() -> None:
    with pytest.raises(discover.DiscoverError, match="parse"):
        discover.steps("if true; then\n  echo never closed\n")


def scripted(results: dict[str, harbor.Observation]) -> tuple[Callable[[Path, str], harbor.Observation], list[str]]:
    """A stand-in for Harbor. Results are chosen by a phrase the solution script no longer contains."""
    calls: list[str] = []

    def run(solution_dir: Path, name: str) -> harbor.Observation:
        script = (solution_dir / "solve.sh").read_text()
        calls.append(name)
        missing = [phrase for phrase in results if phrase != "reference" and phrase not in script]
        return results[missing[0]] if missing else results["reference"]

    return run, calls


def test_probe_reports_removals_the_grader_does_not_notice(make_task: Callable, tmp_path: Path) -> None:
    task_dir = make_task(grader=GRADE_ONLY_A) / "tasks" / TASK_NAME
    accepted = seen(1.0, BOTH_PASSED[:1])
    rejected = seen(0.0, (("test.sh::a", "failed"),))
    run, calls = scripted({"reference": accepted, "alpha": rejected, "beta": accepted})

    probe = discover.probe_task(task_dir, run, tmp_path / "mutants", confirm=1, max_seconds=60)

    assert probe.compatible
    assert [(c.step.text, c.result) for c in probe.candidates] == [
        ("echo alpha > /app/a.txt", discover.NOTICED),
        ("echo beta > /app/b.txt", discover.SUSPECT),
    ]
    suspect = probe.candidates[1]
    assert len(suspect.runs) == 2
    assert "echo beta" not in (Path(suspect.solution_dir) / "solve.sh").read_text()
    assert "echo alpha" in (Path(suspect.solution_dir) / "solve.sh").read_text()
    assert len(calls) == 1 + 1 + 2


def test_probe_notes_when_a_shortened_script_no_longer_runs_cleanly(make_task: Callable, tmp_path: Path) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    crashed = seen(0.0, (("test.sh::a", "failed"), ("test.sh::b", "failed")), exit_code=1)
    run, _ = scripted({"reference": seen(1.0, BOTH_PASSED), "alpha": crashed, "beta": crashed})

    probe = discover.probe_task(task_dir, run, tmp_path / "mutants", confirm=1, max_seconds=60)

    assert [c.ran_like_reference for c in probe.candidates] == [False, False]
    # A script that fell over is not a meaningful unfinished solution, so it is not counted as "noticed".
    assert [c.result for c in probe.candidates] == [discover.BROKEN, discover.BROKEN]
    assert discover.summary([probe])["broke_script"] == 2


def test_a_shortened_script_that_fails_but_still_gets_full_marks_is_a_suspect(
    make_task: Callable, tmp_path: Path
) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    passed_anyway = seen(1.0, BOTH_PASSED, exit_code=1)
    run, _ = scripted({"reference": seen(1.0, BOTH_PASSED), "alpha": passed_anyway, "beta": passed_anyway})

    probe = discover.probe_task(task_dir, run, tmp_path / "mutants", confirm=1, max_seconds=60)

    assert [c.result for c in probe.candidates] == [discover.SUSPECT, discover.SUSPECT]


def test_a_task_whose_reference_is_not_accepted_here_is_incompatible(make_task: Callable, tmp_path: Path) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    run, calls = scripted({"reference": NEVER_STARTED})

    probe = discover.probe_task(task_dir, run, tmp_path / "mutants", confirm=1, max_seconds=60)

    assert not probe.compatible
    assert "reference" in probe.reason
    assert probe.candidates == ()
    assert len(calls) == 2
    # Harbor starting no trial at all is the harness failing, not the task being unsuitable.
    assert probe.harness_failed
    assert discover.summary([probe])["tasks_stopped_by_harness_failure"] == 1


def test_a_task_whose_own_build_or_solution_fails_does_not_stop_the_whole_probe(
    make_task: Callable, tmp_path: Path
) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    trial_ran_but_gave_no_reward = dataclasses.replace(seen(None), error="AgentTimeoutError")
    run, _ = scripted({"reference": trial_ran_but_gave_no_reward})

    probe = discover.probe_task(task_dir, run, tmp_path / "mutants", confirm=1, max_seconds=60)

    assert not probe.compatible and not probe.harness_failed


def test_a_reference_the_grader_really_rejects_is_incompatible_not_a_harness_failure(
    make_task: Callable, tmp_path: Path
) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    run, _ = scripted({"reference": seen(0.0, (("test.sh::a", "failed"),))})

    probe = discover.probe_task(task_dir, run, tmp_path / "mutants", confirm=1, max_seconds=60)

    assert not probe.compatible and not probe.harness_failed


def test_a_task_that_is_too_slow_for_this_machine_is_incompatible(make_task: Callable, tmp_path: Path) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    run, calls = scripted({"reference": seen(1.0, BOTH_PASSED)})

    probe = discover.probe_task(task_dir, run, tmp_path / "mutants", confirm=1, max_seconds=0.5)

    assert not probe.compatible
    assert "slow" in probe.reason
    assert len(calls) == 1


def test_eligible_tasks_need_a_parseable_multi_step_solution_within_the_memory_limit(make_task: Callable) -> None:
    taskset = make_task(solve="#!/bin/bash\nmkdir -p /app\necho alpha > /app/a.txt\necho beta > /app/b.txt\n")

    assert discover.eligible_tasks(taskset, max_memory_mb=2048, exclude=()) == (TASK_NAME,)
    assert discover.eligible_tasks(taskset, max_memory_mb=100, exclude=()) == ()
    assert discover.eligible_tasks(taskset, max_memory_mb=2048, exclude=(TASK_NAME,)) == ()
    (taskset / "tasks" / TASK_NAME / "solution" / "solve.sh").write_text("#!/bin/bash\necho alpha > /app/a.txt\n")
    assert discover.eligible_tasks(taskset, max_memory_mb=2048, exclude=()) == ()


def test_sample_order_depends_only_on_the_seed() -> None:
    names = tuple(f"task-{index}" for index in range(20))

    first = discover.sample_order(names, seed=7)

    assert first == discover.sample_order(tuple(reversed(names)), seed=7)
    assert first != discover.sample_order(names, seed=8)
    assert sorted(first) == sorted(names)


def test_summary_counts_every_candidate_once(make_task: Callable, tmp_path: Path) -> None:
    task_dir = make_task(grader=GRADE_ONLY_A) / "tasks" / TASK_NAME
    accepted = seen(1.0, BOTH_PASSED[:1])
    run, _ = scripted({"reference": accepted, "alpha": seen(0.0, (("test.sh::a", "failed"),)), "beta": accepted})
    probe = discover.probe_task(task_dir, run, tmp_path / "mutants", confirm=1, max_seconds=60)

    totals = discover.summary([probe])

    assert totals["tasks_attempted"] == 1 and totals["tasks_compatible"] == 1
    assert totals["candidates_generated"] == 2 and totals["candidates_run"] == 2
    assert totals["suspects"] == 1 and totals["noticed"] == 1
    assert totals["harbor_runs"] == 1 + 1 + 2
    rows = discover.render([probe]).splitlines()
    assert any(row.startswith("suspect") and "echo beta" in row for row in rows)


def test_the_harness_dying_part_way_stops_the_task_and_says_so(make_task: Callable, tmp_path: Path) -> None:
    three_steps = "#!/bin/bash\necho alpha > /app/a.txt\necho beta > /app/b.txt\necho gamma > /app/c.txt\n"
    task_dir = make_task(solve=three_steps) / "tasks" / TASK_NAME
    rejected = seen(0.0, (("test.sh::a", "failed"),))
    run, calls = scripted({"reference": seen(1.0, BOTH_PASSED), "alpha": rejected, "beta": NEVER_STARTED})

    probe = discover.probe_task(task_dir, run, tmp_path / "mutants", confirm=1, max_seconds=60)

    assert probe.compatible and probe.harness_failed
    assert [c.result for c in probe.candidates] == [discover.NOTICED, harbor.UNDETERMINED]  # gamma never tried
    assert not any("step-03" in name for name in calls)
    assert not probe.candidates[1].ran_like_reference  # a run that never happened ran like nothing
    assert "stopped early" in discover.render([probe])


def test_a_solution_script_that_is_a_link_is_never_read_or_written_through(make_task: Callable, tmp_path: Path) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    outside = tmp_path / "a-file-of-the-users.sh"
    outside.write_text("#!/bin/bash\necho alpha > /app/a.txt\necho beta > /app/b.txt\n")
    kept = outside.read_text()
    (task_dir / "solution" / "solve.sh").unlink()
    (task_dir / "solution" / "solve.sh").symlink_to(outside)
    run, calls = scripted({"reference": seen(1.0, BOTH_PASSED)})

    probe = discover.probe_task(task_dir, run, tmp_path / "mutants", confirm=1, max_seconds=60)

    assert not probe.compatible and "link" in probe.reason
    assert calls == []
    assert outside.read_text() == kept
