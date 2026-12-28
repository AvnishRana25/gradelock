"""The evidence policy: what a trial must show before its verdict is believed.

One policy is chosen for a whole run. It is written into the run's record and printed with
its report, and two records judged under different policies are never compared as if only
the grader differed.

                              `replay`, with or          to change it
                              without `--ci`
    full marks need a         yes                        --allow-reward-only
      test report
    a report with gaps        believed, as `partial`     --require-complete-reports
      (see harbor._gaps)
    a recording played        never a verdict            --simulation
      back, not run now

Only a trial run now is an observation. `--simulation` is for demonstrations and for testing
Gradelock itself: a recording played back is then given a status as if it were a trial. It
still confirms nothing: the record and the report say so, `compare` reads such a record only
when it is told `--simulation` too, and `cases resolve` never closes a defect on one.
"""

from __future__ import annotations

from dataclasses import dataclass

# How a recording played back by a stand-in for Harbor is counted.
REFUSED = "refused"  # never: only a trial run now gives a verdict
SIMULATED = "simulated"  # as if each playback were a trial run now, for a demonstration
RECORDINGS = (REFUSED, SIMULATED)


@dataclass(frozen=True)
class EvidencePolicy:
    """What a trial must show. Each default is what a plain `gradelock replay` uses."""

    require_tests: bool = True  # full marks from a grader that wrote no test report are no verdict
    require_complete: bool = False  # a verdict from a test report with gaps is no verdict
    recordings: str = REFUSED


DEFAULT = EvidencePolicy()


def describe(policy: EvidencePolicy) -> str:
    """The policy in one line, for a report."""
    tests = "full marks need a test report" if policy.require_tests else "full marks are believed on the reward alone"
    gaps = "a report with gaps is no verdict" if policy.require_complete else "a report with gaps is weaker evidence"
    recordings = {
        REFUSED: "only a trial run now gives a verdict",
        SIMULATED: "this run is a simulation, in which a recording played back is given a status as a trial would be",
    }[policy.recordings]
    return f"{tests}; {gaps}; {recordings}"
