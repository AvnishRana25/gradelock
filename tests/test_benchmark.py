"""The benchmark's numbers are counted against tables written by hand, never against Gradelock's own answer."""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

BENCHMARKS = Path(__file__).parent.parent / "benchmarks"
WRITTEN_DOWN = {
    "outcomes": {
        "sound": {"(reference)": "correct_accept", "good": "correct_accept", "bad": "correct_reject"},
        "weak": {"(reference)": "correct_accept", "good": "correct_accept", "bad": "false_accept"},
        "broken": {"(reference)": "inconclusive", "good": "inconclusive", "bad": "inconclusive"},
    }
}


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("summarize", BENCHMARKS / "summarize.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def summarize(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The script, reading a tiny table of its own in place of the bundled examples'."""
    module = load()
    (tmp_path / "examples" / "expected").mkdir(parents=True)
    (tmp_path / "examples" / "expected" / "tiny.json").write_text(json.dumps(WRITTEN_DOWN))
    monkeypatch.setattr(module, "EXAMPLES", tmp_path / "examples")
    return module


def row(case: str, outcome: str, status: str, seconds: tuple[float, ...], confirmed: bool = True) -> dict:
    runs = [{"evidence": "verified", "seconds": second} for second in seconds]
    return {"case_id": f"tiny/{case}", "outcome": outcome, "status": status, "confirmed": confirmed, "runs": runs}


def a_pass(folder: Path, graders: dict[str, list[dict]], recorded: int = 0) -> Path:
    """One pass as `--collect` keeps it: <pass>/<task>/<grader>.json. Returns the folder that holds the passes."""
    for grader, rows in graders.items():
        record = {
            "started_at": "2026-12-27T10:00:00Z",
            "finished_at": "2026-12-27T10:05:00Z",
            "gradelock": {"version": "0.3.0"},
            "harbor": {"version": "0.31.0"},
            "host": {"machine": "arm64"},
            "execution": {"recorded_runs": recorded},
            "results": rows,
        }
        (folder / "tiny").mkdir(parents=True, exist_ok=True)
        (folder / "tiny" / f"{grader}.json").write_text(json.dumps(record))
    return folder.parent


FIRST = {
    "sound": [
        row("(reference)", "correct_accept", "pass", (10.0,)),
        row("good", "correct_accept", "pass", (11.0,)),
        row("bad", "false_accept", "FAIL", (12.0, 13.0, 14.0)),  # a sound grader that got one wrong
    ],
    "weak": [
        row("(reference)", "correct_accept", "pass", (10.0,)),
        row("good", "inconclusive", "undetermined", (20.0, 20.0, 20.0), confirmed=False),
        row("bad", "false_accept", "FAIL", (12.0, 13.0, 14.0)),  # the seeded defect, shown and confirmed
    ],
    "broken": [row(case, "inconclusive", "undetermined", (5.0,), confirmed=False) for case in ("good", "bad")],
}
SECOND = {
    **FIRST,
    "weak": [
        row("good", "correct_accept", "pass", (11.0,)),
        row("bad", "false_accept", "suspect", (12.0,), confirmed=False),  # seen once, and not confirmed
    ],
}


def test_every_result_is_set_against_the_table_written_by_hand(summarize: ModuleType, tmp_path: Path) -> None:
    a_pass(tmp_path / "kept" / "pass-1", FIRST)
    kept = a_pass(tmp_path / "kept" / "pass-2", SECOND)

    summary = summarize.summarize(kept)

    assert summary["corpus"] == {"tasks": 1, "cases": 2, "grader variants": 3, "results expected": 6}
    first, second = (one["by grader"] for one in summary["passes"])
    assert first == {
        "sound": {"results": 2, "seeded defects": 0, "as expected": 1, "false alarm": 1},
        "weak": {"results": 2, "seeded defects": 1, "no verdict": 1, "detected": 1},
        "broken": {"results": 2, "seeded defects": 0, "no verdict, as expected": 2},
    }
    assert second["weak"] == {"results": 2, "seeded defects": 1, "as expected": 1, "seen, not confirmed": 1}
    # The same six results by task, with the trials behind them: 8 rows and 14 trials, the reference's among them.
    assert summary["passes"][0]["by task"] == {
        "tiny": {
            "results": 6,
            "seeded defects": 1,
            "as expected": 1,
            "false alarm": 1,
            "no verdict": 1,
            "detected": 1,
            "no verdict, as expected": 2,
            "trials": 14,
            "trial seconds": 179,
        }
    }
    # Of the six results written down, all are in both passes, and one changed: the weak grader's valid case.
    assert summary["repeatability"] == {"results in every pass": 6, "same outcome in every pass": 5}


def test_a_result_missing_from_one_pass_counts_against_repeatability(summarize: ModuleType, tmp_path: Path) -> None:
    """Regression: a result one pass lacked was left out of the count, which then read "N of N"."""
    a_pass(tmp_path / "kept" / "pass-1", FIRST)
    kept = a_pass(tmp_path / "kept" / "pass-2", {"sound": FIRST["sound"], "weak": FIRST["weak"]})

    summary = summarize.summarize(kept)

    assert summary["corpus"]["results expected"] == 6
    assert summary["repeatability"] == {"results in every pass": 4, "same outcome in every pass": 4}
    assert "4 of the 6 results had the same outcome in both passes" in summarize.markdown(summary)
    assert "2 are not in every pass" in summarize.markdown(summary)


def test_one_pass_says_nothing_about_repeatability(summarize: ModuleType, tmp_path: Path) -> None:
    summary = summarize.summarize(a_pass(tmp_path / "kept" / "pass-1", FIRST))

    assert summary["repeatability"] is None
    assert "same outcome" not in summarize.markdown(summary)
    assert "One pass" in summarize.markdown(summary)


def test_a_case_that_never_ran_is_as_expected_only_where_the_reference_solution_was_to_get_no_verdict(
    summarize: ModuleType, tmp_path: Path
) -> None:
    """A grader that gives the reference solution no verdict holds every case back: for a broken grader that is
    what was written down. Where one case of a working grader was to get no verdict, a case held back because
    the session went wrong shows nothing about that grader."""
    table = {
        "broken": WRITTEN_DOWN["outcomes"]["broken"],
        "renamed": {"(reference)": "correct_accept", "good": "correct_accept", "bad": "inconclusive"},
    }
    (tmp_path / "examples" / "expected" / "tiny.json").write_text(json.dumps({"outcomes": table}))
    held_back = [row(case, "inconclusive", "undetermined", (), confirmed=False) for case in ("good", "bad")]
    reference = row("(reference)", "inconclusive", "undetermined", (5.0, 5.0), confirmed=False)
    graders = {"broken": [reference, *held_back], "renamed": [reference, *held_back]}

    (only,) = summarize.summarize(a_pass(tmp_path / "kept" / "pass-1", graders))["passes"]

    assert only["by grader"] == {
        "broken": {"results": 2, "seeded defects": 0, "no verdict, as expected": 2},
        "renamed": {"results": 2, "seeded defects": 0, "no verdict": 1, "unexpected: never ran": 1},
    }


def test_collecting_a_pass_again_keeps_nothing_of_the_earlier_collection(
    summarize: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a grader whose second run left no record was counted from the first run's."""
    monkeypatch.setattr(summarize.records, "check", lambda record: record)
    monkeypatch.setattr(summarize.meta, "export", lambda record: record)
    output = tmp_path / "bench" / "pass-1"
    for grader in ("sound", "weak"):
        (output / "tiny" / "runs" / grader / "20261227T100000Z").mkdir(parents=True)
        (output / "tiny" / "runs" / grader / "20261227T100000Z" / "results.json").write_text("{}")
    assert summarize.collect(output, tmp_path / "kept") == 2
    (output / "tiny" / "runs" / "weak" / "20261227T100000Z" / "results.json").unlink()  # the run again left none

    assert summarize.collect(output, tmp_path / "kept") == 1

    assert sorted(file.name for file in (tmp_path / "kept" / "pass-1" / "tiny").iterdir()) == ["sound.json"]


def test_trial_times_are_reported_as_they_were_measured(summarize: ModuleType, tmp_path: Path) -> None:
    (only,) = summarize.summarize(a_pass(tmp_path / "kept" / "pass-1", {"sound": FIRST["sound"]}))["passes"]

    assert only["time"] == {
        "trials": 5,
        "infrastructure failures": 0,
        "trial seconds in all": 60,
        "fastest": 10.0,
        "median": 12.0,
        "nine in ten under": 13.6,
        "slowest": 14.0,
    }
    assert (only["pass"], only["from"], only["harbor"]) == ("pass-1", "2026-12-27T10:00:00Z", ["0.31.0"])


def test_a_pass_that_holds_a_recording_is_refused(summarize: ModuleType, tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="recordings played back"):
        summarize.summarize(a_pass(tmp_path / "kept" / "pass-1", FIRST, recorded=1))


def test_the_tables_name_every_grader_and_say_how_repeatable_the_results_were(
    summarize: ModuleType, tmp_path: Path
) -> None:
    a_pass(tmp_path / "kept" / "pass-1", FIRST)
    tables = summarize.markdown(summarize.summarize(a_pass(tmp_path / "kept" / "pass-2", FIRST)))

    assert "| weak | 2 | 1 | 1 | 0 | 0 | 0 | 1 | - |" in tables
    assert "| tiny | 6 | 1 | 1 | 0 | 0 | 1 | 1 | 2 no verdict, as expected | 14 | 179 |" in tables
    assert "| sound | 2 | 0 | 0 | 0 | 0 | 1 | 0 | - |" in tables
    assert "| broken | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 2 no verdict, as expected |" in tables
    assert "Repeatability: 6 of the 6 results had the same outcome in both passes." in tables


def test_the_published_numbers_are_the_ones_the_kept_records_give() -> None:
    """benchmarks/results.json is not typed in: counting the records in benchmarks/records/ again gives it."""
    module = load()

    assert module.summarize(module.RECORDS) == json.loads((BENCHMARKS / "results.json").read_text())
    assert module.markdown(module.summarize(module.RECORDS)) == (BENCHMARKS / "results.md").read_text()


ROOT = BENCHMARKS.parent
WRONG = ("false_accept", "false_reject")


def headline(summary: dict) -> list[str]:
    """The benchmark in six lines, as the README and docs/BENCHMARK.md give it. One column per pass."""
    tables = [
        json.loads(file.read_text())["outcomes"] for file in (ROOT / "src/gradelock/examples/expected").glob("*.json")
    ]
    written = [
        outcome
        for table in tables
        for cases in table.values()
        for case, outcome in cases.items()
        if case != "(reference)"
    ]
    seeded = sum(outcome in WRONG for outcome in written)
    silent = written.count("inconclusive")
    right = len(written) - seeded - silent

    def per_pass(text: Callable[[dict], str]) -> str:
        return " | ".join(text(one) for one in summary["passes"]) + " |"

    def total(one: dict, word: str) -> int:
        return sum(counts.get(word, 0) for counts in one["by grader"].values())

    return [
        "| Seeded defects reported, and confirmed by a second trial | "
        + per_pass(lambda one: f"{total(one, 'detected')} of {seeded}"),
        "| Defects reported where none was seeded | " + per_pass(lambda one: f"{total(one, 'false alarm')} of {right}"),
        "| No verdict where one was expected | "
        + per_pass(lambda one: f"{total(one, 'no verdict')} of {seeded + right}"),
        "| No verdict, where that is the right answer | "
        + per_pass(lambda one: f"{total(one, 'no verdict, as expected')} of {silent}"),
        "| Harbor trials, and infrastructure failures among them | "
        + per_pass(lambda one: f"{one['time']['trials']}, {one['time']['infrastructure failures']}"),
        "| One trial: median, and slowest | "
        + per_pass(lambda one: f"{one['time']['median']} s, {one['time']['slowest']} s"),
    ]


@pytest.mark.parametrize("document", ["README.md", "docs/BENCHMARK.md"])
def test_a_document_that_quotes_the_benchmark_quotes_the_published_numbers(document: str) -> None:
    """A number typed into a document goes stale the next time the trials are run. These are held to the file."""
    text = (ROOT / document).read_text()

    missing = [line for line in headline(json.loads((BENCHMARKS / "results.json").read_text())) if line not in text]

    assert not missing, "\n".join(missing)


def test_the_benchmark_page_holds_the_tables_exactly_as_they_were_counted() -> None:
    assert (BENCHMARKS / "results.md").read_text() in (ROOT / "docs/BENCHMARK.md").read_text()


@pytest.mark.parametrize("named", [".", "..", "no-such-pass", "elsewhere/pass-1"])
def test_collecting_a_folder_that_holds_no_records_stops_and_removes_nothing(
    summarize: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, named: str
) -> None:
    """Regression: what was kept for a pass is cleared before it is collected again, by the last name of
    the folder given. `.` cleared every pass, and a mistyped path cleared the pass of the same name."""
    kept = tmp_path / "benchmarks" / "records"
    (kept / "pass-1" / "a-task").mkdir(parents=True)
    (kept / "pass-1" / "a-task" / "sound.json").write_text("{}")
    (tmp_path / "elsewhere" / "pass-1").mkdir(parents=True)
    monkeypatch.chdir(kept)

    with pytest.raises(SystemExit, match="holds no record"):
        summarize.collect(Path(named) if named in (".", "..") else tmp_path / named, kept)

    assert (kept / "pass-1" / "a-task" / "sound.json").read_text() == "{}"
