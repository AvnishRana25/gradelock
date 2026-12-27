"""Tests for what is recorded about a run, and for the copy of a record that is safe to publish."""

import json
import shlex
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import GRADE_ONLY_A, SOLVE_ONLY_A, TASK_NAME, results_files, saved_results

from gradelock import meta, replay
from gradelock.cli import main

SECRET = "hunter2-very-secret"


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["--ve", "UV_HTTP_TIMEOUT=300"], ["--ve", "UV_HTTP_TIMEOUT=300"]),
        (["--ve", f"API_TOKEN={SECRET}"], ["--ve", "API_TOKEN=<redacted>"]),
        (["--ve", f"OPENAI_API_KEY={SECRET}"], ["--ve", "OPENAI_API_KEY=<redacted>"]),
        (["--ve", f"db_password={SECRET}"], ["--ve", "db_password=<redacted>"]),
        ([f"--auth-token={SECRET}"], ["--auth-token=<redacted>"]),
        ([f"--ve=HF_TOKEN={SECRET}"], ["--ve=HF_TOKEN=<redacted>"]),
        ([f"--ae=OPENAI_API_KEY={SECRET}", "--build"], ["--ae=OPENAI_API_KEY=<redacted>", "--build"]),
        ([f"--ve=PASSWORD={SECRET}=with=equals"], ["--ve=PASSWORD=<redacted>"]),
        (["--ve=UV_HTTP_TIMEOUT=300"], ["--ve=UV_HTTP_TIMEOUT=300"]),
        (["--api-key", SECRET, "--build"], ["--api-key", "<redacted>", "--build"]),
        (["--secret", SECRET], ["--secret", "<redacted>"]),
        (
            ["--index", f"https://user:{SECRET}@example.test/simple"],
            ["--index", "https://<redacted>@example.test/simple"],
        ),
        (
            [f"--index=https://user:{SECRET}@example.test/simple?token={SECRET}"],
            ["--index=https://<redacted>@example.test/simple?token=<redacted>"],
        ),
        ([], []),
    ],
)
def test_arguments_that_look_like_secrets_are_hidden(arguments: list[str], expected: list[str]) -> None:
    safe = meta.redact(arguments)

    assert safe == expected
    assert SECRET not in " ".join(safe)


@pytest.mark.parametrize(
    ("command", "version"),
    [("uvx --from harbor==0.31.0 harbor", "0.31.0"), ("harbor", None), ("python fake_harbor.py", None)],
)
def test_the_harbor_version_is_read_from_the_pin_and_never_guessed(command: str, version: str | None) -> None:
    assert meta.harbor_version(command) == version


def test_the_task_set_commit_is_recorded_when_it_is_a_git_checkout(tmp_path: Path) -> None:
    def git(*arguments: str) -> str:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.test"]
        done = subprocess.run(["git", "-C", str(tmp_path), *identity, *arguments], capture_output=True, text=True)
        return done.stdout.strip()

    git("init", "-q")
    (tmp_path / "file").write_text("one\n")
    git("add", ".")
    git("commit", "-qm", "one")
    commit = git("rev-parse", "HEAD")

    assert meta.taskset(tmp_path, None) == {"path": str(tmp_path), "ref": None, "commit": commit, "dirty": False}
    (tmp_path / "file").write_text("two\n")
    assert meta.taskset(tmp_path, None)["dirty"] is True
    assert meta.taskset(tmp_path, "HEAD") == {"path": str(tmp_path), "ref": "HEAD", "commit": commit, "dirty": None}
    assert meta.taskset(tmp_path, "no-such-ref")["commit"] is None


def test_a_task_set_that_sits_untracked_inside_some_other_checkout_has_no_commit(tmp_path: Path) -> None:
    """The commit of the repository around it says nothing about files that repository does not track."""
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.test"]
    for arguments in (["init", "-q"], [*identity, "commit", "-q", "--allow-empty", "-m", "one"]):
        subprocess.run(["git", "-C", str(tmp_path), *arguments], check=True, capture_output=True)
    inside = tmp_path / "demo" / "tasksets" / "sound"
    (inside / "tasks" / "a-task").mkdir(parents=True)
    (inside / "tasks" / "a-task" / "task.toml").write_text("")

    assert meta.taskset(inside, None) == {"path": str(inside), "ref": None, "commit": None, "dirty": None}


def test_a_task_set_that_is_not_a_git_checkout_has_no_commit(tmp_path: Path) -> None:
    assert meta.taskset(tmp_path, None) == {"path": str(tmp_path), "ref": None, "commit": None, "dirty": None}


def test_what_cannot_be_asked_of_git_is_recorded_as_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_git(*_: object, **__: object) -> None:
        raise OSError("git is not installed")

    monkeypatch.setattr(subprocess, "run", no_git)

    assert meta.taskset(tmp_path, None)["commit"] is None
    assert meta.tool()["git_revision"] is None


def test_this_program_reports_its_version_and_its_own_revision() -> None:
    about = meta.tool()

    assert about["version"]
    # The tests run from the project's checkout, so the revision is this repository's.
    assert about["git_revision"] is None or len(str(about["git_revision"])) == 40
    assert set(meta.host()) == {"python", "system", "release", "machine"}


@pytest.fixture
def record(make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path) -> dict:
    """A real record, from a run in which a reviewed case is graded wrongly by a weak grader."""
    taskset = make_task(grader=GRADE_ONLY_A)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, reviewed_by="Reviewer Realname")
    secret_argument = f"--harbor-args=--ve API_TOKEN={SECRET}"
    assert main(replay_args(cases_dir, taskset, secret_argument, "--min-reviewed", "5")) == 1
    return saved_results(tmp_path)


def test_a_record_holds_what_is_needed_to_repeat_the_run(record: dict) -> None:
    assert record["schema_version"] == 4
    assert record["started_at"].endswith("Z") and record["finished_at"].endswith("Z")
    assert set(record["gradelock"]) == {"version", "git_revision", "git_dirty", "verdict_engine"}
    assert record["gradelock"]["verdict_engine"] == replay.VERDICT_ENGINE
    assert record["harbor"]["version"] is None  # the stand-in pins no version, and none is made up
    assert record["taskset"]["commit"] is None
    assert set(record["tasks"][TASK_NAME]) == {
        "instruction_sha256",
        "environment_sha256",
        "tests_sha256",
        "solution_sha256",
        "task_toml_sha256",
        "settings_sha256",
        "docker_image",
        "docker_image_pinned",
        "docker_image_digest",
        "context",
        "context_sha256",
    }
    assert record["tasks"][TASK_NAME]["docker_image_pinned"] is None  # the fixture task names no image
    assert record["tasks"][TASK_NAME]["docker_image_digest"] is None  # cannot be known after the trial; not guessed
    assert record["execution"]["runs_made"] == 4  # the reference once, the surprising case three times
    assert record["coverage"]["enforced"] == 1 and record["coverage"]["protected"] == 0
    assert record["policy"]["min_reviewed"] == 5 and len(record["policy_problems"]) == 1
    result = record["results"][-1]
    assert result["review"]["reviewed_by"] == "Reviewer Realname"
    assert result["distribution"] == {
        "runs": 3,
        "accepted": 3,
        "rejected": 0,
        "undetermined": 0,
        "infrastructure_failures": 0,
        "recorded": 0,
        "fresh": 3,
    }
    assert (result["independent"], result["confirmed"]) == (3, True)
    assert [run["evidence"] for run in result["runs"]] == ["verified"] * 3
    assert all(run["observation"]["started_at"].endswith("Z") for run in result["runs"])


def test_a_secret_on_the_command_line_never_reaches_the_record(record: dict) -> None:
    assert SECRET not in json.dumps(record)
    assert record["harbor"]["args"] == ["--ve", "API_TOKEN=<redacted>"]


def test_the_exported_copy_keeps_the_verdicts_and_drops_what_is_private(record: dict, tmp_path: Path) -> None:
    shared = meta.export(record)
    text = json.dumps(shared)

    assert shared["sanitized"] is True
    assert [row["outcome"] for row in shared["results"]] == ["correct_accept", "false_accept"]
    assert shared["results"][-1]["runs"][0]["tests"] == {"passed": 1}  # counts, never the benchmark's test names
    assert shared["results"][-1]["review"]["state"] == "current"
    assert shared["taskset"]["path"] == "taskset"
    for private in ("Reviewer Realname", str(tmp_path), str(Path.home()), "test.sh::", "trial_dir", "reason", SECRET):
        assert private not in text
    assert "reviewed_by" not in text and "notes" not in text


@pytest.mark.parametrize(
    ("command", "shared"),
    [
        ("/Users/someone/tools/harbor", "harbor"),
        ("'/opt/my tools/python' '/srv/ci/fake harbor.py'", "python 'fake harbor.py'"),
        ("'/Users/John Smith/bin/harbor' run", "harbor run"),
        ("uvx --from harbor==0.31.0 harbor", "uvx --from harbor==0.31.0 harbor"),
        ("harbor --index=https://example.test/simple/", "harbor --index=https://example.test/simple/"),
        ("env CACHE=/var/cache/uv harbor", "env CACHE=uv harbor"),
    ],
)
def test_the_exported_copy_names_no_folder_on_this_machine(record: dict, command: str, shared: str) -> None:
    arguments = ["--ve", "CACHE=/var/cache/my uv", "--index=https://example.test/simple/", "-o/srv/client-x/jobs"]

    exported = meta.export({**record, "harbor": {"command": command, "version": None, "args": arguments}})

    assert exported["harbor"] == {
        "command": shared,
        "version": None,
        "args": ["--ve", "CACHE=my uv", "--index=https://example.test/simple/", "-ojobs"],
    }


def test_a_field_added_to_the_record_later_is_not_exported_until_someone_decides(record: dict) -> None:
    shared = meta.export({**record, "new_private_field": "something"})

    assert "new_private_field" not in shared


def test_export_is_a_command(record: dict, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    results_file = results_files(tmp_path)[-1]
    capsys.readouterr()

    assert main(["export", str(results_file)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert main(["export", str(results_file), "--output", str(tmp_path / "shared.json")]) == 0

    assert printed == json.loads((tmp_path / "shared.json").read_text()) == meta.export(record)


@pytest.mark.parametrize("content", [None, "not json", '{"schema_version": 1}', '{"schema_version": 2}', "[]"])
def test_export_refuses_a_file_it_does_not_understand(tmp_path: Path, content: str | None) -> None:
    results_file = tmp_path / "results.json"
    if content is not None:
        results_file.write_text(content)

    assert main(["export", str(results_file)]) == 2


def test_the_record_keeps_a_harbor_command_with_spaces_in_one_piece(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path
) -> None:
    """Joined with plain spaces, a folder called "John Smith" came apart and its second half was exported."""
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    spaced = tmp_path / "John Smith"
    spaced.mkdir()
    arguments = replay_args(cases_dir, taskset)
    interpreter, script = shlex.split(arguments[arguments.index("--harbor") + 1])
    (spaced / "harbor.py").write_text(Path(script).read_text())
    arguments[arguments.index("--harbor") + 1] = shlex.join([interpreter, str(spaced / "harbor.py")])

    assert main(arguments) == 0

    saved = saved_results(tmp_path)
    assert shlex.split(saved["harbor"]["command"]) == [interpreter, str(spaced / "harbor.py")]
    assert "John" not in json.dumps(meta.export(saved)["harbor"])


def test_a_status_the_container_made_up_is_not_exported(record: dict) -> None:
    """Test results are exported as counts by status. The status is text from inside the container too."""
    made_up = json.loads(json.dumps(record))
    made_up["results"][-1]["runs"][0]["observation"]["tests"] = [["t::a", "passed"], ["t::b", "SECRET name /etc/x"]]

    shared = meta.export(made_up)

    assert shared["results"][-1]["runs"][0]["tests"] == {"other": 1, "passed": 1}


VARIES_BY_RUN = ("started_at", "finished_at", "duration_sec", "seconds", "trial_dir")


def without_times(value: object) -> object:
    if isinstance(value, dict):
        return {key: without_times(item) for key, item in value.items() if key not in VARIES_BY_RUN}
    return [without_times(item) for item in value] if isinstance(value, list) else value


def test_two_runs_of_the_same_cases_write_the_same_record_apart_from_times(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path
) -> None:
    """The record is the machine-readable result. Nothing in it may depend on the order things happened to load."""
    taskset = make_task(grader=GRADE_ONLY_A)
    for name in ("zeta", "alpha", "mid"):
        cases_dir = make_case(name, "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, "--ci")) == 1
    assert main(replay_args(cases_dir, taskset, "--ci")) == 1

    first, second = (json.loads(path.read_text()) for path in results_files(tmp_path))
    assert without_times(first) == without_times(second)
    assert [row["case_id"] for row in first["results"]] == [
        f"{TASK_NAME}/(reference)",
        f"{TASK_NAME}/alpha",
        f"{TASK_NAME}/mid",
        f"{TASK_NAME}/zeta",
    ]


def test_a_record_written_by_0_1_0_can_still_be_exported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Evidence gathered with an earlier version stays usable: a field added since is null, never invented."""
    old = Path(__file__).parent / "data" / "results-0.1.0.json"

    assert main(["export", str(old)]) == 0

    shared = json.loads(capsys.readouterr().out)
    assert (shared["schema_version"], shared["sanitized"]) == (2, True)
    assert [row["target_evidence"] for row in shared["results"]] == [None] * 4
    # 0.1.0 did not mark a recording played back, so whether a run was one is not known. "false" would be a guess.
    assert {run["recorded"] for row in shared["results"] for run in row["runs"]} == {None}
    assert "/work" not in json.dumps(shared)


def test_a_login_in_an_image_name_is_hidden_however_it_is_written(record: dict) -> None:
    """Seen in review: a password with a slash or an at sign in it got past the pattern."""
    task = next(iter(record["tasks"]))
    for image in (f"https://u:pa/{SECRET}@reg.example/x", f"https://u:{SECRET}@more@reg.example/x:1"):
        edited = {**record, "tasks": {task: {**record["tasks"][task], "docker_image": image}}}

        shared = json.dumps(meta.export(edited))

        assert SECRET not in shared and "<redacted>@reg.example/x" in shared


def test_an_edited_record_cannot_carry_text_of_its_own_into_an_export(record: dict) -> None:
    """Seen in review: fields an export copies as they are could hold anything in a file someone edited."""
    task = next(iter(record["tasks"]))
    edited = {
        **record,
        "tasks": {
            task: {
                **record["tasks"][task],
                "notes": "PRIVATE-1",
                "docker_image": "https://user:PRIVATE-2@example.test/img:1",
            }
        },
        "results": [{**row, "context": "PRIVATE-3", "target_evidence": "PRIVATE-4"} for row in record["results"]],
    }

    shared = json.dumps(meta.export(edited))

    assert "PRIVATE" not in shared and "https://<redacted>@example.test/img:1" in shared


@pytest.mark.parametrize(
    "argument",
    [
        "git+https://github.com/harbor-framework/harbor@v0.31.0",
        "--ve=INDEX=https://pypi.org/simple,CONTACT=me@example.org",
        "https://reg.example:5000/team/image@sha256:0123",
        "https://[::1]:8080/pkg@v1.0",
        "http://host.example:8080?ref=a@b",
    ],
)
def test_an_at_sign_that_is_not_part_of_a_login_is_left_alone(argument: str) -> None:
    """Seen in review: hiding everything up to the last @ turned two different Harbor commands into one, so
    a results file no longer said which harness had made it."""
    assert meta.redact([argument]) == [argument]


def test_hiding_logins_takes_no_longer_on_a_long_argument_built_to_be_slow() -> None:
    """Seen in review: two seconds for 60 kB. A hand-edited record is read by `export`."""
    started = time.monotonic()

    meta.redact(["://a:" * 40_000, "://" * 40_000])

    # The pattern this replaced took about eight seconds here, and this one about half of one.
    assert time.monotonic() - started < 2.0


@pytest.mark.parametrize(
    "argument",
    [
        f"https://me@corp.example:pa/{SECRET}@host.example/x",
        f"https://user:p@ss/{SECRET}@host.example/x",
        f"https://user:{SECRET}@host.example/x",
        f"https://{SECRET}@host.example/x",
    ],
)
def test_a_login_is_hidden_whole_whatever_sits_in_the_name_or_the_password(argument: str) -> None:
    """Seen in review: the narrower pattern stopped at the first at sign, and the rest of a password that
    held a slash was left in the results file."""
    (hidden,) = meta.redact([argument])

    assert SECRET not in hidden and hidden == "https://<redacted>@host.example/x"


def test_a_query_or_a_fragment_on_an_image_name_is_not_exported(record: dict) -> None:
    """Seen in review: no image is named with one, and a token could ride in it."""
    task = next(iter(record["tasks"]))
    images = (
        f"https://reg.example/x?token={SECRET}",
        f"https://reg.example/x#token={SECRET}",
        f"https://user:pa#{SECRET}@reg.example/x",  # seen in review: cut at the # first, the login was kept
        f"https://user:{SECRET}?more@reg.example/x",
    )
    for image in images:
        edited = {**record, "tasks": {task: {**record["tasks"][task], "docker_image": image}}}

        shared = json.dumps(meta.export(edited))

        assert SECRET not in shared and 'reg.example/x"' in shared  # the name itself is kept, and ends there
