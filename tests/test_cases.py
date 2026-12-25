"""Tests for case files: a solution plus a reviewed claim about it."""

from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import SOLVE_ONLY_A, TASK_NAME

from gradelock import cases


def test_load_cases_reads_the_claim_and_the_review_status(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, known_defect="https://example.com/issue/1")

    (case,) = cases.load_cases(cases_dir)

    assert case.id == f"{TASK_NAME}/only-a"
    assert case.task == TASK_NAME
    assert case.validity == cases.INVALID
    assert case.review_status == cases.REVIEWED
    assert case.known_defect == "https://example.com/issue/1"
    assert case.instruction_sha256 == cases.file_digest(taskset / "tasks" / TASK_NAME / "instruction.md")
    assert case.environment_sha256 == cases.tree_digest(taskset / "tasks" / TASK_NAME / "environment")


def test_load_cases_returns_cases_in_a_stable_order(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    make_case("zeta", "invalid", SOLVE_ONLY_A, taskset)
    cases_dir = make_case("alpha", "valid", SOLVE_ONLY_A, taskset)

    assert [case.id for case in cases.load_cases(cases_dir)] == [f"{TASK_NAME}/alpha", f"{TASK_NAME}/zeta"]


def test_load_cases_returns_nothing_for_an_empty_folder(tmp_path: Path) -> None:
    assert cases.load_cases(tmp_path) == ()


def test_a_case_without_a_solve_script_is_refused(make_task: Callable, make_case: Callable) -> None:
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, make_task())
    (cases_dir / TASK_NAME / "only-a" / "solve.sh").unlink()

    with pytest.raises(cases.CaseError, match="solve.sh"):
        cases.load_cases(cases_dir)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('validity = "invalid"', 'validity = "probably wrong"', "validity"),
        ("schema_version = 2", "schema_version = 99", "schema_version"),
        ('status = "reviewed"', 'status = "approved"', "review.status"),
        ('justification = "Written for the test suite."', 'justification = ""', "justification"),
        ('requirement = "Both files must exist with the right content."', "", "requirement"),
        ("instruction_sha256", "instruction_md5", "task.instruction_sha256"),
    ],
)
def test_a_case_this_version_cannot_trust_is_refused(
    make_task: Callable, make_case: Callable, old: str, new: str, message: str
) -> None:
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, make_task())
    case_file = cases_dir / TASK_NAME / "only-a" / "case.toml"
    assert old in case_file.read_text()
    case_file.write_text(case_file.read_text().replace(old, new))

    with pytest.raises(cases.CaseError, match=message):
        cases.load_cases(cases_dir)


def test_a_case_file_that_is_not_toml_is_refused(make_task: Callable, make_case: Callable) -> None:
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, make_task())
    (cases_dir / TASK_NAME / "only-a" / "case.toml").write_text("not = [toml")

    with pytest.raises(cases.CaseError, match="cannot be read"):
        cases.load_cases(cases_dir)


def test_tree_digest_changes_with_content_and_with_file_names(tmp_path: Path) -> None:
    (tmp_path / "Dockerfile").write_text("FROM debian\n")
    before = cases.tree_digest(tmp_path)

    assert cases.tree_digest(tmp_path) == before
    (tmp_path / "Dockerfile").write_text("FROM ubuntu\n")
    changed_content = cases.tree_digest(tmp_path)
    (tmp_path / "Dockerfile").rename(tmp_path / "Containerfile")

    assert len({before, changed_content, cases.tree_digest(tmp_path)}) == 3


@pytest.mark.parametrize("name", ["reference", "-rf", "has space", ".hidden", "a;b"])
def test_a_case_folder_name_that_is_not_plain_is_refused(make_task: Callable, make_case: Callable, name: str) -> None:
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, make_task())
    (cases_dir / TASK_NAME / "only-a").rename(cases_dir / TASK_NAME / name)

    with pytest.raises(cases.CaseError, match="cannot be used"):
        cases.load_cases(cases_dir)


def test_a_case_that_contains_a_link_is_refused(make_task: Callable, make_case: Callable, tmp_path: Path) -> None:
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, make_task())
    (cases_dir / TASK_NAME / "only-a" / "leak").symlink_to(tmp_path / "anything")

    with pytest.raises(cases.CaseError, match="links"):
        cases.load_cases(cases_dir)


def test_a_reviewed_case_must_name_its_reviewer(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()

    with pytest.raises(cases.CaseError, match="review.reviewed_by"):
        cases.load_cases(make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, reviewed_by=""))
    (proposed,) = cases.load_cases(
        make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, status="proposed", reviewed_by="")
    )
    assert proposed.review_status == "proposed"


def test_a_blank_known_defect_does_not_excuse_a_wrong_verdict(make_task: Callable, make_case: Callable) -> None:
    (case,) = cases.load_cases(make_case("only-a", "invalid", SOLVE_ONLY_A, make_task(), known_defect="   "))

    assert case.known_defect == ""


def test_tree_digest_never_follows_a_link(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("one")
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "link").symlink_to(outside)
    before = cases.tree_digest(folder)

    outside.write_text("two")

    assert cases.tree_digest(folder) == before


def test_a_case_folder_that_is_a_link_is_refused(make_task: Callable, make_case: Callable, tmp_path: Path) -> None:
    """Seen in review: a command that rewrites a case would have written through the link, outside the cases."""
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, make_task())
    elsewhere = tmp_path / "elsewhere"
    (cases_dir / TASK_NAME / "only-a").rename(elsewhere)
    (cases_dir / TASK_NAME / "only-a").symlink_to(elsewhere, target_is_directory=True)

    with pytest.raises(cases.CaseError, match="is a link"):
        cases.load_cases(cases_dir)


def test_a_case_cannot_name_tests_without_limit() -> None:
    """Every name is looked up in every test report. Without a limit, a case file in a pull request could
    keep a check busy for as long as it liked."""
    names = [f"checks.py::test_{number}" for number in range(cases.MAX_NAMED_TESTS + 1)]

    with pytest.raises(cases.CaseError, match="names more than 500 tests"):
        cases.parse_expectation({"required_fail": names[:1], "required_fail_any": [names[1:]]}, "invalid", "x")

    assert len(cases.parse_expectation({"required_fail": names[:-1]}, "invalid", "x").names()) == cases.MAX_NAMED_TESTS
