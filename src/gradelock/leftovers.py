"""The containers a stopped Harbor trial left behind, and nothing else.

Harbor 0.31.0 runs each trial as a Docker Compose project named after the trial: the trial
folder's name with `__env` added, lower-cased, a `0` put in front if it does not start with
a letter or a digit, and every character other than a-z, 0-9, `-` and `_` turned into `-`
(read in harbor/trial/trial.py, where the session id is set, and in
harbor/environments/docker/docker.py, `_sanitize_docker_compose_project_name`).

A trial folder's name ends in seven random characters, and Gradelock refuses a job folder
that was already there. So a project named after a trial folder in this run's own job
folder was started by this run and by nothing else. Only such projects are asked about,
and only they are taken down. Nothing is pruned, and no image or volume is removed.

Harbor takes its containers down itself when it is asked to stop. This is for what is left
when it had to be killed.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

DOCKER_TIMEOUT_SEC = 120.0
PROJECT_LABEL = "com.docker.compose.project"
ERROR_CHARS = 300


def compose_project(trial_name: str) -> str:
    """The Compose project Harbor 0.31.0 runs the trial in the folder `trial_name` as."""
    name = f"{trial_name}__env".lower()
    name = name if re.match(r"[a-z0-9]", name) else f"0{name}"
    return re.sub(r"[^a-z0-9_-]", "-", name)


def _docker(*arguments: str) -> str:
    """What `docker` printed. Raises OSError when it is not there, did not answer in time, or failed."""
    try:
        done = subprocess.run(  # noqa: S603
            ["docker", *arguments], capture_output=True, text=True, errors="replace", timeout=DOCKER_TIMEOUT_SEC
        )
    except subprocess.TimeoutExpired as error:
        raise OSError(f"docker did not answer within {DOCKER_TIMEOUT_SEC:.0f}s") from error
    if done.returncode != 0:
        raise OSError((done.stderr or done.stdout).strip()[-ERROR_CHARS:] or f"docker exited with {done.returncode}")
    return done.stdout


def _how_to_look(project: str) -> str:
    return f"look with `docker ps -a --filter label={PROJECT_LABEL}={project}`"


def _remove_project(project: str) -> str:
    try:
        containers = _docker("ps", "-aq", "--filter", f"label={PROJECT_LABEL}={project}").split()
    except OSError as error:
        return f"containers it left could not be looked for ({error}); {_how_to_look(project)}"
    if not containers:
        return "it left no container"
    count = f"{len(containers)} container{'s' if len(containers) != 1 else ''}"
    try:
        _docker("compose", "-p", project, "down")
    except OSError as error:
        return f"{count} it left could not be removed ({error}); {_how_to_look(project)}"
    return f"{count} it left {'were' if len(containers) != 1 else 'was'} removed (Compose project {project})"


def _trials(job_dir: Path) -> list[str]:
    return sorted(path.name for path in job_dir.iterdir() if path.is_dir()) if job_dir.is_dir() else []


def remove(job_dir: Path) -> str:
    """Take down what the trials in this run's own job folder left running. Says what was found and done."""
    trials = _trials(job_dir)
    if not trials:
        return "it had made no trial folder, so there is no container to look for"
    return "; ".join(_remove_project(compose_project(trial)) for trial in trials)


def how_to_look(job_dir: Path) -> str:
    """The commands that show what the trials in this job folder left running, for when nothing looked."""
    return (
        "; ".join(_how_to_look(compose_project(trial)) for trial in _trials(job_dir)) or "it had made no trial folder"
    )
