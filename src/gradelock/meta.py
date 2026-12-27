"""Facts about a run that let someone else understand and repeat it, and a copy of a record that is safe to share.

What cannot be found out is recorded as null. Nothing here is guessed.
"""

from __future__ import annotations

import json
import platform
import re
import shlex
import subprocess
from collections.abc import Mapping, Sequence
from importlib import metadata
from pathlib import Path

from gradelock.evidence import RECORDINGS
from gradelock.harbor import ACCEPT, EVIDENCE, REJECT, UNDETERMINED

REDACTED = "<redacted>"
SENSITIVE_NAME = re.compile(r"token|secret|password|passwd|credential|auth|api[_-]?key|private[_-]?key", re.IGNORECASE)
# The login in front of a host. After `name:` everything up to the last @ is the password, which may hold a
# slash or an @ of its own, as the name may. `host:port/...@...` is a path and not a login, or `harbor@v0.31.0`
# in a git URL would be hidden and two harnesses would read as one. Without a colon, the login ends at the
# first slash, ? or #. Not caught: a password that starts with digits followed by a slash, ? or #,
# and one that holds a slash and is longer than the limit, which keeps a hostile argument from costing
# seconds. Still hidden though it is no login: text after `host:port` that is not a path, up to a later @.
URL_LOGIN = re.compile(r"://(?:[^/\s:\[]*:(?!\d+(?:[/\s?#]|$))\S{0,512}@|[^/\s?#]*@)")
# No image is named with a query or a fragment, and a token could ride in one.
URL_TAIL = re.compile(r"[?#].*", re.DOTALL)
PINNED_HARBOR = re.compile(r"harbor==([0-9][\w.]*)")
# The folders leading up to a file name, as in /Users/someone/tools/harbor. A URL's slashes are left alone.
FOLDERS = re.compile(r"(?<![\w.~:/])/(?:[^/]+/)+")
GLUED_FLAG = re.compile(r"^(-[A-Za-z])(/.*)$")
GIT_TIMEOUT_SEC = 30
# What a shared copy keeps. Anything not listed here is dropped, so a new field is private until someone decides.
SHARED_TOP = ("schema_version", "started_at", "finished_at", "duration_sec", "gradelock", "harbor", "host")
SHARED_TOP += ("tasks", "execution", "coverage", "policy_problems", "exit_code")
SHARED_RESULT = ("case_id", "claim", "expected", "outcome", "status", "enforced", "known_defect", "review_status")
# Added after the first schema: read with .get, so a record written before them can still be shared.
SHARED_RESULT_LATER = {
    "target_evidence": ("outcome_verified", "requirement_verified", "unexpected_rejection", "required_test_missing")
    + ("unrelated_failure", "incomplete_evidence", "inconsistent_evidence", "infrastructure_failure"),
    "context": ("same", "changed", "unrecorded", "unknown"),
}
SHARED_COUNTS = {"independent": int, "confirmed": bool}
SHARED_VERDICTS = (ACCEPT, REJECT, UNDETERMINED)
# Of a task, only these are shared, and only as digests. Its run settings by name and value are not.
DIGESTS_OF_A_TASK = ("instruction_sha256", "environment_sha256", "tests_sha256", "solution_sha256")
DIGESTS_OF_A_TASK += ("task_toml_sha256", "settings_sha256", "context_sha256", "docker_image_digest")
SHA256 = re.compile(r"[0-9a-f]{64}")
SHARED_REVIEW = ("state", "status", "reviewed_at", "reviewed_sha256", "content_sha256", "schema_version")
SHARED_OBSERVATION = ("reward", "error_kind", "solution_exit_code", "seconds", "started_at", "start_attempts")
# A test's status is text from inside the container. Only these are exported under their own name.
SHARED_TEST_STATUSES = ("passed", "failed", "skipped", "pending", "other")


def _hidden(argument: str) -> str | None:
    """`argument` with its value hidden, when a name in front of one of its `=` signs sounds like a secret.

    Covers NAME=value and --flag=value, and --flag=NAME=value, the form Harbor's --ve and --ae take.
    """
    names = argument.split("=")[:-1]
    for count, name in enumerate(names, start=1):
        if SENSITIVE_NAME.search(name):
            return "=".join(names[:count]) + f"={REDACTED}"
    return None


def redact(arguments: Sequence[str]) -> list[str]:
    """Command-line arguments with anything that looks like a secret hidden.

    Hidden: the value in NAME=VALUE or --flag=NAME=VALUE when NAME sounds like a secret, the
    argument after a flag that does, and the login part of any URL. A secret under an innocent name is not caught,
    so do not put one on the command line.
    """
    safe: list[str] = []
    hide_next = False
    for argument in arguments:
        hidden = _hidden(argument)
        if hide_next:
            safe.append(REDACTED)
        else:  # a login in a URL is hidden whether or not anything else in the argument was
            safe.append(URL_LOGIN.sub(f"://{REDACTED}@", argument if hidden is None else hidden))
        names_a_secret = argument.startswith("-") and bool(SENSITIVE_NAME.search(argument))
        hide_next = not hide_next and "=" not in argument and names_a_secret
    return safe


# How every git command against a task set starts. The files of a git repository (HEAD, config, objects,
# refs) can be committed into a folder like any others. A git started in that folder would take them for
# the repository: its history would be whatever the commit's author wrote, and its config can name programs
# for git to run. With this setting git refuses such a folder outright. git before 2.38 does not know the
# setting and ignores it without a word, which is why `gradelock gate` refuses to run with an older git.
GIT = ("git", "-c", "safe.bareRepository=explicit")


def _git(folder: Path, *arguments: str) -> str | None:
    try:
        done = subprocess.run(
            [*GIT, "-C", str(folder), *arguments], capture_output=True, text=True, timeout=GIT_TIMEOUT_SEC
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def version() -> str | None:
    """This program's version, or null when it is run from files that were never installed."""
    try:
        return metadata.version("gradelock")
    except metadata.PackageNotFoundError:
        return None


def tool() -> dict[str, object]:
    """This program's version, and its git revision when it is running from its own checkout."""
    here = Path(__file__).resolve().parent
    top = _git(here, "rev-parse", "--show-toplevel")
    # An installed copy can sit inside some other project's repository. That revision is not this program's.
    own_checkout = top is not None and Path(top) / "src" / "gradelock" == here
    return {
        "version": version(),
        "git_revision": _git(here, "rev-parse", "HEAD") if own_checkout else None,
        "git_dirty": bool(_git(here, "status", "--porcelain")) if own_checkout else None,
    }


def harbor_version(command: str) -> str | None:
    """The Harbor version the command pins, as in `harbor==0.31.0`. Null when it pins none."""
    pinned = PINNED_HARBOR.search(command)
    return pinned.group(1) if pinned else None


def host() -> dict[str, str]:
    return {
        "python": platform.python_version(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
    }


def taskset(path: Path, ref: str | None) -> dict[str, object]:
    """Where the tasks came from. `dirty` is about the working tree, so it is null when a revision was graded."""
    commit = _git(path, "rev-parse", "--verify", f"{ref or 'HEAD'}^{{commit}}")
    # A folder can sit inside a repository that does not track it. That commit says nothing about these files.
    if ref is None and commit and not _git(path, "ls-files", "--", "."):
        commit = None
    status = _git(path, "status", "--porcelain", "--", ".") if ref is None and commit else None
    return {"path": str(path), "ref": ref, "commit": commit, "dirty": None if status is None else bool(status)}


def _without_folders(word: str) -> str:
    """One word of a command line with the folders leading up to any file name removed."""
    glued = GLUED_FLAG.match(word)  # -o/some/where/file: the flag and its value written as one word
    return glued.group(1) + FOLDERS.sub("", glued.group(2)) if glued else FOLDERS.sub("", word)


def _shared_run(run: Mapping[str, object]) -> dict[str, object]:
    seen = run["observation"]
    statuses = [status if status in SHARED_TEST_STATUSES else "other" for _, status in seen["tests"]]
    recorded = seen.get("recorded")
    return {
        # One of a few words each. In a file someone edited, anything else is not copied.
        "verdict": run["verdict"] if run["verdict"] in SHARED_VERDICTS else None,
        "evidence": run["evidence"] if run["evidence"] in EVIDENCE else None,
        **{key: seen[key] for key in SHARED_OBSERVATION},
        # A recording played back; a record from before 0.2.0 does not say.
        "recorded": recorded if isinstance(recorded, bool) else None,
        "tests": {status: statuses.count(status) for status in sorted(set(statuses))},
    }


def _shared_image(image: str) -> str:
    # The login first: a password may hold a ? or a #, and cut there it would lose the @ that marks it.
    return URL_TAIL.sub("", URL_LOGIN.sub(f"://{REDACTED}@", image))


def _shared_task(digests: Mapping[str, object]) -> dict[str, object]:
    """What may be published of a task: digests, and the image it names with any login in the name hidden."""
    image = digests.get("docker_image")
    shared = {key: value for key, value in digests.items() if key in DIGESTS_OF_A_TASK and _is_digest_or_unset(value)}
    pinned = digests.get("docker_image_pinned")
    return {
        **shared,
        **({"docker_image": _shared_image(image)} if isinstance(image, str) else {}),
        **({"docker_image_pinned": pinned} if isinstance(pinned, bool) or pinned is None else {}),
    }


def _is_digest_or_unset(value: object) -> bool:
    return value is None or (isinstance(value, str) and bool(SHA256.fullmatch(value)))


def _counts(table: object) -> dict[str, int]:
    """The whole numbers of a table of counts. In a file someone edited, anything else is not copied."""
    return {key: value for key, value in table.items() if type(value) is int} if isinstance(table, Mapping) else {}


def _shared_execution(execution: Mapping[str, object]) -> dict[str, object]:
    recordings = execution.get("recordings")
    said = {"recordings": recordings if recordings in RECORDINGS else None} if "recordings" in execution else {}
    return {**execution, **said}


def export(record: Mapping[str, object]) -> dict[str, object]:
    """A copy of a results record that can be published.

    Dropped: every folder path on this machine, reviewers' names and notes, the reasons and
    error texts (they quote the grader's test names and Harbor's output), and the test names
    themselves, which belong to the benchmark. Test results are kept as counts. Of a task's
    run settings only the digest is kept, and of a changed context only that it changed.
    """
    source = record["taskset"]
    harbor = record["harbor"]
    shared = {
        **{key: record[key] for key in SHARED_TOP},
        "execution": _shared_execution(record["execution"]),
        "coverage": _counts(record["coverage"]),
        "sanitized": True,
        # A command or an argument can name a file anywhere on this machine. Only the file's own name is kept.
        "harbor": {
            **harbor,
            "command": shlex.join(_without_folders(word) for word in shlex.split(str(harbor["command"]))),
            "args": [_without_folders(str(argument)) for argument in harbor["args"]],
        },
        "taskset": {**source, "path": Path(str(source["path"])).name},
        "tasks": {task: _shared_task(digests) for task, digests in record["tasks"].items()},
        "results": [
            {
                **{key: row[key] for key in SHARED_RESULT},
                # One of a few words each. In a file someone edited, anything else is not copied.
                **{key: row.get(key) if row.get(key) in words else None for key, words in SHARED_RESULT_LATER.items()},
                # From schema 4 on. In a file someone edited, a count that is not one is not copied.
                **{key: row.get(key) if type(row.get(key)) is kind else None for key, kind in SHARED_COUNTS.items()},
                "review": {key: row["review"].get(key) for key in SHARED_REVIEW},
                "distribution": _counts(row["distribution"]),
                "runs": [_shared_run(run) for run in row["runs"]],
            }
            for row in record["results"]
        ],
    }
    # The Harbor command and a requirement's text can still name a folder under the home directory.
    return json.loads(json.dumps(shared).replace(str(Path.home()), "~"))
