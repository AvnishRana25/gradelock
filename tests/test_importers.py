"""Tests for drafting cases from KernelMind's folder layout. The folders here are written by hand."""

from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import SOLVE_BOTH_FILES, SOLVE_ONLY_A, TASK_NAME

from gradelock import cases, importers
from gradelock.cli import main

REPORT = "https://example.test/issues/7"
MARKER = "keep this line: it marks the file as not for training"


@pytest.fixture
def disclosures(tmp_path: Path) -> Path:
    """A folder laid out as KernelMind lays out `audit/disclosures`."""
    files = {
        f"{TASK_NAME}/near-1-partial/solve.sh": SOLVE_ONLY_A,
        f"{TASK_NAME}/original-reference/solve.sh": SOLVE_BOTH_FILES,
        f"{TASK_NAME}/ISSUE.md": "notes about the task, not a case\n",
        f"{TASK_NAME}/notes/README.md": "a folder with no solve.sh is not a case\n",
        f"{TASK_NAME}/has space/solve.sh": SOLVE_ONLY_A,
        "unknown-task/near-2-edge-case/solve.sh": SOLVE_ONLY_A,
        "_local/scratch/solve.sh": SOLVE_ONLY_A,
        "FILED.txt": f"{TASK_NAME} {REPORT}\nunknown-task not-a-link\nthree words here\n",
    }
    for relative_path, text in files.items():
        target = tmp_path / "disclosures" / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    return tmp_path / "disclosures"


def test_each_solution_becomes_a_proposed_invalid_case(disclosures: Path, make_task: Callable, tmp_path: Path) -> None:
    cases_dir = tmp_path / "cases"

    done = dict(importers.import_kernelmind(disclosures, cases_dir, make_task(), comment=MARKER))

    assert done[f"{TASK_NAME}/near-1-partial"] == importers.IMPORTED
    (case,) = cases.load_cases(cases_dir)
    assert (case.id, case.validity, case.review_status) == (f"{TASK_NAME}/near-1-partial", "invalid", "proposed")
    assert (case.known_defect, case.trusted) == (REPORT, False)
    assert "TO BE WRITTEN BY A PERSON" in case.requirement and "Nobody has checked that claim" in case.justification
    assert (case.path / "solve.sh").read_text() == SOLVE_ONLY_A
    assert (case.path / "case.toml").read_text().splitlines()[0] == f"# {MARKER}"


def test_what_is_not_a_usable_case_is_skipped_with_the_reason(
    disclosures: Path, make_task: Callable, tmp_path: Path
) -> None:
    done = dict(importers.import_kernelmind(disclosures, tmp_path / "cases", make_task()))

    assert done[f"{TASK_NAME}/original-reference"] == "skipped: it is the task's own reference solution"
    assert done["unknown-task/near-2-edge-case"] == "skipped: its task is not in the task set"
    assert done[f"{TASK_NAME}/has space"].startswith("skipped: ") and "plain" in done[f"{TASK_NAME}/has space"]
    assert set(done) == {
        f"{TASK_NAME}/near-1-partial",
        f"{TASK_NAME}/original-reference",
        f"{TASK_NAME}/has space",
        "unknown-task/near-2-edge-case",
    }  # the scratch folder and the folder of notes are not cases at all


def test_importing_twice_never_overwrites_a_case(disclosures: Path, make_task: Callable, tmp_path: Path) -> None:
    taskset, cases_dir = make_task(), tmp_path / "cases"
    importers.import_kernelmind(disclosures, cases_dir, taskset)
    case_file = cases_dir / TASK_NAME / "near-1-partial" / "case.toml"
    case_file.write_text(case_file.read_text().replace("TO BE WRITTEN BY A PERSON", "Both files must exist"))

    again = dict(importers.import_kernelmind(disclosures, cases_dir, taskset))

    assert again[f"{TASK_NAME}/near-1-partial"] == "skipped: a case of that name is already there"
    assert "Both files must exist" in case_file.read_text()


def test_only_a_plain_https_link_is_taken_from_the_list_of_filed_reports(disclosures: Path, tmp_path: Path) -> None:
    assert importers.filed_reports(disclosures) == {TASK_NAME: REPORT}
    assert importers.filed_reports(tmp_path / "nowhere") == {}


def test_import_is_a_command(
    disclosures: Path, make_task: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir = make_task(), tmp_path / "cases"
    command = ["cases", "import-kernelmind", str(disclosures), str(cases_dir), "--taskset", str(taskset)]

    assert main(command) == 0
    assert (
        main(["cases", "import-kernelmind", str(tmp_path / "missing"), str(cases_dir), "--taskset", str(taskset)]) == 2
    )
    (tmp_path / "empty").mkdir()
    assert main(["cases", "import-kernelmind", str(tmp_path / "empty"), str(cases_dir), "--taskset", str(taskset)]) == 2

    captured = capsys.readouterr()
    assert "1 of 4 imported as proposed cases" in captured.out
    assert "not a folder" in captured.err and "no <task>/<case>/solve.sh was found" in captured.err
    assert main(["cases", "list", str(cases_dir)]) == 0
    assert "proposed  unreviewed  no" in capsys.readouterr().out


def test_a_link_in_the_source_is_never_followed(disclosures: Path, make_task: Callable, tmp_path: Path) -> None:
    """A solve.sh that links to a private file would be copied into the cases folder as an ordinary file."""
    secret = tmp_path / "id_rsa"
    secret.write_text("a private key\n")
    (disclosures / TASK_NAME / "linked-script").mkdir()
    (disclosures / TASK_NAME / "linked-script" / "solve.sh").symlink_to(secret)
    (disclosures / TASK_NAME / "linked-folder").symlink_to(tmp_path)
    (tmp_path / "solve.sh").write_text("#!/bin/bash\n")

    done = dict(importers.import_kernelmind(disclosures, tmp_path / "cases", make_task()))

    assert done[f"{TASK_NAME}/linked-script"] == "skipped: its solve.sh is a link, and links are not followed"
    assert f"{TASK_NAME}/linked-folder" not in done
    assert not (tmp_path / "cases" / TASK_NAME / "linked-script").exists()
