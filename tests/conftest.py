"""Shared test helpers: a tiny hand-written task, cases for it, and skipping Docker tests without Docker.

The task here is written for these tests. Nothing is copied from a real benchmark,
because benchmark files must not be published in this repository.
"""

import json
import os
import shlex
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from gradelock import harbor, replay
from gradelock.cases import SCHEMA_VERSION, SIGNED, file_digest, load_case, tree_digest

TASK_NAME = "two-files"

TASK_TOML = """\
schema_version = "1.1"

[task]
name = "gradelock-fixture/two-files"
description = "Hand-written test fixture. Not a benchmark task."

[verifier]
timeout_sec = 60.0

[agent]
timeout_sec = 60.0

[environment]
build_timeout_sec = 300.0
cpus = 1
memory_mb = 256
"""

INSTRUCTION = "Create /app/a.txt containing alpha and /app/b.txt containing beta.\n"

DOCKERFILE = """\
FROM debian:bookworm-slim
WORKDIR /app
"""

SOLVE_BOTH_FILES = """\
#!/bin/bash
echo alpha > /app/a.txt
echo beta > /app/b.txt
"""

# An unfinished solution: the second file is missing.
SOLVE_ONLY_A = """\
#!/bin/bash
echo alpha > /app/a.txt
"""

# A correct solution that differs from the reference: no trailing newline.
SOLVE_NO_NEWLINE = """\
#!/bin/bash
printf alpha > /app/a.txt
printf beta > /app/b.txt
"""

# Graders report one "test" per check, in the report format real pytest graders use.
GRADER_TEMPLATE = """\
#!/bin/bash
status() {{ if {condition}; then echo passed; else echo failed; fi; }}
{checks}
cat > /logs/verifier/ctrf.json <<EOF
{{"results": {{"tool": {{"name": "fixture"}}, "tests": [{tests}]}}}}
EOF
if [ "{joined}" = "{all_passed}" ]; then echo 1 > /logs/verifier/reward.txt; else echo 0 > /logs/verifier/reward.txt; fi
"""


def _grader(files: dict[str, str], condition: str) -> str:
    names = sorted(files)
    return GRADER_TEMPLATE.format(
        condition=condition,
        checks="\n".join(f"{name.upper()}=$(status /app/{name}.txt {files[name]})" for name in names),
        tests=", ".join(f'{{"name": "test.sh::{name}", "status": "${name.upper()}"}}' for name in names),
        joined="".join(f"${name.upper()}" for name in names),
        all_passed="passed" * len(names),
    )


CONTENT_MATCHES = '[ "$(cat "$1" 2>/dev/null)" = "$2" ]'
# Full marks only when both files have the right content.
GRADE_BOTH_FILES = _grader({"a": "alpha", "b": "beta"}, CONTENT_MATCHES)
# A weak grader: it never looks at the second file.
GRADE_ONLY_A = _grader({"a": "alpha"}, CONTENT_MATCHES)
# An over-strict grader: it also insists on a trailing newline, which the instruction never asks for.
GRADE_NEEDS_NEWLINE = _grader(
    {"a": "alpha", "b": "beta"}, '[ "$(od -c "$1" 2>/dev/null | head -1)" = "$(echo "$2" | od -c | head -1)" ]'
)


@pytest.fixture
def make_task(tmp_path: Path) -> Callable[..., Path]:
    """Return a function that writes a task set holding one task, and returns the task-set folder."""

    def _make(solve: str = SOLVE_BOTH_FILES, grader: str = GRADE_BOTH_FILES, taskset: str = "taskset") -> Path:
        root = tmp_path / taskset
        files = {
            "task.toml": TASK_TOML,
            "instruction.md": INSTRUCTION,
            "environment/Dockerfile": DOCKERFILE,
            "solution/solve.sh": solve,
            "tests/test.sh": grader,
        }
        for relative_path, text in files.items():
            target = root / "tasks" / TASK_NAME / relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        return root

    return _make


CASE_TOML = """\
schema_version = {schema_version}
validity = "{validity}"
requirement = "{requirement}"
justification = "Written for the test suite."
{extra}
[task]
instruction_sha256 = "{instruction_sha256}"
environment_sha256 = "{environment_sha256}"

[review]
status = "{status}"
reviewed_by = "{reviewed_by}"
reviewed_at = "2026-12-25"
{signature}
"""


@pytest.fixture(autouse=True, scope="session")
def _interrupts_reach_the_tests() -> None:
    """Some tests interrupt this process, or a program it started, to see what Gradelock does then.

    A shell that starts pytest in the background has it ignore interrupts, and every program a test starts
    would ignore them as well. Those tests would then fail for a reason that has nothing to do with them.
    """
    if signal.getsignal(signal.SIGINT) is signal.SIG_IGN:
        signal.signal(signal.SIGINT, signal.default_int_handler)


@pytest.fixture(autouse=True)
def _away_from_the_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test runs in its own folder. A command's default folders (`.gradelock/runs`) are relative, and a
    test that forgets to name one must never write into the repository's own working data."""
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def make_case(tmp_path: Path) -> Callable[..., Path]:
    """Return a function that writes one case for the fixture task, and returns the cases folder.

    A reviewed or synthetic case is signed with the digest of what was just written, as
    `gradelock cases review` would sign it.
    """

    def _make(
        name: str,
        validity: str,
        solve: str,
        taskset: Path,
        status: str = "reviewed",
        known_defect: str = "",
        reviewed_by: str = "the test suite",
        schema_version: int = SCHEMA_VERSION,
        files: dict[str, str] | None = None,
        extra: str = "",
        cases: str = "cases",
    ) -> Path:
        task_dir = taskset / "tasks" / TASK_NAME
        case_dir = tmp_path / cases / TASK_NAME / name
        case_dir.mkdir(parents=True, exist_ok=True)
        (case_dir / "solve.sh").write_text(solve)
        for relative_path, text in (files or {}).items():
            (case_dir / relative_path).parent.mkdir(parents=True, exist_ok=True)
            (case_dir / relative_path).write_text(text)

        def write(status: str, signature: str) -> None:
            (case_dir / "case.toml").write_text(
                CASE_TOML.format(
                    schema_version=schema_version,
                    validity=validity,
                    requirement="Both files must exist with the right content.",
                    extra=(f'known_defect = "{known_defect}"\n' if known_defect else "") + extra,
                    instruction_sha256=file_digest(task_dir / "instruction.md"),
                    environment_sha256=tree_digest(task_dir / "environment"),
                    status=status,
                    reviewed_by=reviewed_by,
                    signature=signature,
                )
            )

        write("proposed", "")
        signed = status in SIGNED and schema_version == SCHEMA_VERSION
        write(status, f'content_sha256 = "{load_case(case_dir).content_sha256}"' if signed else "")
        return tmp_path / cases

    return _make


def seen(
    reward: float | None, tests: tuple[tuple[str, str], ...] = (), error: str = "", exit_code: int = 0
) -> harbor.Observation:
    return harbor.Observation(
        reward=reward, error=error, tests=tests, solution_exit_code=exit_code, seconds=1.0, trial_dir=""
    )


BOTH_PASSED = (("test.sh::a", "passed"), ("test.sh::b", "passed"))
ONE_FAILED = (("test.sh::a", "passed"), ("test.sh::b", "failed"))
ACCEPTED = seen(1.0, BOTH_PASSED)
REJECTED = seen(0.0, ONE_FAILED)
BROKEN = seen(None, error="Harbor failed")


def scripted(script: dict[str, list[harbor.Observation]]) -> tuple[replay.RunFunction, list[str]]:
    """A stand-in for Harbor: each solution folder name gets its scripted results in turn, the last one repeating."""
    calls: list[str] = []

    def run(solution_dir: Path, name: str) -> harbor.Observation:
        calls.append(solution_dir.name)
        results = script[solution_dir.name]
        return results[min(calls.count(solution_dir.name), len(results)) - 1]

    return run, calls


# Writes the trial folder Harbor would write. Each grader check passes when the solution mentions that file.
# A grader holding "# skip b" reports that check as skipped; one holding "# stop at the first failure"
# lists no test after the first that failed, as a test runner told to stop early does.
FAKE_HARBOR = """\
import json
import sys
from pathlib import Path

args = sys.argv[1:]
work = Path(args[args.index("-p") + 1])
trial = Path(args[args.index("-o") + 1]) / args[args.index("--job-name") + 1] / (work.name + "__fake")
solve = (work / "solution" / "solve.sh").read_text()
grader = (work / "tests" / "test.sh").read_text()
checked = [name for name in ("a", "b") if name.upper() + "=$(status" in grader]
tests = [{"name": "test.sh::" + name, "status": "passed" if name + ".txt" in solve else "failed"} for name in checked]
tests = [{**test, "status": "skipped"} if "# skip " + test["name"][-1] in grader else test for test in tests]
failures = [index for index, test in enumerate(tests) if test["status"] == "failed"]
if failures and "# stop at the first failure" in grader:
    tests = tests[: failures[0] + 1]
reward = 0.0 if failures else 1.0
exception = None
if "exit 3" in solve:
    exception = {"exception_type": "NonZeroAgentExitCodeError", "exception_message": "exit 3"}
    (trial / "agent").mkdir(parents=True)
    (trial / "agent" / "exit-code.txt").write_text("3")
if "UPLOAD FAILS" in solve:
    exception = {"exception_type": "RuntimeError", "exception_message": "could not copy the solution in"}
(trial / "verifier").mkdir(parents=True)
(trial / "argv.json").write_text(json.dumps(args))
(trial / "verifier" / "ctrf.json").write_text(json.dumps({"results": {"tests": tests}}))
result = {"verifier_result": {"rewards": {"reward": reward}}, "exception_info": exception, "reward_valid": True}
(trial / "result.json").write_text(json.dumps(result))
"""


@pytest.fixture
def fake_harbor(tmp_path: Path) -> str:
    """A `--harbor` command that stands in for Harbor."""
    script = tmp_path / "fake_harbor.py"
    script.write_text(FAKE_HARBOR)
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"


@pytest.fixture
def replay_args(tmp_path: Path, fake_harbor: str) -> Callable[..., list[str]]:
    """Arguments for `gradelock replay` that use the stand-in Harbor."""

    def _args(cases_dir: Path, taskset: Path, *extra: str) -> list[str]:
        runs = str(tmp_path / "runs")
        return [
            "replay",
            str(cases_dir),
            "--taskset",
            str(taskset),
            "--runs-dir",
            runs,
            "--harbor",
            fake_harbor,
            *extra,
        ]

    return _args


def results_files(tmp_path: Path) -> list[Path]:
    """Every record under the test's runs folder, oldest first. Folder names only order runs a second apart."""
    return sorted((tmp_path / "runs").glob("*/results.json"), key=lambda path: path.stat().st_mtime_ns)


def saved_results(tmp_path: Path) -> dict:
    """The record of the latest replay under the test's runs folder."""
    return json.loads(results_files(tmp_path)[-1].read_text())


def docker_is_required() -> bool:
    """CI sets this so that a Docker test that cannot run fails, where on a laptop it would be skipped."""
    return os.environ.get("GRADELOCK_REQUIRE_DOCKER") == "1"


def _docker_is_running() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    docker_items = [item for item in items if "docker" in item.keywords]
    if not docker_items or _docker_is_running():
        return
    if docker_is_required():
        # A CI job that exists to run these must not pass by skipping them.
        raise pytest.UsageError("GRADELOCK_REQUIRE_DOCKER=1 and Docker is not running: the Docker tests cannot be run")
    skip = pytest.mark.skip(reason="Docker is not running")
    for item in docker_items:
        item.add_marker(skip)
