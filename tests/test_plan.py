# ruff: noqa: F401, F811 - pytest fixtures are imported by name
"""`gradelock plan` says which tasks a change reaches. When it cannot tell, it must say every one of them."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import TASK_NAME, saved_results
from test_gate import _git_reads_no_configuration_of_this_machine, change, git, repository

from gradelock.cli import main
from gradelock.plan import impact

TASKS = ("alpha", "beta")
LOCK = "cases/gradelock.lock.json"


def reaches(*changed: str) -> tuple[list[str], bool]:
    touched, everything = impact(changed, TASKS, "tasks", "cases", LOCK)
    return sorted(touched), bool(everything)


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        (("tasks/alpha/tests/test.sh",), (["alpha"], False)),
        (("tasks/alpha/instruction.md",), (["alpha"], False)),
        (("tasks/alpha/task.toml",), (["alpha"], False)),
        (("cases/beta/a-case/solve.sh", LOCK), (["beta"], False)),
        (("README.md", "docs/notes.md"), ([], False)),
        ((), ([], False)),
        # Nothing here shows what these reach, so every task is run.
        ((".github/workflows/check.yml",), ([], True)),
        (("tasks/shared/helpers.py",), ([], True)),
        (("tasks/README.md",), ([], True)),
        (("cases/notes.txt",), ([], True)),
        (("pyproject.toml", "tasks/alpha/tests/test.sh"), (["alpha"], True)),
        ((LOCK,), ([], True)),
        ((LOCK, "tasks/alpha/tests/test.sh"), (["alpha"], True)),
    ],
)
def test_a_change_reaches_the_tasks_whose_files_or_cases_it_touches_and_everything_when_that_is_unclear(
    changed: tuple[str, ...], expected: tuple[list[str], bool]
) -> None:
    assert reaches(*changed) == expected


def planned(repo: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, dict]:
    capsys.readouterr()
    cases, taskset = str(repo / "cases"), str(repo / "taskset")
    code = main(["plan", cases, "--taskset", taskset, "--base", "main", "--json", *extra])
    printed = capsys.readouterr().out
    return code, json.loads(printed) if printed else {}


def test_an_edited_grader_selects_its_task_and_counts_the_trials_before_it_is_committed(
    repository: Callable,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = repository()
    grader = repo / "taskset" / "tasks" / TASK_NAME / "tests" / "test.sh"
    grader.write_text(grader.read_text() + "\n# edited, not committed\n")

    code, plan = planned(repo, capsys)

    (task,) = plan["tasks"]
    assert (code, plan["everything_because"]) == (0, [])
    assert task["reasons"] == [f"taskset/tasks/{TASK_NAME}/tests/test.sh"]
    # Three cases and the reference solution, once each at least, and each twice more if it had to be confirmed.
    assert (task["cases"], task["trials"], task["most_trials"], task["seconds"]) == (3, 4, 12, None)
    assert "gate" in plan["note"]


def test_a_readme_selects_nothing_and_a_new_file_beside_the_tasks_selects_everything(
    repository: Callable,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = repository()
    change(repo, lambda repo: (repo / "README.md").write_text("A better benchmark.\n"))
    _, unaffected = planned(repo, capsys)
    (repo / "taskset" / "tasks" / "shared.sh").write_text("echo\n")  # never added to git
    _, unclear = planned(repo, capsys)

    assert [task["reasons"] for task in unaffected["tasks"]] == [[]]
    assert unclear["tasks"][0]["reasons"] and "taskset/tasks/shared.sh" in unclear["everything_because"][0]


def test_the_time_a_named_record_took_is_shown_as_that_and_not_as_a_forecast(
    repository: Callable,
    fake_harbor: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = repository()
    runs = str(tmp_path / "runs")
    replayed = ["replay", str(repo / "cases"), "--taskset", str(repo / "taskset"), "--harbor", fake_harbor]
    assert main([*replayed, "--runs-dir", runs]) == 0
    (record,) = Path(runs).glob("*/results.json")
    grader = repo / "taskset" / "tasks" / TASK_NAME / "tests" / "test.sh"
    grader.write_text(grader.read_text() + "\n# edited\n")

    code, plan = planned(repo, capsys, "--times-from", str(record))

    took = sum(run["observation"]["seconds"] for result in saved_results(tmp_path)["results"] for run in result["runs"])
    assert code == 0 and plan["tasks"][0]["seconds"] == pytest.approx(took)


@pytest.mark.parametrize("base", ["no-such-revision", "--output=elsewhere"])
def test_a_base_that_cannot_be_read_is_exit_2_and_never_an_empty_plan(
    repository: Callable,
    capsys: pytest.CaptureFixture[str],
    base: str,
) -> None:
    repo = repository()
    capsys.readouterr()

    code = main(["plan", str(repo / "cases"), "--taskset", str(repo / "taskset"), f"--base={base}"])

    shown = capsys.readouterr()
    assert (code, shown.out) == (2, "")
    assert "Replay every case" in shown.err


def test_a_new_file_that_git_ignores_still_selects_its_task(
    repository: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: a replay copies an ignored file with the rest of the task, and the plan selected nothing."""
    repo = repository()
    (repo / ".git" / "info" / "exclude").write_text("*.local\n")
    (repo / "taskset" / "tasks" / TASK_NAME / "tests" / "extra.local").write_text("echo\n")

    _, plan = planned(repo, capsys)

    assert plan["tasks"][0]["reasons"] == [f"taskset/tasks/{TASK_NAME}/tests/extra.local"]


def test_cases_that_git_does_not_track_are_exit_2_and_not_a_plan_that_selects_nothing(
    repository: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = repository()
    shutil.copytree(repo / "cases", repo / "private")
    (repo / ".git" / "info" / "exclude").write_text("private/\n")
    capsys.readouterr()

    code = main(["plan", str(repo / "private"), "--taskset", str(repo / "taskset"), "--base", "main"])

    shown = capsys.readouterr()
    assert (code, shown.out) == (2, "")
    assert "git tracks no file" in shown.err


def test_a_submodule_told_to_be_ignored_still_selects_its_task(
    repository: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = repository()
    inside = f"taskset/tasks/{TASK_NAME}/tests/lib"
    first = git(repo, "rev-parse", "HEAD")
    (repo / ".gitmodules").write_text(f'[submodule "lib"]\n\tpath = {inside}\n\turl = ./lib\n\tignore = all\n')
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{first},{inside}")
    git(repo, "add", ".gitmodules")
    git(repo, "commit", "--quiet", "--message", "A submodule")
    git(repo, "checkout", "--quiet", "-b", "bump")
    git(repo, "update-index", "--cacheinfo", f"160000,{git(repo, 'rev-parse', 'HEAD')},{inside}")
    git(repo, "commit", "--quiet", "--message", "The submodule moves")

    _, plan = planned(repo, capsys)

    assert inside in plan["tasks"][0]["reasons"]
