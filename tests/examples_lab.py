"""Runs the bundled example tasks with no Docker, no Harbor and no recording: plain local processes.

It is a second opinion on the recordings the demo plays back. A solution's `solve.sh` and a
grader's `test.sh` are run here as they are, except that the folders they name in the
container, `/app`, `/logs/verifier` and `/tmp`, become folders of a temporary sandbox, so two
runs at once never share a file. What they leave is written out as the trial folder Harbor
would have left, and read by the same code that reads a real one.

This is not the container: the Python and the awk are this machine's. It can show that a
recording and a local run disagree. It is no evidence about a grader under Harbor.

Run as a script it takes the arguments of `harbor run` and leaves the trial folder Harbor
would: a stand-in for tests that need trials made now, not recordings played back.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from gradelock import demo, harbor

EXAMPLES = demo.EXAMPLES
TIMEOUT_SEC = 60


# One of the three folders as a whole path or the start of one: not the `/app` in `/app/app.db`, nor in `x/app`.
CONTAINER_FOLDERS = re.compile(r"(?<![\w.-])(?:/logs/verifier|/app|/tmp)(?![\w.-])")


def _local(text: str, box: Path) -> str:
    """`text` with the container's folders turned into the sandbox's. One pass: a path put in is not read again."""
    folders = {"/logs/verifier": box / "logs", "/app": box / "app", "/tmp": box / "tmp"}  # noqa: S108
    return CONTAINER_FOLDERS.sub(lambda found: str(folders[found.group()]), text)


def _run(script: Path, box: Path) -> int:
    (box / "tmp").mkdir(exist_ok=True)
    sandboxed = {**os.environ, "TMPDIR": str(box / "tmp")}
    done = subprocess.run(
        ["bash", str(script)], cwd=box / "app", capture_output=True, timeout=TIMEOUT_SEC, env=sandboxed
    )
    return done.returncode


def _copy_rewritten(source: Path, target: Path, box: Path) -> None:
    target.mkdir(parents=True)
    for path in source.iterdir():
        if path.is_file():
            (target / path.name).write_text(_local(path.read_text(), box))


def environment_files(task_dir: Path) -> list[Path]:
    """The files the task's image puts in /app. Its Dockerfile must copy each one there under its own name."""
    copies = [line.split()[1:] for line in (task_dir / "environment" / "Dockerfile").read_text().splitlines()]
    copied = {name for *names, target in copies if names for name in names if target in ("/app/", f"/app/{name}")}
    files = sorted(path for path in (task_dir / "environment").iterdir() if path.name != "Dockerfile")
    assert {path.name for path in files} <= copied, f"{task_dir.name}: a file of the environment is not copied to /app"
    return files


def solve(task_dir: Path, solution_dir: Path, box: Path, inputs: Mapping[str, str] | None = None) -> int:
    """Lay out /app as the image does, with `inputs` in place of the files they name, and run the solution in it."""
    app = box / "app"
    app.mkdir(parents=True)
    for path in environment_files(task_dir):
        shutil.copyfile(path, app / path.name)
    for name, text in (inputs or {}).items():
        (app / name).write_text(text)
    script = box / "solve.sh"
    script.write_text(_local((solution_dir / "solve.sh").read_text(), box))
    return _run(script, box)


def grade(tests_dir: Path, box: Path, exit_code: int, job_dir: Path) -> harbor.Observation:
    """Run the grader on what the solution left in the sandbox, and read the result as a Harbor trial is read."""
    for stale in (box / "tests", box / "logs"):
        shutil.rmtree(stale, ignore_errors=True)
    _copy_rewritten(tests_dir, box / "tests", box)
    (box / "logs").mkdir()
    _run(box / "tests" / "test.sh", box)
    trial = job_dir / "local__trial"
    shutil.copytree(box / "logs", trial / "verifier")
    reward_file = trial / "verifier" / "reward.txt"
    reward = float(reward_file.read_text()) if reward_file.is_file() else None
    failed = {"exception_type": harbor.SOLUTION_EXIT_EXCEPTION, "exception_message": f"exit {exit_code}"}
    result = {
        "verifier_result": {"rewards": {"reward": reward}},
        "exception_info": failed if exit_code else None,
        "reward_valid": True,
    }
    (trial / "result.json").write_text(json.dumps(result))
    if exit_code:
        (trial / "agent").mkdir()
        (trial / "agent" / "exit-code.txt").write_text(str(exit_code))
    return harbor.read_trial(job_dir, 0.0, "")


def left_by(task_dir: Path, solution_dir: Path, box: Path, inputs: Mapping[str, str] | None = None) -> Path:
    """Run the solution on these inputs and return the folder that stands in for /app, with whatever it left there."""
    solve(task_dir, solution_dir, box, inputs)
    return box / "app"


def stand_in_for_harbor(arguments: Sequence[str]) -> None:
    """`harbor run -p <task> ... -o <jobs> --job-name <job>`: run the task's solution and grader here, now."""
    work = Path(arguments[arguments.index("-p") + 1])
    job_dir = Path(arguments[arguments.index("-o") + 1]) / arguments[arguments.index("--job-name") + 1]
    with tempfile.TemporaryDirectory(prefix="gradelock-lab-") as box:
        exit_code = solve(work, work / "solution", Path(box))
        grade(work / "tests", Path(box), exit_code, job_dir)


if __name__ == "__main__":
    stand_in_for_harbor(sys.argv[1:])
