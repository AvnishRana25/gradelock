"""Tests for what a run must have protected before it may pass: coverage counts, requirements, the baseline."""

import json
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from conftest import ACCEPTED, BROKEN, REJECTED, SOLVE_BOTH_FILES, SOLVE_ONLY_A, TASK_NAME, scripted

from gradelock import casefile, cases, harbor, policy, replay

CONFIRM = 2
TODAY = date(2026, 12, 25)
DEFECT = "https://example.test/issues/1"
# name: (claim, what the grader does, options for the case file)
Spec = tuple[str, harbor.Observation, dict[str, object]]


@pytest.fixture
def judged(make_task: Callable, make_case: Callable) -> Callable[..., tuple]:
    """Write the given cases, replay them with scripted results, and return (cases, results)."""

    def _judged(specs: dict[str, Spec], enforce_all: bool = False) -> tuple[tuple[cases.Case, ...], tuple]:
        taskset = make_task()
        for name, (claim, _, options) in specs.items():
            solve = SOLVE_BOTH_FILES if claim == "valid" else SOLVE_ONLY_A
            cases_dir = make_case(name, claim, solve, taskset, **options)
        loaded = cases.load_cases(cases_dir)
        run, _ = scripted({"solution": [ACCEPTED], **{name: [seen] for name, (_, seen, _) in specs.items()}})
        results = replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM, enforce_all, today=TODAY)
        return loaded, results

    return _judged


def unmet(rules: policy.Policy, loaded: tuple, results: tuple, selected: tuple | None = None) -> tuple[str, ...]:
    return policy.problems(rules, loaded, loaded if selected is None else selected, results, TODAY)


def test_coverage_counts_what_was_found_run_and_enforced(judged: Callable) -> None:
    loaded, results = judged(
        {
            "good": ("valid", ACCEPTED, {}),
            "wrong": ("invalid", REJECTED, {}),
            "made-up": ("invalid", REJECTED, {"status": "synthetic", "reviewed_by": ""}),
            "draft": ("invalid", REJECTED, {"status": "proposed"}),
            "old": ("invalid", REJECTED, {"status": "retired"}),
            "excused": ("invalid", ACCEPTED, {"known_defect": DEFECT}),
            "legacy": ("invalid", REJECTED, {"schema_version": 1}),
            "broken": ("invalid", BROKEN, {}),
        }
    )

    assert policy.coverage(loaded, loaded, results, TODAY) == {
        "discovered": 8,
        "selected": 8,
        "retired": 1,
        "proposed": 1,
        "reviewed": 4,  # good, wrong, excused, broken: the legacy case's review is not current
        "synthetic": 1,
        "known_defects": 1,
        "stale": 1,
        "skipped": 0,
        "inconclusive": 1,
        "enforced": 4,  # good, wrong, made-up, broken: a case that ran, is trusted and has no exemption
        "protected": 3,  # of those, the ones the grader got right
        "requirement_verified": 0,  # of those, the ones shown by tests the case names: none of these names any
        "fresh_runs": 9,  # the reference once, six cases once each, and the broken one three times
        "recorded_runs": 0,
        "infrastructure_failures": 3,
        "independent_confirmations": 6,  # every verdict reached: the reference's and five cases'
        "unconfirmed_findings": 0,
    }


@pytest.mark.parametrize(
    "options",
    [
        {"status": "proposed"},
        {"status": "retired"},
        {"known_defect": DEFECT},
        {"schema_version": 1},
    ],
    ids=["proposed", "retired", "known defect", "legacy review"],
)
def test_a_run_that_enforces_nothing_does_not_pass_under_ci(judged: Callable, options: dict) -> None:
    """Without --ci each of these exits 0, having protected nothing."""
    claim_seen = ACCEPTED if "known_defect" in options else REJECTED
    loaded, results = judged({"only": ("invalid", claim_seen, options)})

    found = unmet(policy.Policy(ci=True), loaded, results)

    assert policy.coverage(loaded, loaded, results, TODAY)["enforced"] == 0
    assert len(found) == 1 and "0 enforced cases ran" in found[0]
    assert unmet(policy.Policy(), loaded, results) == ()


def test_enforce_all_does_not_make_an_unreviewed_case_count(judged: Callable) -> None:
    """--enforce-all changes how verdicts are judged. It must not be a way to satisfy --ci with unreviewed cases."""
    loaded, results = judged({"draft": ("invalid", REJECTED, {"status": "proposed"})}, enforce_all=True)

    assert results[-1].status == replay.PASS and not results[-1].enforced
    assert "0 enforced cases ran" in unmet(policy.Policy(ci=True), loaded, results)[0]


def test_one_enforced_case_satisfies_ci(judged: Callable) -> None:
    loaded, results = judged({"wrong": ("invalid", REJECTED, {})})

    assert unmet(policy.Policy(ci=True), loaded, results) == ()
    assert policy.exit_code(results, ()) == replay.EXIT_OK


def test_minimum_counts_are_checked(judged: Callable) -> None:
    loaded, results = judged(
        {
            "wrong": ("invalid", REJECTED, {}),
            "made-up": ("invalid", REJECTED, {"status": "synthetic", "reviewed_by": ""}),
        }
    )

    assert unmet(policy.Policy(min_enforced=2, min_reviewed=1), loaded, results) == ()
    enforced, reviewed = unmet(policy.Policy(min_enforced=3, min_reviewed=2), loaded, results)
    assert "2 enforced cases ran, and at least 3 are required" in enforced
    assert "1 cases carry a current review by a person, and at least 2 are required" in reviewed


def test_require_reviewed_names_every_case_a_person_has_not_reviewed(judged: Callable) -> None:
    loaded, results = judged(
        {
            "wrong": ("invalid", REJECTED, {}),
            "made-up": ("invalid", REJECTED, {"status": "synthetic", "reviewed_by": ""}),
            "draft": ("invalid", REJECTED, {"status": "proposed"}),
            "old": ("invalid", REJECTED, {"status": "retired"}),
        }
    )

    (found,) = unmet(policy.Policy(require_reviewed=True), loaded, results)

    assert found == f"not covered by a current review by a person: {TASK_NAME}/draft, {TASK_NAME}/made-up"


def test_a_required_task_must_have_an_enforced_case(judged: Callable) -> None:
    loaded, results = judged({"wrong": ("invalid", REJECTED, {})})

    assert unmet(policy.Policy(require_tasks=(TASK_NAME,)), loaded, results) == ()
    assert unmet(policy.Policy(require_tasks=("other-task",)), loaded, results) == (
        "task other-task has no enforced case",
    )


def test_both_claims_can_be_required_for_every_task(judged: Callable) -> None:
    """Invalid cases alone never notice a grader that rejects everything; valid cases alone never notice a lax one."""
    only_invalid = judged({"wrong": ("invalid", REJECTED, {})})
    both = judged({"wrong": ("invalid", REJECTED, {}), "good": ("valid", ACCEPTED, {})})
    draft_valid = judged({"wrong": ("invalid", REJECTED, {}), "good": ("valid", ACCEPTED, {"status": "proposed"})})
    rules = policy.Policy(require_both_claims=True)

    assert unmet(rules, *only_invalid) == (f"task {TASK_NAME} has no enforced valid case",)
    assert unmet(rules, *both) == ()
    assert unmet(rules, *draft_valid) == (f"task {TASK_NAME} has no enforced valid case",)


def test_a_known_defect_seen_fixed_must_be_resolved_before_ci_passes(judged: Callable) -> None:
    """Left unresolved, the exemption would excuse the same defect if it came back."""
    loaded, results = judged(
        {"wrong": ("invalid", REJECTED, {}), "excused": ("invalid", REJECTED, {"known_defect": DEFECT})}
    )

    (found,) = unmet(policy.Policy(ci=True), loaded, results)

    assert results[-2].status == replay.FIXED
    assert "gradelock cases resolve" in found and f"{TASK_NAME}/excused" in found
    assert unmet(policy.Policy(), loaded, results) == ()


def test_an_unmet_requirement_turns_a_pass_into_exit_2_and_never_hides_a_failure(judged: Callable) -> None:
    _, passing = judged({"wrong": ("invalid", REJECTED, {})})
    _, failing = judged({"wrong": ("invalid", ACCEPTED, {})})

    assert policy.exit_code(passing, ()) == replay.EXIT_OK
    assert policy.exit_code(passing, ("something is missing",)) == replay.EXIT_UNDETERMINED
    assert policy.exit_code(failing, ("something is missing",)) == replay.EXIT_REGRESSION


@pytest.fixture
def locked(judged: Callable, tmp_path: Path) -> tuple[tuple, tuple, Path]:
    """Two enforced cases and the baseline that lists them."""
    loaded, results = judged({"wrong": ("invalid", REJECTED, {}), "good": ("valid", ACCEPTED, {})})
    lock = tmp_path / "gradelock.lock.json"
    policy.write_lock(lock, loaded, TODAY)
    return loaded, results, lock


def reload(loaded: tuple) -> tuple[cases.Case, ...]:
    return cases.load_cases(loaded[0].path.parent.parent)


def test_cases_that_match_the_baseline_meet_it(locked: tuple) -> None:
    loaded, results, lock = locked

    assert unmet(policy.Policy(baseline=policy.read_lock(lock)), loaded, results) == ()
    assert json.loads(lock.read_text())["cases"][f"{TASK_NAME}/good"] == {
        "validity": "valid",
        "status": "reviewed",
        "review": "current",
        "content_sha256": loaded[0].content_sha256,
        "known_defect": False,
        "enforced": True,
        "context_sha256": None,  # these cases record no run settings
        "excused_until": None,  # and no known defect excuses them
    }


def record_settings(case: cases.Case, memory_mb: str) -> None:
    case_file = case.path / "case.toml"
    text = case_file.read_text().split("\n[context]")[0]
    case_file.write_text(f'{text}\n[context]\nenvironment_memory_mb = "{memory_mb}"\n')


def test_run_settings_rewritten_since_the_baseline_are_noticed(locked: tuple, tmp_path: Path) -> None:
    """A case's [context] is not signed by its review. A change that alters the task and the context
    together would otherwise acknowledge itself."""
    loaded, results, _ = locked
    record_settings(loaded[0], "256")
    lock = tmp_path / "with-context.lock.json"
    policy.write_lock(lock, reload(loaded), TODAY)
    assert unmet(policy.Policy(baseline=policy.read_lock(lock)), reload(loaded), results) == ()

    record_settings(loaded[0], "64")

    (problem,) = unmet(policy.Policy(baseline=policy.read_lock(lock)), reload(loaded), results)
    assert problem.startswith("run settings on record (its [context]) changed since the baseline:")
    assert loaded[0].id in problem and reload(loaded)[0].review_state == cases.CURRENT
    assert policy.lock_drift(lock, reload(loaded), TODAY) == (loaded[0].id,)


def test_a_baseline_written_before_0_2_0_holds_no_run_settings_and_is_not_called_changed(locked: tuple) -> None:
    """Not recorded then is not the same as different now: the base branch's lock may still be an old one."""
    loaded, results, lock = locked
    old = json.loads(lock.read_text())
    for entry in old["cases"].values():
        del entry["context_sha256"]
    lock.write_text(json.dumps(old))
    record_settings(loaded[0], "256")

    assert unmet(policy.Policy(baseline=policy.read_lock(lock)), reload(loaded), results) == ()


@pytest.mark.parametrize(
    ("now", "noticed"),
    [('expires = "2027-06-30"\n', True), ("", True), ('expires = "2026-12-31"\n', False)],
    ids=["a later last day", "no last day at all", "an earlier last day"],
)
def test_an_excuse_made_to_last_longer_than_the_baseline_allowed_is_noticed(
    locked: tuple, tmp_path: Path, now: str, noticed: bool
) -> None:
    """Seen in review: a known defect's last day could be moved on, the wrong verdict stayed excused, and the
    lock file did not change by a byte."""
    loaded, results, _ = locked
    case_file = loaded[0].path / "case.toml"
    excused = f'[known_defect]\nurl = "{DEFECT}"\nexpires = "2027-01-10"\n\n[task]'
    case_file.write_text(case_file.read_text().replace("[task]", excused))
    lock = tmp_path / "excused.lock.json"
    policy.write_lock(lock, reload(loaded), TODAY)
    assert unmet(policy.Policy(baseline=policy.read_lock(lock)), reload(loaded), results) == ()

    case_file.write_text(case_file.read_text().replace('expires = "2027-01-10"\n', now))

    found = unmet(policy.Policy(baseline=policy.read_lock(lock)), reload(loaded), results)
    assert [problem.split(":")[0] for problem in found] == (
        ["excused by a known defect for longer than in the baseline"] if noticed else []
    )
    assert policy.lock_drift(lock, reload(loaded), TODAY) == (loaded[0].id,)  # either way the lock is written again


def test_a_case_removed_since_the_baseline_is_noticed(locked: tuple) -> None:
    loaded, results, lock = locked
    remaining = tuple(case for case in loaded if case.id.endswith("/wrong"))

    (found,) = unmet(policy.Policy(baseline=policy.read_lock(lock)), remaining, results)

    assert found.startswith(f"in the baseline and no longer among the cases: {TASK_NAME}/good")
    assert "gradelock cases lock" in found


def test_a_case_changed_since_the_baseline_is_noticed(locked: tuple) -> None:
    loaded, results, lock = locked
    (loaded[0].path / "solve.sh").write_text("#!/bin/bash\ntrue\n")

    (found,) = unmet(policy.Policy(baseline=policy.read_lock(lock)), reload(loaded), results)

    assert found.startswith(f"changed since the baseline: {TASK_NAME}/good")


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('status = "reviewed"', 'status = "proposed"'),
        ('status = "reviewed"', 'status = "retired"'),
        ("[task]", f'known_defect = "{DEFECT}"\n\n[task]'),
    ],
    ids=["demoted to proposed", "retired", "excused as a known defect"],
)
def test_a_case_weakened_since_the_baseline_is_noticed(locked: tuple, old: str, new: str) -> None:
    """Each of these edits used to turn a failing check green without a line of grader code changing."""
    loaded, results, lock = locked
    case_file = loaded[0].path / "case.toml"
    case_file.write_text(case_file.read_text().replace(old, new))

    (found,) = unmet(policy.Policy(baseline=policy.read_lock(lock)), reload(loaded), results)

    assert found.startswith(f"enforced in the baseline and not enforced now: {TASK_NAME}/good")


def test_an_enforced_case_left_out_of_the_run_is_noticed(locked: tuple) -> None:
    loaded, results, lock = locked
    selected = tuple(case for case in loaded if case.id.endswith("/wrong"))

    (found,) = unmet(policy.Policy(baseline=policy.read_lock(lock)), loaded, results, selected)

    assert found.startswith(f"enforced in the baseline and left out of this run: {TASK_NAME}/good")


def test_a_case_added_since_the_baseline_is_fine(locked: tuple, make_case: Callable, make_task: Callable) -> None:
    loaded, results, lock = locked
    make_case("newer", "invalid", SOLVE_ONLY_A, make_task())

    assert unmet(policy.Policy(baseline=policy.read_lock(lock)), reload(loaded), results) == ()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (None, "not a baseline"),
        ("not json", "not a baseline"),
        ("[]", "not a baseline"),
        ('{"schema_version": 1}', "not a baseline"),
        ('{"schema_version": 9, "cases": {}}', "schema_version must be 1"),
        ('{"schema_version": 1, "cases": []}', "not a table of case records"),
        ('{"schema_version": 1, "cases": {}}', "lists no case"),
        ('{"schema_version": 1, "cases": {"a/b": true}}', "not a table of case records"),
    ],
)
def test_a_baseline_that_cannot_be_trusted_is_refused(tmp_path: Path, text: str | None, message: str) -> None:
    lock = tmp_path / "gradelock.lock.json"
    if text is not None:
        lock.write_text(text)

    with pytest.raises(policy.PolicyError, match=message):
        policy.read_lock(lock)


def test_a_long_list_of_names_is_cut_short() -> None:
    assert policy._listed([f"t/c{number}" for number in range(11)]).endswith("t/c7 and 3 more")


def test_leaving_cases_out_with_only_does_not_meet_a_requirement_about_every_case(judged: Callable) -> None:
    """`--only '*/wrong'` used to make --require-reviewed and --require-both-claims look at one case."""
    loaded, results = judged({"wrong": ("invalid", REJECTED, {}), "draft": ("valid", ACCEPTED, {"status": "proposed"})})
    selected = tuple(case for case in loaded if case.id.endswith("/wrong"))
    of_selected = tuple(result for result in results if not result.case_id.endswith("/draft"))

    reviewed = unmet(policy.Policy(require_reviewed=True), loaded, of_selected, selected)
    both = unmet(policy.Policy(require_both_claims=True), loaded, of_selected, selected)

    assert reviewed == (f"not covered by a current review by a person: {TASK_NAME}/draft",)
    assert both == (f"task {TASK_NAME} has no enforced valid case",)


def test_a_fix_still_has_to_be_resolved_when_every_case_is_enforced(judged: Callable) -> None:
    """--enforce-all reports a fixed known defect as a plain pass. The record excusing a relapse is still open."""
    specs = {"wrong": ("invalid", REJECTED, {}), "excused": ("invalid", REJECTED, {"known_defect": DEFECT})}
    loaded, results = judged(specs, enforce_all=True)

    (found,) = unmet(policy.Policy(ci=True), loaded, results)

    assert results[-2].status == replay.PASS
    assert "gradelock cases resolve" in found and f"{TASK_NAME}/excused" in found


def test_a_review_by_a_person_replaced_by_a_synthetic_mark_is_noticed(locked: tuple) -> None:
    """The case is still enforced, so nothing else notices that nobody stands behind it any more."""
    loaded, results, lock = locked
    casefile.review_case(loaded[0].path, TODAY, synthetic=True)

    (found,) = unmet(policy.Policy(baseline=policy.read_lock(lock)), reload(loaded), results)

    assert found.startswith(f"reviewed by a person in the baseline and not now: {TASK_NAME}/good")


def test_a_copy_of_a_reviewed_case_is_not_a_reviewed_case(judged: Callable) -> None:
    """A review signs the case's name with its content. Copying a folder used to make a second current review."""
    loaded, _ = judged({"wrong": ("invalid", REJECTED, {})})
    for name in ("wrong-2", "wrong-3"):
        shutil.copytree(loaded[0].path, loaded[0].path.parent / name)
    copies = reload(loaded)
    run, _ = scripted({"solution": [ACCEPTED], "wrong": [REJECTED]})
    results = replay.replay_task(loaded[0].path.parents[2] / "taskset" / "tasks" / TASK_NAME, copies, run, CONFIRM)

    counts = policy.coverage(copies, copies, results, TODAY)

    assert [case.review_state for case in copies] == [cases.CURRENT, cases.CHANGED, cases.CHANGED]
    assert (counts["reviewed"], counts["enforced"], counts["stale"]) == (1, 1, 2)
    assert unmet(policy.Policy(min_reviewed=2, min_enforced=2), copies, results) != ()


def test_a_lock_file_stripped_of_run_settings_no_longer_matches_the_cases(locked: tuple) -> None:
    """Seen in review: one change could strip them from the lock and the next rewrite a case's [context],
    with no baseline left to answer to. A lock written before 0.2.0 fails the same way: write it again."""
    loaded, _, lock = locked
    stripped = json.loads(lock.read_text())
    for entry in stripped["cases"].values():
        del entry["context_sha256"]
    lock.write_text(json.dumps(stripped))

    assert policy.lock_drift(lock, loaded, TODAY) == tuple(sorted(case.id for case in loaded))


def test_a_baseline_that_does_not_say_how_long_an_excuse_lasts_cannot_vouch_for_it(
    locked: tuple, tmp_path: Path
) -> None:
    """Seen in review: a lock written by 0.1.0 holds no last day, so against it a last day could be moved on
    in the very change that writes the lock again. That one change now needs someone to approve it."""
    loaded, results, _ = locked
    case_file = loaded[0].path / "case.toml"
    excused = f'[known_defect]\nurl = "{DEFECT}"\nexpires = "2027-01-10"\n\n[task]'
    case_file.write_text(case_file.read_text().replace("[task]", excused))
    lock = tmp_path / "from-0.1.0.lock.json"
    policy.write_lock(lock, reload(loaded), TODAY)
    old = json.loads(lock.read_text())
    for entry in old["cases"].values():
        del entry["excused_until"]
    lock.write_text(json.dumps(old))

    found = unmet(policy.Policy(baseline=policy.read_lock(lock)), reload(loaded), results)

    assert [problem.split(":")[0] for problem in found] == [
        "excused by a known defect, in a baseline that does not say until when"
    ]
    assert loaded[0].id in found[0]

    # Seen in review: a case the old baseline neither enforced nor excused has nothing there to move on.
    for entry in old["cases"].values():
        entry.update(enforced=False, known_defect=False)
    lock.write_text(json.dumps(old))

    found = unmet(policy.Policy(baseline=policy.read_lock(lock)), reload(loaded), results)
    assert not [problem for problem in found if "does not say until when" in problem]
