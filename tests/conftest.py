"""Shared test helpers: a tiny hand-written task, cases for it, and skipping Docker tests without Docker.

The task here is written for these tests. Nothing is copied from a real benchmark,
because benchmark files must not be published in this repository.
"""

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from gradelock.cases import file_digest, tree_digest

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
schema_version = 1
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
"""


@pytest.fixture
def make_case(tmp_path: Path) -> Callable[..., Path]:
    """Return a function that writes one case for the fixture task, and returns the cases folder."""

    def _make(
        name: str,
        validity: str,
        solve: str,
        taskset: Path,
        status: str = "reviewed",
        known_defect: str = "",
        reviewed_by: str = "the test suite",
    ) -> Path:
        task_dir = taskset / "tasks" / TASK_NAME
        case_dir = tmp_path / "cases" / TASK_NAME / name
        case_dir.mkdir(parents=True, exist_ok=True)
        (case_dir / "solve.sh").write_text(solve)
        (case_dir / "case.toml").write_text(
            CASE_TOML.format(
                validity=validity,
                requirement="Both files must exist with the right content.",
                extra=f'known_defect = "{known_defect}"\n' if known_defect else "",
                instruction_sha256=file_digest(task_dir / "instruction.md"),
                environment_sha256=tree_digest(task_dir / "environment"),
                status=status,
                reviewed_by=reviewed_by,
            )
        )
        return tmp_path / "cases"

    return _make


def _docker_is_running() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    docker_items = [item for item in items if "docker" in item.keywords]
    if not docker_items or _docker_is_running():
        return
    skip = pytest.mark.skip(reason="Docker is not running")
    for item in docker_items:
        item.add_marker(skip)
