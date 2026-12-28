"""Run one command that may hang, and be sure it is gone afterwards.

Harbor is started through `uvx`, and `uvx` starts Harbor as a child of its own. Killing
`uvx` leaves Harbor running, with its trial and its containers. So the command is given a
process group of its own, and it is the group that is stopped:

1. It is asked to stop, the way Ctrl-C asks (SIGINT). Harbor 0.31.0 answers that by
   cancelling its trial and taking its containers down itself.
2. Whatever is left of the group when the grace period ends is killed (SIGKILL).

The same is done when this program is itself interrupted: the command has left the
terminal's foreground group, so the interrupt has to be passed on by hand.

A shell that starts a program in the background has it ignore interrupts, and whatever
that program starts ignores them too. Harbor would then never hear the request, and every
stop would cost the whole grace period and end in a kill. So the command is always started
with interrupts handled the default way, however this program was started.

Output goes to a file and never a pipe. A child that outlives the command keeps a pipe
open, and reading it to the end would wait for that child. Only the end is read back.
POSIX only, as Gradelock is.
"""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

GRACE_SEC = 60.0  # for Harbor to take a trial's containers down; measured at 10 to 15 s on an 8 GB laptop
KILL_WAIT_SEC = 10.0
POLL_SEC = 0.05
# Memory is bounded by this. The file is not: a command that prints without end fills the disk until it is stopped.
OUTPUT_KEPT_BYTES = 20_000
INTERRUPTED = "interrupted"  # it went when it was asked to
KILLED = "killed"  # it, or something it started, had to be killed


@dataclass(frozen=True)
class Ended:
    exit_code: int | None  # None when it was stopped: its exit code then says nothing about what it was doing
    output: str  # the end of what it wrote to its output and its error output, in the order written
    seconds: float
    timed_out: bool = False
    stopped: str = ""  # INTERRUPTED or KILLED when it was stopped; empty when it ended by itself


def _signal_group(process: subprocess.Popen[bytes], signal_number: int) -> None:
    """Send a signal to the command and to everything it started that stayed in its group."""
    try:
        # The command leads its group, so the group's id is the command's. That id is not given to another
        # process while any member of the group is alive, so this reaches nothing the command did not start.
        os.killpg(process.pid, signal_number)
    except (ProcessLookupError, PermissionError):
        # Nothing of it is left. macOS answers "not permitted" for a group whose last member has ended and
        # is waiting to be collected: there is nothing in it to signal either.
        pass


def _gone(process: subprocess.Popen[bytes]) -> bool:
    """Whether the command has ended, and everything it started in its group with it."""
    if process.poll() is None:
        return False
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False  # macOS: its last member has ended and has not been collected yet. Ask again
    return False


def _gone_within(process: subprocess.Popen[bytes], seconds: float) -> bool:
    ends = time.monotonic() + seconds
    while not _gone(process):
        if time.monotonic() >= ends:
            return False
        time.sleep(POLL_SEC)
    return True


def _stop(process: subprocess.Popen[bytes], grace_sec: float) -> str:
    """Ask the group to stop and kill what is left of it after the grace period. Says which it took."""
    try:
        _signal_group(process, signal.SIGINT)
        if _gone_within(process, grace_sec):
            return INTERRUPTED
    except BaseException:
        _signal_group(process, signal.SIGKILL)  # interrupted a second time: no more patience, and no orphan
        raise
    _signal_group(process, signal.SIGKILL)
    _gone_within(process, KILL_WAIT_SEC)
    return KILLED


def _end_of(output: tempfile._TemporaryFileWrapper[bytes]) -> str:
    size = output.seek(0, os.SEEK_END)
    output.seek(max(0, size - OUTPUT_KEPT_BYTES))
    return output.read().decode(errors="replace")


def _start(command: Sequence[str], cwd: Path, output: tempfile._TemporaryFileWrapper[bytes]) -> subprocess.Popen[bytes]:
    """Start the command in a session of its own, hearing interrupts even where this program ignores them."""
    # A handler set in Python is not passed on to a new program: it starts with the default. "Ignore" is passed on.
    ignored = (
        signal.getsignal(signal.SIGINT) is signal.SIG_IGN and threading.current_thread() is threading.main_thread()
    )
    if ignored:
        signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        return subprocess.Popen(  # noqa: S603
            list(command),
            cwd=cwd,
            stdin=subprocess.DEVNULL,  # a command that asks a question gets no answer, and does not wait for one
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    finally:
        if ignored:
            signal.signal(signal.SIGINT, signal.SIG_IGN)


def run(command: Sequence[str], cwd: Path, deadline_sec: float, grace_sec: float = GRACE_SEC) -> Ended:
    """Run `command` in `cwd` for at most `deadline_sec`, then stop it and everything it started.

    Raises OSError or ValueError when the command cannot be started. An interrupt of this
    program is passed on to the command, which is stopped before the interrupt is raised again.
    """
    started = time.monotonic()
    with tempfile.TemporaryFile() as output:
        process = _start(command, cwd, output)
        stopped = ""
        try:
            process.wait(timeout=deadline_sec)
        except subprocess.TimeoutExpired:
            stopped = _stop(process, grace_sec)
        except BaseException:
            _stop(process, grace_sec)
            raise
        return Ended(
            exit_code=None if stopped else process.returncode,
            output=_end_of(output),
            seconds=time.monotonic() - started,
            timed_out=bool(stopped),
            stopped=stopped,
        )
