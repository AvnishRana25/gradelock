"""Tests for running a command that may hang: its deadline, what is stopped with it, what is kept of its output.

Every stand-in here is a real process, and every time is measured with a clock. Nothing is mocked:
a mock of `Popen` would show that the code calls what it calls, and not that a process is gone.
"""

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from gradelock import process

DEADLINE = 3.0  # long enough for a stand-in to have started, on a busy machine too
GRACE = 1.0
SLACK = 4.0  # what a busy machine may add to any of the times below
IGNORES_INTERRUPT = "import signal, time\nsignal.signal(signal.SIGINT, signal.SIG_IGN)\ntime.sleep(60)\n"


def command(tmp_path: Path, body: str) -> list[str]:
    script = tmp_path / "stand-in.py"
    script.write_text(body)
    return [sys.executable, str(script)]


def gone(pid: int, within: float = SLACK) -> bool:
    """Whether the process ends within the time given. A process is only ever asked, with signal 0."""
    ends = time.monotonic() + within
    while time.monotonic() < ends:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_a_command_that_finishes_gives_its_exit_code_and_only_the_end_of_its_output(tmp_path: Path) -> None:
    noisy = "import sys\nprint('x' * 500_000, file=sys.stderr)\nprint('the last line')\nsys.exit(3)\n"

    ended = process.run(command(tmp_path, noisy), tmp_path, deadline_sec=30.0)

    assert (ended.exit_code, ended.stopped, ended.timed_out) == (3, "", False)
    assert ended.output.endswith("the last line\n") and len(ended.output) <= process.OUTPUT_KEPT_BYTES


def test_a_command_that_stops_when_asked_is_not_killed_and_is_not_waited_for_longer(tmp_path: Path) -> None:
    marker = tmp_path / "cleaned-up"
    tidy = (
        "import pathlib, sys, time\n"
        "try:\n    time.sleep(60)\n"
        f"except KeyboardInterrupt:\n    time.sleep(0.2)\n    pathlib.Path({str(marker)!r}).write_text('done')\n"
        "    sys.exit(130)\n"
    )

    started = time.monotonic()
    ended = process.run(command(tmp_path, tidy), tmp_path, deadline_sec=DEADLINE, grace_sec=30.0)
    elapsed = time.monotonic() - started

    assert (ended.stopped, ended.timed_out, ended.exit_code) == (process.INTERRUPTED, True, None)
    assert marker.read_text() == "done"  # it was given the time to clean up after itself
    assert DEADLINE <= elapsed < DEADLINE + SLACK  # and nobody sat out the 30 s it could have had


def test_a_command_that_ignores_the_request_is_killed_after_the_grace_period_and_no_later(tmp_path: Path) -> None:
    started = time.monotonic()
    ended = process.run(command(tmp_path, IGNORES_INTERRUPT), tmp_path, deadline_sec=DEADLINE, grace_sec=GRACE)
    elapsed = time.monotonic() - started

    assert (ended.stopped, ended.timed_out, ended.exit_code) == (process.KILLED, True, None)
    assert DEADLINE + GRACE <= elapsed < DEADLINE + GRACE + SLACK


def test_a_child_the_command_started_does_not_outlive_it(tmp_path: Path) -> None:
    """`uvx` starts Harbor as its own child. Killing `uvx` alone leaves Harbor, and its containers, running."""
    pid_file = tmp_path / "child.pid"
    child = tmp_path / "child.py"
    child.write_text(IGNORES_INTERRUPT)
    parent = (
        "import pathlib, subprocess, sys, time\n"
        f"child = subprocess.Popen([sys.executable, {str(child)!r}])\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))\n"
        "time.sleep(60)\n"
    )

    ended = process.run(command(tmp_path, parent), tmp_path, deadline_sec=DEADLINE, grace_sec=GRACE)

    assert ended.stopped == process.KILLED  # the parent went when asked; its child did not, and was killed
    assert gone(int(pid_file.read_text()))


def test_a_child_that_keeps_the_output_open_does_not_keep_the_caller_waiting(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    leaves_one_behind = (
        "import pathlib, subprocess, sys\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(8)'])\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))\n"
        "print('finished')\n"
    )

    started = time.monotonic()
    ended = process.run(command(tmp_path, leaves_one_behind), tmp_path, deadline_sec=30.0)
    elapsed = time.monotonic() - started
    os.kill(int(pid_file.read_text()), signal.SIGKILL)  # this test's own leftover

    assert (ended.exit_code, ended.output) == (0, "finished\n")
    assert elapsed < SLACK  # not the 8 s its child holds the output open for


def test_an_interrupt_of_this_program_stops_the_command_before_it_is_passed_on(tmp_path: Path) -> None:
    """The command has a session of its own, so a Ctrl-C in the terminal no longer reaches it by itself."""
    marker = tmp_path / "was-asked"
    pid_file = tmp_path / "pid"
    asked = (
        "import os, pathlib, time\n"
        f"try:\n    pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n    time.sleep(60)\n"
        f"except KeyboardInterrupt:\n    pathlib.Path({str(marker)!r}).write_text('asked')\n"
    )

    def interrupt_once_it_runs() -> None:
        while not pid_file.exists():
            time.sleep(0.05)
        time.sleep(0.2)
        os.kill(os.getpid(), signal.SIGINT)

    interrupter = threading.Thread(target=interrupt_once_it_runs)
    interrupter.start()

    with pytest.raises(KeyboardInterrupt):
        process.run(command(tmp_path, asked), tmp_path, deadline_sec=60.0, grace_sec=30.0)
    interrupter.join()

    assert marker.read_text() == "asked" and gone(int(pid_file.read_text()))


def test_a_command_that_cannot_be_started_is_an_error_and_not_a_result(tmp_path: Path) -> None:
    with pytest.raises(OSError, match="no-such-program"):
        process.run([str(tmp_path / "no-such-program")], tmp_path, deadline_sec=1.0)


def test_a_command_hears_the_request_even_where_this_program_was_started_ignoring_interrupts(tmp_path: Path) -> None:
    """A shell starts a background job with interrupts ignored, and a new program inherits that.

    Measured before this was handled: the stand-in never heard the request, the whole grace period
    was sat out, and it was killed.
    """
    marker = tmp_path / "cleaned-up"
    tidy = tmp_path / "tidy.py"
    tidy.write_text(
        "import pathlib, time\n"
        "try:\n    time.sleep(60)\n"
        f"except KeyboardInterrupt:\n    pathlib.Path({str(marker)!r}).write_text('done')\n"
    )
    as_a_background_job = (
        "import signal, sys\n"
        "from pathlib import Path\n"
        "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        "from gradelock import process\n"
        f"ended = process.run([sys.executable, {str(tidy)!r}], Path({str(tmp_path)!r}), {DEADLINE}, 30.0)\n"
        "print(ended.stopped, signal.getsignal(signal.SIGINT) is signal.SIG_IGN)\n"
    )

    started = time.monotonic()
    done = subprocess.run([sys.executable, "-c", as_a_background_job], capture_output=True, text=True, timeout=120)
    elapsed = time.monotonic() - started

    assert done.stdout.split() == [process.INTERRUPTED, "True"], done.stderr  # and it still ignores them itself
    assert marker.read_text() == "done" and elapsed < DEADLINE + SLACK
