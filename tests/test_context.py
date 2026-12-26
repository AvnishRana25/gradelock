"""Tests for the execution context: how a task runs its trials, kept apart from what a review signed."""

import json
import tomllib
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from conftest import (
    GRADE_ONLY_A,
    SOLVE_ONLY_A,
    TASK_NAME,
    TASK_TOML,
    results_files,
    saved_results,
)

from gradelock import casefile, cases, context, policy, replay
from gradelock.cli import main

SECRET = "hunter2-must-not-be-copied"
CASE_ID = f"{TASK_NAME}/only-a"
PINNED = "example.test/img@sha256:" + "a" * 64
MOVED = "example.test/img@sha256:" + "b" * 64
RECORDED = {
    "agent_timeout_sec": "60.0",
    "environment_build_timeout_sec": "300.0",
    "environment_cpus": "1",
    "environment_memory_mb": "256",
    "toml_schema_version": "1.1",
}


def task_toml(taskset: Path) -> Path:
    return taskset / "tasks" / TASK_NAME / "task.toml"


def change(taskset: Path, old: str, new: str) -> None:
    text = task_toml(taskset).read_text()
    assert text.count(old) == 1
    task_toml(taskset).write_text(text.replace(old, new))


def case_file(cases_dir: Path) -> Path:
    return cases_dir / TASK_NAME / "only-a" / "case.toml"


def revalidate(cases_dir: Path, taskset: Path, *extra: str) -> int:
    return main(["cases", "revalidate", str(cases_dir), "--taskset", str(taskset), "--by", "A. Maintainer", *extra])


@pytest.fixture
def recorded(make_task: Callable, make_case: Callable) -> tuple[Path, Path]:
    """A reviewed case whose execution context is on record."""
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    assert revalidate(cases_dir, taskset) == replay.EXIT_OK
    return taskset, cases_dir


def the_case(tmp_path: Path) -> dict:
    return saved_results(tmp_path)["results"][-1]


# What the context is.


def test_the_context_is_the_settings_a_solution_runs_under_and_never_a_secret(tmp_path: Path) -> None:
    (tmp_path / "task.toml").write_text(
        TASK_TOML
        + f'docker_image = "{PINNED}"\nallow_internet = false\nworkdir = "/app"\n\n'
        + f'[environment.env]\nB_TOKEN = "{SECRET}"\nA_MODE = "fast"\n\n'
        + f'[[environment.mcp_servers]]\nname = "tools"\nheaders = {{ Authorization = "{SECRET}" }}\n\n'
        + f'[solution.env]\nKEY = "{SECRET}"\n\n[verifier.env]\nGRADER_KEY = "{SECRET}"\n\n'
        + '[metadata]\ndifficulty = "hard"\n'
    )

    settings = context.settings(tmp_path)

    assert settings == {
        **RECORDED,
        "environment_allow_internet": "false",
        "environment_docker_image": PINNED,
        "environment_env_names": "A_MODE,B_TOKEN",  # the names, never what they are set to
        "environment_mcp_servers_sha256": settings["environment_mcp_servers_sha256"],
        "environment_workdir": "/app",
        "solution_env_names": "KEY",
    }
    assert len(settings["environment_mcp_servers_sha256"]) == 64
    assert SECRET not in json.dumps(settings)
    assert list(settings) == sorted(settings)  # the same order every time
    assert context.fingerprint(settings) == context.fingerprint(dict(reversed(settings.items())))


@pytest.mark.parametrize("content", [None, "not = [toml", "[environment]\nmemory_mb = 1\n[environment]\n"])
def test_a_task_file_that_cannot_be_read_gives_no_context_at_all(tmp_path: Path, content: str | None) -> None:
    if content is not None:
        (tmp_path / "task.toml").write_text(content)

    assert context.settings(tmp_path) is None
    assert context.state(RECORDED, None) == (context.UNKNOWN, ())  # unknown, and not called changed


def test_the_state_names_each_setting_that_differs() -> None:
    now = {**RECORDED, "environment_memory_mb": "64", "environment_gpus": "1"}
    del now["agent_timeout_sec"]

    assert context.state(RECORDED, RECORDED) == (context.SAME, ())
    assert context.state(None, RECORDED) == (context.UNRECORDED, ())
    assert context.state(RECORDED, now) == (
        context.CHANGED,
        (
            "agent_timeout_sec: 60.0 -> (not set)",
            "environment_gpus: (not set) -> 1",
            "environment_memory_mb: 256 -> 64",
        ),
    )


# What a change to the task does to a reviewed case.


@pytest.mark.parametrize(
    ("old", "new", "named"),
    [
        ("memory_mb = 256", "memory_mb = 64", "environment_memory_mb: 256 -> 64"),
        ("[agent]\ntimeout_sec = 60.0", "[agent]\ntimeout_sec = 6.0", "agent_timeout_sec: 60.0 -> 6.0"),
        ("cpus = 1", "cpus = 4", "environment_cpus: 1 -> 4"),
        ("cpus = 1", f'cpus = 1\ndocker_image = "{PINNED}"', f"environment_docker_image: (not set) -> {PINNED}"),
        (
            "memory_mb = 256",
            'memory_mb = 256\n\n[environment.env]\nNEW_FLAG = "1"',
            "environment_env_names: (not set) -> NEW_FLAG",
        ),
    ],
    ids=["memory", "agent timeout", "cpus", "image", "a new environment variable"],
)
def test_a_changed_run_setting_is_seen_and_needs_an_acknowledgement_not_a_new_review(
    recorded: tuple[Path, Path],
    replay_args: Callable,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    old: str,
    new: str,
    named: str,
) -> None:
    taskset, cases_dir = recorded
    review_before = tomllib.loads(case_file(cases_dir).read_text())["review"]
    change(taskset, old, new)
    capsys.readouterr()

    # By default the verdict stands and the change is shown.
    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_OK
    told = capsys.readouterr().out
    row = the_case(tmp_path)
    assert (row["context"], row["context_changes"], row["review"]["state"]) == ("changed", [named], "current")
    assert f"{CASE_ID}: changed since it was recorded: {named}" in told and "gradelock cases revalidate" in told

    # Asked to, the run does not pass until a person has acknowledged the change.
    assert main(replay_args(cases_dir, taskset, "--ci", "--require-context")) == replay.EXIT_UNDETERMINED
    assert "execution context that is not the one on record" in capsys.readouterr().out
    assert revalidate(cases_dir, taskset) == replay.EXIT_OK
    assert f"{CASE_ID}: {named}" in capsys.readouterr().out
    assert main(replay_args(cases_dir, taskset, "--ci", "--require-context")) == replay.EXIT_OK
    assert the_case(tmp_path)["context"] == "same"

    # The acknowledgement is not a review: what the reviewer signed was not touched.
    after = tomllib.loads(case_file(cases_dir).read_text())
    assert after["review"] == review_before
    assert after["context"]["acknowledged_by"] == "A. Maintainer"
    assert after["context"]["acknowledged_at"] == date.today().isoformat()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("[verifier]\ntimeout_sec = 60.0", "[verifier]\ntimeout_sec = 6.0"),  # the grader's own setting
        ('description = "Hand-written test fixture. Not a benchmark task."', 'description = "Reworded."'),
        ("memory_mb = 256", 'memory_mb = 256\n\n[metadata]\ndifficulty = "hard"\nauthor_name = "Someone"'),
        ("cpus = 1\nmemory_mb = 256", "memory_mb = 256\ncpus = 1  # moved, with a comment"),
    ],
    ids=["verifier timeout", "description", "metadata", "order and comments"],
)
def test_what_does_not_change_how_a_solution_runs_does_not_change_the_context(
    recorded: tuple[Path, Path], replay_args: Callable, tmp_path: Path, old: str, new: str
) -> None:
    taskset, cases_dir = recorded
    change(taskset, old, new)

    assert main(replay_args(cases_dir, taskset, "--ci", "--require-context")) == replay.EXIT_OK

    assert (the_case(tmp_path)["context"], the_case(tmp_path)["context_changes"]) == ("same", [])


def test_a_changed_grader_is_the_thing_under_test_and_touches_neither_review_nor_context(
    recorded: tuple[Path, Path], replay_args: Callable, tmp_path: Path
) -> None:
    taskset, cases_dir = recorded
    (taskset / "tasks" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_ONLY_A)

    assert main(replay_args(cases_dir, taskset, "--ci", "--require-context")) == replay.EXIT_REGRESSION

    row = the_case(tmp_path)
    assert (row["status"], row["context"], row["review"]["state"]) == (replay.FAIL, "same", "current")


@pytest.mark.parametrize("changed_file", ["instruction.md", "environment/Dockerfile"])
def test_a_changed_instruction_or_dockerfile_is_a_matter_for_the_reviewer(
    recorded: tuple[Path, Path], replay_args: Callable, tmp_path: Path, changed_file: str
) -> None:
    """What the claim was judged against has changed. No acknowledgement of run settings brings the case back."""
    taskset, cases_dir = recorded
    target = taskset / "tasks" / TASK_NAME / changed_file
    target.write_text(target.read_text() + "\n# and one more line\n")

    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_UNDETERMINED
    assert the_case(tmp_path)["outcome"] == replay.STALE
    assert revalidate(cases_dir, taskset) == replay.EXIT_OK
    assert main(replay_args(cases_dir, taskset)) == replay.EXIT_UNDETERMINED

    assert the_case(tmp_path)["outcome"] == replay.STALE


def test_an_image_pinned_by_digest_shows_when_it_moves_and_one_named_by_tag_cannot(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    change(taskset, "cpus = 1", f'cpus = 1\ndocker_image = "{PINNED}"')
    revalidate(cases_dir, taskset)

    # Pinned: another digest is another image, and it shows.
    change(taskset, PINNED, MOVED)
    main(replay_args(cases_dir, taskset))
    task = saved_results(tmp_path)["tasks"][TASK_NAME]
    assert the_case(tmp_path)["context_changes"] == [f"environment_docker_image: {PINNED} -> {MOVED}"]
    # The digest in the name is what the task asks for. What ran is still not known here, and is not made up.
    assert (task["docker_image_pinned"], task["docker_image_digest"]) == (True, None)

    # Named by tag: the tag can be moved to another image and nothing here can tell. That is said, not hidden.
    change(taskset, MOVED, "example.test/img:latest")
    revalidate(cases_dir, taskset)
    capsys.readouterr()
    main(replay_args(cases_dir, taskset))
    task = saved_results(tmp_path)["tasks"][TASK_NAME]
    assert the_case(tmp_path)["context"] == "same"
    assert (task["docker_image_pinned"], task["docker_image_digest"]) == (False, None)  # unknown, and not made up
    assert "1 task names its image by tag" in capsys.readouterr().out


def test_a_case_with_no_context_on_record_says_so_and_fails_only_when_one_is_required(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every case written before 0.2.0 is like this. Not recorded is not the same as changed."""
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_OK
    assert (the_case(tmp_path)["context"], the_case(tmp_path)["context_changes"]) == ("unrecorded", [])
    assert "1 case records no execution context" in capsys.readouterr().out
    assert main(replay_args(cases_dir, taskset, "--ci", "--require-context")) == replay.EXIT_UNDETERMINED
    assert f"record none: {CASE_ID}" in capsys.readouterr().out
    assert saved_results(tmp_path)["execution"]["require_context"] is True


def test_run_settings_that_cannot_be_read_are_unknown_and_never_called_changed(
    recorded: tuple[Path, Path], replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir = recorded
    task_toml(taskset).write_text("not = [toml")
    capsys.readouterr()

    assert main(replay_args(cases_dir, taskset, "--ci")) == replay.EXIT_OK
    assert (the_case(tmp_path)["context"], the_case(tmp_path)["context_changes"]) == ("unknown", [])
    assert "1 case's run settings are not known" in capsys.readouterr().out
    assert saved_results(tmp_path)["tasks"][TASK_NAME]["context_sha256"] is None
    assert main(replay_args(cases_dir, taskset, "--ci", "--require-context")) == replay.EXIT_UNDETERMINED
    assert f"cannot be read now: {CASE_ID}" in capsys.readouterr().out
    with pytest.raises(cases.CaseError, match="cannot be read"):
        casefile.record_context(case_file(cases_dir).parent, date.today(), taskset / "tasks" / TASK_NAME)


def test_the_record_holds_the_context_and_no_secret_from_the_task_file(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    change(taskset, "memory_mb = 256", f'memory_mb = 256\n\n[environment.env]\nAPI_TOKEN = "{SECRET}"')
    revalidate(cases_dir, taskset)
    main(replay_args(cases_dir, taskset))

    record = saved_results(tmp_path)

    settings = {**RECORDED, "environment_env_names": "API_TOKEN"}
    assert record["tasks"][TASK_NAME]["context"] == settings
    assert record["tasks"][TASK_NAME]["context_sha256"] == context.fingerprint(settings)
    assert record["host"]["machine"] and record["host"]["system"]  # where it ran is on record too
    written = results_files(tmp_path)[-1].read_text() + case_file(cases_dir).read_text() + capsys.readouterr().out
    assert SECRET not in written and "API_TOKEN" in written


def test_an_export_says_that_the_context_changed_and_not_what_the_settings_are(
    recorded: tuple[Path, Path], replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir = recorded
    change(taskset, "memory_mb = 256", "memory_mb = 64")
    main(replay_args(cases_dir, taskset))
    capsys.readouterr()

    assert main(["export", str(results_files(tmp_path)[-1])]) == replay.EXIT_OK

    printed = capsys.readouterr().out
    shared = json.loads(printed)
    assert shared["results"][-1]["context"] == "changed" and "context_changes" not in shared["results"][-1]
    assert shared["tasks"][TASK_NAME]["context_sha256"] and "context" not in shared["tasks"][TASK_NAME]
    assert "environment_memory_mb" not in printed


# Recording it.


def test_a_new_case_records_the_context_it_was_drafted_under(make_task: Callable, tmp_path: Path) -> None:
    taskset = make_task()
    solve = tmp_path / "solve.sh"
    solve.write_text(SOLVE_ONLY_A)
    new = ["cases", "new", str(tmp_path / "cases"), CASE_ID, "--taskset", str(taskset), "--validity", "invalid"]

    assert main([*new, "--requirement", "r", "--justification", "j", "--solve", str(solve)]) == replay.EXIT_OK

    case = cases.load_case(tmp_path / "cases" / TASK_NAME / "only-a")
    assert case.context == RECORDED
    assert "acknowledged_by" not in tomllib.loads((case.path / "case.toml").read_text())["context"]  # nobody did


def test_a_new_case_for_a_task_whose_settings_cannot_be_read_records_none(make_task: Callable, tmp_path: Path) -> None:
    taskset = make_task()
    task_toml(taskset).write_text("not = [toml")
    solve = tmp_path / "solve.sh"
    solve.write_text(SOLVE_ONLY_A)

    case = casefile.new_case(
        tmp_path / "cases" / TASK_NAME / "only-a", task_toml(taskset).parent, "invalid", "r", "j", solve
    )

    assert case.context is None and "[context]" not in (case.path / "case.toml").read_text()


def test_a_review_against_the_task_as_it_is_now_records_its_context(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, status="proposed")
    review = ["cases", "review", str(cases_dir), CASE_ID, "--reviewer", "A. Reviewer"]

    assert main(review) == replay.EXIT_OK
    assert cases.load_case(case_file(cases_dir).parent).context is None  # no task was looked at
    assert main([*review, "--taskset", str(taskset)]) == replay.EXIT_OK

    case = cases.load_case(case_file(cases_dir).parent)
    assert (case.context, case.review_state) == (RECORDED, cases.CURRENT)
    assert tomllib.loads(case_file(cases_dir).read_text())["context"]["acknowledged_by"] == "A. Reviewer"


def test_revalidate_writes_only_the_context_and_drops_settings_that_are_gone(
    recorded: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir = recorded
    before = cases.load_case(case_file(cases_dir).parent)
    capsys.readouterr()

    assert revalidate(cases_dir, taskset) == replay.EXIT_OK
    assert f"{CASE_ID}: unchanged" in capsys.readouterr().out
    change(taskset, "cpus = 1\n", "")
    assert revalidate(cases_dir, taskset, "--only", "no-such-task/*") == replay.EXIT_UNDETERMINED  # nothing matched
    assert cases.load_case(case_file(cases_dir).parent).context == RECORDED
    assert revalidate(cases_dir, taskset, "--only", f"{TASK_NAME}/*") == replay.EXIT_OK

    after = cases.load_case(case_file(cases_dir).parent)
    assert after.context == {key: value for key, value in RECORDED.items() if key != "environment_cpus"}
    assert (after.content_sha256, after.reviewed_sha256, after.review_state) == (
        before.content_sha256,
        before.reviewed_sha256,
        cases.CURRENT,
    )


def test_revalidate_refuses_a_task_it_cannot_find_or_read_and_writes_nothing(
    recorded: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir = recorded
    before = case_file(cases_dir).read_text()

    assert revalidate(cases_dir, tmp_path / "no-such-taskset") == replay.EXIT_UNDETERMINED
    task_toml(taskset).write_text("not = [toml")
    assert revalidate(cases_dir, taskset) == replay.EXIT_UNDETERMINED

    assert case_file(cases_dir).read_text() == before
    assert "cannot be read" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("table", "problem"),
    [
        ("[context]\nenvironment_memory_mb = 256\n", "context.environment_memory_mb must be text"),
        ('context = "the usual"\n', "context must be a table"),
    ],
)
def test_a_context_that_is_not_one_this_program_writes_does_not_load(
    recorded: tuple[Path, Path], table: str, problem: str
) -> None:
    _, cases_dir = recorded
    text = case_file(cases_dir).read_text()
    case_file(cases_dir).write_text(text.split("[context]")[0].replace("[task]", f"{table}\n[task]", 1))

    with pytest.raises(cases.CaseError, match=problem):
        cases.load_case(case_file(cases_dir).parent)


# In policy, and between two records.


def test_only_enforced_cases_are_held_to_the_context_requirement(
    recorded: tuple[Path, Path], make_case: Callable, replay_args: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir = recorded
    make_case("draft", "invalid", SOLVE_ONLY_A, taskset, status="proposed")  # a draft, with no context on record
    capsys.readouterr()

    assert main(replay_args(cases_dir, taskset, "--ci", "--require-context")) == replay.EXIT_OK

    assert "1 case records no execution context" in capsys.readouterr().out
    assert policy.Policy().require_context is False


def test_between_two_records_a_run_setting_spoils_the_pair_and_a_description_does_not(
    recorded: tuple[Path, Path], replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir = recorded
    main(replay_args(cases_dir, taskset))
    change(taskset, 'description = "Hand-written test fixture. Not a benchmark task."', 'description = "Reworded."')
    main(replay_args(cases_dir, taskset))
    change(taskset, "memory_mb = 256", "memory_mb = 64")
    main(replay_args(cases_dir, taskset))
    first, reworded, less_memory = (str(path) for path in results_files(tmp_path))
    capsys.readouterr()

    assert main(["compare", "--base-results", first, "--head-results", reworded, "--ci"]) == replay.EXIT_OK
    assert main(["compare", "--base-results", first, "--head-results", less_memory]) == replay.EXIT_UNDETERMINED
    assert "the task's run settings (task.toml) differ" in capsys.readouterr().out


def test_between_two_records_another_architecture_is_noted_and_refused_when_strict(
    recorded: tuple[Path, Path], replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir = recorded
    main(replay_args(cases_dir, taskset))
    here = results_files(tmp_path)[-1]
    record = json.loads(here.read_text())
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text(json.dumps({**record, "host": {**record["host"], "machine": "riscv64"}}))
    pair = ["compare", "--base-results", str(here), "--head-results", str(elsewhere)]
    capsys.readouterr()

    assert main(pair) == replay.EXIT_OK
    assert "machine architecture" in capsys.readouterr().out
    assert main([*pair, "--require-comparable-cases"]) == replay.EXIT_UNDETERMINED


@pytest.mark.parametrize(
    "extra",
    ["\n[environment_memory]\nmb = 256\n", '\n[environment]\n"memory.mb" = 256\n'],
    ids=["a table named like a setting", "a key that only differs in its punctuation"],
)
def test_a_setting_cannot_hide_behind_another_that_would_share_its_name(tmp_path: Path, extra: str) -> None:
    """Seen in review: the second setting took the first one's name, so a raised memory limit read as unchanged."""
    raised = TASK_TOML.replace("memory_mb = 256", "memory_mb = 99999")
    if "[environment]" in extra:
        raised, extra = raised.replace("memory_mb = 99999", 'memory_mb = 99999\n"memory.mb" = 256'), ""
    (tmp_path / "task.toml").write_text(raised + extra)

    assert context.state(RECORDED, context.settings(tmp_path))[0] == context.CHANGED


def test_two_settings_that_still_share_a_name_make_the_context_unknown(tmp_path: Path) -> None:
    (tmp_path / "task.toml").write_text(TASK_TOML + '\n["extra.table"]\nkey = 1\n\n[extra_table]\nkey = 1\n')

    assert context.settings(tmp_path) is None
    assert context.state(RECORDED, context.settings(tmp_path)) == (context.UNKNOWN, ())


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("[environment]\nmemory_mb = 4096\n", '[environment]\n"memory.mb" = 4096\n'),
        ("[environment]\nmemory_mb = 4096\n", "[environment_memory]\nmb = 4096\n"),
        ("limit = 1\n", "[toml]\nlimit = 1\n"),
        ("[extra_table]\nhosts = [1]\n", "[extra]\ntable_hosts = [1]\n"),
        ('["extra.table"]\nenv = { A = "1" }\n', '[extra_table]\nenv = { A = "1" }\n'),
    ],
    ids=["punctuation in a key", "a table named like a setting", "a table called toml", "two lists", "two env tables"],
)
def test_two_different_settings_are_never_recorded_as_the_same_one(tmp_path: Path, one: str, other: str) -> None:
    """Seen in review: `memory_mb`, `"memory.mb"` and `[environment_memory] mb` were all recorded under one
    name. Harbor ignores a key it does not know, so a limit could be renamed away and read as unchanged."""
    (tmp_path / "task.toml").write_text(one)
    before = context.settings(tmp_path)
    (tmp_path / "task.toml").write_text(other)

    assert context.state(before, context.settings(tmp_path))[0] == context.CHANGED


def test_nothing_called_env_and_no_login_is_ever_copied(tmp_path: Path) -> None:
    """Seen in review: a top-level [env] table, an env written as text and a login in an image name were copied."""
    (tmp_path / "task.toml").write_text(
        TASK_TOML.replace("memory_mb = 256", f'memory_mb = 256\nenv = "TOKEN={SECRET}"')
        + f'docker_image = "https://user:{SECRET}@example.test/img:1"\n\n[env]\nAPI_KEY = "{SECRET}"\n'
    )

    settings = context.settings(tmp_path)

    assert SECRET not in json.dumps(settings)
    assert settings["toml_env_names"] == "API_KEY" and len(settings["environment_env_sha256"]) == 64
    # A digest and not a blanked-out login: a login that is replaced must still show as a change.
    assert "environment_docker_image" not in settings and len(settings["environment_docker_image_sha256"]) == 64


@pytest.mark.parametrize(
    ("line", "name"),
    [
        (f'registry_password = "{SECRET}"', "environment_registry_password"),
        (f'API-Key = "{SECRET}"', "environment_API-Key"),
        (f'index = "https://example.test/simple?token={SECRET}"', "environment_index"),
        (f'mirror = "https://user:pa/{SECRET}@example.test/x"', "environment_mirror"),
        (f'mirror = "https://user:{SECRET[:4]}@{SECRET}@example.test/x"', "environment_mirror"),
    ],
)
def test_a_setting_that_looks_like_a_secret_is_kept_as_a_digest(tmp_path: Path, line: str, name: str) -> None:
    """Seen in review: a value under a key called password, and a token in a URL, were copied as they are."""
    (tmp_path / "task.toml").write_text(TASK_TOML.replace("memory_mb = 256", f"memory_mb = 256\n{line}"))
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "task.toml").write_text(
        TASK_TOML.replace("memory_mb = 256", f"memory_mb = 256\n{line.replace(SECRET, 'another-value')}")
    )

    settings, other = context.settings(tmp_path), context.settings(tmp_path / "other")

    assert SECRET not in json.dumps(settings)
    assert name not in settings and len(settings[f"{name}_sha256"]) == 64
    assert settings[f"{name}_sha256"] != other[f"{name}_sha256"]  # and a change to it still shows


def test_a_setting_that_is_not_one_plain_line_is_kept_as_a_digest(
    make_task: Callable, make_case: Callable, capsys: pytest.CaptureFixture[str]
) -> None:
    """Seen in review: a value with a line separator in it was recorded once, and then the case could not be
    written again."""
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    change(taskset, "memory_mb = 256", 'memory_mb = 256\nworkdir = "/app\\u2028/x"')

    assert revalidate(cases_dir, taskset) == replay.EXIT_OK
    assert revalidate(cases_dir, taskset) == replay.EXIT_OK  # and again, with nothing to change

    recorded = cases.load_cases(cases_dir)[0].context
    assert "environment_workdir" not in recorded and len(recorded["environment_workdir_sha256"]) == 64
    assert "unchanged" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("line", "name"),
    [
        (f'index = "https://example.test/simple#token={SECRET}"', "environment_index"),
        (f'[auth]\nvalue = "{SECRET}"', "auth_value"),
    ],
)
def test_a_secret_named_only_by_its_table_or_carried_after_a_hash_is_kept_as_a_digest(
    tmp_path: Path, line: str, name: str
) -> None:
    """Seen in review: only the key was looked at, never the table it sits in, and only `?`, never `#`."""
    (tmp_path / "task.toml").write_text(
        f"{TASK_TOML}\n{line}\n"
        if line.startswith("[")
        else TASK_TOML.replace("memory_mb = 256", f"memory_mb = 256\n{line}")
    )

    settings = context.settings(tmp_path)

    assert SECRET not in json.dumps(settings)
    assert name not in settings and len(settings[f"{name}_sha256"]) == 64


@pytest.mark.parametrize(
    ("real", "made_to_look_like_it"),
    [
        ('mirror = "https://user:pass@example.test/x"', 'mirror_sha256 = "{environment_mirror_sha256}"'),
        ('env = { A = "1", B = "2" }', 'env_names = "{environment_env_names}"'),
        ("hosts = [1, 2]", 'hosts_sha256 = "{environment_hosts_sha256}"'),
    ],
)
def test_no_setting_can_be_written_to_pass_for_the_record_of_another(
    tmp_path: Path, real: str, made_to_look_like_it: str
) -> None:
    """Seen in review: a login was kept as `mirror_sha256`, and a task that set a key of that very name to
    the digest was recorded just the same, so taking the login away showed no change."""
    (tmp_path / "task.toml").write_text(TASK_TOML.replace("memory_mb = 256", f"memory_mb = 256\n{real}"))
    before = context.settings(tmp_path)
    forged = made_to_look_like_it.format(**before)
    (tmp_path / "task.toml").write_text(TASK_TOML.replace("memory_mb = 256", f"memory_mb = 256\n{forged}"))

    after = context.settings(tmp_path)

    assert context.state(before, after)[0] == context.CHANGED
