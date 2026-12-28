"""Tests for a case's expectation: which tests must show the verdict, and what is concluded when they do not."""

import itertools
import shlex
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import ACCEPTED, BROKEN, FAKE_HARBOR, SOLVE_ONLY_A, TASK_NAME, saved_results, scripted, seen

from gradelock import cases, cli, expectation, harbor, policy, replay
from gradelock.evidence import DEFAULT, EvidencePolicy
from gradelock.expectation import (
    INCOMPLETE_EVIDENCE,
    INCONSISTENT_EVIDENCE,
    INFRASTRUCTURE_FAILURE,
    OUTCOME_VERIFIED,
    REQUIRED_TEST_MISSING,
    REQUIREMENT_VERIFIED,
    UNEXPECTED_REJECTION,
    UNRELATED_FAILURE,
)

A, B = "test.sh::a", "test.sh::b"
MUST_FAIL_B = f'[expectation]\nrequired_fail = ["{B}"]\n'
B_FAILED = seen(0.0, ((A, "passed"), (B, "failed")))
CONFIRM = 2


@pytest.fixture
def judged(make_task: Callable, make_case: Callable) -> Callable[..., replay.CaseResult]:
    """Replay one case with scripted runs and the given `[expectation]` table; return its result."""

    def _judged(
        validity: str,
        expects: str,
        case_runs: list[harbor.Observation],
        reference: harbor.Observation = ACCEPTED,
        rules: EvidencePolicy = DEFAULT,
        **case_options: object,
    ) -> replay.CaseResult:
        taskset = make_task()
        loaded = cases.load_cases(make_case("the-case", validity, SOLVE_ONLY_A, taskset, extra=expects, **case_options))
        run, _ = scripted({"solution": [reference], "the-case": case_runs})
        return replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM, rules=rules)[-1]

    return _judged


# The twelve situations a requirement-level expectation has to tell apart.


def test_1_a_rejection_through_the_named_test_is_requirement_verified(judged: Callable) -> None:
    result = judged("invalid", MUST_FAIL_B, [B_FAILED])

    assert (result.outcome, result.status) == (replay.CORRECT_REJECT, replay.PASS)
    assert result.target_evidence == REQUIREMENT_VERIFIED


def test_2_a_rejection_only_through_another_test_is_an_unrelated_failure_and_no_verdict(judged: Callable) -> None:
    only_a_failed = seen(0.0, ((A, "failed"), (B, "passed")))

    result = judged("invalid", MUST_FAIL_B, [only_a_failed])

    assert (result.outcome, result.status) == (replay.INCONCLUSIVE, replay.UNDETERMINED)
    assert result.target_evidence == UNRELATED_FAILURE
    assert B in result.reason and A in result.reason
    assert replay.exit_code([result]) == replay.EXIT_UNDETERMINED  # never a confirmed grader defect


def test_3_a_named_test_that_is_not_in_the_report_is_missing(judged: Callable) -> None:
    """What 0.1.0 called correct_reject / verified / exit 0: the test for b never appears, and a fails."""
    b_never_ran = seen(0.0, ((A, "failed"),))

    result = judged("invalid", MUST_FAIL_B, [b_never_ran])

    assert (result.outcome, result.status) == (replay.INCONCLUSIVE, replay.UNDETERMINED)
    assert result.target_evidence == REQUIRED_TEST_MISSING
    assert "not in the report" in result.reason


def test_4_a_named_test_that_was_skipped_is_incomplete_evidence(judged: Callable) -> None:
    b_skipped = seen(0.0, ((A, "failed"), (B, "skipped")))

    result = judged("invalid", MUST_FAIL_B, [b_skipped])

    assert (result.outcome, result.target_evidence) == (replay.INCONCLUSIVE, INCOMPLETE_EVIDENCE)
    assert "did not run" in result.reason


def test_5_a_named_test_that_passed_although_the_reward_is_zero_is_inconsistent(judged: Callable) -> None:
    all_passed_and_zero = seen(0.0, ((A, "passed"), (B, "passed")))

    result = judged("invalid", MUST_FAIL_B, [all_passed_and_zero])

    assert (result.outcome, result.target_evidence) == (replay.INCONCLUSIVE, INCONSISTENT_EVIDENCE)


@pytest.mark.parametrize("failing", [A, B])
def test_6_any_one_of_several_acceptable_failures_is_enough(judged: Callable, failing: str) -> None:
    either = f'[expectation]\nrequired_fail_any = ["{A}", "{B}"]\n'
    passing = B if failing == A else A

    result = judged("invalid", either, [seen(0.0, ((failing, "failed"), (passing, "passed")))])

    assert (result.outcome, result.target_evidence) == (replay.CORRECT_REJECT, REQUIREMENT_VERIFIED)


def test_6_each_group_of_acceptable_failures_needs_one(judged: Callable) -> None:
    both_groups = f'[expectation]\nrequired_fail_any = [["{A}"], ["{B}"]]\n'

    result = judged("invalid", both_groups, [B_FAILED])

    assert (result.outcome, result.target_evidence) == (replay.INCONCLUSIVE, UNRELATED_FAILURE)


def test_7_a_valid_alternative_rejected_by_an_added_restriction_is_an_unexpected_rejection(judged: Callable) -> None:
    must_pass_both = f'[expectation]\nrequired_pass = ["{A}", "{B}"]\n'

    result = judged("valid", must_pass_both, [B_FAILED])

    assert (result.outcome, result.status) == (replay.FALSE_REJECT, replay.FAIL)
    assert result.target_evidence == UNEXPECTED_REJECTION
    assert B in result.reason


BARE_REWARD_ALLOWED = EvidencePolicy(require_tests=False)  # --allow-reward-only


def test_8_a_grader_with_no_test_ids_is_judged_on_its_outcome_where_a_bare_reward_is_allowed(judged: Callable) -> None:
    no_report = seen(1.0)

    result = judged("valid", "", [no_report], reference=no_report, rules=BARE_REWARD_ALLOWED)

    assert (result.outcome, result.status) == (replay.CORRECT_ACCEPT, replay.PASS)
    assert result.target_evidence == INCOMPLETE_EVIDENCE  # the outcome rests on the reward alone


def test_8_an_expectation_cannot_be_met_by_a_grader_that_writes_no_report(judged: Callable) -> None:
    no_report = seen(1.0)
    must_pass_a = f'[expectation]\nrequired_pass = ["{A}"]\n'

    result = judged("valid", must_pass_a, [no_report], reference=no_report, rules=BARE_REWARD_ALLOWED)

    assert (result.outcome, result.target_evidence) == (replay.INCONCLUSIVE, REQUIRED_TEST_MISSING)


@pytest.mark.parametrize("schema_version", [cases.SCHEMA_VERSION, cases.LEGACY_SCHEMA_VERSION])
def test_9_a_case_without_an_expectation_is_judged_as_before(
    make_task: Callable, make_case: Callable, schema_version: int
) -> None:
    taskset = make_task()
    loaded = cases.load_cases(make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, schema_version=schema_version))
    run, _ = scripted({"solution": [ACCEPTED], "the-case": [B_FAILED]})

    result = replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM)[-1]

    assert not loaded[0].expectation
    if schema_version == cases.SCHEMA_VERSION:
        assert (result.outcome, result.status, result.target_evidence) == (
            replay.CORRECT_REJECT,
            replay.PASS,
            OUTCOME_VERIFIED,
        )
    else:  # a schema 1 case still loads, and its unsigned review is still not trusted
        assert (result.outcome, loaded[0].review_state) == (replay.STALE, cases.LEGACY)


def test_10_changing_an_expectation_after_the_review_voids_the_review(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    cases_dir = make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, extra=MUST_FAIL_B)
    case_file = cases_dir / TASK_NAME / "the-case" / "case.toml"
    original = case_file.read_text()
    signed = cases.load_cases(cases_dir)[0]

    case_file.write_text(original.replace(B, A))
    edited = cases.load_cases(cases_dir)[0]
    case_file.write_text(original.replace(MUST_FAIL_B, ""))
    removed = cases.load_cases(cases_dir)[0]

    assert signed.review_state == cases.CURRENT
    assert (edited.review_state, removed.review_state) == (cases.CHANGED, cases.CHANGED)
    assert len({signed.content_sha256, edited.content_sha256, removed.content_sha256}) == 3


def test_11_the_same_test_name_in_two_reports_is_two_tests(judged: Callable) -> None:
    second = f"second-ctrf: {B}"
    reference = seen(1.0, ((A, "passed"), (B, "passed"), (second, "passed")))
    only_the_second_failed = seen(0.0, ((A, "passed"), (B, "passed"), (second, "failed")))

    wrong_report = judged("invalid", MUST_FAIL_B, [only_the_second_failed], reference=reference)
    right_report = judged(
        "invalid", f'[expectation]\nrequired_fail = ["{second}"]\n', [only_the_second_failed], reference=reference
    )

    assert (wrong_report.outcome, wrong_report.target_evidence) == (replay.INCONCLUSIVE, UNRELATED_FAILURE)
    assert (right_report.outcome, right_report.target_evidence) == (replay.CORRECT_REJECT, REQUIREMENT_VERIFIED)


def test_12_an_infrastructure_failure_is_never_evidence_about_a_named_test(judged: Callable) -> None:
    result = judged("invalid", MUST_FAIL_B, [BROKEN])

    assert (result.outcome, result.status) == (replay.INFRA_FAILURE, replay.UNDETERMINED)
    assert result.target_evidence == INFRASTRUCTURE_FAILURE


# What else the classification has to get right.


def test_a_confirmed_false_accept_stays_a_failure_and_says_what_the_named_test_did(judged: Callable) -> None:
    result = judged("invalid", MUST_FAIL_B, [ACCEPTED])

    assert (result.outcome, result.status) == (replay.FALSE_ACCEPT, replay.FAIL)
    assert result.target_evidence == OUTCOME_VERIFIED
    assert f"passed: {B}" in result.reason


def test_a_named_test_the_reference_does_not_pass_can_show_nothing(judged: Callable) -> None:
    renamed = '[expectation]\nrequired_fail = ["test.sh::b_renamed"]\n'
    reference_skips_b = seen(1.0, ((A, "passed"), (B, "skipped")))

    gone = judged("invalid", renamed, [B_FAILED])
    idle = judged("invalid", MUST_FAIL_B, [seen(0.0, ((A, "failed"), (B, "skipped")))], reference=reference_skips_b)

    assert (gone.outcome, gone.target_evidence) == (replay.INCONCLUSIVE, REQUIRED_TEST_MISSING)
    assert "reference solution's report" in gone.reason
    assert (idle.outcome, idle.target_evidence) == (replay.INCONCLUSIVE, INCOMPLETE_EVIDENCE)


def test_a_test_the_case_expects_to_pass_and_that_failed_is_an_unrelated_failure(judged: Callable) -> None:
    b_and_only_b = f'[expectation]\nrequired_fail = ["{B}"]\nrequired_pass = ["{A}"]\n'
    both_failed = seen(0.0, ((A, "failed"), (B, "failed")))

    clean = judged("invalid", b_and_only_b, [B_FAILED])
    broke_more = judged("invalid", b_and_only_b, [both_failed])

    assert clean.target_evidence == REQUIREMENT_VERIFIED
    assert (broke_more.outcome, broke_more.target_evidence) == (replay.INCONCLUSIVE, UNRELATED_FAILURE)


def test_other_failures_beside_the_named_one_are_reported_and_do_not_undo_it(judged: Callable) -> None:
    both_failed = seen(0.0, ((A, "failed"), (B, "failed")))

    result = judged("invalid", MUST_FAIL_B, [both_failed])

    assert (result.outcome, result.target_evidence) == (replay.CORRECT_REJECT, REQUIREMENT_VERIFIED)
    assert f"also failed: {A}" in result.reason


def test_a_named_test_stands_for_every_parameter_set_reported_under_it(judged: Callable) -> None:
    """One CTRF plugin lists `test_b[1]`, an older one a single `test_b`. An expectation names the function."""
    sets = ((A, "passed"), (f"{B}[1]", "passed"), (f"{B}[x y]", "passed"))
    one_set_failed = ((A, "passed"), (f"{B}[1]", "passed"), (f"{B}[x y]", "failed"))

    result = judged("invalid", MUST_FAIL_B, [seen(0.0, one_set_failed)], reference=seen(1.0, sets))
    exact = judged(
        "invalid",
        f'[expectation]\nrequired_fail = ["{B}[1]"]\n',
        [seen(0.0, one_set_failed)],
        reference=seen(1.0, sets),
    )

    assert (result.outcome, result.target_evidence) == (replay.CORRECT_REJECT, REQUIREMENT_VERIFIED)
    assert (exact.outcome, exact.target_evidence) == (replay.INCONCLUSIVE, UNRELATED_FAILURE)


def test_a_named_test_listed_twice_with_two_statuses_is_inconsistent(judged: Callable) -> None:
    twice = seen(0.0, ((A, "passed"), (B, "failed"), (B, "passed")))

    result = judged("invalid", MUST_FAIL_B, [twice])

    assert (result.outcome, result.target_evidence) == (replay.INCONCLUSIVE, INCONSISTENT_EVIDENCE)


# Parameter sets. An audit of 0.3.0 found that a name standing for `a[1]` was matched to it for the state of the test
# and not when looking for a contradiction, so a report that called `a[1]` both passed and failed verified `a`.

A1, A2 = f"{A}[1]", f"{A}[2]"


@pytest.mark.parametrize("named", [A, A1], ids=["the function", "the parameter set"])
def test_contradicting_results_for_a_parameter_set_never_verify_a_named_test(judged: Callable, named: str) -> None:
    reference = seen(1.0, ((A1, "passed"), (B, "passed")))
    both_ways = seen(0.0, ((A1, "passed"), (A1, "failed"), (B, "failed")))

    result = judged("invalid", f'[expectation]\nrequired_fail = ["{named}"]\n', [both_ways], reference=reference)

    assert (result.outcome, result.status) == (replay.INCONCLUSIVE, replay.UNDETERMINED)
    assert result.target_evidence == INCONSISTENT_EVIDENCE
    assert A1 in result.reason
    assert replay.exit_code([result]) == replay.EXIT_UNDETERMINED


def test_two_parameter_sets_that_ended_differently_contradict_nothing(judged: Callable) -> None:
    reference = seen(1.0, ((A1, "passed"), (A2, "passed"), (B, "passed")))
    one_failed = seen(0.0, ((A1, "passed"), (A2, "failed"), (B, "passed")))

    result = judged("invalid", f'[expectation]\nrequired_fail = ["{A}"]\n', [one_failed], reference=reference)

    assert (result.outcome, result.target_evidence) == (replay.CORRECT_REJECT, REQUIREMENT_VERIFIED)


def test_a_name_that_is_already_a_parameter_set_stands_for_itself_alone(judged: Callable) -> None:
    """Regression: a parameter value holding `][` reads as a set under a set. `a[1]` passed, and `a[1][b]`, another
    test, failed: that verified `required_fail = ["a[1]"]`."""
    other = f"{A1}[b]"
    reference = seen(1.0, ((A1, "passed"), (other, "passed")))
    only_the_other_failed = seen(0.0, ((A1, "passed"), (other, "failed")))

    result = judged(
        "invalid", f'[expectation]\nrequired_fail = ["{A1}"]\n', [only_the_other_failed], reference=reference
    )

    assert result.target_evidence == UNRELATED_FAILURE


@pytest.mark.parametrize("table", ["required_pass", "required_run"])
def test_a_parameter_set_the_reference_ran_and_this_run_did_not_is_missing(judged: Callable, table: str) -> None:
    reference = seen(1.0, ((A1, "passed"), (A2, "passed"), (B, "passed")))
    one_gone = seen(0.0, ((A1, "passed"), (B, "failed")))
    expects = f'[expectation]\nrequired_fail = ["{B}"]\n{table} = ["{A}"]\n'

    result = judged("invalid", expects, [one_gone], reference=reference)

    assert (result.outcome, result.target_evidence) == (replay.INCONCLUSIVE, REQUIRED_TEST_MISSING)


EXPECTATIONS = {
    "required_fail": cases.Expectation(required_fail=(A,)),
    "required_pass": cases.Expectation(required_fail=(B,), required_pass=(A,)),
    "required_run": cases.Expectation(required_fail=(B,), required_run=(A,)),
    "required_fail_any": cases.Expectation(required_fail_any=((A, B),)),
}
OBSERVATIONS = [(name, status) for name in (A1, A2) for status in ("passed", "failed", "skipped")]


@pytest.mark.parametrize("expects", EXPECTATIONS.values(), ids=EXPECTATIONS)
def test_over_every_small_report_of_parameter_sets(expects: cases.Expectation) -> None:
    """Up to three observations of two parameter sets, repeats included, beside an unrelated test that failed."""
    reference = {A1: "passed", A2: "passed", B: "passed"}
    wants_all_of_a = A in (*expects.required_pass, *expects.required_run)
    problems, verified = [], 0
    for size in range(4):
        for report in itertools.combinations_with_replacement(OBSERVATIONS, size):
            found = set()
            for tests in set(itertools.permutations((*report, (B, "failed")))):
                run = replay.Run(harbor.REJECT, "", seen(0.0, tests), harbor.VERIFIED)
                found.add(expectation.assess(expects, harbor.REJECT, [run], reference)[0])
            if len(found) > 1:
                problems.append(f"{report}: the order of the report changed the result: {found}")
            if REQUIREMENT_VERIFIED not in found:
                continue
            verified += 1
            if harbor.contradicted(report):
                problems.append(f"{report}: verified on a contradiction")
            ran = {name for name, status in report if status != "skipped"}
            if wants_all_of_a and (ran != {A1, A2} or any(status == "skipped" for _, status in report)):
                problems.append(f"{report}: verified though a parameter set the reference ran did not run here")
    assert problems == []
    assert verified  # the rule isn't so strict that nothing is verified


CONTRADICTS = FAKE_HARBOR.replace(
    "reward = 0.0 if failures else 1.0\n",
    """reward = 0.0 if failures else 1.0
ran = [("test.sh::a[1]", "passed"), ("test.sh::b", "passed")]
if failures:
    ran = [("test.sh::a[1]", "passed"), ("test.sh::a[1]", "failed"), ("test.sh::b", "failed")]
tests = [{"name": name, "status": status} for name, status in ran]
""",
)


STRICTNESS = {"default": [], "strict": ["--require-complete-reports"], "ci": ["--ci"]}


@pytest.mark.parametrize("policy_flags", STRICTNESS.values(), ids=STRICTNESS)
def test_the_command_exits_2_on_contradicting_parameter_sets(
    tmp_path: Path, make_task: Callable, make_case: Callable, replay_args: Callable, policy_flags: list[str]
) -> None:
    taskset = make_task()
    expects = f'[expectation]\nrequired_fail = ["{A}"]\n'
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, extra=expects)
    stand_in = tmp_path / "contradicting_harbor.py"
    stand_in.write_text(CONTRADICTS)
    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(stand_in))}"

    code = cli.main([*replay_args(cases_dir, taskset, *policy_flags), "--harbor", command])

    case = next(result for result in saved_results(tmp_path)["results"] if result["case_id"].endswith("only-a"))
    assert (code, case["status"]) == (2, "undetermined")
    assert case["target_evidence"] != REQUIREMENT_VERIFIED


def test_a_valid_case_is_requirement_verified_when_its_named_tests_ran_and_passed(judged: Callable) -> None:
    expects = f'[expectation]\nrequired_pass = ["{A}"]\nrequired_run = ["{B}"]\n'

    met = judged("valid", expects, [ACCEPTED])
    unmet = judged("valid", expects, [seen(1.0, ((A, "passed"),))], reference=seen(1.0, ((A, "passed"),)))

    assert (met.outcome, met.target_evidence) == (replay.CORRECT_ACCEPT, REQUIREMENT_VERIFIED)
    assert (unmet.outcome, unmet.target_evidence) == (replay.INCONCLUSIVE, REQUIRED_TEST_MISSING)


def test_a_known_defect_seen_fixed_for_another_reason_is_not_reported_as_fixed(judged: Callable) -> None:
    only_a_failed = seen(0.0, ((A, "failed"), (B, "passed")))

    fixed = judged("invalid", MUST_FAIL_B, [B_FAILED], known_defect="https://example.test/1")
    not_shown = judged("invalid", MUST_FAIL_B, [only_a_failed], known_defect="https://example.test/1")

    assert (fixed.status, fixed.target_evidence) == (replay.FIXED, REQUIREMENT_VERIFIED)
    assert (not_shown.status, not_shown.outcome) == (replay.UNDETERMINED, replay.INCONCLUSIVE)


def test_runs_that_disagree_about_the_named_test_are_inconsistent() -> None:
    expects = cases.Expectation(required_fail=(B,))
    reference = {A: "passed", B: "passed"}
    first = replay.Run(harbor.REJECT, "", B_FAILED, harbor.VERIFIED)
    second = replay.Run(harbor.REJECT, "", seen(0.0, ((A, "failed"), (B, "passed"))), harbor.VERIFIED)

    kind, _ = expectation.assess(expects, harbor.REJECT, [first, second], reference)

    assert kind == INCONSISTENT_EVIDENCE


# The table in the case file.


def test_the_digest_of_a_case_without_an_expectation_is_what_0_1_0_signed() -> None:
    """A literal from Gradelock 0.1.0 (commit d5c9695). If this changes, every existing review is void."""
    digest = cases.claim_digest(
        "two-files",
        "only-a",
        "invalid",
        "Both files must exist.",
        "Written for the test suite.",
        "a" * 64,
        "b" * 64,
        "c" * 64,
    )

    assert digest == "f0b2eed3bbb379495dc22dd9c6a52d2e424d5882c9d00e584ef9d691dd7f97cc"


def test_an_expectation_is_part_of_what_a_review_signs_whatever_order_it_is_written_in() -> None:
    plain = ("two-files", "only-a", "invalid", "r", "j", "a" * 64, "b" * 64, "c" * 64)
    first = cases.parse_expectation({"required_fail": [B, A], "required_pass": ["t::c"]}, "invalid", "case.toml")
    reordered = cases.parse_expectation({"required_pass": ["t::c"], "required_fail": [A, B]}, "invalid", "case.toml")
    other = cases.parse_expectation({"required_fail": [A]}, "invalid", "case.toml")

    assert cases.claim_digest(*plain, first.signed()) == cases.claim_digest(*plain, reordered.signed())
    assert cases.claim_digest(*plain, first.signed()) != cases.claim_digest(*plain, other.signed())
    assert cases.claim_digest(*plain, first.signed()) != cases.claim_digest(*plain)
    assert cases.claim_digest(*plain, cases.NO_EXPECTATION.signed()) == cases.claim_digest(*plain)


@pytest.mark.parametrize(
    ("validity", "table", "problem"),
    [
        ("invalid", {"required_fial": [B]}, "required_fial"),
        ("invalid", {"required_fail": B}, "a list"),
        ("invalid", {"required_fail": [7]}, "test ids"),
        ("invalid", {"required_fail": [""]}, "test ids"),
        ("invalid", {"required_fail": ["x" * 3000]}, "test ids"),
        ("invalid", {"required_fail": [B, B]}, "twice"),
        ("invalid", {"required_fail": []}, "must name"),
        ("invalid", {"required_pass": [A]}, "must name"),
        ("invalid", {"required_fail": [B], "required_pass": [B]}, "both"),
        ("invalid", {"required_fail_any": [[A], B]}, "groups"),
        ("invalid", {"required_fail_any": [[]]}, "groups"),
        ("valid", {"required_fail": [B]}, "valid"),
        ("valid", {"required_fail_any": [B]}, "valid"),
        ("valid", {}, "must name"),
        ("valid", "must pass b", "table"),
    ],
)
def test_an_expectation_that_cannot_mean_what_it_says_is_refused(validity: str, table: object, problem: str) -> None:
    with pytest.raises(cases.CaseError, match=problem):
        cases.parse_expectation(table, validity, "case.toml")


def test_a_case_file_with_a_mistyped_expectation_does_not_load(make_task: Callable, make_case: Callable) -> None:
    taskset = make_task()
    cases_dir = make_case("the-case", "invalid", SOLVE_ONLY_A, taskset, status="proposed")
    case_file = cases_dir / TASK_NAME / "the-case" / "case.toml"
    case_file.write_text(case_file.read_text() + f'\n[expectation]\nrequire_fail = ["{B}"]\n')

    with pytest.raises(cases.CaseError, match="require_fail"):
        cases.load_cases(cases_dir)


# The requirement a run can be held to.


def test_requiring_target_evidence_fails_a_run_whose_enforced_cases_name_no_test(
    make_task: Callable, make_case: Callable
) -> None:
    taskset = make_task()
    make_case("named", "invalid", SOLVE_ONLY_A, taskset, extra=MUST_FAIL_B)
    loaded = cases.load_cases(make_case("unnamed", "invalid", SOLVE_ONLY_A, taskset))
    run, _ = scripted({"solution": [ACCEPTED], "named": [B_FAILED], "unnamed": [B_FAILED]})
    results = replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, CONFIRM)
    today = replay.date.today()

    lenient = policy.problems(policy.Policy(), loaded, loaded, results, today)
    strict = policy.problems(policy.Policy(require_target_evidence=True), loaded, loaded, results, today)

    assert lenient == ()
    assert len(strict) == 1 and f"{TASK_NAME}/unnamed" in strict[0] and f"{TASK_NAME}/named" not in strict[0]
    assert policy.coverage(loaded, loaded, results, today)["requirement_verified"] == 1
