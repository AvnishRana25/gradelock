"""A recording played back is never evidence about a grader as it is now.

An independent review of the first evidence policy found the rule held in a plain `replay --ci`
and nowhere else: `compare --ci` exited 1 on recordings alone, one number in a record's header
decided whether it held any, a recording counted towards "confirmed" in `replay` and not in
`cases resolve`, and a report said "17 verdicts confirmed" of a run with no trial in it. Each
test here is one of those, with the outcome that is wanted written out.

The rule now: only a fresh trial is an observation. A recording gives no verdict, unless the
run is a declared simulation, and then it gives a status and still confirms nothing.
"""

from __future__ import annotations

import dataclasses
import json
import shlex
import subprocess
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from conftest import (
    ACCEPTED,
    BROKEN,
    FAKE_HARBOR,
    GRADE_BOTH_FILES,
    GRADE_ONLY_A,
    REJECTED,
    SOLVE_BOTH_FILES,
    SOLVE_ONLY_A,
    TASK_NAME,
    scripted,
)

from gradelock import cases, evidence, harbor, meta, policy, records, replay, report, resolution
from gradelock.cli import main
from gradelock.evidence import EvidencePolicy

TODAY = date(2026, 12, 27)
DEFECT = "https://example.test/issues/1"
PLAYED_ACCEPT = dataclasses.replace(ACCEPTED, recorded=True)
PLAYED_REJECT = dataclasses.replace(REJECTED, recorded=True)
PLAYED_FAILURE = dataclasses.replace(BROKEN, recorded=True)
SIMULATION = EvidencePolicy(recordings=evidence.SIMULATED)
OLD_RECORD = Path(__file__).parent / "data" / "results-0.1.0.json"


@pytest.fixture
def replayed(make_task: Callable, make_case: Callable) -> Callable[..., tuple]:
    """One case and its task's reference solution, each given the runs the test scripts for it."""

    def _replayed(
        validity: str,
        case_runs: list[harbor.Observation],
        reference_runs: tuple[harbor.Observation, ...] = (ACCEPTED,),
        rules: EvidencePolicy = evidence.DEFAULT,
        confirm: int = 2,
        **case_options: object,
    ) -> tuple:
        taskset = make_task()
        loaded = cases.load_cases(make_case("the-case", validity, SOLVE_ONLY_A, taskset, **case_options))
        run, _ = scripted({"solution": list(reference_runs), "the-case": case_runs})
        results = replay.replay_task(taskset / "tasks" / TASK_NAME, loaded, run, confirm, today=TODAY, rules=rules)
        return loaded, results

    return _replayed


def counts(loaded: list, results: tuple) -> dict[str, int]:
    return policy.coverage(loaded, loaded, results, TODAY)


# ---- replay: what a recording is worth ----


def test_a_recording_gives_no_verdict_and_nothing_is_judged_behind_a_recorded_control(replayed: Callable) -> None:
    loaded, (reference, result) = replayed("invalid", [PLAYED_REJECT], reference_runs=(PLAYED_ACCEPT,))

    assert [run.evidence for run in reference.runs] == [harbor.RECORDING_REFUSED] * 3
    assert (reference.outcome, reference.status, reference.independent, reference.confirmed) == (
        replay.INCONCLUSIVE,
        replay.UNDETERMINED,
        0,
        False,
    )
    assert (result.outcome, result.runs) == (replay.INCONCLUSIVE, ())
    assert replay.exit_code([reference, result]) == replay.EXIT_UNDETERMINED
    assert counts(loaded, (reference, result))["independent_confirmations"] == 0


def test_three_fresh_rejections_behind_a_control_that_was_only_played_back_are_no_finding(replayed: Callable) -> None:
    """Regression: the control was a recording, three trials run now rejected the case, and the run exited 1."""
    _, (reference, result) = replayed("valid", [REJECTED] * 3, reference_runs=(PLAYED_ACCEPT,))

    assert (reference.outcome, result.status) == (replay.INCONCLUSIVE, replay.UNDETERMINED)
    assert replay.exit_code([reference, result]) == replay.EXIT_UNDETERMINED


def test_one_fresh_trial_and_one_recording_do_not_confirm_a_wrong_verdict(replayed: Callable) -> None:
    _, (_, result) = replayed("valid", [REJECTED, PLAYED_REJECT, PLAYED_REJECT])

    assert (result.outcome, result.status) == (replay.INCONCLUSIVE, replay.UNDETERMINED)
    assert (result.independent, result.confirmed) == (0, False)


def test_a_simulation_gives_a_status_and_never_a_confirmation(replayed: Callable) -> None:
    loaded, (reference, result) = replayed(
        "valid", [PLAYED_REJECT] * 3, reference_runs=(PLAYED_ACCEPT,), rules=SIMULATION
    )

    assert (result.outcome, result.status) == (replay.FALSE_REJECT, replay.FAIL)
    assert (result.independent, result.confirmed) == (0, False)
    assert (reference.outcome, reference.independent, reference.confirmed) == (replay.CORRECT_ACCEPT, 0, False)
    seen = counts(loaded, (reference, result))
    assert (seen["fresh_runs"], seen["recorded_runs"]) == (0, 4)
    assert (seen["independent_confirmations"], seen["unconfirmed_findings"]) == (0, 1)
    line = report.evidence_lines(seen, SIMULATION)[0]
    assert line.startswith("trials: 0 fresh, 4 recordings played back") and "0 verdicts confirmed" in line


def test_fresh_trials_are_counted_one_each_and_confirm_what_they_agree_on(replayed: Callable) -> None:
    loaded, (reference, result) = replayed("valid", [REJECTED] * 3)

    assert (result.status, result.independent, result.confirmed) == (replay.FAIL, 3, True)
    assert (reference.independent, reference.confirmed) == (1, True)
    seen = counts(loaded, (reference, result))
    assert (seen["independent_confirmations"], seen["unconfirmed_findings"]) == (2, 0)


def test_a_fix_needs_two_fresh_trials_for_replay_and_for_resolve_alike(replayed: Callable) -> None:
    """Regression: one fresh trial and one recording made `fixed`, confirmed, and `cases resolve` said no."""
    for rules, status in ((evidence.DEFAULT, replay.UNDETERMINED), (SIMULATION, replay.FIXED)):
        loaded, (_, result) = replayed(
            "invalid", [REJECTED, PLAYED_REJECT], confirm=1, rules=rules, known_defect=DEFECT
        )
        row = json.loads(json.dumps(dataclasses.asdict(result)))

        assert (result.status, result.confirmed) == (status, False)
        assert "fewer than 2 runs of the case made afresh" in resolution._quality_problem(loaded[0], row)


def test_a_verdict_the_named_tests_did_not_show_is_no_observation_of_anything(replayed: Callable) -> None:
    expects = '[expectation]\nrequired_fail = ["test.sh::a"]\n'  # the rejection came from test b, not from a

    _, (_, result) = replayed("invalid", [REJECTED], extra=expects)

    assert (result.outcome, result.independent, result.confirmed) == (replay.INCONCLUSIVE, 0, False)


def test_a_recorded_failure_played_three_times_is_not_three_infrastructure_failures(replayed: Callable) -> None:
    loaded, results = replayed("valid", [ACCEPTED], reference_runs=(PLAYED_FAILURE,))
    assert (counts(loaded, results)["recorded_runs"], counts(loaded, results)["infrastructure_failures"]) == (3, 0)

    loaded, results = replayed("valid", [ACCEPTED], reference_runs=(BROKEN, ACCEPTED, ACCEPTED))
    assert counts(loaded, results)["infrastructure_failures"] == 1
    assert replay.distribution(results[0].runs)["infrastructure_failures"] == 1


def test_a_rejection_of_the_reference_solution_that_was_not_confirmed_is_counted_as_one(replayed: Callable) -> None:
    loaded, results = replayed("valid", [ACCEPTED], reference_runs=(REJECTED, ACCEPTED, ACCEPTED))
    assert results[0].outcome == replay.FLAKY and counts(loaded, results)["unconfirmed_findings"] == 1

    loaded, results = replayed("valid", [ACCEPTED], reference_runs=(REJECTED, REJECTED, REJECTED))
    assert results[0].status == replay.FAIL and counts(loaded, results)["unconfirmed_findings"] == 0


# ---- the command line, with stand-ins for Harbor that play recordings back ----


def stand_in(tmp_path: Path, name: str, old: str, new: str) -> str:
    """conftest's stand-in for Harbor with one line changed."""
    assert old in FAKE_HARBOR
    script = tmp_path / f"{name}.py"
    script.write_text(FAKE_HARBOR.replace(old, new))
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"


@pytest.fixture
def plays_back(tmp_path: Path) -> str:
    """Says of every trial that it is a recording played back."""
    return stand_in(tmp_path, "plays_back", '"reward_valid": True}', '"reward_valid": True, "recorded_trial": True}')


@pytest.fixture
def writes_no_report(tmp_path: Path) -> str:
    """A grader that writes its reward and no test report."""
    line = '(trial / "verifier" / "ctrf.json").write_text(json.dumps({"results": {"tests": tests}}))\n'
    return stand_in(tmp_path, "writes_no_report", line, "")


def git(folder: Path, *args: str) -> str:
    identity = ["-c", "user.name=test", "-c", "user.email=test@example.com"]
    done = subprocess.run(["git", "-C", str(folder), *identity, *args], check=True, capture_output=True, text=True)
    return done.stdout.strip()


@pytest.fixture
def two_graders(make_task: Callable, make_case: Callable) -> tuple[Path, Path, str]:
    """A task set whose last commit has the sound grader and whose working tree has one that checks one file."""
    taskset = make_task()
    make_case("good", "valid", SOLVE_BOTH_FILES, taskset)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)
    git(taskset, "init", "--quiet")
    git(taskset, "add", ".")
    git(taskset, "commit", "--quiet", "-m", "sound grader")
    (taskset / "tasks" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_ONLY_A)
    return taskset, cases_dir, git(taskset, "rev-parse", "HEAD")


def newest(runs: Path) -> Path:
    return max(runs.glob("*/results.json"), key=lambda path: path.stat().st_mtime_ns)


@pytest.fixture
def simulated(two_graders: tuple, plays_back: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> list[Path]:
    """Two records made of recordings alone, with --simulation: the sound grader, then the weak one."""
    taskset, cases_dir, sound = two_graders
    files = []
    for side, ref, code in (("base", ["--ref", sound], replay.EXIT_OK), ("head", [], replay.EXIT_REGRESSION)):
        runs = tmp_path / "runs" / side
        args = ["replay", str(cases_dir), "--taskset", str(taskset), "--runs-dir", str(runs), "--harbor", plays_back]
        assert main([*args, "--simulation", *ref]) == code
        files.append(newest(runs))
    capsys.readouterr()
    return files


@pytest.mark.parametrize("flags", [[], ["--ci"], ["--ci", "--repeat", "2"], ["--ci", "--enforce-all"]])
def test_recordings_alone_never_end_a_replay_with_0_or_with_1(
    two_graders: tuple, plays_back: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], flags: list[str]
) -> None:
    taskset, cases_dir, _ = two_graders
    runs = tmp_path / "runs"
    args = ["replay", str(cases_dir), "--taskset", str(taskset), "--runs-dir", str(runs), "--harbor", plays_back]

    code = main([*args, *flags])

    record = json.loads(newest(runs).read_text())
    assert code == replay.EXIT_UNDETERMINED
    assert {row["status"] for row in record["results"]} == {replay.UNDETERMINED}
    assert record["execution"]["recordings"] == "refused" and record["execution"]["fresh_runs"] == 0
    assert record["coverage"]["independent_confirmations"] == 0
    assert "fresh trials are required" in capsys.readouterr().out


def test_a_simulation_says_so_on_its_first_line_and_in_its_record(
    two_graders: tuple, plays_back: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taskset, cases_dir, _ = two_graders
    runs = tmp_path / "runs"
    args = ["replay", str(cases_dir), "--taskset", str(taskset), "--runs-dir", str(runs), "--harbor", plays_back]

    code = main([*args, "--ci", "--simulation"])

    record = json.loads(newest(runs).read_text())
    by_case = {row["case_id"].split("/")[1]: (row["status"], row["confirmed"]) for row in record["results"]}
    assert code == replay.EXIT_REGRESSION and by_case["only-a"] == (replay.FAIL, False)
    assert record["execution"]["recordings"] == "simulated" and record["coverage"]["independent_confirmations"] == 0
    assert capsys.readouterr().out.startswith("SIMULATION:")


def test_a_simulation_in_which_every_trial_was_run_now_is_not_called_one(
    make_task: Callable, make_case: Callable, replay_args: Callable, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: with no recording played, the report still said nothing below was evidence."""
    taskset = make_task()
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset)

    assert main(replay_args(cases_dir, taskset, "--simulation")) == replay.EXIT_OK

    assert "SIMULATION" not in capsys.readouterr().out
    file = newest(tmp_path / "runs")
    assert main(["compare", "--base-results", str(file), "--head-results", str(file), "--ci"]) == replay.EXIT_OK


# ---- compare ----


@pytest.mark.parametrize("flags", [[], ["--ci"], ["--require-head-pass"]])
def test_compare_refuses_two_simulations_unless_it_is_asked_for_one(
    simulated: list[Path], capsys: pytest.CaptureFixture[str], flags: list[str]
) -> None:
    """Regression: `compare --ci` exited 1, "4 regressions", on records with no trial in them."""
    base, head = simulated

    code = main(["compare", "--base-results", str(base), "--head-results", str(head), *flags])

    said = capsys.readouterr()
    assert code == replay.EXIT_UNDETERMINED
    assert "regression" not in said.out and "--simulation" in said.err


@pytest.mark.parametrize("flags", [[], ["--ci"]])
def test_compare_of_two_simulations_is_one_itself_and_says_so(
    simulated: list[Path], tmp_path: Path, capsys: pytest.CaptureFixture[str], flags: list[str]
) -> None:
    base, head = simulated
    output = tmp_path / "comparison.json"
    saved = ["--base-results", str(base), "--head-results", str(head), "--output", str(output)]

    code = main(["compare", *saved, "--simulation", *flags])

    comparison = json.loads(output.read_text())
    changes = {change["case_id"].split("/")[1]: change["change"] for change in comparison["changes"]}
    assert code == replay.EXIT_REGRESSION and changes["only-a"] == "regression"
    assert comparison["simulation"] is True
    assert capsys.readouterr().out.lstrip().startswith("SIMULATION:")


@pytest.mark.parametrize(
    ("flags", "code", "recordings"),
    [(["--ci"], replay.EXIT_UNDETERMINED, "refused"), (["--ci", "--simulation"], replay.EXIT_REGRESSION, "simulated")],
)
def test_comparing_two_revisions_on_recordings_is_no_regression_unless_it_is_a_simulation(
    two_graders: tuple, plays_back: str, tmp_path: Path, flags: list[str], code: int, recordings: str
) -> None:
    taskset, cases_dir, sound = two_graders
    runs = tmp_path / "runs"
    args = ["compare", str(cases_dir), "--taskset", str(taskset), "--runs-dir", str(runs), "--harbor", plays_back]

    assert main([*args, "--base", sound, *flags]) == code

    made = [json.loads(file.read_text())["execution"]["recordings"] for file in runs.glob("*/results.json")]
    assert made == [recordings, recordings]


def test_a_record_from_before_runs_said_what_they_were_is_not_vouched_for(capsys: pytest.CaptureFixture[str]) -> None:
    """A 0.1.0 record does not say whether a run was a trial or a recording. That is not the same as none."""
    saved = ["--base-results", str(OLD_RECORD), "--head-results", str(OLD_RECORD)]

    assert main(["compare", *saved]) == replay.EXIT_OK
    capsys.readouterr()
    assert main(["compare", *saved, "--ci"]) == replay.EXIT_UNDETERMINED

    assert "does not say whether its runs were trials" in capsys.readouterr().out


@pytest.mark.parametrize("flag", ["--allow-reward-only", "--require-complete-reports", "--enforce-all", "--repeat=2"])
def test_compare_of_saved_records_refuses_an_option_that_only_a_replay_can_obey(
    simulated: list[Path], capsys: pytest.CaptureFixture[str], flag: str
) -> None:
    """Regression: every replay option was accepted with saved records, and ignored."""
    base, head = simulated

    code = main(["compare", "--base-results", str(base), "--head-results", str(head), "--simulation", flag])

    assert code == replay.EXIT_UNDETERMINED
    assert f"{flag.split('=')[0]} changes how a replay is made" in capsys.readouterr().err


# ---- a record that does not agree with itself ----


def _no_recordings_in_the_header(record: dict) -> None:
    record["execution"]["recorded_runs"] = 0


def _no_count_in_the_header(record: dict) -> None:
    del record["execution"]["recorded_runs"]


def _a_count_that_is_text(record: dict) -> None:
    record["execution"]["recorded_runs"] = str(record["execution"]["recorded_runs"])


def _a_count_that_is_not_whole(record: dict) -> None:
    record["execution"]["recorded_runs"] = float(record["execution"]["recorded_runs"])


def _fresh_runs_that_were_not(record: dict) -> None:
    record["execution"]["fresh_runs"] = record["execution"]["recorded_runs"]


def _runs_that_do_not_say(record: dict) -> None:
    for run in record["results"][-1]["runs"]:
        del run["observation"]["recorded"]


def _runs_that_do_not_say_and_counts_to_match(record: dict) -> None:
    """Every count is made to agree with runs that say nothing: only the missing marks give the record away."""
    for row in record["results"]:
        for run in row["runs"]:
            del run["observation"]["recorded"]
        row["distribution"]["fresh"], row["distribution"]["recorded"] = 0, 0
        row["independent"], row["confirmed"] = 0, False
    record["execution"]["fresh_runs"], record["execution"]["recorded_runs"] = record["execution"]["runs_made"], 0


def _a_row_that_counts_them_fresh(record: dict) -> None:
    spread = record["results"][-1]["distribution"]
    spread["fresh"], spread["recorded"] = spread["recorded"], 0


def _a_row_confirmed_by_nothing(record: dict) -> None:
    record["results"][-1]["confirmed"] = True


def _a_row_whose_counts_are_not_numbers(record: dict) -> None:
    record["results"][-1]["independent"], record["results"][-1]["confirmed"] = True, 7


def _no_runs_listed(record: dict) -> None:
    """Regression: with `runs` gone from every row, nothing was left to count, and no count was checked."""
    for row in record["results"]:
        del row["runs"]


EDITS = [
    _no_runs_listed,
    _no_recordings_in_the_header,
    _no_count_in_the_header,
    _a_count_that_is_text,
    _a_count_that_is_not_whole,
    _fresh_runs_that_were_not,
    _runs_that_do_not_say,
    _runs_that_do_not_say_and_counts_to_match,
    _a_row_that_counts_them_fresh,
    _a_row_confirmed_by_nothing,
    _a_row_whose_counts_are_not_numbers,
]


@pytest.mark.parametrize("edit", EDITS, ids=lambda edit: edit.__name__.strip("_"))
def test_a_record_edited_to_hide_its_recordings_is_refused(
    simulated: list[Path], tmp_path: Path, capsys: pytest.CaptureFixture[str], edit: Callable[[dict], None]
) -> None:
    """Regression: with `recorded_runs` set to 0 and nothing else changed, `compare --ci` exited 0, "fixed 4"."""
    record = json.loads(simulated[1].read_text())
    assert records.check(record) is record
    edit(record)
    edited = tmp_path / "edited.json"
    edited.write_text(json.dumps(record))

    with pytest.raises(records.RecordError, match="record cannot be used"):
        records.check(record)
    for flags in ([], ["--ci"], ["--simulation"]):
        saved = ["--base-results", str(edited), "--head-results", str(edited)]
        assert main(["compare", *saved, *flags]) == replay.EXIT_UNDETERMINED
    assert main(["export", str(edited)]) == replay.EXIT_UNDETERMINED
    assert "record cannot be used" in capsys.readouterr().err


def test_a_defect_is_never_closed_on_runs_that_do_not_say_they_were_trials(
    make_task: Callable, make_case: Callable, plays_back: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: with the mark deleted from a simulated record's runs, `cases resolve` exited 0."""
    taskset = make_task(grader=GRADE_ONLY_A)
    cases_dir = make_case("only-a", "invalid", SOLVE_ONLY_A, taskset, known_defect=DEFECT)
    (taskset / "tasks" / TASK_NAME / "tests" / "test.sh").write_text(GRADE_BOTH_FILES)  # the grader is fixed
    runs = tmp_path / "runs"
    args = ["replay", str(cases_dir), "--taskset", str(taskset), "--runs-dir", str(runs), "--harbor", plays_back]
    main([*args, "--simulation"])
    file = newest(runs)
    record = json.loads(file.read_text())
    row = record["results"][-1]
    assert (row["status"], row["confirmed"]) == (replay.FIXED, False)
    resolve = ["cases", "resolve", str(cases_dir), f"{TASK_NAME}/only-a", "--by", "A. Maintainer", "--results"]
    capsys.readouterr()

    assert main([*resolve, str(file)]) == replay.EXIT_UNDETERMINED
    assert "fewer than 2 runs of the case made afresh (3 were recordings played back)" in capsys.readouterr().err

    for run in row["runs"]:
        del run["observation"]["recorded"]
    assert "fewer than 2 runs of the case made afresh" in resolution._quality_problem(
        cases.load_cases(cases_dir)[0], row
    )
    assert "known_defect" in (cases_dir / TASK_NAME / "only-a" / "case.toml").read_text()


def test_an_export_copies_a_count_only_if_it_is_one(simulated: list[Path]) -> None:
    record = json.loads(simulated[1].read_text())
    as_written = meta.export(record)["results"][-1]
    assert (as_written["independent"], as_written["confirmed"]) == (0, False)  # kept, where they are counts
    assert as_written["runs"][0]["recorded"] is True and as_written["distribution"]["recorded"] == 3
    smuggled = "reviewer Jane Doe, /srv/private/notes.txt"
    record["execution"]["recordings"] = record["coverage"]["independent_confirmations"] = smuggled
    row = record["results"][-1]
    row["independent"], row["confirmed"], row["distribution"]["fresh"] = True, 7, smuggled
    row["runs"][0]["observation"]["recorded"] = row["runs"][0]["evidence"] = row["runs"][0]["verdict"] = smuggled

    shared = meta.export(record)  # straight to the export, past the check that would have refused the record

    assert smuggled not in json.dumps(shared)
    out = shared["results"][-1]
    assert (out["independent"], out["confirmed"]) == (None, None)
    assert shared["execution"]["recorded_runs"] == record["execution"]["recorded_runs"]


# ---- a grader that writes no test report ----


@pytest.mark.parametrize(
    ("flags", "code", "outcome"),
    [
        ([], replay.EXIT_UNDETERMINED, replay.INCONCLUSIVE),
        (["--allow-reward-only"], replay.EXIT_OK, replay.CORRECT_ACCEPT),
        (["--allow-reward-only", "--require-complete-reports"], replay.EXIT_UNDETERMINED, replay.INCONCLUSIVE),
    ],
)
def test_a_bare_reward_is_believed_only_where_that_was_asked_for_and_never_as_a_complete_report(
    make_task: Callable,
    make_case: Callable,
    writes_no_report: str,
    tmp_path: Path,
    flags: list[str],
    code: int,
    outcome: str,
) -> None:
    """Regression: with complete reports required, no report at all passed where one skipped test did not."""
    taskset = make_task()
    cases_dir = make_case("good", "valid", SOLVE_BOTH_FILES, taskset)
    runs = tmp_path / "runs"
    args = ["replay", str(cases_dir), "--taskset", str(taskset), "--runs-dir", str(runs), "--harbor", writes_no_report]

    assert main([*args, *flags]) == code

    record = json.loads(newest(runs).read_text())
    assert record["results"][0]["outcome"] == outcome
    assert record["execution"]["require_test_evidence"] is ("--allow-reward-only" not in flags)


def test_a_simulation_passed_off_as_an_older_record_with_no_runs_is_refused_where_fresh_trials_are_required(
    simulated: list[Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: a simulated record with its schema set to 3, its runs deleted and the counts only schema 4
    has removed. `compare --ci` exited 0, "stable correct": with no run listed, nothing said a run was a recording."""
    record = json.loads(simulated[0].read_text())
    record["schema_version"] = 3
    for key in ("fresh_runs", "recorded_runs"):
        del record["execution"][key]
    for row in record["results"]:
        del row["runs"], row["independent"], row["confirmed"]
        del row["distribution"]["fresh"], row["distribution"]["recorded"]
    edited = tmp_path / "edited.json"
    edited.write_text(json.dumps(record))
    saved = ["--base-results", str(edited), "--head-results", str(edited)]

    under_ci, plain = main(["compare", *saved, "--ci"]), main(["compare", *saved])

    assert (under_ci, plain) == (replay.EXIT_UNDETERMINED, replay.EXIT_OK)  # before: 0 under --ci as well
    assert "does not say whether its runs were trials" in capsys.readouterr().out
