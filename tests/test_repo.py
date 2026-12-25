"""Checks on the repository itself: what must never be committed, and what must never be skipped quietly."""

import re
import subprocess
from pathlib import Path

import conftest
import pytest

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


def test_the_ci_workflow_runs_untrusted_code_without_secrets_or_write_access() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text()

    assert "pull_request_target" not in workflow.replace("never pull_request_target", "")
    assert "secrets." not in workflow
    assert "permissions:\n  contents: read\n" in workflow
    assert 'GRADELOCK_REQUIRE_DOCKER: "1"' in workflow
    # Every action is pinned to a commit, not to a tag someone could move.
    uses = re.findall(r"uses: (\S+)", workflow)
    assert uses and all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action) for action in uses)
