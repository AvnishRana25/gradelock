"""Runs the bundled example tasks with no Docker, no Harbor and no recording: plain local processes.

It is a second opinion on the recordings the demo plays back. A solution's `solve.sh` and a
grader's `test.sh` are run here as they are, except that the two folders they name in the
container, `/app` and `/logs/verifier`, become folders of a temporary sandbox. What they
leave is written out as the trial folder Harbor would have left, and read by the same code
that reads a real one.

This is not the container: the Python and the awk are this machine's. It can show that a
recording and a local run disagree. It cannot stand in for a Harbor trial.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

from gradelock import demo, harbor

EXAMPLES = demo.EXAMPLES
TIMEOUT_SEC = 60


def _local(text: str, box: Path) -> str:
    return text.replace("/logs/verifier", str(box / "logs")).replace("/app", str(box / "app"))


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
    return subprocess.run(["bash", str(script)], cwd=app, capture_output=True, timeout=TIMEOUT_SEC).returncode


def grade(tests_dir: Path, box: Path, exit_code: int, job_dir: Path) -> harbor.Observation:
    """Run the grader on what the solution left in the sandbox, and read the result as a Harbor trial is read."""
    for stale in (box / "tests", box / "logs"):
        shutil.rmtree(stale, ignore_errors=True)
    _copy_rewritten(tests_dir, box / "tests", box)
    (box / "logs").mkdir()
    subprocess.run(["bash", str(box / "tests" / "test.sh")], cwd=box / "app", capture_output=True, timeout=TIMEOUT_SEC)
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
