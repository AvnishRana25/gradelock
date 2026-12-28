"""Tests for the demo, its example tasks and the recorded Harbor trials it plays back without Docker."""

import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from gradelock import cases, demo, harbor, playback, replay
from gradelock.cli import main

TASKS = tuple(demo.task_names())
VARIANTS = ("sound", "weak", "strict", "broken")


def written_down(task: str, examples: Path | None = None) -> dict:
    """A task's file of literals: how each solution comes out under each grader, and what the comparisons say."""
    return json.loads(((examples or demo.EXAMPLES) / "expected" / f"{task}.json").read_text())


def expected_outcomes(variant: str) -> dict[str, str]:
    rows = {task: written_down(task)["outcomes"].get(variant, {}) for task in TASKS}
    return {f"{task}/{case}": outcome for task, cases_ in rows.items() for case, outcome in cases_.items()}


def expected_changes(pair: str, change: str) -> int:
    return sum(kind == change for task in TASKS for kind in written_down(task)["changes"].get(pair, {}).values())


@pytest.fixture
def examples(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of the bundled examples that a test may edit. The demo is pointed at it."""
    copy = tmp_path / "examples"
    shutil.copytree(demo.EXAMPLES, copy, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(demo, "EXAMPLES", copy)
    monkeypatch.setattr(demo, "RECORDINGS", copy / "recordings.json")
    return copy


def outcomes(out: Path, variant: str) -> dict[str, str]:
    (record,) = (out / "runs" / variant).glob("*/results.json")
    return {row["case_id"]: row["outcome"] for row in json.loads(record.read_text())["results"]}


def test_the_recorded_demo_shows_every_kind_of_result(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "demo"

    assert main(["demo", "--out", str(out)]) == demo.EXIT_AS_EXPECTED

    report = capsys.readouterr().out
    assert report.startswith("RECORDED TRIALS: this plays back Harbor ") and "Nothing is graded afresh" in report
    assert "demo: 16 of 16 scenarios came out as expected" in report
    assert " -P -m gradelock.playback " in report  # never imports from the folder the demo is run in
    for variant in (*VARIANTS, "reworded", "merged", "unrelated", "former"):
        shown_on = {case_id.split("/")[0] for case_id in outcomes(out, variant)}
        wanted = {
            case: outcome for case, outcome in expected_outcomes(variant).items() if case.split("/")[0] in shown_on
        }
        assert outcomes(out, variant) == wanted and wanted
    for kind in ("correct_accept", "correct_reject", "false_accept", "false_reject", "inconclusive", "stale"):
        assert kind in report
    # What the runs are evidence of, apart from the verdict: each kind the bundled graders can show.
    for evidence in ("requirement verified", "outcome verified", "unrelated failure", "required test missing"):
        assert evidence in report
    assert "REGRESSION" in report and "requirements not met:" in report
    changes = json.loads((out / "comparison-sound-to-weak.json").read_text())
    regressions = expected_changes("sound-to-weak", "regression")
    assert regressions >= len(TASKS)  # every task's weak grader gives full marks to something wrong
    assert sum(change["change"] == "regression" for change in changes["changes"]) == regressions
    assert changes["exit_code"] == 1
    fixed = json.loads((out / "comparison-weak-to-sound.json").read_text())
    assert (fixed["summary"]["fixed"], fixed["summary"]["regressions"], fixed["exit_code"]) == (regressions, 0, 0)
    corrected = json.loads((out / "comparison-former-to-sound.json").read_text())
    assert (corrected["summary"]["fixed"], corrected["summary"]["regressions"], corrected["exit_code"]) == (2, 0, 0)
    assert {change["case_id"] for change in corrected["changes"] if change["change"] == "fixed"} == {
        "ledger-replay/adds-a-total-row",
        "ledger-replay/drops-zero-balances",
    }
    apart = json.loads((out / "comparison-sound-to-strict-evidence.json").read_text())
    every_row = len(expected_outcomes("sound"))
    assert (apart["summary"]["comparable"], apart["summary"]["incompatible"], apart["exit_code"]) == (0, every_row, 2)
    # Every comparison here is between simulated runs, and says so where nobody can miss it.
    assert all(file["simulation"] is True for file in (changes, fixed, corrected))  # each comparison says what it is
    # The last thing on the screen is one line for each scenario.
    recap = report[report.index("what each scenario's command did") :]
    assert "   2  a weak grader" in recap and "exit 1  as expected" in recap and "NOT AS EXPECTED" not in recap


def test_the_brief_demo_shows_what_each_scenario_proved_and_none_of_the_reports(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    assert main(["demo", "--brief", "--out", str(tmp_path / "demo")]) == demo.EXIT_AS_EXPECTED

    shown = capfd.readouterr()
    assert "demo: 16 of 16 scenarios came out as expected" in shown.out
    assert "=== 5 of 16: a rejection for another reason ===" in shown.out and "exit 2  as expected" in shown.out
    assert "summary:" not in shown.out and "running" not in shown.err  # no command's own report
    assert len(shown.out.splitlines()) < 8 * 16  # a few lines for each scenario, and the table at the end


def test_a_recording_played_back_is_never_passed_off_as_a_trial_run_now(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The weak grader's FAIL is confirmed by playing one recording a second time. That must be said."""
    out = tmp_path / "demo"
    main(["demo", "--out", str(out), "--task", "csv-dedupe"])

    (results_file,) = (out / "runs" / "weak").glob("*/results.json")
    record = json.loads(results_file.read_text())

    failed = next(row for row in record["results"] if row["status"] == replay.FAIL)
    assert (failed["distribution"]["runs"], failed["distribution"]["recorded"]) == (2, 2)
    assert (failed["independent"], failed["confirmed"]) == (0, False)  # no trial was run: nothing is confirmed
    assert all(run["observation"]["recorded"] for row in record["results"] for run in row["runs"])
    made = record["execution"]["runs_made"]
    assert record["execution"]["recorded_runs"] == made > 0 and record["execution"]["fresh_runs"] == 0
    # The weak grader lets two wrong solutions through (keeps-last, sorted-by-address): two findings, neither confirmed.
    assert record["execution"]["recordings"] == "simulated" and record["coverage"]["unconfirmed_findings"] == 2
    told = capsys.readouterr().out
    assert f"({made} runs, {made} of them recordings played back and not trials run now; a recording shows what" in told
    assert "SIMULATION: recordings played back are given a status as if they were trials (--simulation)" in told
    capsys.readouterr()
    assert main(["export", str(results_file)]) == 0
    assert '"recorded": true' in capsys.readouterr().out  # and an export still says so


def test_the_recorded_demo_can_run_on_one_task(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "demo"

    assert main(["demo", "--task", "ini-merge", "--out", str(out)]) == demo.EXIT_AS_EXPECTED

    assert set(outcomes(out, "weak")) == {f"ini-merge/{case}" for case in written_down("ini-merge")["outcomes"]["weak"]}
    assert "11 of 11" in capsys.readouterr().out  # the graders only one other task has are left out


def test_the_demo_notices_when_a_result_is_not_the_expected_one(
    examples: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The outcomes come from replaying the trials, not from the table. Change the table and the demo fails."""
    expected = written_down("csv-dedupe", examples)
    expected["outcomes"]["weak"]["keeps-last"] = "correct_reject"
    expected["changes"]["sound-to-weak"]["keeps-last"] = "stable_correct"
    (examples / "expected" / "csv-dedupe.json").write_text(json.dumps(expected))

    assert main(["demo", "--task", "csv-dedupe", "--out", str(tmp_path / "demo")]) == demo.EXIT_UNEXPECTED

    report = capsys.readouterr().out
    assert "NOT AS EXPECTED: csv-dedupe/keeps-last: false_accept, expected correct_reject" in report
    assert "NOT AS EXPECTED: csv-dedupe/keeps-last: regression, expected stable_correct" in report
    assert "12 of 14 scenarios came out as expected" in report


def test_a_solution_edited_since_the_recording_gets_no_verdict_at_all(
    examples: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A recording belongs to the exact files it graded. For anything else there is nothing to play back."""
    reference = examples / "tasks" / "csv-dedupe" / "solution" / "solve.sh"
    reference.write_text(reference.read_text() + "# one more line\n")
    out = tmp_path / "demo"

    assert main(["demo", "--task", "csv-dedupe", "--out", str(out)]) == demo.EXIT_UNEXPECTED

    assert outcomes(out, "sound")["csv-dedupe/(reference)"] == replay.INFRA_FAILURE
    assert "no Harbor run of exactly this task and solution was recorded" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("arguments", "words"),
    [
        (["--task", "no-such-task"], "no such bundled task: no-such-task"),
        (["--record"], "--record needs --docker"),
    ],
)
def test_the_demo_refuses_what_it_cannot_do(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: list[str], words: str
) -> None:
    assert main(["demo", "--out", str(tmp_path / "demo"), *arguments]) == demo.EXIT_COULD_NOT_RUN

    assert words in capsys.readouterr().err and not (tmp_path / "demo").exists()


def test_the_demo_never_writes_into_a_folder_that_holds_another_demo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "demo"
    assert main(["demo", "--task", "ini-merge", "--out", str(out)]) == demo.EXIT_AS_EXPECTED

    assert main(["demo", "--task", "ini-merge", "--out", str(out)]) == demo.EXIT_COULD_NOT_RUN

    assert "already holds a demo" in capsys.readouterr().err


def test_the_real_demo_says_so_when_docker_is_not_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(demo, "_docker_is_running", lambda: False)

    assert main(["demo", "--docker", "--out", str(tmp_path / "demo")]) == demo.EXIT_COULD_NOT_RUN

    assert "Docker is not running" in capsys.readouterr().err


def test_a_copy_without_recordings_says_how_to_make_real_trials(
    examples: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (examples / "recordings.json").unlink()

    assert main(["demo", "--out", str(tmp_path / "demo")]) == demo.EXIT_COULD_NOT_RUN

    assert "gradelock demo --docker" in capsys.readouterr().err


def test_the_real_demo_runs_the_same_commands_with_real_harbor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_harbor: str
) -> None:
    """With --docker the scenarios are the same and nothing is played back. Harbor itself is stood in for here."""
    monkeypatch.setattr(demo, "_docker_is_running", lambda: True)
    seen: list[list[str]] = []

    def invoke(arguments: list[str]) -> int:
        seen.append(arguments)
        return 0

    assert demo.run(invoke, docker=True, out=tmp_path / "demo") == demo.EXIT_UNEXPECTED  # nothing really ran

    assert [arguments[0] for arguments in seen] == ["replay"] * 7 + ["compare"] * 2
    assert all("--build" in arguments and "--harbor" not in arguments for arguments in seen[:7])
    assert not any("--simulation" in arguments for arguments in seen)  # a real trial is never called a simulation
    assert sorted(path.name for path in (tmp_path / "demo" / "tasksets" / "sound" / "tasks").iterdir()) == [
        "csv-dedupe"
    ]


def test_an_interrupted_demo_stops_there_and_records_nothing(
    examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An interrupted replay exits 2 and leaves a partial record. Seen with real Harbor: the demo took the 2 for
    one scenario's result and started the next grader, so stopping it took one interrupt per grader."""
    monkeypatch.setattr(demo, "_docker_is_running", lambda: True)
    recordings = (examples / "recordings.json").read_bytes()
    seen: list[list[str]] = []

    def interrupted(arguments: list[str]) -> int:
        seen.append(arguments)
        run_dir = Path(arguments[arguments.index("--runs-dir") + 1]) / "20261227T000000-abcdef"
        run_dir.mkdir(parents=True)
        (run_dir / "results.partial.json").write_text("{}")
        return replay.EXIT_UNDETERMINED

    code = demo.run(interrupted, docker=True, tasks=["csv-dedupe"], out=tmp_path / "demo", record=True)

    assert code == demo.EXIT_COULD_NOT_RUN
    assert len(seen) == 1  # no second grader was started
    assert "interrupted" in capsys.readouterr().err
    assert (examples / "recordings.json").read_bytes() == recordings  # half a task's trials replace nothing


def needed_digests(tmp_path: Path) -> set[str]:
    """The digest of every task-with-solution folder the full demo hands to Harbor."""
    demo.build(tmp_path / "built", TASKS)
    loaded = cases.load_cases(tmp_path / "built" / "cases")
    digests = set()
    for variant in (*VARIANTS, *demo.EXTRA_VARIANTS):
        for task in demo.tasks_with(variant, TASKS):
            task_dir = tmp_path / "built" / "tasksets" / variant / "tasks" / task
            # Under the broken grader the reference is not accepted, so no case is ever run.
            solutions = [] if variant == "broken" else [case.path for case in loaded if case.task == task]
            for number, solution in enumerate([task_dir / "solution", *solutions]):
                work = harbor.assemble_task(task_dir, solution, tmp_path / "work" / variant / task / str(number))
                digests.add(cases.tree_digest(work))
    return digests


def test_the_recordings_are_exactly_the_trials_the_demo_needs(tmp_path: Path) -> None:
    """One recording for every trial the demo plays back, and none left over from files that have since changed."""
    recorded = json.loads(demo.RECORDINGS.read_text())

    assert set(recorded["trials"]) == needed_digests(tmp_path)
    assert recorded["harbor"] == "0.31.0"


def test_the_recordings_hold_verdict_data_only(tmp_path: Path) -> None:
    text = demo.RECORDINGS.read_text()
    recorded = json.loads(text)

    for private in ("/Users/", "/home/", "/private/", "/tmp/", "trial_dir", "stdout", "started_at", "traceback"):
        assert private not in text
    assert set(recorded) == {"about", "harbor", "recorded_at", "host", "trials"}
    for trial in recorded["trials"].values():
        assert set(trial) == {"task", "run", "result", "reports", "exit_code"}
        assert set(trial["result"]) == {"verifier_result", "exception_info", "reward_valid"}


def test_a_recording_keeps_only_what_gradelock_reads_from_a_trial(tmp_path: Path) -> None:
    verifier = tmp_path / "verifier"
    verifier.mkdir()
    report = {"results": {"tests": [{"name": "checks.py::test_a", "status": "passed", "trace": "/Users/someone/x"}]}}
    (verifier / "ctrf.json").write_text(json.dumps(report))
    (tmp_path / "exit-code.txt").write_text("3\n")
    result = {
        "verifier_result": {"rewards": {"reward": 0.0}, "stdout": "/Users/someone/logs"},
        "exception_info": {"exception_type": "E", "exception_message": "m", "exception_traceback": "/Users/someone"},
        "trial_uri": "file:///Users/someone/trial",
    }

    kept = playback.trial_record(result, verifier, tmp_path / "exit-code.txt")

    assert kept == {
        "result": {
            "verifier_result": {"rewards": {"reward": 0.0}},
            "exception_info": {"exception_type": "E", "exception_message": "m"},
            "reward_valid": True,
        },
        "reports": {"ctrf.json": {"results": {"tests": [{"name": "checks.py::test_a", "status": "passed"}]}}},
        "exit_code": "3",
    }


def test_a_played_back_trial_reads_exactly_like_the_one_that_was_recorded(tmp_path: Path) -> None:
    recorded = {
        "result": {"verifier_result": {"rewards": {"reward": 0.0}}, "exception_info": None, "reward_valid": True},
        "reports": {"ctrf.json": {"results": {"tests": [{"name": "checks.py::test_a", "status": "failed"}]}}},
        "exit_code": None,
    }

    playback.write_trial(tmp_path / "job" / "task__recorded", recorded)
    seen = harbor.read_trial(tmp_path / "job", seconds=0.0, harbor_output="")

    assert (seen.reward, seen.tests, seen.solution_exit_code) == (0.0, (("checks.py::test_a", "failed"),), 0)


def test_harvest_finds_each_trial_by_the_digest_of_what_it_graded(make_task: Callable, tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    task_dir = make_task() / "tasks" / "two-files"
    work = harbor.assemble_task(task_dir, task_dir / "solution", run_dir / "work" / "two-files--reference-1")
    playback.write_trial(
        run_dir / "harbor" / "two-files--reference-1" / "two-files__abc",
        {"result": {"verifier_result": {"rewards": {"reward": 1.0}}}, "reports": {}, "exit_code": None},
    )

    harvested = demo.harvest(run_dir)

    assert list(harvested) == [cases.tree_digest(work)]
    assert harvested[cases.tree_digest(work)]["run"] == "two-files--reference-1"


def test_recording_a_task_again_replaces_what_was_recorded_for_it_and_for_no_other_task(
    examples: Path, make_task: Callable, tmp_path: Path
) -> None:
    """A recording is found by the digest of the files it graded. Once a task's files change, its old
    recordings can never be played back again, and they must not stay in the file for ever."""
    earlier = {"old-digest": {"task": "two-files"}, "another-task": {"task": "csv-dedupe"}}
    (examples / "recordings.json").write_text(json.dumps({"trials": earlier}))
    run_dir = tmp_path / "out" / "runs" / "sound" / "20261227T000000-abc123"
    task_dir = make_task() / "tasks" / "two-files"
    work = harbor.assemble_task(task_dir, task_dir / "solution", run_dir / "work" / "two-files--reference-1")
    playback.write_trial(
        run_dir / "harbor" / "two-files--reference-1" / "two-files__abc",
        {"result": {"verifier_result": {"rewards": {"reward": 1.0}}}, "reports": {}, "exit_code": None},
    )

    demo._save_recordings(tmp_path / "out", ["two-files"])

    kept = json.loads((examples / "recordings.json").read_text())["trials"]
    assert set(kept) == {cases.tree_digest(work), "another-task"}


@pytest.mark.parametrize(
    ("exception", "kept"),
    [("AgentTimeoutError", 0), ("VerifierTimeoutError", 0), (harbor.SOLUTION_EXIT_EXCEPTION, 1)],
)
def test_a_trial_harbor_marked_as_failed_is_never_kept_as_a_recording(
    make_task: Callable, tmp_path: Path, exception: str, kept: int
) -> None:
    """Seen while recording on a busy machine: a trial hit a time limit with a reward of 1 already written.
    Played back, it would have stood for the grader's answer. A solution script that exits with an error is
    another matter: that is what the trial showed, and Harbor still grades it."""
    run_dir = tmp_path / "run"
    task_dir = make_task() / "tasks" / "two-files"
    harbor.assemble_task(task_dir, task_dir / "solution", run_dir / "work" / "two-files--reference-1")
    failed = {"exception_info": {"exception_type": exception}, "verifier_result": {"rewards": {"reward": 1.0}}}
    playback.write_trial(
        run_dir / "harbor" / "two-files--reference-1" / "two-files__abc",
        {"result": failed, "reports": {}, "exit_code": None},
    )

    assert len(demo.harvest(run_dir)) == kept


def test_the_example_tasks_are_what_the_readme_says_they_are() -> None:
    loaded = cases.load_cases(demo.EXAMPLES / "cases")

    assert len(TASKS) >= 3 and len(loaded) >= 14
    for task in TASKS:
        table = written_down(task)["outcomes"]
        ids = {case.id.split("/")[1] for case in loaded if case.task == task} | {"(reference)"}
        assert all(set(table[variant]) == ids for variant in table) and set(VARIANTS) <= set(table)
        claims = [case.validity for case in loaded if case.task == task]
        assert claims.count("valid") >= 1 and claims.count("invalid") >= 2
        # The sound grader is right about every solution, the weak one accepts something wrong, the strict one
        # rejects something right, and the broken one says nothing.
        assert set(table["sound"].values()) == {"correct_accept", "correct_reject"}
        assert "false_accept" in table["weak"].values() and "false_reject" not in table["weak"].values()
        assert "false_reject" in table["strict"].values() and "false_accept" not in table["strict"].values()
        assert set(table["broken"].values()) == {"inconclusive"}
    # Enforced, and honest about it: nobody is named as having reviewed a case no person judged.
    assert all((case.review_status, case.trusted, case.reviewed_by) == ("synthetic", True, "") for case in loaded)
    runners = {(demo.EXAMPLES / "tasks" / task / "tests" / "runner.py").read_text() for task in TASKS}
    assert len(runners) == 1


@pytest.fixture
def played_back(tmp_path: Path) -> list[str]:
    """`gradelock replay` on the bundled cases and their sound graders, with the recordings standing in for Harbor."""
    demo.build(tmp_path / "laid-out", ["ledger-replay"])
    stand_in = f"{sys.executable} -P -m gradelock.playback {demo.RECORDINGS}"
    taskset = str(tmp_path / "laid-out" / "tasksets" / "sound")
    return ["replay", str(tmp_path / "laid-out" / "cases"), "--taskset", taskset, "--harbor", stand_in]


def record_of(runs: Path) -> dict:
    (results,) = runs.glob("*/results.json")
    return json.loads(results.read_text())


def test_a_gate_never_goes_green_on_recordings(
    played_back: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Found by an outside audit of 0.2.0: this command, on recordings alone, exited 0."""
    strictest = ["--ci", "--require-test-evidence", "--require-complete-reports"]

    code = main([*played_back, *strictest, "--runs-dir", str(tmp_path / "runs")])

    told = capsys.readouterr().out
    record = record_of(tmp_path / "runs")
    assert code == replay.EXIT_UNDETERMINED
    assert "fresh trials are required, and 3 of the 3 runs were recordings played back" in told
    assert {row["outcome"] for row in record["results"]} == {replay.INCONCLUSIVE}
    assert record["policy"]["require_fresh_trials"] is True and record["execution"]["recordings"] == "refused"
    assert record["coverage"]["independent_confirmations"] == 0


def test_without_ci_a_recording_is_no_verdict_either(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    demo.build(tmp_path / "laid-out", ["ledger-replay"])
    stand_in = f"{sys.executable} -P -m gradelock.playback {demo.RECORDINGS}"
    weak = str(tmp_path / "laid-out" / "tasksets" / "weak")
    arguments = ["replay", str(tmp_path / "laid-out" / "cases"), "--taskset", weak, "--harbor", stand_in]

    code = main([*arguments, "--runs-dir", str(tmp_path / "runs")])

    record = record_of(tmp_path / "runs")
    by_case = {row["case_id"].split("/")[1]: row for row in record["results"]}
    assert code == replay.EXIT_UNDETERMINED  # not 1 and not 0: the weak grader's recordings show nothing now
    assert {row["outcome"] for row in by_case.values()} == {replay.INCONCLUSIVE}
    assert by_case["(reference)"]["runs"][0]["evidence"] == harbor.RECORDING_REFUSED
    assert record["coverage"]["independent_confirmations"] == 0 and record["execution"]["recordings"] == "refused"
    assert "a recording played back, not a trial run now" in capsys.readouterr().out


def test_a_declared_simulation_is_marked_in_the_report_the_record_the_summary_and_every_comparison(
    played_back: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary.md"
    for side in ("base", "head"):
        runs = ["--runs-dir", str(tmp_path / side), "--summary", str(summary)]
        assert main([*played_back, "--ci", "--simulation", *runs]) == replay.EXIT_OK
    told = capsys.readouterr().out
    record = record_of(tmp_path / "head")
    results = [str(next((tmp_path / side).glob("*/results.json"))) for side in ("base", "head")]

    saved = ["--base-results", results[0], "--head-results", results[1], "--summary", str(summary)]
    unasked = main(["compare", *saved, "--ci"])
    refusal = capsys.readouterr().err
    asked = main(["compare", *saved, "--ci", "--simulation"])
    compared = capsys.readouterr().out

    assert told.count("SIMULATION: recordings played back are given a status as if they were trials") == 2
    assert summary.read_text().count("**SIMULATION: recordings played back are given a status") == 2
    assert record["execution"]["recordings"] == "simulated" and record["policy"]["require_fresh_trials"] is False
    assert (record["execution"]["fresh_runs"], record["execution"]["recorded_runs"]) == (0, 9)
    assert record["coverage"]["independent_confirmations"] == 0
    assert unasked == replay.EXIT_UNDETERMINED
    assert "the head record gives a verdict to 9 recordings played back, of 9 runs" in refusal
    assert asked == replay.EXIT_OK and compared.lstrip().startswith("SIMULATION:")
    assert "base against head (SIMULATION: no evidence about a grader as it is now)" in summary.read_text()


def test_two_options_that_contradict_each_other_are_refused_before_anything_runs(
    played_back: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    flags = ["--allow-reward-only", "--require-test-evidence"]

    assert main([*played_back, *flags, "--runs-dir", str(tmp_path / "runs")]) == replay.EXIT_UNDETERMINED

    assert "ask for opposite things" in capsys.readouterr().err and not (tmp_path / "runs").exists()
