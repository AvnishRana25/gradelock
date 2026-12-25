"""Tests for writing case files: starting one, recording a review, recording that a known defect is fixed."""

from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from conftest import SOLVE_ONLY_A, TASK_NAME

from gradelock import casefile, cases

TODAY = date(2026, 12, 25)
MARKER = "keep this line: it marks the file as not for training"
DEFECT = "https://example.test/issues/1"


@pytest.fixture
def new_case(make_task: Callable, tmp_path: Path) -> Callable[..., Path]:
    """Start a proposed case with `gradelock cases new`'s function; returns the case folder."""

    def _new(name: str = "the-case", **options: str) -> Path:
        task_dir = make_task() / "tasks" / TASK_NAME
        solve = tmp_path / "draft.sh"
        solve.write_text(SOLVE_ONLY_A)
        case_dir = tmp_path / "cases" / TASK_NAME / name
        casefile.new_case(
            case_dir, task_dir, "invalid", 'Both files, "a" and "b".', "Only a is written.", solve, **options
        )
        return case_dir

    return _new


def test_a_new_case_is_proposed_and_loads(new_case: Callable) -> None:
    case = cases.load_case(new_case(comment=MARKER))

    assert (case.review_status, case.review_state, case.enforced(TODAY)) == (cases.PROPOSED, cases.UNREVIEWED, False)
    assert case.requirement == 'Both files, "a" and "b".'  # quotes survive being written as TOML
    assert (case.path / "solve.sh").read_text() == SOLVE_ONLY_A
    assert (case.path / "case.toml").read_text().splitlines()[0] == f"# {MARKER}"


@pytest.mark.parametrize("name", ["reference", "has space", "../escape", ".hidden"])
def test_a_new_case_needs_a_plain_name(new_case: Callable, name: str) -> None:
    with pytest.raises(cases.CaseError, match="plain"):
        new_case(name)


def test_a_new_case_never_overwrites_an_existing_one(new_case: Callable) -> None:
    case_dir = new_case()
    (case_dir / "solve.sh").write_text("# my work\n")

    with pytest.raises(cases.CaseError, match="already exists"):
        new_case()

    assert (case_dir / "solve.sh").read_text() == "# my work\n"


def test_a_new_case_that_cannot_be_written_leaves_nothing_behind(make_task: Callable, tmp_path: Path) -> None:
    task_dir = make_task() / "tasks" / TASK_NAME
    case_dir = tmp_path / "cases" / TASK_NAME / "the-case"

    with pytest.raises(cases.CaseError, match="solution script"):
        casefile.new_case(case_dir, task_dir, "invalid", "r", "j", tmp_path / "no-such-file.sh")

    assert not case_dir.exists()


def test_a_review_signs_the_case_as_it_is_and_keeps_everything_else_in_the_file(new_case: Callable) -> None:
    case_dir = new_case(comment=MARKER)
    case_file = case_dir / "case.toml"
    case_file.write_text(case_file.read_text() + 'proposed_by = "a drafting tool"\n')
    before = cases.load_case(case_dir)

    after = casefile.review_case(case_dir, TODAY, reviewer=" A. Reviewer ", notes="read the instruction twice")

    text = case_file.read_text()
    assert (after.review_status, after.review_state, after.enforced(TODAY)) == (cases.REVIEWED, cases.CURRENT, True)
    assert (after.reviewed_by, after.reviewed_at, after.review_notes) == (
        "A. Reviewer",
        "2026-12-25",
        "read the instruction twice",
    )
    assert after.reviewed_sha256 == before.content_sha256 == after.content_sha256
    assert text.splitlines()[0] == f"# {MARKER}"  # the first-line marker must survive every rewrite
    assert 'proposed_by = "a drafting tool"' in text


def test_a_review_needs_the_name_of_a_person(new_case: Callable) -> None:
    case_dir = new_case()

    with pytest.raises(cases.CaseError, match="name of the person"):
        casefile.review_case(case_dir, TODAY, reviewer="  ")

    assert cases.load_case(case_dir).review_status == cases.PROPOSED


def test_a_synthetic_review_records_no_reviewer(new_case: Callable) -> None:
    case = casefile.review_case(new_case(), TODAY, synthetic=True)

    assert (case.review_status, case.reviewed_by, case.trusted) == (cases.SYNTHETIC, "", True)


def test_reviewing_again_after_an_edit_makes_the_review_current_again(new_case: Callable) -> None:
    case_dir = new_case()
    casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer")
    (case_dir / "solve.sh").write_text("#!/bin/bash\ntrue\n")
    assert cases.load_case(case_dir).review_state == cases.CHANGED

    again = casefile.review_case(case_dir, date(2027, 1, 2), reviewer="B. Reviewer")

    assert (again.review_state, again.reviewed_by, again.reviewed_at) == (cases.CURRENT, "B. Reviewer", "2027-01-02")
    assert (case_dir / "case.toml").read_text().count("[review]") == 1


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('[review]\nstatus = "proposed"\n', 'review = { status = "proposed" }\n'),
        ('[review]\nstatus = "proposed"\n', 'review.status = "proposed"\n'),
    ],
    ids=["inline table", "dotted key"],
)
def test_a_case_file_that_cannot_be_edited_safely_is_left_exactly_as_it_was(
    new_case: Callable, old: str, new: str
) -> None:
    case_dir = new_case()
    case_file = case_dir / "case.toml"
    assert old in case_file.read_text()
    # The review table is moved up, before [task], written in a way the editor does not handle.
    case_file.write_text(case_file.read_text().replace(old, "").replace("[task]", f"{new}\n[task]"))
    original = case_file.read_text()
    assert cases.load_case(case_dir).review_status == cases.PROPOSED

    with pytest.raises(cases.CaseError, match="could not be updated"):
        casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer")

    assert case_file.read_text() == original


def test_resolving_a_known_defect_makes_the_case_enforced_without_undoing_its_review(new_case: Callable) -> None:
    case_dir = new_case()
    case_file = case_dir / "case.toml"
    case_file.write_text(case_file.read_text().replace("[task]", f'known_defect = "{DEFECT}"\n\n[task]'))
    reviewed = casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer")
    assert (reviewed.exemption(TODAY), reviewed.enforced(TODAY)) == (DEFECT, False)

    resolved = casefile.resolve_case(case_dir, TODAY, " A. Maintainer ", revision="abc123", reason=" seen fixed ")

    assert (resolved.resolved_by, resolved.resolved_at, resolved.resolved_revision, resolved.resolved_kind) == (
        "A. Maintainer",
        "2026-12-25",
        "abc123",
        "manual",
    )
    assert 'reason = "seen fixed"' in case_file.read_text()
    assert (resolved.exemption(TODAY), resolved.enforced(TODAY), resolved.review_state) == ("", True, cases.CURRENT)
    assert resolved.known_defect == DEFECT  # the link stays, as the history of the case


def test_only_a_case_with_an_open_known_defect_can_be_resolved(new_case: Callable) -> None:
    case_dir = new_case()
    with pytest.raises(cases.CaseError, match="no known_defect"):
        casefile.resolve_case(case_dir, TODAY, "A. Maintainer", reason="seen fixed")

    case_file = case_dir / "case.toml"
    case_file.write_text(case_file.read_text().replace("[task]", f'known_defect = "{DEFECT}"\n\n[task]'))
    with pytest.raises(cases.CaseError, match="name of the person"):
        casefile.resolve_case(case_dir, TODAY, " ", reason="seen fixed")
    with pytest.raises(cases.CaseError, match="needs a reason"):  # a fix nobody saw run must at least be explained
        casefile.resolve_case(case_dir, TODAY, "A. Maintainer")
    casefile.resolve_case(case_dir, TODAY, "A. Maintainer", reason="seen fixed")

    with pytest.raises(cases.CaseError, match="already resolved by A. Maintainer"):
        casefile.resolve_case(case_dir, TODAY, "Someone Else", reason="seen fixed")


def test_a_resolution_written_by_0_1_0_still_loads_and_does_not_say_what_it_rested_on(new_case: Callable) -> None:
    case_dir = new_case()
    case_file = case_dir / "case.toml"
    defect = f'known_defect = "{DEFECT}"\n\n[task]'
    resolved = '\n[resolution]\nresolved_by = "A. Maintainer"\nresolved_at = "2026-12-25"\n'
    case_file.write_text(case_file.read_text().replace("[task]", defect) + resolved)

    case = cases.load_case(case_dir)

    assert (case.resolved_by, case.resolved_kind, case.exemption(TODAY)) == ("A. Maintainer", "", "")


def test_a_known_defect_can_carry_an_expiry_day_after_which_it_excuses_nothing(new_case: Callable) -> None:
    case_dir = new_case()
    case_file = case_dir / "case.toml"
    record = f'[known_defect]\nurl = "{DEFECT}"\nexpires = 2027-01-31\nreason = "fix is in review upstream"\n'
    case_file.write_text(case_file.read_text() + "\n" + record)
    case = casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer")

    assert (case.known_defect, case.known_defect_expires) == (DEFECT, "2027-01-31")
    assert (case.exemption(date(2027, 1, 31)), case.enforced(date(2027, 1, 31))) == (DEFECT, False)
    assert (case.exemption(date(2027, 2, 1)), case.enforced(date(2027, 2, 1))) == ("", True)


@pytest.mark.parametrize(
    ("record", "message"),
    [
        ("known_defect = 7\n", "known_defect must be text or a table"),
        ('[known_defect]\nexpires = "2027-01-31"\n', "known_defect.url"),
        ('[known_defect]\nurl = "https://example.test/1"\nexpires = "soon"\n', "known_defect.expires"),
        ('[resolution]\nresolved_at = "2026-12-25"\n', "resolution.resolved_by"),
    ],
)
def test_a_malformed_known_defect_record_is_refused(new_case: Callable, record: str, message: str) -> None:
    case_dir = new_case()
    case_file = case_dir / "case.toml"
    table = record.startswith("[")
    text = case_file.read_text()
    case_file.write_text(text + "\n" + record if table else text.replace("[task]", f"{record}\n[task]"))

    with pytest.raises(cases.CaseError, match=message):
        cases.load_case(case_dir)


def test_a_review_keeps_the_comments_and_the_keys_it_does_not_manage(new_case: Callable) -> None:
    """The whole [review] table used to be written afresh, and these four lines went with it."""
    case_dir = new_case()
    case_file = case_dir / "case.toml"
    case_file.write_text(
        case_file.read_text()
        + "# drafted from the upstream report\n"
        + "draft_round = 3\n"
        + 'checked = ["instruction", "solution"]\n'
        + 'proposed_by = "a drafting tool"  # not a person\n'
        + "\n# what follows is not about the review\n[notes]\nkept = true\n"
    )

    after = casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer")

    text = case_file.read_text()
    for line in (
        "# drafted from the upstream report",
        "draft_round = 3",
        'checked = ["instruction", "solution"]',
        'proposed_by = "a drafting tool"  # not a person',
        "# what follows is not about the review",
        "[notes]\nkept = true",
    ):
        assert line in text
    assert (after.review_state, after.reviewed_by) == (cases.CURRENT, "A. Reviewer")
    assert text.count("status = ") == 1


def test_a_comment_beside_a_value_the_review_replaces_is_kept_on_its_own_line(new_case: Callable) -> None:
    case_dir = new_case()
    case_file = case_dir / "case.toml"
    case_file.write_text(case_file.read_text().replace('status = "proposed"', 'status = "proposed"  # waiting for Sam'))

    casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer")

    assert "# waiting for Sam" in case_file.read_text() and 'status = "reviewed"' in case_file.read_text()


def test_a_review_table_the_review_cannot_edit_safely_is_refused_and_left_alone(new_case: Callable) -> None:
    case_dir = new_case()
    case_file = case_dir / "case.toml"
    case_file.write_text(case_file.read_text() + 'notes = """\nseveral\nlines\n"""\n')
    before = case_file.read_text()

    with pytest.raises(cases.CaseError, match="edit"):
        casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer")

    assert case_file.read_text() == before


def test_an_old_case_file_with_a_comment_on_its_version_line_is_upgraded_by_a_review(new_case: Callable) -> None:
    """The line was not recognised, the review was announced, and the case stayed untrusted."""
    case_dir = new_case()
    case_file = case_dir / "case.toml"
    case_file.write_text(case_file.read_text().replace("schema_version = 2", "schema_version = 1  # the old layout"))

    after = casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer")

    assert (after.schema_version, after.review_state) == (2, cases.CURRENT)
    assert "schema_version = 2  # the old layout" in case_file.read_text()


def test_a_review_against_the_task_as_it_is_now_brings_back_a_case_the_task_left_behind(
    new_case: Callable, tmp_path: Path
) -> None:
    """The instruction changed, so the case is stale. Reviewing it against the task as it is now is the way back."""
    case_dir = new_case()
    task_dir = tmp_path / "taskset" / "tasks" / TASK_NAME
    before = casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer")
    (task_dir / "instruction.md").write_text("Write both files, and a third.\n")
    (task_dir / "environment" / "Dockerfile").write_text("FROM scratch\n")

    unchanged = casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer")
    again = casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer", task_dir=task_dir)

    assert unchanged.instruction_sha256 == before.instruction_sha256  # without the task, the review signs the old one
    assert again.review_state == cases.CURRENT
    assert (again.instruction_sha256, again.environment_sha256) == (
        cases.file_digest(task_dir / "instruction.md"),
        cases.tree_digest(task_dir / "environment"),
    )
    assert again.content_sha256 != before.content_sha256


def test_a_review_against_the_task_that_cannot_be_recorded_changes_nothing(new_case: Callable, tmp_path: Path) -> None:
    case_dir = new_case()
    task_dir = tmp_path / "taskset" / "tasks" / TASK_NAME
    case_file = case_dir / "case.toml"
    case_file.write_text(
        case_file.read_text().replace('[review]\nstatus = "proposed"\n', 'review.status = "proposed"\n')
    )
    as_found = case_file.read_text()
    (task_dir / "instruction.md").write_text("Write both files, and a third.\n")

    with pytest.raises(cases.CaseError):
        casefile.review_case(case_dir, TODAY, reviewer="A. Reviewer", task_dir=task_dir)

    assert case_file.read_text() == as_found
