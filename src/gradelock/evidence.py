"""The evidence policy: what a trial must show before its verdict is believed.

One policy is chosen for a whole run. It is written into the run's record and printed with
its report, and two records judged under different policies are never compared as if only
the grader differed.

                              plain `replay`       `replay --ci`        to change it
    full marks need a         yes                  yes                  --allow-reward-only
      test report
    a report with gaps        believed, as         believed, as         --require-complete-reports
      (see harbor._gaps)      `partial`            `partial`
    a recording played        one observation,     never a verdict      --require-fresh-trials,
      back, not run now       however often                             --simulation
                              it is played

`--simulation` is for demonstrations and for testing Gradelock itself: every playback counts
as if it were a trial. The record and the report say so, `compare --ci` refuses such a
record, and `cases resolve` never closes a defect on one.
"""

from __future__ import annotations

from dataclasses import dataclass

# How a recording played back by a stand-in for Harbor is counted.
REFUSED = "refused"  # never: fresh trials are required
ONCE = "once"  # as one observation of the past, however many times it is played
SIMULATED = "simulated"  # as if each playback were a trial run now
RECORDINGS = (REFUSED, ONCE, SIMULATED)


@dataclass(frozen=True)
class EvidencePolicy:
    """What a trial must show. Each default is what a plain `gradelock replay` uses."""

    require_tests: bool = True  # full marks from a grader that wrote no test report are no verdict
    require_complete: bool = False  # a verdict from a test report with gaps is no verdict
    recordings: str = ONCE


DEFAULT = EvidencePolicy()


def describe(policy: EvidencePolicy) -> str:
    """The policy in one line, for a report."""
    tests = "full marks need a test report" if policy.require_tests else "full marks are believed on the reward alone"
    gaps = "a report with gaps is no verdict" if policy.require_complete else "a report with gaps is weaker evidence"
    recordings = {
        REFUSED: "fresh trials are required",
        ONCE: "a recording played back is one observation, however often it is played",
        SIMULATED: "SIMULATION, recordings are counted as if they were trials",
    }[policy.recordings]
    return f"{tests}; {gaps}; {recordings}"
