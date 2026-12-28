"""Tests for `gradelock gate`: its rules one at a time, then the command on a small repository.

The rules are the ones the example workflow used to hold as shell: which commit is the base, which lock
file is the baseline, which label approves one, which folders are new tasks. The command is then run on
the hand-written fixture task, in a temporary git repository, with the stand-in for Harbor of conftest.py.
tests/test_workflow.py runs the same command as a workflow calls it, on a bundled example task.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import GRADE_BOTH_FILES, GRADE_ONLY_A, SOLVE_NO_NEWLINE, SOLVE_ONLY_A, TASK_NAME

from gradelock import cli, demo, gate, harbor, meta, replay
from gradelock.cli import main

GIT_ENVIRONMENT = {
    "GIT_AUTHOR_NAME": "A. Contributor",
    "GIT_AUTHOR_EMAIL": "contributor@example.test",
    "GIT_COMMITTER_NAME": "A. Contributor",
    "GIT_COMMITTER_EMAIL": "contributor@example.test",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}
SOLVE_NOTHING = "#!/bin/bash\n"
OWN_LOCK = b"the lock in the checkout"
OWN_LABEL = "gradelock-baseline:479a962fc6c31e82c83d29e3"  # from `printf 'the lock in the checkout' | shasum -a 256`
NO_SUCH_COMMIT = "0123456789012345678901234567890123456789"
TRACKED = ("taskset", "cases", "README.md")  # the test's folder also holds its stand-in for Harbor and its output


@pytest.fixture(autouse=True)
def _git_reads_no_configuration_of_this_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """The gate starts git itself. What it finds must not depend on the developer's own git settings."""
    for name, value in GIT_ENVIRONMENT.items():
        monkeypatch.setenv(name, value)


def git(folder: Path, *arguments: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), *arguments], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def commit(folder: Path, message: str) -> str:
    git(folder, "add", "--all")
    git(folder, "commit", "--quiet", "--message", message)
    return git(folder, "rev-parse", "HEAD")


# The rules, one at a time.


def test_the_base_of_a_merge_commit_is_its_first_parent_whatever_base_is_named() -> None:
    """GitHub checks out its merge of the pull request into the base branch, which can be newer than the event's."""
    assert gate.base_of(("1111", "2222"), "3333") == "1111"


@pytest.mark.parametrize("parents", [("1111",), ()], ids=["one parent", "no parent"])
def test_the_base_of_a_checkout_that_is_not_a_merge_is_the_one_named(parents: tuple[str, ...]) -> None:
    assert gate.base_of(parents, "3333") == "3333"


def test_the_approval_label_names_the_first_24_hex_digits_of_the_lock_files_sha_256() -> None:
    """The digest is from `printf '{"cases": {}}\\n' | shasum -a 256`, not from the code under test."""
    assert gate.approval_label(b'{"cases": {}}\n') == "gradelock-baseline:24917825d92c5162d0f1d8c1"


@pytest.mark.parametrize(
    ("base", "labels", "source", "lock"),
    [
        (None, (), "own (no lock on base)", OWN_LOCK),
        (OWN_LOCK, (), "own (identical)", OWN_LOCK),
        (b"the lock at the base", ("bug", OWN_LABEL), "own (approved)", OWN_LOCK),
        (b"the lock at the base", (), "base", b"the lock at the base"),
        (
            b"the lock at the base",
            ("bug", "gradelock-baseline:24917825d92c5162d0f1d8c1"),
            "base",
            b"the lock at the base",
        ),
        (b"the lock at the base", (OWN_LABEL + "0", "x" + OWN_LABEL), "base", b"the lock at the base"),
    ],
    ids=["no lock at the base", "the same file", "approved", "not approved", "another lock approved", "nearly"],
)
def test_the_baseline_is_the_bases_lock_unless_the_checkouts_own_can_be_trusted(
    base: bytes | None, labels: tuple[str, ...], source: str, lock: bytes
) -> None:
    chosen = gate.choose_baseline(OWN_LOCK, base, labels)

    assert (chosen.source, chosen.lock, chosen.label) == (source, lock, OWN_LABEL)


@pytest.mark.parametrize(
    ("text", "labels"),
    [('["bug", "gradelock-baseline:abc"]', ("bug", "gradelock-baseline:abc")), ("[]", ()), ("null", ()), ("", ())],
)
def test_labels_are_read_as_a_json_list_of_names(text: str, labels: tuple[str, ...]) -> None:
    assert gate.labels_from(text) == labels


@pytest.mark.parametrize("text", ["bug", '"bug"', "[1]", '{"bug": true}', '[["bug"]]', "[" * 100_000])
def test_labels_that_are_not_a_json_list_of_names_are_refused(text: str) -> None:
    with pytest.raises(gate.GateError, match="--labels-json"):
        gate.labels_from(text)


@pytest.fixture
def tasks(tmp_path: Path) -> Callable[..., tuple[Path, str]]:
    """A repository with one task and one file beside it, committed. Returns it and its commit, after `prepare`."""

    def build(prepare: Callable[[Path], None] = lambda repo: None, taskset: str = ".") -> tuple[Path, str]:
        repo = tmp_path / "tasks-only"
        (repo / taskset / "tasks" / "old").mkdir(parents=True)
        (repo / taskset / "tasks" / "old" / "task.toml").write_text("old\n")
        (repo / taskset / "tasks" / "later").write_text("soon\n")
        prepare(repo)
        git(repo, "init", "--quiet", "--initial-branch", "main")
        return repo, commit(repo, "The tasks as they stand")

    return build


def add_task(repo: Path, name: str, taskset: str = ".") -> None:
    (repo / taskset / "tasks" / name).mkdir()
    (repo / taskset / "tasks" / name / "task.toml").write_text("new\n")
    (repo / taskset / "tasks" / name / "instruction.md").write_text("new\n")


@pytest.mark.parametrize("name", ["ini-merge", "-n", "-e", "tâche", "*", "::error::not a command"])
def test_a_folder_added_under_tasks_is_a_new_task_whatever_it_is_called(tasks: Callable, name: str) -> None:
    """Regression, from the shell this replaces: a task folder named -n was swallowed by `echo`."""
    repo, base = tasks()
    add_task(repo, name)
    commit(repo, "A new task")

    assert gate.new_tasks(repo, base) == (name,)


def test_new_tasks_are_listed_once_each_in_order_and_a_task_the_base_had_is_not_one(tasks: Callable) -> None:
    repo, base = tasks()
    add_task(repo, "b-task")
    add_task(repo, "a-task")
    (repo / "tasks" / "old" / "notes.md").write_text("A file added to a task the base already had.\n")
    commit(repo, "Two new tasks")

    assert gate.new_tasks(repo, base) == ("a-task", "b-task")


def test_a_file_added_beside_the_task_folders_is_not_a_task_and_a_link_there_is(tasks: Callable) -> None:
    """git lists a link as one name under tasks/, as it lists a file. A link can lead to a task."""
    repo, base = tasks()
    (repo / "tasks" / "README.md").write_text("The tasks.\n")
    (repo / "tasks" / "linked").symlink_to("../elsewhere")
    commit(repo, "A file and a link")

    assert gate.new_tasks(repo, base) == ("linked",)


def test_a_folder_that_takes_the_place_of_a_file_is_a_new_task(tasks: Callable) -> None:
    repo, base = tasks()
    (repo / "tasks" / "later").unlink()
    add_task(repo, "later")
    commit(repo, "A folder where there was a file")

    assert gate.new_tasks(repo, base) == ("later",)


def test_a_renamed_task_is_a_new_task(tasks: Callable) -> None:
    """git reports a moved folder as a rename unless told not to, and then nothing was 'added'."""
    repo, base = tasks()
    shutil.move(repo / "tasks" / "old", repo / "tasks" / "new-name")
    commit(repo, "A task renamed")

    assert gate.new_tasks(repo, base) == ("new-name",)


@pytest.mark.parametrize("name", ["old\nold", "a\x1b[2Jb", "a\rb"], ids=["a line break", "an escape", "a return"])
def test_a_new_task_whose_name_cannot_be_printed_stops_the_gate(tasks: Callable, name: str) -> None:
    """Regression: a folder called `old<line break>old` read as a task that was already there."""
    repo, base = tasks()
    add_task(repo, name)
    commit(repo, "A task with a name made to mislead")

    with pytest.raises(gate.GateError, match="cannot be printed"):
        gate.new_tasks(repo, base)


def test_tasks_are_found_in_a_task_set_that_is_a_folder_of_the_repository(tasks: Callable) -> None:
    repo, base = tasks(taskset="bench")
    add_task(repo, "new", taskset="bench")
    (repo / "tasks").mkdir()
    (repo / "tasks" / "not-of-this-task-set").write_text("Outside the task set.\n")
    commit(repo, "A new task")

    assert gate.new_tasks(repo / "bench", base) == ("new",)


def test_tasks_kept_at_the_top_of_the_task_set_are_found_when_the_gate_is_told_so(tasks: Callable) -> None:
    repo, base = tasks()
    add_task(repo, "new")
    commit(repo, "A new task")

    assert gate.new_tasks(repo / "tasks", base, ".") == ("new",)


def test_at_the_top_of_a_task_set_a_new_folder_is_a_task_only_if_it_holds_a_task_toml(tasks: Callable) -> None:
    """A task set with its tasks at the top also has `docs` and `.github` there. A pull request that adds one of
    those adds no task. A link there is still taken for one: what it points at cannot be read from the commit."""
    repo, base = tasks()
    add_task(repo, "new")
    for folder in ("docs", ".github/workflows"):
        (repo / "tasks" / folder).mkdir(parents=True)
        (repo / "tasks" / folder / "notes.md").write_text("Not a task.\n")
    (repo / "tasks" / "linked").symlink_to("old")
    commit(repo, "A new task, two folders that are none, and a link")

    assert gate.new_tasks(repo / "tasks", base, ".") == ("linked", "new")
    assert gate.new_tasks(repo, base) == (".github", "docs", "linked", "new")  # under `tasks`, every folder is one


@pytest.mark.parametrize(
    ("said", "too_old"),
    [
        ("git version 2.50.1 (Apple Git-155)", False),
        ("git version 2.38.0", False),
        ("git version 2.37.9", True),
        ("git version 1.9.1", True),
        ("no such program", True),
    ],
)
def test_a_git_that_does_not_know_how_to_refuse_a_planted_repository_is_too_old(said: str, too_old: bool) -> None:
    """git 2.38 is the first with `safe.bareRepository`. An older one ignores the setting without a word."""
    assert gate.git_is_too_old(said) is too_old


@pytest.fixture
def planted(tmp_path: Path) -> tuple[Path, str]:
    """A task set in the folder `bench` of a repository, with the files of another repository committed into it.

    HEAD, config, objects and refs are ordinary files to the commit that holds them. To a git started in that
    folder they are a repository: its history is whatever the pull request wrote, and its config can name
    programs for git to run. Returns the task set, and the commit of the real repository.
    """
    other = tmp_path / "other"
    (other / "tasks" / "note").mkdir(parents=True)
    (other / "tasks" / "note" / "task.toml").write_text("not this benchmark's\n")
    git(other, "init", "--quiet", "--initial-branch", "main")
    commit(other, "Another history")
    bench = tmp_path / "repo" / "bench"
    (bench / "tasks" / "old").mkdir(parents=True)
    (bench / "tasks" / "old" / "task.toml").write_text("old\n")
    git(bench.parent, "init", "--quiet", "--initial-branch", "main")
    base = commit(bench.parent, "The tasks as they stand")
    (bench / "tasks" / "old" / "task.toml").write_text("changed\n")
    for name in ("HEAD", "config"):
        shutil.copy(other / ".git" / name, bench / name)
    for name in ("objects", "refs"):
        shutil.copytree(other / ".git" / name, bench / name)
    commit(bench.parent, "A change, and a repository's files beside it")
    return bench, base


def test_the_files_of_a_repository_committed_into_the_task_set_are_never_taken_for_its_history(
    planted: tuple[Path, str], tmp_path: Path
) -> None:
    """Regression: the gate read the planted history, found that nothing differed in it, and exited 0."""
    bench, _ = planted

    with pytest.raises(gate.GateError, match="bare repository"):
        gate._base_commit(bench, "main")  # `main` of the planted history, were it read
    assert meta.taskset(bench, "main")["commit"] is None
    assert replay.task_at(bench, "note", "main", tmp_path / "extracted") is None


def test_a_file_that_becomes_a_link_is_a_new_task(tasks: Callable) -> None:
    """Regression: git calls this a change of type, not an addition, and the list of added paths left it out."""
    repo, base = tasks()
    (repo / "tasks" / "later").unlink()
    (repo / "tasks" / "later").symlink_to("../elsewhere")
    commit(repo, "A link where a file was")

    assert gate.new_tasks(repo, base) == ("later",)


def test_a_submodule_the_pull_request_tells_git_to_ignore_is_still_a_new_task_and_a_difference(tasks: Callable) -> None:
    """Regression: `ignore = all` in a .gitmodules the pull request wrote hid the submodule from `git diff`."""
    repo, base = tasks()
    (repo / ".gitmodules").write_text('[submodule "sub"]\n\tpath = tasks/sub\n\turl = ./sub\n\tignore = all\n')
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{base},tasks/sub")
    git(repo, "add", ".gitmodules")
    git(repo, "commit", "--quiet", "--message", "A submodule, and a word to git to overlook it")

    assert gate.new_tasks(repo, base) == ("sub",)
    assert gate._differs(repo, base, ("tasks",)) is True


# The command, on a small repository.


@pytest.fixture
def repository(tmp_path: Path, make_task: Callable, make_case: Callable) -> Callable[..., Path]:
    """The fixture task and three cases for it, marked synthetic, with their lock file, committed on `main`.

    The task set is the folder `taskset` of the repository and the cases are beside it, in `cases`.
    """

    def build(grader: str = GRADE_BOTH_FILES) -> Path:
        taskset = make_task(grader=grader)
        solutions = {"no-newline": ("valid", SOLVE_NO_NEWLINE), "only-a": ("invalid", SOLVE_ONLY_A)}
        for name, (validity, solve) in {**solutions, "nothing": ("invalid", SOLVE_NOTHING)}.items():
            cases = make_case(name, validity, solve, taskset, status="proposed")
            written_with_the_task = ["--synthetic", "--taskset", str(taskset)]  # which also records the run settings
            assert main(["cases", "review", str(cases), f"{TASK_NAME}/{name}", *written_with_the_task]) == 0
        assert main(["cases", "lock", str(cases)]) == 0
        (tmp_path / "README.md").write_text("A benchmark.\n")
        git(tmp_path, "init", "--quiet", "--initial-branch", "main")
        git(tmp_path, "add", *TRACKED)
        git(tmp_path, "commit", "--quiet", "--message", "The benchmark as it stands")
        return tmp_path

    return build


def change(repo: Path, edit: Callable[[Path], None]) -> None:
    """Commit `edit` on a branch of its own, checked out as it is: not merged into `main`."""
    git(repo, "checkout", "--quiet", "-b", "change", "main")
    edit(repo)
    git(repo, "add", "--all", "--", *TRACKED)
    git(repo, "commit", "--quiet", "--message", "A change")


def reword_the_readme(repo: Path) -> None:
    (repo / "README.md").write_text("A better benchmark.\n")


def grade_with(grader: str) -> Callable[[Path], None]:
    return lambda repo: (repo / "taskset" / "tasks" / TASK_NAME / "tests" / "test.sh").write_text(grader)


def relock(repo: Path) -> None:
    assert main(["cases", "lock", str(repo / "cases")]) == 0


def remove_a_case(repo: Path) -> None:
    shutil.rmtree(repo / "cases" / TASK_NAME / "nothing")
    relock(repo)


@pytest.fixture
def run_gate(tmp_path: Path, fake_harbor: str) -> Callable[..., int]:
    """Run `gradelock gate` on the repository, for cases no person reviewed unless a test says otherwise."""

    def run(*extra: str, base: str = "main", unreviewed: bool = True, cases: str = "cases") -> int:
        arguments = ["gate", str(tmp_path / cases), "--taskset", str(tmp_path / "taskset"), "--base", base]
        arguments += ["--harbor", fake_harbor, "--out", str(tmp_path / "out"), "--summary", str(tmp_path / "summary")]
        return main([*arguments, *(["--allow-unreviewed"] if unreviewed else []), *extra])

    return run


def outcome(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "out" / "gate.json").read_text())


def record(tmp_path: Path, side: str = "head") -> dict:
    (results,) = (tmp_path / "out" / side).glob("*/results.json")
    return json.loads(results.read_text())


def test_a_change_to_no_task_and_no_case_exits_0_and_replays_nothing(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    repo = repository()
    change(repo, reword_the_readme)

    code = run_gate()

    assert code == 0
    assert outcome(tmp_path) == {
        "schema_version": 1,
        "exit_code": 0,
        "relevant": False,
        "base": git(repo, "rev-parse", "main"),
        "baseline": None,
        "approval_label": None,
        "required_tasks": [],
        "complete_reports_required": True,
        "head_results": None,
        "base_results": None,
        "comparison": None,
    }
    assert "nothing was replayed" in (tmp_path / "summary").read_text()
    assert not (tmp_path / "out" / "head").exists()


def test_a_grader_that_still_gets_every_case_right_passes_and_the_outcome_says_what_was_done(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))

    code = run_gate()

    found, made = outcome(tmp_path), record(tmp_path)
    (results,) = (tmp_path / "out" / "head").glob("*/results.json")
    assert (code, found["exit_code"], found["relevant"]) == (0, 0, True)
    assert (found["baseline"], found["required_tasks"]) == ("own (identical)", [])
    assert (found["head_results"], found["base_results"], found["comparison"]) == (str(results), None, None)
    # The replay was the strict one, on fresh trials, against the lock file the gate chose.
    rules = made["policy"]
    assert (rules["ci"], rules["require_both_claims"], rules["require_context"]) == (True, True, True)
    assert (rules["require_reviewed"], rules["baseline"]) == (False, str(tmp_path / "out" / "trusted.lock.json"))
    assert (made["execution"]["require_complete_reports"], made["execution"]["recordings"]) == (True, "refused")
    assert [row["outcome"] for row in made["results"]] == [
        "correct_accept",
        "correct_accept",
        "correct_reject",
        "correct_reject",
    ]


def test_a_weakened_grader_exits_1(repository: Callable, run_gate: Callable, tmp_path: Path) -> None:
    repo = repository()
    change(repo, grade_with(GRADE_ONLY_A))

    code = run_gate()

    assert (code, outcome(tmp_path)["exit_code"]) == (1, 1)
    assert "false_accept" in (tmp_path / "summary").read_text()


def test_cases_no_person_reviewed_fail_the_gate_unless_it_is_told_to_allow_them(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))

    code = run_gate(unreviewed=False)

    assert code == 2
    assert record(tmp_path)["policy"]["require_reviewed"] is True
    assert "not covered by a current review by a person" in "".join(record(tmp_path)["policy_problems"])


def test_in_a_merge_checkout_the_base_is_the_first_parent_and_not_the_one_named(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))
    git(repo, "checkout", "--quiet", "--detach", "main")
    git(repo, "merge", "--quiet", "--no-ff", "--message", "Merge of the pull request into main", "change")

    code = run_gate(base=NO_SUCH_COMMIT)

    assert (code, outcome(tmp_path)["base"]) == (0, git(repo, "rev-parse", "main"))


@pytest.mark.parametrize("base", [NO_SUCH_COMMIT, "no-such-branch", "--output=/tmp/x", ""])
def test_a_base_that_is_not_a_commit_of_the_checkout_stops_the_gate_and_is_never_no_change(
    repository: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str], base: str
) -> None:
    """In the shell this replaces, a base that git did not have read as 'the base has no lock file'."""
    repo = repository()
    change(repo, remove_a_case)

    code = run_gate(f"--base={base}")

    found = outcome(tmp_path)
    assert (code, found["exit_code"], found["relevant"], found["baseline"]) == (2, 2, None, None)
    assert "fetch-depth: 0" in capsys.readouterr().err
    assert "stopped with exit code 2 before a replay gave a verdict" in (tmp_path / "summary").read_text()
    assert not (tmp_path / "out" / "head").exists()


def test_a_folder_that_is_not_a_git_checkout_stops_the_gate(
    make_task: Callable, make_case: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case("only-a", "invalid", SOLVE_ONLY_A, make_task())

    code = run_gate()

    assert (code, outcome(tmp_path)["exit_code"]) == (2, 2)
    assert "is not a git checkout" in capsys.readouterr().err


def test_a_lock_file_that_does_not_list_the_cases_stops_the_gate_before_a_baseline_is_chosen_or_a_case_replayed(
    repository: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The order matters. Without the check, one change could empty the lock and a later one delete the cases."""
    repo = repository()
    cases = repo / "cases" / TASK_NAME
    change(repo, lambda repo: shutil.copytree(cases / "only-a", cases / "only-a-again"))

    code = run_gate()

    found = outcome(tmp_path)
    assert (code, found["exit_code"], found["relevant"]) == (2, 2, True)
    assert (found["baseline"], found["approval_label"], found["head_results"]) == (None, None, None)
    assert f"does not match the cases: {TASK_NAME}/only-a-again" in capsys.readouterr().err
    assert not (tmp_path / "out" / "head").exists() and not (tmp_path / "out" / "trusted.lock.json").exists()


def test_a_checkout_with_no_lock_file_stops_the_gate(repository: Callable, run_gate: Callable, tmp_path: Path) -> None:
    repo = repository()
    change(repo, lambda repo: (repo / "cases" / "gradelock.lock.json").unlink())

    code = run_gate()

    assert (code, outcome(tmp_path)["head_results"]) == (2, None)


def test_a_removed_case_answers_to_the_bases_lock_until_a_label_approves_exactly_this_one(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    repo = repository()
    change(repo, remove_a_case)

    refused = run_gate()
    asked_for = outcome(tmp_path)
    told = (tmp_path / "summary").read_text()
    approved = run_gate("--labels-json", json.dumps(["bug", asked_for["approval_label"]]))

    assert (refused, asked_for["baseline"]) == (2, "base")
    assert f"adds the label `{asked_for['approval_label']}`" in told
    assert f"in the baseline and no longer among the cases: {TASK_NAME}/nothing" in told
    assert (approved, outcome(tmp_path)["baseline"]) == (0, "own (approved)")
    assert "A maintainer approved exactly this inventory" in (tmp_path / "summary").read_text()


def test_a_base_with_no_lock_file_makes_the_checkouts_own_the_baseline_and_says_so(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    repo = repository()
    git(repo, "rm", "--quiet", "cases/gradelock.lock.json")
    git(repo, "commit", "--quiet", "--message", "Before there was a lock file")
    change(repo, relock)

    code = run_gate()

    assert (code, outcome(tmp_path)["baseline"]) == (0, "own (no lock on base)")
    assert "The base branch has no lock file yet" in (tmp_path / "summary").read_text()


@pytest.mark.parametrize("labels", ["bug", '{"gradelock-baseline:0": true}'])
def test_labels_that_are_not_a_json_list_stop_the_gate(
    repository: Callable, run_gate: Callable, tmp_path: Path, labels: str
) -> None:
    repo = repository()
    change(repo, remove_a_case)

    code = run_gate("--labels-json", labels)

    assert (code, outcome(tmp_path)["head_results"]) == (2, None)


def test_a_new_task_with_no_case_fails_and_its_name_cannot_start_a_line_of_the_log(
    repository: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A CI runner obeys a line that starts with `::`, and a folder may be called anything."""
    repo = repository()
    name = "::error::not a command"
    tasks = repo / "taskset" / "tasks"
    change(repo, lambda repo: shutil.copytree(tasks / TASK_NAME, tasks / name))

    code = run_gate()

    printed = capsys.readouterr()
    assert (code, outcome(tmp_path)["required_tasks"]) == (2, [name])
    assert f"task {name} has no enforced" in "".join(record(tmp_path)["policy_problems"])
    assert name in printed.out
    assert not [line for line in (printed.out + printed.err).splitlines() if line.lstrip().startswith("::")]


def test_the_comparison_with_the_base_is_made_only_when_asked_for(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    repo = repository(grader=GRADE_ONLY_A)
    change(repo, grade_with(GRADE_BOTH_FILES))

    without = run_gate()
    not_made, base_replayed = outcome(tmp_path), (tmp_path / "out" / "base").exists()
    with_it = run_gate("--compare-base")

    found = outcome(tmp_path)
    assert (without, not_made["base_results"], not_made["comparison"], base_replayed) == (0, None, None, False)
    assert (with_it, found["comparison"]) == (0, str(tmp_path / "out" / "comparison.json"))
    compared = json.loads((tmp_path / "out" / "comparison.json").read_text())
    assert (compared["summary"]["fixed"], compared["summary"]["regressions"], compared["exit_code"]) == (1, 0, 0)
    # The base was replayed at the base commit, under the evidence rules of the head and under no policy.
    base, head = record(tmp_path, "base"), json.loads(Path(found["head_results"]).read_text())
    assert base["taskset"]["ref"] == git(repo, "rev-parse", "main") and base["policy"]["ci"] is False
    assert base["execution"]["require_complete_reports"] is head["execution"]["require_complete_reports"] is True
    assert base["execution"]["recorded_runs"] == head["execution"]["recorded_runs"] == 0  # trials made now


def test_a_comparison_that_finds_a_regression_does_not_change_the_gates_exit_code(
    repository: Callable, run_gate: Callable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A report, never the gate. Here the comparison is made to exit 1 beside a head replay that exits 0."""
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))
    run_as_it_is = gate._run

    def run(asked: argparse.Namespace) -> int:
        code = run_as_it_is(asked)
        return 1 if hasattr(asked, "head_results") else code  # only `compare` has that option

    monkeypatch.setattr(gate, "_run", run)

    code = run_gate("--compare-base")

    found = outcome(tmp_path)
    assert (code, found["exit_code"], found["comparison"]) == (0, 0, str(tmp_path / "out" / "comparison.json"))


def test_a_gate_interrupted_while_it_compares_never_exits_0(
    repository: Callable, run_gate: Callable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The head replay passed. An interrupt after it still ends the command as every interrupted command ends: 2."""
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))

    def interrupted(*_: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(gate, "_compared", interrupted)

    code = run_gate("--compare-base")

    found = outcome(tmp_path)
    assert (code, found["exit_code"], found["comparison"]) == (2, 2, None)
    assert found["head_results"] is not None  # what the head replay found is still there to read


@pytest.mark.parametrize("stopped_by", [RuntimeError("no room"), KeyboardInterrupt()])
def test_a_comparison_that_cannot_be_made_leaves_the_head_replays_exit_code(
    repository: Callable,
    run_gate: Callable,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    stopped_by: BaseException,
) -> None:
    repo = repository()
    change(repo, grade_with(GRADE_ONLY_A))

    def stop(*_: object) -> None:
        raise stopped_by

    monkeypatch.setattr(gate, "_compared", stop)

    code = run_gate("--compare-base")

    found = outcome(tmp_path)
    assert (code, found["exit_code"], found["comparison"]) == (1, 1, None)  # a 1 is never hidden behind a 2
    assert "the comparison with the base was not made" in capsys.readouterr().err


def move_the_cases_behind_a_link(repo: Path) -> None:
    (repo / "cases").rename(repo / "store")
    (repo / "cases").symlink_to("store")
    git(repo, "add", "store")


def move_the_lock_file_behind_a_link(repo: Path) -> None:
    (repo / "cases" / "gradelock.lock.json").rename(repo / "the-lock.json")
    (repo / "cases" / "gradelock.lock.json").symlink_to("../the-lock.json")
    git(repo, "add", "the-lock.json")


@pytest.mark.parametrize("move", [move_the_cases_behind_a_link, move_the_lock_file_behind_a_link])
def test_cases_or_a_lock_file_reached_through_a_link_stop_the_gate(
    repository: Callable,
    run_gate: Callable,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    move: Callable[[Path], None],
) -> None:
    """Regression: git watches the link, not what it leads to. Once `cases` was a link, a pull request that
    removed a case behind it changed nothing git was asked about, and one that removed a case and weakened a
    grader found no lock file at the base, and was held to its own."""
    repo = repository()
    change(repo, move)

    code = run_gate()

    found = outcome(tmp_path)
    assert (code, found["exit_code"], found["baseline"], found["head_results"]) == (2, 2, None, None)
    assert "reached through a link" in capsys.readouterr().err


def test_a_base_that_reached_its_cases_through_a_link_is_never_read_as_a_base_with_no_lock_file(
    repository: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = repository()
    move_the_cases_behind_a_link(repo)
    git(repo, "add", "--all", "--", "cases")
    git(repo, "commit", "--quiet", "--message", "The cases behind a link, on the base branch")

    def a_folder_again_with_a_case_removed(repo: Path) -> None:
        (repo / "cases").unlink()
        (repo / "store").rename(repo / "cases")
        git(repo, "rm", "--quiet", "-r", "--cached", "store")
        remove_a_case(repo)

    change(repo, a_folder_again_with_a_case_removed)

    code = run_gate()

    assert (code, outcome(tmp_path)["baseline"]) == (2, None)  # before: 0, "own (no lock on base)"
    assert "the base revision reaches its lock file through a link" in capsys.readouterr().err


def test_cases_the_commit_does_not_hold_stop_the_gate(
    repository: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cases git does not track never differ from the base, whatever is done to them: nothing would be watched."""
    repo = repository()
    git(repo, "rm", "--quiet", "-r", "--cached", "cases")
    git(repo, "commit", "--quiet", "--message", "The cases, no longer tracked")
    git(repo, "checkout", "--quiet", "-b", "change", "main")
    grade_with(GRADE_BOTH_FILES + "# reworded\n")(repo)
    git(repo, "commit", "--quiet", "--all", "--message", "A grader reworded")

    code = run_gate()

    assert (code, outcome(tmp_path)["baseline"]) == (2, None)  # before: 0, "own (no lock on base)"
    assert "is not a folder of the commit" in capsys.readouterr().err


def test_a_task_that_has_cases_and_is_not_under_the_watched_folder_stops_the_gate(
    repository: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: a replay finds a task at the top of the task set when `tasks/` has none of that name, and
    the gate watches `tasks/`. Moved there by one pull request, its grader was weakened by the next, which
    changed nothing the gate asked git about."""
    repo = repository()
    (repo / "taskset" / "tasks" / "another").mkdir()
    (repo / "taskset" / "tasks" / "another" / "task.toml").write_text("another\n")
    git(repo, "mv", f"taskset/tasks/{TASK_NAME}", f"taskset/{TASK_NAME}")
    git(repo, "add", "taskset")
    git(repo, "commit", "--quiet", "--message", "The task at the top of the task set, on the base branch")
    change(repo, lambda repo: (repo / "taskset" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_ONLY_A))

    code = run_gate()

    assert (code, outcome(tmp_path)["relevant"]) == (2, None)  # before: 0, "no task and no case differs"
    assert f"{TASK_NAME} has cases and is not a task under tasks/" in capsys.readouterr().err


def test_a_task_moved_to_the_top_with_one_file_left_behind_under_tasks_stops_the_gate(
    repository: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression, found after the test above passed: a replay takes a task from `tasks/` only if its task.toml is
    there. With a README left in `tasks/<task>/`, the folder was still there for the gate and not for the replay."""
    repo = repository()
    git(repo, "mv", f"taskset/tasks/{TASK_NAME}", f"taskset/{TASK_NAME}")
    (repo / "taskset" / "tasks" / TASK_NAME).mkdir()
    (repo / "taskset" / "tasks" / TASK_NAME / "README.md").write_text("Moved.\n")
    git(repo, "add", "taskset")
    git(repo, "commit", "--quiet", "--message", "The task at the top, and a note where it was")
    change(repo, lambda repo: (repo / "taskset" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_ONLY_A))

    code = run_gate()

    assert (code, outcome(tmp_path)["relevant"]) == (2, None)  # before: 0, "no task and no case differs"
    assert f"{TASK_NAME} has cases and is not a task under tasks/" in capsys.readouterr().err


def test_with_tasks_at_the_top_a_second_copy_under_tasks_stops_the_gate(
    repository: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: a replay prefers `tasks/<task>`. A pull request added a sound copy there and weakened the
    task at the top: the copy was replayed and passed, and the task people use was never run."""
    repo = repository()
    git(repo, "mv", f"taskset/tasks/{TASK_NAME}", f"taskset/{TASK_NAME}")
    git(repo, "commit", "--quiet", "--message", "The task at the top of the task set, on the base branch")

    def add_a_sound_copy_and_weaken_the_task(repo: Path) -> None:
        shutil.copytree(repo / "taskset" / TASK_NAME, repo / "taskset" / "tasks" / TASK_NAME)
        (repo / "taskset" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_ONLY_A)

    change(repo, add_a_sound_copy_and_weaken_the_task)

    code = run_gate("--tasks-dir", ".")

    assert (code, outcome(tmp_path)["head_results"]) == (2, None)  # before: 0, every case graded correctly
    assert f"the task {TASK_NAME} has cases and must be in one place" in capsys.readouterr().err


def at_the_top(repository: Callable) -> Path:
    """The repository with its task at the top of the task set, committed on `main`: the layout of `--tasks-dir .`."""
    repo = repository()
    git(repo, "mv", f"taskset/tasks/{TASK_NAME}", f"taskset/{TASK_NAME}")
    (repo / "taskset" / "tasks" / "README.md").write_text("Tasks used to be here.\n")
    git(repo, "add", "taskset")
    git(repo, "commit", "--quiet", "--message", "The task at the top of the task set, on the base branch")
    return repo


def a_weak_task_behind_a_link_and_a_sound_copy_under_tasks(repo: Path) -> None:
    taskset = repo / "taskset"
    shutil.copytree(taskset / TASK_NAME, taskset / "tasks" / TASK_NAME)
    (taskset / TASK_NAME).rename(taskset / "tasks" / "weak")
    (taskset / "tasks" / "weak" / "tests" / "test.sh").write_text(GRADE_ONLY_A)
    (taskset / TASK_NAME).symlink_to("tasks/weak")


def a_sound_copy_behind_a_linked_tasks_folder(repo: Path) -> None:
    taskset = repo / "taskset"
    shutil.copytree(taskset / TASK_NAME, taskset / "decoy" / TASK_NAME)
    shutil.rmtree(taskset / "tasks")
    (taskset / "tasks").symlink_to("decoy")
    (taskset / TASK_NAME / "tests" / "test.sh").write_text(GRADE_ONLY_A)
    git(repo, "add", "taskset")


@pytest.mark.parametrize(
    "edit", [a_weak_task_behind_a_link_and_a_sound_copy_under_tasks, a_sound_copy_behind_a_linked_tasks_folder]
)
def test_a_task_the_replay_would_reach_through_a_link_stops_the_gate(
    repository: Callable,
    run_gate: Callable,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    edit: Callable[[Path], None],
) -> None:
    """Regression, the fourth of its kind: git follows no link and the replay does. A task that was there for the
    replay, through a link, was not there for the check, so a sound copy was replayed in place of a weakened task."""
    repo = at_the_top(repository)
    change(repo, edit)

    code = run_gate("--tasks-dir", ".")

    assert (code, outcome(tmp_path)["head_results"]) == (2, None)  # before: 0, every case graded correctly
    assert f"the task {TASK_NAME}" in capsys.readouterr().err


@pytest.mark.parametrize(("grader", "code"), [(GRADE_BOTH_FILES + "# reworded\n", 0), (GRADE_ONLY_A, 1)])
def test_a_task_kept_at_the_top_of_the_task_set_is_still_replayed_and_judged(
    repository: Callable, run_gate: Callable, tmp_path: Path, grader: str, code: int
) -> None:
    """The refusals above must cost nothing to a benchmark that keeps its tasks at the top of its task set: every
    case is still replayed, a grader that gets them right passes, and one that does not fails."""
    repo = at_the_top(repository)
    change(repo, lambda repo: (repo / "taskset" / TASK_NAME / "tests" / "test.sh").write_text(grader))

    assert run_gate("--tasks-dir", ".") == code

    replayed = {row["case_id"] for row in record(tmp_path)["results"]}
    assert outcome(tmp_path)["relevant"] is True
    assert replayed >= {f"{TASK_NAME}/no-newline", f"{TASK_NAME}/only-a", f"{TASK_NAME}/nothing"}


def test_the_gate_looks_for_a_task_where_a_replay_does_and_in_that_order() -> None:
    """One rule, in one place, for both. They disagreed four times while each had its own."""
    assert replay.task_places("two-files") == ("tasks/two-files", "two-files")


def test_the_folder_of_tasks_is_tasks_or_the_top_of_the_task_set_and_nothing_else(
    repository: Callable, run_gate: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    """A replay looks for a task in two places. Told to watch a third, the gate would watch what is not replayed."""
    repo = repository()

    def add_a_folder_of_graders(repo: Path) -> None:
        (repo / "taskset" / "graders").mkdir()
        (repo / "taskset" / "graders" / "one.sh").write_text(GRADE_ONLY_A)

    change(repo, add_a_folder_of_graders)

    assert run_gate("--tasks-dir", "graders") == 2
    assert "--tasks-dir is `tasks` or `.`" in capsys.readouterr().err


def test_a_task_set_reached_through_a_link_stops_the_gate(
    repository: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: git is started in the task set's folder and follows a link there, to a folder nobody
    watches, while the files replayed are the ones the link leads to."""
    repo = repository()
    shutil.copytree(repo / "taskset", repo / "unwatched")
    (repo / "unwatched" / "tasks" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_ONLY_A)
    git(repo, "add", "unwatched")
    git(repo, "commit", "--quiet", "--message", "A copy of the task set with a weak grader, where nothing looks")

    def link_the_task_set_to_it(repo: Path) -> None:
        shutil.rmtree(repo / "taskset")
        (repo / "taskset").symlink_to("unwatched")

    change(repo, link_the_task_set_to_it)

    code = run_gate()

    assert (code, outcome(tmp_path)["relevant"]) == (2, None)  # before: 0, "no task and no case differs"
    assert "reached through a link" in capsys.readouterr().err


def test_a_task_set_that_is_a_link_to_the_top_of_its_own_repository_stops_the_gate(
    repository: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: with the task set a link to the repository's top, git found no folder between the two
    and the link itself was never looked at. Tasks and cases moved to the top were then all new to the gate, and
    the base had no lock file where it looked, so the pull request's own lock became the baseline."""
    repo = repository()
    git(repo, "mv", "cases", "taskset/cases")
    git(repo, "commit", "--quiet", "--message", "The cases inside the task set, on the base branch")

    def move_everything_to_the_top_and_link_the_task_set_there(repo: Path) -> None:
        (repo / "taskset" / "tasks").rename(repo / "tasks")
        (repo / "taskset" / "cases").rename(repo / "cases")
        (repo / "taskset").rmdir()
        (repo / "taskset").symlink_to(".")
        (repo / "tasks" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_ONLY_A)
        shutil.rmtree(repo / "cases" / TASK_NAME / "only-a")  # the case that would catch the weaker grader
        relock(repo)
        git(repo, "add", "tasks")

    change(repo, move_everything_to_the_top_and_link_the_task_set_there)

    code = run_gate(cases="taskset/cases")

    assert (code, outcome(tmp_path)["relevant"]) == (2, None)  # before: 0, with the checkout's own lock trusted
    assert "reached through a link" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("edit", "relevant"), [(reword_the_readme, False), (grade_with(GRADE_BOTH_FILES + "# reworded\n"), True)]
)
def test_retired_cases_of_a_task_that_is_gone_do_not_stop_the_gate(
    repository: Callable,
    run_gate: Callable,
    make_case: Callable,
    tmp_path: Path,
    edit: Callable[[Path], None],
    relevant: bool,
) -> None:
    """Regression: a replay never runs a retired case, whatever happens to its task. The gate asked for
    the task of every case folder, so a benchmark that kept the cases of a task it had removed could merge nothing."""
    repo = repository()
    make_case("old", "invalid", SOLVE_ONLY_A, repo / "taskset", status="retired")
    (repo / "cases" / "a-task-long-gone").mkdir()
    (repo / "cases" / TASK_NAME / "old").rename(repo / "cases" / "a-task-long-gone" / "old")
    relock(repo)
    git(repo, "add", "cases")
    git(repo, "commit", "--quiet", "--message", "A retired case, kept after its task was removed")
    change(repo, edit)

    code = run_gate()

    assert (code, outcome(tmp_path)["relevant"]) == (0, relevant)  # before: 2, "is not a task under tasks/"


def test_a_git_too_old_to_refuse_a_planted_repository_stops_the_gate(
    repository: Callable,
    run_gate: Callable,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The check above is of no use unless the gate makes it. Nothing failed when the call was taken out."""
    repo = repository()
    change(repo, reword_the_readme)
    monkeypatch.setattr(gate, "git_is_too_old", lambda said: True)

    code = run_gate()

    assert (code, outcome(tmp_path)["relevant"]) == (2, None)
    assert "git 2.38 or newer is needed" in capsys.readouterr().err


def test_a_change_to_gitattributes_alone_is_a_relevant_change(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    """It changes the files git writes into a checkout, the graders among them, without changing one in a commit."""
    repo = repository()
    change(repo, lambda repo: (repo / "taskset" / ".gitattributes").write_text("* text eol=crlf\n"))

    code = run_gate()

    assert (code, outcome(tmp_path)["relevant"]) == (0, True)  # before: not relevant, and nothing replayed


def test_a_link_left_where_the_gate_writes_the_trusted_lock_is_replaced_and_not_followed(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    """Regression: with the default --out, inside the checkout, a committed link there named a file to overwrite."""
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))
    (tmp_path / "elsewhere").write_text("the owner's file\n")
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "trusted.lock.json").symlink_to(tmp_path / "elsewhere")

    code = run_gate()

    assert code == 0
    assert (tmp_path / "elsewhere").read_text() == "the owner's file\n"
    assert not (tmp_path / "out" / "trusted.lock.json").is_symlink()


def test_a_gate_interrupted_while_it_replays_the_base_never_exits_0(
    repository: Callable,
    run_gate: Callable,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Regression: the replay hears the interrupt itself and ends with exit code 2, which the comparison
    threw away. The head replay had passed, so the gate exited 0. Here the interrupt lands in a Harbor run."""
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))
    run_as_it_is = harbor.run_solution

    def interrupted_once_the_head_is_judged(*arguments: object, **options: object) -> harbor.Observation:
        if any((tmp_path / "out" / "head").glob("*/results.json")):
            raise KeyboardInterrupt("interrupted")
        return run_as_it_is(*arguments, **options)

    monkeypatch.setattr(harbor, "run_solution", interrupted_once_the_head_is_judged)

    code = run_gate("--compare-base")

    found = outcome(tmp_path)
    assert (code, found["exit_code"], found["base_results"], found["comparison"]) == (2, 2, None, None)
    assert found["head_results"] is not None  # what the head replay found is still there to read
    assert "interrupted: the comparison with the base was not made" in capsys.readouterr().err


def test_an_earlier_runs_files_are_not_left_to_be_read_as_this_runs(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))

    first = run_gate("--compare-base")
    had_comparison = (tmp_path / "out" / "comparison.json").is_file()
    second = run_gate("--compare-base", "--labels-json", "not json")

    assert (first, had_comparison, second) == (0, True, 2)
    assert outcome(tmp_path)["exit_code"] == 2
    assert not (tmp_path / "out" / "comparison.json").exists()


def test_a_summary_that_cannot_be_written_never_passes(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    repo = repository()
    change(repo, reword_the_readme)
    (tmp_path / "summary").mkdir()

    code = run_gate()

    assert (code, outcome(tmp_path)["relevant"]) == (2, False)


def test_an_outcome_that_cannot_be_written_turns_a_pass_into_2(
    repository: Callable, run_gate: Callable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))

    def no_room(path: Path, text: str) -> None:
        raise OSError("no space left on device")

    monkeypatch.setattr(gate.records, "write_whole", no_room)

    assert run_gate() == 2


def test_the_gate_starts_each_command_with_exactly_the_options_that_command_has(
    repository: Callable, run_gate: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gate fills in a Namespace for `cases lock`, `replay` and `compare` itself. One that named an option
    the command does not have would set nothing, and say nothing."""
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))
    started: list[argparse.Namespace] = []
    run_as_it_is = gate._run
    monkeypatch.setattr(gate, "_run", lambda asked: started.append(asked) or run_as_it_is(asked))
    as_the_command_line_parses_them = [
        ["cases", "lock", "cases"],
        ["replay", "cases", "--taskset", "."],
        ["replay", "cases", "--taskset", "."],
        ["compare"],
    ]

    assert run_gate("--compare-base") == 0

    expected = [
        set(vars(cli.build_parser().parse_args(line))) - {"command"} for line in as_the_command_line_parses_them
    ]
    assert [set(vars(asked)) for asked in started] == expected


def test_a_lock_file_kept_under_another_name_is_the_one_checked_and_the_one_read_from_the_base(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    repo = repository()
    named = repo / "cases" / "inventory.json"
    git(repo, "mv", "cases/gradelock.lock.json", "cases/inventory.json")
    git(repo, "commit", "--quiet", "--message", "The lock file under another name")

    def remove_a_case_and_lock_again(repo: Path) -> None:
        shutil.rmtree(repo / "cases" / TASK_NAME / "nothing")
        assert main(["cases", "lock", str(repo / "cases"), "--output", str(named)]) == 0

    change(repo, remove_a_case_and_lock_again)

    not_told = run_gate()
    found_untold = outcome(tmp_path)
    told = run_gate("--lock", str(named))

    assert (not_told, found_untold["baseline"]) == (2, None)  # no lock file where the gate looks unless told
    assert (told, outcome(tmp_path)["baseline"]) == (2, "base")
    assert f"in the baseline and no longer among the cases: {TASK_NAME}/nothing" in (tmp_path / "summary").read_text()


def test_task_folders_at_the_top_of_the_task_set_are_watched_once_the_gate_is_told_where_they_are(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    """With no folder `tasks` the gate stops. Left to go on, it would find that nothing under `tasks` changed."""
    repo = repository()
    git(repo, "mv", f"taskset/tasks/{TASK_NAME}", f"taskset/{TASK_NAME}")
    git(repo, "commit", "--quiet", "--message", "The task folders at the top of the task set")
    (repo / "taskset" / "tasks").rmdir()  # git keeps no empty folder, so a fresh checkout has none

    def add_a_task(repo: Path) -> None:
        (repo / "taskset" / "extra").mkdir()
        (repo / "taskset" / "extra" / "task.toml").write_text("")

    change(repo, add_a_task)

    not_told = run_gate()
    found_untold = outcome(tmp_path)
    told = run_gate("--tasks-dir", ".")

    assert (not_told, found_untold["relevant"]) == (2, None)
    assert (told, outcome(tmp_path)["required_tasks"]) == (2, ["extra"])
    assert "task extra has no enforced" in "".join(record(tmp_path)["policy_problems"])


def test_a_cases_folder_that_is_not_there_stops_the_gate_and_never_reads_as_nothing_changed(
    repository: Callable, tmp_path: Path
) -> None:
    repo = repository()
    change(repo, reword_the_readme)
    mistyped = ["gate", str(repo / "casez"), "--taskset", str(repo / "taskset"), "--base", "main"]

    code = main([*mistyped, "--out", str(tmp_path / "out")])

    assert (code, outcome(tmp_path)["relevant"]) == (2, None)


def test_recordings_played_back_fail_the_gate_unless_it_is_declared_a_simulation(tmp_path: Path) -> None:
    """A stand-in that plays recorded trials back is not Harbor. The gate asks for fresh trials unless it is told
    that the run is a simulation, and then the record says so."""
    repo = tmp_path / "laid-out"
    demo.build(repo, ["ledger-replay"])
    cases, taskset = repo / "cases", repo / "tasksets" / "sound"
    assert main(["cases", "lock", str(cases)]) == 0
    git(repo, "init", "--quiet", "--initial-branch", "main")
    commit(repo, "The benchmark as it stands")
    (taskset / "tasks" / "README.md").write_text("The tasks.\n")  # a change the gate must look at, and no new task
    commit(repo, "A change")
    stand_in = f"{sys.executable} -P -m gradelock.playback {demo.RECORDINGS}"
    on_recordings = ["gate", str(cases), "--taskset", str(taskset), "--base", "HEAD^", "--harbor", stand_in]

    refused = main([*on_recordings, "--allow-unreviewed", "--out", str(tmp_path / "refused")])
    simulated = main([*on_recordings, "--allow-unreviewed", "--out", str(tmp_path / "simulated"), "--simulation"])

    assert (refused, simulated) == (2, 0)
    (results,) = (tmp_path / "simulated" / "head").glob("*/results.json")
    assert json.loads(results.read_text())["execution"]["recordings"] == "simulated"


def test_a_simulation_is_never_the_default_and_once_declared_both_replays_and_the_comparison_are_told(
    repository: Callable, run_gate: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))
    started: list[argparse.Namespace] = []
    run_as_it_is = gate._run
    monkeypatch.setattr(gate, "_run", lambda asked: started.append(asked) or run_as_it_is(asked))

    run_gate("--compare-base")
    run_gate("--compare-base", "--simulation")

    # In order: the lock check, which has no such option, the two replays and the comparison.
    told = [getattr(asked, "simulation", None) for asked in started]
    assert told == [None, False, False, False, None, True, True, True]


# The stand-in for Harbor lists no test after the first failed one for a grader that holds this line, as a test
# runner told to stop early does (`pytest -x`).
GRADE_AND_STOP_AT_THE_FIRST_FAILURE = GRADE_BOTH_FILES + "# stop at the first failure\n"


@pytest.mark.parametrize(
    ("grader", "options", "code"),
    [
        (GRADE_AND_STOP_AT_THE_FIRST_FAILURE + "# reworded\n", [], 2),
        (GRADE_AND_STOP_AT_THE_FIRST_FAILURE + "# reworded\n", ["--allow-incomplete-reports"], 0),
        (GRADE_ONLY_A, ["--allow-incomplete-reports"], 1),
    ],
    ids=["a complete report required", "incomplete reports allowed", "allowed, and the grader weakened"],
)
def test_a_grader_that_stops_at_its_first_failure_passes_the_gate_only_where_the_repository_allows_it(
    repository: Callable, run_gate: Callable, tmp_path: Path, grader: str, options: list[str], code: int
) -> None:
    """Regression: the gate required a complete report of every trial and had no way to say otherwise, so a
    benchmark whose graders stop at the first failure could never pass it. Without the option nothing changes: a
    rejection whose report has a gap is no verdict. With it the rejection counts, on evidence the record calls
    `partial`, and a grader that gets a case wrong still fails."""
    repo = repository(GRADE_AND_STOP_AT_THE_FIRST_FAILURE)
    change(repo, grade_with(grader))

    assert run_gate(*options) == code

    rows = {row["case_id"].split("/")[1]: row for row in record(tmp_path)["results"]}
    if grader != GRADE_ONLY_A:  # `nothing` writes neither file: the grader stops before its second check
        judged = ("inconclusive", "partial") if code else ("correct_reject", "partial")
        assert (rows["nothing"]["outcome"], rows["nothing"]["runs"][0]["evidence"]) == judged
    assert outcome(tmp_path)["complete_reports_required"] is (not options)


def test_the_comparison_with_the_base_gets_what_the_replay_of_the_head_left_of_the_time(
    repository: Callable, run_gate: Callable, tmp_path: Path
) -> None:
    """Regression: each of the two replays was given the whole of --max-seconds, so a job whose time limit allowed
    for one could be stopped during the second, before gate.json was written and with nothing to upload."""
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))

    assert run_gate("--compare-base", "--max-seconds", "600") == 0

    head, base = record(tmp_path)["execution"]["max_seconds"], record(tmp_path, "base")["execution"]["max_seconds"]
    assert head == 600 and 0 < base < 600  # before: 600 and 600
    assert outcome(tmp_path)["comparison"] is not None


def test_no_comparison_with_the_base_is_started_when_the_head_used_up_the_time(
    repository: Callable, run_gate: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = repository()
    change(repo, grade_with(GRADE_BOTH_FILES + "# reworded\n"))

    code = run_gate("--compare-base", "--max-seconds", "0.000001")

    assert code == 2  # the head replay itself ran out of time: its cases were not judged
    assert (outcome(tmp_path)["base_results"], outcome(tmp_path)["comparison"]) == (None, None)
    assert not list((tmp_path / "out" / "base").glob("*/results.json"))  # before: a second replay was started
    assert "no time is left" in capsys.readouterr().out
    assert "no time is left" in (tmp_path / "summary").read_text()  # where a reader of `comparison: null` looks
