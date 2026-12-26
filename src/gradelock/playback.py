"""Stands in for Harbor in the offline demo: it writes the trial folder that a recorded Harbor run left behind.

    python -m gradelock.playback <recordings.json> run -p <task folder> -o <jobs folder> --job-name <name> ...

It takes the arguments `gradelock` gives to `harbor run`, so everything after it (reading
the trial, judging it, repeat runs, exit codes) is the ordinary code path. It runs nothing
and grades nothing. A recording is found by the digest of the task folder it is given,
solution included, so a task or solution that was edited since has no recording, and the
trial says so instead of showing a stale result.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from gradelock.cases import tree_digest
from gradelock.harbor import RECORDED_MARK

NO_RECORDING = {
    "exception_info": {
        "exception_type": "NoRecording",
        "exception_message": "no Harbor run of exactly this task and solution was recorded; "
        "run `gradelock demo --docker` to grade it for real",
    }
}


def trial_record(result: dict[str, object], verifier: Path, exit_code_file: Path) -> dict[str, object]:
    """What a recording keeps of one Harbor trial: only the fields Gradelock reads, and no path or log."""
    exception = result.get("exception_info") or None
    reports = {}
    for report in sorted(verifier.glob("*ctrf*.json")):
        tests = json.loads(report.read_text())["results"]["tests"]
        reports[report.name] = {"results": {"tests": [{"name": t["name"], "status": t["status"]} for t in tests]}}
    return {
        "result": {
            "verifier_result": result.get("verifier_result") and {"rewards": result["verifier_result"]["rewards"]},
            "exception_info": exception
            and {key: exception.get(key) for key in ("exception_type", "exception_message")},
            "reward_valid": result.get("reward_valid", True),
        },
        "reports": reports,
        "exit_code": exit_code_file.read_text().strip() if exit_code_file.is_file() else None,
    }


def write_trial(trial: Path, recorded: dict[str, object] | None) -> None:
    """Write the files Gradelock reads from a Harbor trial folder."""
    (trial / "verifier").mkdir(parents=True)
    if recorded is None:
        (trial / "result.json").write_text(json.dumps({**NO_RECORDING, RECORDED_MARK: True}))
        return
    # Marked, so that nothing downstream takes a recording played twice for two trials.
    (trial / "result.json").write_text(json.dumps({**recorded["result"], RECORDED_MARK: True}))
    for name, report in recorded["reports"].items():
        (trial / "verifier" / name).write_text(json.dumps(report))
    if recorded["exit_code"] is not None:
        (trial / "agent").mkdir()
        (trial / "agent" / "exit-code.txt").write_text(recorded["exit_code"])


def main(argv: list[str]) -> int:
    recordings, arguments = Path(argv[0]), argv[1:]
    work = Path(arguments[arguments.index("-p") + 1])
    trial = Path(arguments[arguments.index("-o") + 1]) / arguments[arguments.index("--job-name") + 1]
    trials = json.loads(recordings.read_text())["trials"]
    write_trial(trial / f"{work.name}__recorded", trials.get(tree_digest(work)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
