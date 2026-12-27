"""What the command-line modules share: the usage-error exit, run folders, Harbor's extra arguments, option types."""

from __future__ import annotations

import argparse
import shlex
import sys
import time
import uuid
from pathlib import Path

from gradelock import harbor, replay

EXIT_USAGE_ERROR = 2  # the same class as "could not be determined": nothing was shown either way
DEFAULT_RUNS_DIR = Path(".gradelock/runs")
SHOWN_CHARS = 4000  # of a requirement or a justification, when a case is shown for review


def fail(message: str) -> int:
    """Say why nothing was done, on one line. A message can quote a case file, a task file or a record that
    someone else wrote, and a CI runner obeys a line that starts with a command of its own."""
    print(f"gradelock: {harbor.printable(message, MESSAGE_CHARS)}", file=sys.stderr)
    return EXIT_USAGE_ERROR


MESSAGE_CHARS = 4000


def new_run_dir(runs_dir: Path, suffix: str = "") -> Path:
    return runs_dir / f"{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}{suffix}"


def harbor_args(args: argparse.Namespace) -> list[str]:
    """Extra arguments for every `harbor run`, saved with the results because they change how a run is made."""
    return [*(["--force-build"] if args.build else []), *shlex.split(args.harbor_args)]


def append(path: Path | None, text: str, code: int) -> int:
    """Add a Markdown report to a file, such as the one GitHub names in GITHUB_STEP_SUMMARY. Returns the exit code.

    A summary that cannot be written turns a 0 into a 2. It never hides a 1 behind a 2.
    """
    if path is None:
        return code
    try:
        with path.open("a") as summary:
            summary.write(text + "\n")
    except OSError as error:
        print(f"gradelock: the summary could not be written to {path}: {error}", file=sys.stderr)
        return code or replay.EXIT_UNDETERMINED
    print(f"summary: {path}")
    return code


def at_least_one(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def not_negative(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def seconds(text: str) -> float:
    value = float(text)
    if not 0 <= value < float("inf"):  # not a number fails this too
        raise argparse.ArgumentTypeError("must be a number of seconds, 0 or more")
    return value


def seconds_above_zero(text: str) -> float:
    value = seconds(text)
    if value == 0:
        raise argparse.ArgumentTypeError("must be more than 0 seconds")
    return value


def command_line(text: str) -> str:
    try:
        shlex.split(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"not a command line: {error}") from error
    return text


def harbor_command(text: str) -> str:
    if not command_line(text).strip():
        raise argparse.ArgumentTypeError("the command is empty")
    return text


def add_run_options(
    command: argparse.ArgumentParser, confirm: int, taskset_required: bool = True, runs_dir: bool = True
) -> None:
    command.add_argument(
        "--taskset", type=Path, required=taskset_required, help="checkout of the task set (tasks/<task>/...)"
    )
    command.add_argument(
        "--confirm",
        type=at_least_one,
        default=confirm,
        help="extra runs when a verdict is not the anticipated one; one surprise is never believed "
        f"(default: {confirm})",
    )
    command.add_argument("--build", action="store_true", help="build each image from its Dockerfile (--force-build)")
    command.add_argument(
        "--harbor-args",
        type=command_line,
        default="",
        metavar="ARGS",
        help="extra arguments for every `harbor run`, e.g. --harbor-args='--ve UV_HTTP_TIMEOUT=300' on a slow network",
    )
    command.add_argument(
        "--harbor",
        type=harbor_command,
        default=harbor.DEFAULT_HARBOR,
        help=f"how to start Harbor (default: {harbor.DEFAULT_HARBOR})",
    )
    if runs_dir:  # `gate` names one folder for everything it writes, and keeps its runs under it
        command.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR, help="where results and logs are kept")
