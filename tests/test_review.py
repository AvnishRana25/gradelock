"""Review integrity: a review covers exactly the content it signed, and nothing else can borrow it."""

import unicodedata
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from conftest import ACCEPTED, GRADE_ONLY_A, REJECTED, SOLVE_BOTH_FILES, SOLVE_ONLY_A, TASK_NAME, scripted

from gradelock import casefile, cases, replay

CONFIRM = 2
TODAY = date(2026, 12, 25)
# Worked out by hand with hashlib alone, from the definitions in cases.py. If these change,
# every review ever signed stops being recognised, so a change here must be deliberate.
GOLDEN_FILES = {"solve.sh": "#!/bin/bash\necho alpha > /app/a.txt\n", "data/input.txt": "x\n"}
GOLDEN_TREE_DIGEST = "c3196ad700f7b87dbd952cca555ef14f182daa2058bb9dbd6e07c29da39129a2"
GOLDEN_CLAIM_DIGEST = "bb37bcc0a47e24566bc44cb34b7beacbc534107d3bf5d543d5946761d074bafa"
GOLDEN_PARTS_ORDER_DIGEST = "0aa35c28d615b5987c9755cb46b4206fdf88855fb460bfb51a6bc67cd8b7fcf6"


def write_files(folder: Path, files: dict[str, str]) -> Path:
    for relative_path, text in files.items():
        (folder / relative_path).parent.mkdir(parents=True, exist_ok=True)
        (folder / relative_path).write_text(text)
    return folder


def edit(case_file: Path, old: str, new: str) -> None:
    text = case_file.read_text()
    assert old in text
    case_file.write_text(text.replace(old, new))


@pytest.fixture
def reviewed(make_task: Callable, make_case: Callable) -> tuple[Path, Path, Path]:
    """A reviewed case with a supporting file. Returns the task set, the cases folder and the case folder."""
    taskset = make_task()
    cases_dir = make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, files={"data/input.txt": "x\n"})
    return taskset, cases_dir, cases_dir / TASK_NAME / "the-case"


def replayed(taskset: Path, cases_dir: Path) -> tuple[replay.CaseResult, list[str]]:
    run, calls = scripted({"solution": [ACCEPTED], "the-case": [REJECTED]})
    results = replay.replay_task(taskset / "tasks" / TASK_NAME, cases.load_cases(cases_dir), run, CONFIRM)
    return results[-1], calls


def test_the_tree_digest_is_the_documented_one(tmp_path: Path) -> None:
    assert cases.tree_digest(write_files(tmp_path, GOLDEN_FILES)) == GOLDEN_TREE_DIGEST


def test_the_claim_digest_is_the_documented_one() -> None:
    digest = cases.claim_digest(
        task="two-files",
        case="the-case",
        validity="invalid",
        requirement="Both files must exist.",
        justification="Only one file is written.",
        instruction_sha256="a" * 64,
        environment_sha256="b" * 64,
        files_sha256=GOLDEN_TREE_DIGEST,
    )

    assert digest == GOLDEN_CLAIM_DIGEST


def test_files_are_ordered_by_path_parts_so_every_platform_agrees(tmp_path: Path) -> None:
    """Ordered as text, "a-b/x" comes before "a/y"; ordered as Windows paths it comes after. Parts settle it."""
    assert cases.tree_digest(write_files(tmp_path, {"a-b/x": "1", "a/y": "2"})) == GOLDEN_PARTS_ORDER_DIGEST


def test_the_digest_does_not_depend_on_the_order_files_were_written(tmp_path: Path) -> None:
    forwards = write_files(tmp_path / "one", GOLDEN_FILES)
    backwards = write_files(tmp_path / "two", dict(reversed(GOLDEN_FILES.items())))

    assert cases.tree_digest(forwards) == cases.tree_digest(backwards) == GOLDEN_TREE_DIGEST


def test_a_file_name_gives_one_digest_whichever_way_its_accents_are_encoded(tmp_path: Path) -> None:
    """macOS may hand back a decomposed name for a file that Linux stores composed."""
    composed, decomposed = (unicodedata.normalize(form, "caf\u00e9.txt") for form in ("NFC", "NFD"))
    assert composed != decomposed

    one = cases.tree_digest(write_files(tmp_path / "one", {composed: "x"}))
    two = cases.tree_digest(write_files(tmp_path / "two", {decomposed: "x"}))

    assert one == two


def test_an_untouched_reviewed_case_is_trusted_and_enforced(reviewed: tuple[Path, Path, Path]) -> None:
    taskset, cases_dir, _ = reviewed
    (case,) = cases.load_cases(cases_dir)

    result, calls = replayed(taskset, cases_dir)

    assert (case.review_state, case.trusted, case.enforced(TODAY)) == (cases.CURRENT, True, True)
    assert (result.outcome, result.enforced, calls) == (replay.CORRECT_REJECT, True, ["solution", "the-case"])


@pytest.mark.parametrize(
    "change",
    [
        lambda case_dir: (case_dir / "solve.sh").write_text(SOLVE_BOTH_FILES),
        lambda case_dir: (case_dir / "data" / "input.txt").write_text("y\n"),
        lambda case_dir: (case_dir / "data" / "extra.txt").write_text("new\n"),
        lambda case_dir: (case_dir / "data" / "input.txt").unlink(),
        lambda case_dir: (case_dir / "data" / "input.txt").rename(case_dir / "data" / "renamed.txt"),
        lambda case_dir: edit(case_dir / "case.toml", 'validity = "invalid"', 'validity = "valid"'),
        lambda case_dir: edit(case_dir / "case.toml", "Both files must exist", "One file must exist"),
        lambda case_dir: edit(case_dir / "case.toml", "Written for the test suite.", "Because I say so."),
    ],
    ids=[
        "solution replaced",
        "supporting file edited",
        "supporting file added",
        "supporting file removed",
        "supporting file renamed",
        "claim flipped",
        "requirement reworded",
        "justification reworded",
    ],
)
def test_any_change_to_what_the_review_covered_voids_it(reviewed: tuple[Path, Path, Path], change: Callable) -> None:
    """The review signed the old content. Whatever is on disk now, nobody has reviewed it."""
    taskset, cases_dir, case_dir = reviewed

    change(case_dir)
    (case,) = cases.load_cases(cases_dir)
    result, calls = replayed(taskset, cases_dir)

    assert (case.review_state, case.trusted, case.enforced(TODAY)) == (cases.CHANGED, False, False)
    assert (result.outcome, result.status, result.enforced) == (replay.STALE, replay.UNDETERMINED, False)
    assert "changed after the review" in result.reason
    assert "the-case" not in calls  # a case nobody has reviewed in this form is not run as if someone had


@pytest.mark.parametrize(
    "change",
    [
        lambda case_dir: edit(case_dir / "case.toml", 'reviewed_by = "the test suite"', 'reviewed_by = "A. Reviewer"'),
        lambda case_dir: edit(case_dir / "case.toml", 'reviewed_at = "2026-12-25"', 'reviewed_at = "2027-01-02"'),
        lambda case_dir: edit(case_dir / "case.toml", "[review]", '[review]\nnotes = "checked again"'),
        lambda case_dir: edit(case_dir / "case.toml", "[task]", 'known_defect = "https://example.test/1"\n\n[task]'),
    ],
    ids=["reviewer renamed", "review date changed", "note added", "known defect recorded"],
)
def test_a_change_to_the_review_record_itself_does_not_void_the_review(
    reviewed: tuple[Path, Path, Path], change: Callable
) -> None:
    """The digest covers what was reviewed, not the record of the review, so there is no circular hashing."""
    _, cases_dir, case_dir = reviewed

    change(case_dir)

    assert cases.load_cases(cases_dir)[0].review_state == cases.CURRENT


def test_a_changed_grader_does_not_void_a_review(reviewed: tuple[Path, Path, Path]) -> None:
    """The grader is the thing under test. A case that went stale whenever it changed could never test it."""
    taskset, cases_dir, _ = reviewed

    (taskset / "tasks" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_ONLY_A)
    result, calls = replayed(taskset, cases_dir)

    assert (result.outcome, result.enforced) == (replay.CORRECT_REJECT, True)
    assert "the-case" in calls


@pytest.mark.parametrize(
    ("file", "word"), [("instruction.md", "instruction"), ("environment/Dockerfile", "environment")]
)
def test_a_changed_instruction_or_environment_makes_the_case_stale(
    reviewed: tuple[Path, Path, Path], file: str, word: str
) -> None:
    taskset, cases_dir, _ = reviewed

    (taskset / "tasks" / TASK_NAME / file).write_text("something else\n")
    result, calls = replayed(taskset, cases_dir)

    assert (result.outcome, result.enforced) == (replay.STALE, False)
    assert word in result.reason and calls == []


def test_a_review_recorded_under_the_old_schema_is_not_trusted(make_task: Callable, make_case: Callable) -> None:
    """Schema 1 signed nothing, so its "reviewed" cannot be told from a solution swapped in later."""
    taskset = make_task()
    cases_dir = make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, schema_version=1)
    (case,) = cases.load_cases(cases_dir)

    result, calls = replayed(taskset, cases_dir)

    assert (case.review_state, case.trusted, case.enforced(TODAY)) == (cases.LEGACY, False, False)
    assert (result.outcome, result.enforced, calls) == (replay.STALE, False, [])
    assert "schema 1" in result.reason and "gradelock cases review" in result.reason


def test_a_proposed_case_under_the_old_schema_still_runs_unenforced(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    cases_dir = make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, schema_version=1, status="proposed")

    result, _ = replayed(taskset, cases_dir)

    assert (result.outcome, result.enforced, result.review["state"]) == (replay.CORRECT_REJECT, False, cases.UNREVIEWED)


def test_reviewing_an_old_schema_case_again_brings_it_up_to_date(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    cases_dir = make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, schema_version=1)

    case = casefile.review_case(cases_dir / TASK_NAME / "the-case", TODAY, reviewer="A. Reviewer")

    assert (case.schema_version, case.review_state, case.reviewed_by) == (2, cases.CURRENT, "A. Reviewer")


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('content_sha256 = "', 'content_sha1 = "', "review.content_sha256"),
        ('reviewed_by = "the test suite"', 'reviewed_by = ""', "review.reviewed_by"),
        ('reviewed_by = "the test suite"', "", "review.reviewed_by"),
        ('reviewed_at = "2026-12-25"', 'reviewed_at = "Christmas"', "review.reviewed_at"),
    ],
    ids=["no digest", "empty reviewer", "no reviewer", "not a date"],
)
def test_a_case_that_claims_a_review_it_cannot_back_is_refused(
    reviewed: tuple[Path, Path, Path], old: str, new: str, message: str
) -> None:
    _, cases_dir, case_dir = reviewed

    edit(case_dir / "case.toml", old, new)

    with pytest.raises(cases.CaseError, match=message):
        cases.load_cases(cases_dir)


def test_a_case_folder_with_no_case_file_is_an_error_not_a_skipped_case(reviewed: tuple[Path, Path, Path]) -> None:
    """Deleting case.toml used to make a case vanish from the run without a word."""
    _, cases_dir, case_dir = reviewed

    (case_dir / "case.toml").unlink()

    with pytest.raises(cases.CaseError, match="case.toml is missing"):
        cases.load_cases(cases_dir)


def test_a_synthetic_case_is_enforced_and_names_no_reviewer(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    cases_dir = make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, status="synthetic", reviewed_by="")
    (case,) = cases.load_cases(cases_dir)

    result, _ = replayed(taskset, cases_dir)

    assert (case.review_status, case.trusted, case.reviewed_by) == (cases.SYNTHETIC, True, "")
    assert (result.enforced, result.review["status"]) == (True, cases.SYNTHETIC)


def test_every_result_says_who_reviewed_the_case_and_what_that_is_worth(reviewed: tuple[Path, Path, Path]) -> None:
    taskset, cases_dir, _ = reviewed
    (case,) = cases.load_cases(cases_dir)

    result, _ = replayed(taskset, cases_dir)

    assert result.review == {
        "state": cases.CURRENT,
        "status": cases.REVIEWED,
        "reviewed_by": "the test suite",
        "reviewed_at": "2026-12-25",
        "notes": "",
        "reviewed_sha256": case.content_sha256,
        "content_sha256": case.content_sha256,
        "schema_version": 2,
    }
