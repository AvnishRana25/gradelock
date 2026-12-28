"""Checks on the repository itself: what must never be committed, and what must never be skipped quietly."""

import re
import shlex
import subprocess
from pathlib import Path

import conftest
import pytest

from gradelock import cli

ROOT = Path(__file__).resolve().parent.parent
# Benchmark files carry a marker asking that they be kept out of training data. Written in two
# halves here, so that this file does not carry the marker it looks for.
MARKERS = (re.compile("BENCHMARK DATA SHOULD " + "NEVER APPEAR"), re.compile("canary" + r" GUID [0-9a-f]{8}-"))


def tracked_files() -> list[Path]:
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, text=True)
    if listed.returncode != 0:
        pytest.skip("not a git checkout, so there is no list of tracked files to check")
    return [ROOT / name for name in listed.stdout.split("\0") if name]


def test_no_tracked_file_carries_a_benchmark_marker() -> None:
    """Anything copied or derived from a benchmark task belongs under .gradelock/, which git ignores."""
    marked = [
        str(path.relative_to(ROOT))
        for path in tracked_files()
        if path.is_file() and any(marker.search(path.read_text(errors="replace")) for marker in MARKERS)
    ]

    assert marked == []


def test_working_data_and_private_notes_are_never_tracked() -> None:
    names = [str(path.relative_to(ROOT)) for path in tracked_files()]

    assert [name for name in names if name.startswith(".gradelock/") or name == "docs/BUSINESS.md"] == []


class Item:
    def __init__(self, *keywords: str) -> None:
        self.keywords = set(keywords)
        self.markers: list[object] = []

    def add_marker(self, marker: object) -> None:
        self.markers.append(marker)


def test_docker_tests_are_skipped_on_a_machine_without_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(conftest, "_docker_is_running", lambda: False)
    monkeypatch.delenv("GRADELOCK_REQUIRE_DOCKER", raising=False)
    needs_docker, plain = Item("docker"), Item()

    conftest.pytest_collection_modifyitems(None, [needs_docker, plain])

    assert len(needs_docker.markers) == 1 and plain.markers == []


def test_docker_tests_that_cannot_run_are_an_error_where_they_are_required(monkeypatch: pytest.MonkeyPatch) -> None:
    """In the CI job that exists to run them, a skip would be a pass that tested nothing."""
    monkeypatch.setattr(conftest, "_docker_is_running", lambda: False)
    monkeypatch.setenv("GRADELOCK_REQUIRE_DOCKER", "1")

    with pytest.raises(pytest.UsageError, match="Docker is not running"):
        conftest.pytest_collection_modifyitems(None, [Item("docker")])


WORKFLOWS = (".github/workflows/ci.yml", "docs/examples/grader-check.yml", "docs/examples/grader-check-advanced.yml")
# The basic example calls Gradelock's own action. It leaves the commit for the reader to name.
GRADELOCK_ITSELF = "AvnishRana25/gradelock@<commit>"


def without_comments(name: str) -> str:
    """A workflow file's own lines, with no comment line: what a comment says is not what the file does."""
    lines = (ROOT / name).read_text().splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#")) + "\n"


@pytest.mark.parametrize("name", WORKFLOWS)
def test_a_workflow_runs_untrusted_code_without_secrets_or_write_access(name: str) -> None:
    workflow = without_comments(name)

    assert "pull_request_target" not in workflow
    assert "secrets." not in workflow
    assert "permissions:\n  contents: read\n" in workflow
    # Every action is pinned to a commit, not to a tag someone could move.
    uses = re.findall(r"uses: (\S+)", workflow)
    assert uses and all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action) for action in uses if action != GRADELOCK_ITSELF)


def test_this_repositorys_docker_tests_cannot_pass_by_being_skipped() -> None:
    assert 'GRADELOCK_REQUIRE_DOCKER: "1"' in (ROOT / WORKFLOWS[0]).read_text()


@pytest.mark.parametrize("name", WORKFLOWS[1:])
def test_an_example_workflow_leaves_the_order_of_the_check_to_the_gate(name: str) -> None:
    """The order matters: a lock that has drifted from its cases must stop the job before a baseline is trusted
    or a case replayed. `gradelock gate` keeps that order now, and tests/test_gate.py holds it to it. A workflow
    that ran one of the steps by itself could get it wrong again."""
    workflow = without_comments(name)

    assert "gradelock replay" not in workflow and "cases lock" not in workflow and "--baseline" not in workflow
    assert "paths:" not in workflow  # a required check that is filtered out by path never reports


DOCUMENTS = (
    "README.md",
    "CLAUDE.md",
    "CONTRIBUTING.md",
    "docs/REFERENCE.md",
    "docs/CI.md",
    "docs/RECORDS.md",
    "docs/INSTALL.md",
    "docs/MIGRATION.md",
    "docs/CASE-STUDY.md",
    "docs/BENCHMARK.md",
    "docs/INTEGRATION.md",
    "docs/examples/DEMONSTRATION.md",
)
CODE_BLOCK = re.compile(r"^```bash\n(.*?)^```", re.MULTILINE | re.DOTALL)
OPTIONAL_PART = re.compile(r"[\[\]]")  # "[--head REV]" in a synopsis


def documented_commands() -> list[tuple[str, list[str]]]:
    """Every `gradelock` command line in a code block of the documents, as (where, arguments)."""
    found = []
    for name in DOCUMENTS:
        for block in CODE_BLOCK.findall((ROOT / name).read_text()):
            for line in block.replace("\\\n", " ").splitlines():
                words = shlex.split(OPTIONAL_PART.sub("", line), comments=True)
                if words[:1] == ["gradelock"] or words[:3] == ["uv", "run", "gradelock"]:
                    found.append((f"{name}: {line.strip()}", words[words.index("gradelock") + 1 :]))
    return found


def test_every_documented_command_is_one_the_program_accepts(capsys: pytest.CaptureFixture[str]) -> None:
    """A command in the README that the parser refuses is a broken promise to a first-time user."""
    commands = documented_commands()
    assert len(commands) > 15, "the documents' commands were not found: has their layout changed?"

    refused = []
    for where, arguments in commands:
        try:
            cli.build_parser().parse_args(arguments)
        except SystemExit as stopped:
            if stopped.code:  # `--version` and `--help` stop with 0: they were accepted
                refused.append(f"{where}\n    {capsys.readouterr().err.strip().splitlines()[-1]}")

    assert not refused, "\n".join(refused)


LINK = re.compile(r"\]\(([^)\s]+)\)")
PUBLISHED = ("README.md", "CHANGELOG.md", "CONTRIBUTING.md", "src/gradelock/examples/README.md")


def headings(document: Path) -> set[str]:
    """The anchors GitHub gives a document's headings: lower case, punctuation dropped, spaces as dashes."""
    lines = [line for line in CODE_BLOCK.sub("", document.read_text()).splitlines() if line.startswith("#")]
    return {re.sub(r"[^a-z0-9 _-]", "", line.lstrip("#").strip().lower()).replace(" ", "-") for line in lines}


def test_every_link_between_the_documents_names_a_file_and_a_heading_that_are_there() -> None:
    """A document that was split or renamed leaves links behind. The private notes are not published or checked."""
    documents = [ROOT / name for name in PUBLISHED] + sorted((ROOT / "docs").rglob("*.md"))
    broken = []
    for document in documents:
        if document.name == "BUSINESS.md":
            continue
        for link in LINK.findall(document.read_text()):
            target, _, anchor = link.partition("#")
            if re.match(r"[a-z]+:", target):  # another site
                continue
            file = (document.parent / target).resolve() if target else document
            if not file.exists() or (anchor and file.suffix == ".md" and anchor not in headings(file)):
                broken.append(f"{document.relative_to(ROOT)}: {link}")

    assert not broken, "\n".join(broken)


def test_no_document_holds_a_placeholder_where_a_measured_number_belongs() -> None:
    """The documents' numbers are filled in from the benchmark's records. A marker left behind was never filled."""
    documents = [ROOT / name for name in PUBLISHED] + sorted((ROOT / "docs").rglob("*.md"))

    unfilled = [
        str(file.relative_to(ROOT)) for file in documents if file.name != "BUSINESS.md" and "@@" in file.read_text()
    ]

    assert not unfilled


def test_the_version_is_printed(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.build_parser().parse_args(["--version"])

    assert stopped.value.code == 0
    assert re.fullmatch(r"gradelock \d+\.\d+\.\d+\n", capsys.readouterr().out)
