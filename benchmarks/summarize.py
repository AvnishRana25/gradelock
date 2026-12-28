"""Turn the records of real Harbor sessions on the bundled example tasks into the benchmark's numbers.

    for task in csv-dedupe ini-merge ledger-replay event-rollup checkpoint-resume schema-migrate; do
      uv run gradelock demo --docker --task $task --brief --out .gradelock/bench/pass-1/$task   # and again as pass-2
    done
    uv run python benchmarks/summarize.py --collect .gradelock/bench/pass-1 .gradelock/bench/pass-2
    uv run python benchmarks/summarize.py          # the numbers again, from the records kept in benchmarks/records/

`--collect` copies each run's record into `benchmarks/records/<pass>/<task>/<grader>.json` through
`gradelock export`, which leaves out folders of this machine and the names of tests. The numbers are
then counted from those files alone, so anyone can count them again.

Every count is set against the tables in `src/gradelock/examples/expected/`, which were written by
hand before a trial ran and say what each grader should do with each case. Nothing here asks
Gradelock what the right answer is. A record that holds a recording played back is refused: these
numbers are about trials that ran.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from gradelock import meta, records

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE.parent / "src" / "gradelock" / "examples"
RECORDS = HERE / "records"
CORRECT = ("correct_accept", "correct_reject")
WRONG = ("false_accept", "false_reject")
REFERENCE = "(reference)"
COLUMNS = ("results", "seeded defects", "detected", "seen, not confirmed", "missed", "false alarm", "no verdict")
TRIALS = ("trials", "trial seconds")
Key = tuple[str, str]  # a grader variant, and a case id


def written_down() -> dict[Key, str]:
    """What each grader variant should do with each case, from the hand-written tables."""
    files = sorted((EXAMPLES / "expected").glob("*.json"))
    tables = {file.stem: json.loads(file.read_text())["outcomes"] for file in files}
    return {
        (variant, f"{task}/{case}"): outcome
        for task, variants in tables.items()
        for variant, cases in variants.items()
        for case, outcome in cases.items()
    }


def collect(demo_output: Path, kept: Path) -> int:
    """Export the newest record of every grader of every task under one pass. Returns how many were kept.

    What an earlier collection of the same pass kept is removed first: a grader whose run left no record
    this time must not be counted from the last one's.
    """
    newest: dict[tuple[str, str], Path] = {}
    for file in sorted(demo_output.glob("*/runs/*/*/results.json")):  # <task>/runs/<grader>/<time stamp>/
        newest[(file.parents[3].name, file.parents[1].name)] = file
    if not newest or demo_output.name in ("", ".."):  # never clear a pass on the word of a path given by mistake
        raise SystemExit(f"{demo_output} holds no record of a pass, or has no name to keep one under")
    shutil.rmtree(kept / demo_output.name, ignore_errors=True)
    for (task, grader), file in newest.items():
        target = kept / demo_output.name / task / f"{grader}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(meta.export(records.check(json.loads(file.read_text()))), indent=1) + "\n")
    return len(newest)


def read_pass(folder: Path) -> tuple[dict[Key, dict], list[dict]]:
    """The result for every grader variant and case in one pass, and the records they came from."""
    rows: dict[Key, dict] = {}
    files = sorted(folder.glob("*/*.json"))
    found = [json.loads(file.read_text()) for file in files]
    for file, record in zip(files, found, strict=True):
        if record["execution"]["recorded_runs"] != 0:
            sys.exit(f"{file} holds recordings played back: these numbers are made from trials that ran")
        rows |= {(file.stem, row["case_id"]): row for row in record["results"]}
    return rows, found


def kind(expected: str, row: Mapping[str, object] | None, control: str | None = None) -> str:
    """One word for how a result stands against what was written down.

    `control` is what was written down for the reference solution under the same grader. A case that ran no
    trial was held back because the reference solution got no verdict: that is the expected result only
    where the reference solution was to get none, as under a broken grader.
    """
    seen = row["outcome"] if row else "not run"
    if expected in WRONG:  # a defect seeded in this grader, which this case was written to show
        if seen == expected:
            return "detected" if row["status"] == "FAIL" and row["confirmed"] is True else "seen, not confirmed"
        return "missed" if seen in CORRECT else "no verdict"
    if expected in CORRECT:
        return {True: "as expected", False: "false alarm" if seen in WRONG else "no verdict"}[seen == expected]
    if seen != expected:
        return f"unexpected: {seen}"
    return "no verdict, as expected" if row["runs"] or control == expected else "unexpected: never ran"


def task_of(case_id: str) -> str:
    return case_id.split("/")[0]


def tally(expected: Mapping[Key, str], rows: Mapping[Key, dict], by_task: bool = False) -> dict[str, dict[str, int]]:
    """For each grader variant, or each task: how many results, how many seeded defects, and what became of each.

    A result is one case under one grader. The reference solution's row is the control, not a case.
    """
    found: dict[str, dict[str, int]] = {}
    for (variant, case_id), outcome in expected.items():
        if case_id.endswith(f"/{REFERENCE}"):
            continue
        counts = found.setdefault(task_of(case_id) if by_task else variant, {"results": 0, "seeded defects": 0})
        counts["results"] += 1
        counts["seeded defects"] += outcome in WRONG
        control = expected.get((variant, f"{task_of(case_id)}/{REFERENCE}"))
        word = kind(outcome, rows.get((variant, case_id)), control)
        counts[word] = counts.get(word, 0) + 1
    return found


def with_trials(tasks: Mapping[str, Mapping[str, int]], rows: Mapping[Key, dict]) -> dict[str, dict[str, int]]:
    """Each task's counts, and the trials behind them, the reference solution's among them."""
    seconds: dict[str, list[float]] = {}
    for (_, case_id), row in rows.items():
        seconds.setdefault(task_of(case_id), []).extend(run["seconds"] for run in row["runs"])
    return {
        task: {**counts, "trials": len(seconds.get(task, [])), "trial seconds": round(sum(seconds.get(task, [])))}
        for task, counts in tasks.items()
    }


def timings(found: Sequence[Mapping[str, object]]) -> dict[str, float | int]:
    """How long the trials took, one number per trial: from Harbor's start to its last file."""
    runs = [run for record in found for row in record["results"] for run in row["runs"]]
    seconds = sorted(run["seconds"] for run in runs)
    return {
        "trials": len(seconds),
        "infrastructure failures": sum(run["evidence"] == "infrastructure_failure" for run in runs),
        "trial seconds in all": round(sum(seconds)),
        "fastest": round(seconds[0], 1),
        "median": round(statistics.median(seconds), 1),
        "nine in ten under": round(statistics.quantiles(seconds, n=10, method="inclusive")[8], 1),
        "slowest": round(seconds[-1], 1),
    }


def provenance(found: Sequence[Mapping[str, object]]) -> dict[str, object]:
    def said(*path: str) -> list[object]:
        values = set()
        for record in found:
            value: object = record
            for step in path:
                value = value[step]
            values.add(json.dumps(value, sort_keys=True))
        return [json.loads(text) for text in sorted(values)]

    return {
        "from": min(record["started_at"] for record in found),
        "to": max(record["finished_at"] for record in found),
        "gradelock": said("gradelock"),
        "harbor": said("harbor", "version"),
        "host": said("host"),
    }


def summarize(kept: Path) -> dict[str, object]:
    expected = written_down()
    passes = sorted(folder for folder in kept.iterdir() if folder.is_dir())
    read = [read_pass(folder) for folder in passes]
    results = [key for key in expected if not key[1].endswith(f"/{REFERENCE}")]
    cases = {case_id for _, case_id in results}
    shared = [key for key in results if all(key in rows for rows, _ in read)]
    same = sum(len({rows[key]["outcome"] for rows, _ in read}) == 1 for key in shared)
    return {
        "corpus": {
            "tasks": len({case_id.split("/")[0] for case_id in cases}),
            "cases": len(cases),
            "grader variants": len({variant for variant, _ in expected}),
            "results expected": len(results),
        },
        "passes": [
            {
                "pass": folder.name,
                "by grader": tally(expected, rows),
                "by task": with_trials(tally(expected, rows, by_task=True), rows),
                "time": timings(found),
                **provenance(found),
            }
            for folder, (rows, found) in zip(passes, read, strict=True)
        ],
        # One pass cannot disagree with itself: it says nothing about whether a result would come out the same again.
        "repeatability": {"results in every pass": len(shared), "same outcome in every pass": same}
        if len(read) > 1
        else None,
    }


def _row(name: str, counts: Mapping[str, int]) -> str:
    shown = (*COLUMNS, *TRIALS, "as expected")
    rest = ", ".join(f"{count} {word}" for word, count in counts.items() if word not in shown)
    trials = "".join(f" {counts[column]} |" for column in TRIALS if column in counts)
    return f"| {name} | {' | '.join(str(counts.get(column, 0)) for column in COLUMNS)} | {rest or '-'} |{trials}"


def markdown(summary: Mapping[str, object]) -> str:
    """The tables of the report. The words around them are in docs/BENCHMARK.md."""
    lines = []
    for one in summary["passes"]:
        time = one["time"]
        lines += [
            f"### {one['pass']}: {one['from']} to {one['to']}",
            "",
            f"| grader | {' | '.join(COLUMNS)} | other |",
            f"|---|{'---:|' * len(COLUMNS)}---|",
            *(_row(variant, counts) for variant, counts in one["by grader"].items()),
            "",
            f"| task | {' | '.join(COLUMNS)} | other | {' | '.join(TRIALS)} |",
            f"|---|{'---:|' * len(COLUMNS)}---|{'---:|' * len(TRIALS)}",
            *(_row(task, counts) for task, counts in one["by task"].items()),
            "",
            f"{time['trials']} trials, {time['infrastructure failures']} infrastructure failures, "
            f"{time['trial seconds in all']} s of trials in all. One trial: fastest {time['fastest']} s, "
            f"median {time['median']} s, nine in ten under {time['nine in ten under']} s, slowest {time['slowest']} s.",
            "",
        ]
    lines.append(_repeatability(summary))
    return "\n".join(lines) + "\n"


def _repeatability(summary: Mapping[str, object]) -> str:
    again, expected = summary["repeatability"], summary["corpus"]["results expected"]
    if again is None:
        return "One pass: nothing is known about how repeatable these results are."
    passes = "both passes" if len(summary["passes"]) == 2 else f"all {len(summary['passes'])} passes"
    absent = expected - again["results in every pass"]
    missing = f" {absent} are not in every pass." if absent else ""
    same = again["same outcome in every pass"]
    return f"Repeatability: {same} of the {expected} results had the same outcome in {passes}.{missing}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--collect", nargs="+", type=Path, default=[], metavar="PASS", help="demo output to export")
    args = parser.parse_args(argv)
    for demo_output in args.collect:
        print(f"{demo_output}: {collect(demo_output, RECORDS)} records kept under {RECORDS / demo_output.name}")
    summary = summarize(RECORDS)
    (HERE / "results.json").write_text(json.dumps(summary, indent=1) + "\n")
    (HERE / "results.md").write_text(markdown(summary))
    print(markdown(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
