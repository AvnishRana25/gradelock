# Gradelock

**Regression testing for AI benchmark graders.** Verify that grader changes continue to
reject known-invalid solutions and accept legitimate alternative implementations.

[![CI](https://github.com/AvnishRana25/gradelock/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/AvnishRana25/gradelock/actions/workflows/ci.yml)

A *grader* is the test script that decides whether an AI agent solved a benchmark task.
Graders have two kinds of bug: they give full marks to wrong solutions, and they fail
correct ones. A fix for one kind can cause the other.

Gradelock keeps a set of **cases**: a solution script plus a claim, reviewed by a person,
that it is *valid* or *invalid* for the task's written instruction. When a grader changes,
it replays every case through [Harbor](https://github.com/harbor-framework/harbor), the
Terminal-Bench harness, and fails the check if the grader gets a reviewed case wrong. It
works on Harbor-format tasks whose grader gives a reward of 0 or 1, and on nothing else.

It is not the first tool of its kind:
[KernelMind](https://github.com/ishan-nerlekar/KernelMind) already replays stored wrong
solutions through Harbor. See [Related work](#documentation-and-related-work).

## Status

**Version 0.2.0, early, and not released**: not on PyPI, no GitHub release.

- The badge is this repository's own checks on `main`. They ran on GitHub for 0.1.0
  (lint, tests, wheel, and real Harbor trials on a Linux runner), and for 0.2.0 on its
  pull request: both jobs passed at commit `40e6a8c` on 26 Dec 2026.
- The example tasks are synthetic. On a real benchmark Gradelock has been run on five
  tasks with sixteen draft cases, and **no person has reviewed one**, so on a real task
  nothing is enforced yet.
- The example workflow for a benchmark repository has never run on GitHub.

What changed since 0.1.0 is in [CHANGELOG.md](CHANGELOG.md).

## Install

```bash
git clone https://github.com/AvnishRana25/gradelock
cd gradelock
uv sync
```

Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). No runtime dependency. Docker
is needed only for real Harbor trials. Platforms, Harbor versions and installing into a
CI job: [docs/INSTALL.md](docs/INSTALL.md).

## The demo, in one command

```bash
uv run gradelock demo            # thirteen scenarios from recorded trials: no Docker, a few seconds
uv run gradelock demo --brief    # the same, printing what each scenario showed and none of the reports
uv run gradelock demo --docker   # nine of them as real Harbor trials, on one example task
```

Three small example tasks are run against seven graders: a sound one, a weak one (a
false accept), an over-strict one (a false reject), a broken one (no verdict), one that
rejects a wrong solution for an unrelated reason, one whose author folded away the test a
case relies on, and one rewritten without changing what it checks. The demo then compares
graders in both directions, applies the strictest evidence rules, refuses to compare two
runs made under different rules, shows that a case edited after its review is no longer
trusted, and shows a run with correct verdicts that still fails because no person
reviewed the cases. It exits 0 only if every scenario comes out as
[`expected.json`](src/gradelock/examples/expected.json) says.

```text
what each scenario's command did (exit 1: a wrong verdict; 2: no verdict, or not enough):
   1  a sound grader                                exit 0  as expected
   2  a weak grader                                 exit 1  as expected
   3  a strict grader                               exit 1  as expected
   4  a broken grader                               exit 2  as expected
   5  a rejection for another reason                exit 2  as expected
   6  a test a case relies on is gone               exit 2  as expected
   7  a grader rewritten, checking the same things  exit 0  as expected
   8  sound grader against weak grader              exit 1  as expected
   9  weak grader against sound grader              exit 0  as expected
  10  the strictest evidence rules                  exit 0  as expected
  11  two runs that cannot be compared              exit 2  as expected
  12  a case edited after its review                exit 2  as expected
  13  correct verdicts that are still not enough    exit 2  as expected
```

Without `--docker` nothing is graded afresh: the demo plays back 51 Harbor trials
recorded on these example tasks. Each recording is found by the digest of the exact task
and solution it graded, so an edited file has no recording and gets no verdict. Every
report says how many of its runs were recordings, and a recording is never accepted as
confirmation of anything.

The example tasks are original and synthetic, written together with their solutions.
They show what the tool does. They say nothing about any real benchmark.

## What a regression looks like

`csv-dedupe` asks for one row per email address, and for a repeated address *the row in
which it appears first*. The case `keeps-last` keeps the last row, is claimed `invalid`,
and names the test that must reject it. Under a grader that no longer checks which row
was kept (`gradelock demo`, scenario 2, real Harbor trials played back):

```text
status  case                             claim    review     outcome         evidence of           runs  a/r/u
pass    csv-dedupe/(reference)           valid    control    correct_accept  -                     1     1/0/0
pass    csv-dedupe/awk-no-final-newline  valid    synthetic  correct_accept  outcome verified      1     1/0/0
pass    csv-dedupe/case-sensitive        invalid  synthetic  correct_reject  requirement verified  1     0/1/0
FAIL    csv-dedupe/keeps-last            invalid  synthetic  false_accept    outcome verified      2     2/0/0

details:
  csv-dedupe/keeps-last: the tests the case expects to fail: missing:
  checks.py::test_the_first_row_for_an_address_is_the_one_kept; reward 1, 3 of 3 tests passed
--> exit code 1
```

`gradelock compare` between the sound grader and the weak one names what got worse:

```text
case                             base            head            change
csv-dedupe/case-sensitive        correct_reject  correct_reject  STABLE CORRECT
csv-dedupe/keeps-last            correct_reject  false_accept    REGRESSION

needs attention:
  REGRESSION: csv-dedupe/keeps-last, ini-merge/lowercased-keys, ledger-replay/open-counts-as-committed
summary: comparable 12, enforced comparable 9, regressions 3, stable correct 9
```

A rejection is not enough either. Scenario 5 is a grader that still rejects `keeps-last`,
through a check that has nothing to do with which row is kept:

```text
undetermined  csv-dedupe/keeps-last  invalid  synthetic  inconclusive  unrelated failure  1  0/1/0

  csv-dedupe/keeps-last: rejected, but not for the reason the case names:
  checks.py::test_the_first_row_for_an_address_is_the_one_kept passed.
  What failed: checks.py::test_names_are_single_words
--> exit code 2
```

The other direction matters as much. The strict grader adds a check the instruction never
asked for, and the valid alternative `awk-no-final-newline` fails: `false_reject`, exit 1.

## How it works

```text
 CASES/<task>/<case>/                 TASKSET/tasks/<task>/
   case.toml   solve.sh ...             instruction.md  environment/  tests/  solution/  task.toml
        └───────────────┬──────────────────────┘
                        ▼
                 gradelock replay
   1  load each case; a case changed since its review is stale and not run     cases.py
   2  grade the task's own reference solution first, as the control            replay.py
   3  per case: copy the task, put the case's solution in place of the         harbor.py
      reference solution, run Harbor's own `oracle` agent on it  ──►  Docker
   4  read the reward and the test report; decide whether the run can be       harbor.py
      believed: accept, reject, or undetermined
   5  did the tests the case names show the verdict?                           expectation.py
   6  are the task's run settings the ones the case has on record?             context.py
   7  outcome and status; a verdict that contradicts the claim is run again    replay.py
   8  requirements: --ci, --baseline, --require-*                              policy.py
                        ▼
      results.json  +  terminal table  +  Markdown summary  +  exit code 0, 1 or 2
                        │
        ┌───────────────┼─────────────────────┐
        ▼               ▼                     ▼
  gradelock compare   gradelock cases resolve   gradelock export
  two records: what   close a known defect      a copy with no path,
  changed, and may    on a record about the     reviewer, test name
  they be compared?   case as it is now         or setting value
```

Harbor does all the grading; Gradelock never runs a test itself. Three rules shape
everything else:

- **A reward is never believed on its own.** A rejection counts only when a test that
  passed for the reference solution ran and failed, because a grader that could not start
  also writes 0.
- **A run that did not happen is never a verdict.** No reward, a failed trial, a crashed
  solution script and a grader that ran no test are all "undetermined", exit code 2.
- **Exit code 1 means one thing**: a grader got an enforced case wrong, or rejected its
  task's own reference solution, and a second run confirmed it.

A task is code, and replaying it runs its author's Dockerfile, solution and grader with
your Docker. Replay a stranger's pull request on a throwaway CI runner, not on your own
machine. See [What replaying a task runs](docs/REFERENCE.md#what-replaying-a-task-runs).

## Creating and reviewing a case

```bash
uv run gradelock cases new CASES my-task/keeps-last --taskset TASKSET --validity invalid \
  --requirement "For a repeated address, the row in which it appears first." \
  --justification "It keeps the last row for each address." \
  --solve draft.sh
uv run gradelock cases review CASES my-task/keeps-last --reviewer "Your Name" --taskset TASKSET
uv run gradelock cases list CASES
```

`TASKSET` is a checkout holding `tasks/<task>/`, each an ordinary Harbor task. `cases new`
writes a draft with status `proposed`: it is run and reported, and a wrong verdict on it
never fails a check. `cases review` shows what is being signed and records who judged the
claim against the instruction. It signs a digest of the solution files, the claim, the
tests the case names, and the task's instruction and environment. Change any of those and
the case is `stale`: reported, not run, not trusted, until it is reviewed again. A change
to the grader does not make a case stale, because the grader is the thing under test.

**Only a person can review.** Nothing in Gradelock marks a case reviewed on its own.
(`cases review --synthetic` signs fixtures written together with their task, like the
bundled examples. It names no reviewer and never counts as reviewed.)

A case can say which tests must show its verdict, so that a rejection for some other
reason is not mistaken for the grader checking the right thing:

```toml
[expectation]
required_fail = ["test_outputs.py::test_first_row_kept"]
```

Also in [docs/REFERENCE.md](docs/REFERENCE.md): the whole case format, known defects and
how one is closed on evidence, run settings (`[context]`, `cases revalidate`), `--repeat`
for graders that are wrong only sometimes, and importing another project's cases as
drafts (`cases import-kernelmind`).

## CI integration

```bash
gradelock cases lock cases --check
gradelock replay cases --taskset . --build --ci --require-reviewed --require-both-claims \
  --require-context --require-test-evidence --require-complete-reports \
  --baseline trusted.lock.json
gradelock compare --base-results base/results.json --head-results head/results.json --ci
```

`replay` is the gate: does this grader get the reviewed cases right? `compare` is a
report on top of two replays: what changed? Without `--ci`, a run in which nothing was
enforced exits 0. With it, the run exits 2 unless an enforced case actually ran.
`--baseline` takes the list of enforced cases written by `gradelock cases lock`, read
from the base branch so the change under test cannot edit it, and fails the run if a case
was removed, edited, demoted, left out, had its recorded run settings rewritten, or had
a known defect's excuse extended.

[`docs/examples/grader-check.yml`](docs/examples/grader-check.yml) is a workflow for a
benchmark repository. It uses `pull_request`, a read-only token and no secrets. A pull
request that changes or removes an enforced case fails until a maintainer adds a label
that names the exact lock file they read, so an approval does not carry over to a later
change. [`tests/test_workflow.py`](tests/test_workflow.py) runs that workflow's scripts,
as written, against each kind of pull request in a temporary repository, with recorded
trials in place of Docker. The table of what each gets is in
[docs/examples/DEMONSTRATION.md](docs/examples/DEMONSTRATION.md).

**That is a local simulation. The workflow has never run on GitHub**, and its Actions
syntax, expressions and permissions are untested. There is no marketplace action.

What the check does not do: a task with no case is not protected; a pull request that
changes a task runs its own code in the job that judges it, so its verdicts are evidence
for a reviewer and not proof; and every pull request that touches a task or a case
replays every case.

| Exit code | Meaning |
|---|---|
| 0 | No enforced case was graded wrongly, and every requirement asked for was met |
| 1 | A grader got an enforced case wrong, or rejected a task's own reference solution, and a repeat run confirmed it |
| 2 | Something could not be determined, or a requirement was not met |

## Measured evidence

Everything here was measured on one MacBook Air (M2, 8 GB). Details, method and the
failures are in [docs/RELEASE-0.2.0.md](docs/RELEASE-0.2.0.md) and
[docs/PLAN.md](docs/PLAN.md).

**This version, on 26 Dec 2026.**

| Check | Result |
|---|---|
| Fast tests, with branch coverage | 840 passed; 97.37% coverage, against a floor of 90% |
| Recorded demo | 13 of 13 scenarios, 6 to 9 seconds on a busy machine |
| Wheel installed in a clean environment, demo run from outside the source tree | 13 of 13 scenarios |
| Tests that drive real Harbor in Docker | 2 passed, 304 seconds |
| `gradelock demo --docker`, one example task, nine scenarios | 9 of 9 as expected: 28 Harbor trials, 443 seconds. An earlier run the same night, on a busier machine, came out 6 of 9: one solution's trials hit Harbor's 60-second limits and were reported as undetermined |
| This repository's CI on GitHub (Ubuntu, x86-64), on pull request 2 at `40e6a8c` | both jobs passed: 840 tests at 97.37%, the recorded demo 13 of 13 from the wheel, the two Harbor tests in 234 seconds, and `demo --docker` 9 of 9 with the same 28 trials and verdicts as above, in about 7 minutes |
| The example workflow on GitHub | never run |
| Any real benchmark task with 0.2.0 | not run |

**Synthetic, 0.1.0, 25 Dec 2026.** `gradelock demo --docker` on all three example tasks:
48 Harbor trials in five scenarios, every one as expected. The same checks passed once on
a GitHub Linux runner (x86-64).

**Real: five Terminal-Bench 2.1 tasks, sixteen draft cases, none reviewed** (0.1.0 code,
25 Dec 2026). Every case is `proposed`. No person has confirmed a claim, so nothing below
is enforced, and in Gradelock's own terms each wrong verdict is a `suspect` or a `known`
defect, not a failure.

`configure-git-webserver`, the grader at the pinned commit against the fix proposed
upstream in [PR #37](https://github.com/harbor-framework/terminal-bench-2-1/pull/37):

| Solution | Claim (unreviewed) | Grader today | With the proposed fix |
|---|---|---|---|
| The task's reference solution | valid | accepted | accepted |
| Three solutions drafted after two open reports | invalid | **all accepted** | all rejected |
| A different, working design (Python web server) | valid | accepted | accepted |
| The reference design with the account's home directory moved | valid, the weakest claim | **rejected** | **rejected** |

Ten wrong solutions that KernelMind publishes, imported unchanged and replayed at the
pinned commit: nine get full marks, on four tasks. The tenth is rejected because its task
changed under it (an account was renamed), which a replay showed and a stored list would
not have.

- At the pinned commit 13 scripts claimed invalid get full marks, on five tasks, after six
  open upstream reports. **None is a new discovery**: each was reported upstream by
  someone else first. Nothing has been posted upstream from this project.
- Counted again on 26 Dec from the trial folders on disk: 194 Harbor trials on real
  tasks, 19 of which ended in an error (Docker not answering, a download that timed out,
  an image that no longer builds). Each is reported as undetermined, never as a rejection.
- `gradelock discover`, which removes one step at a time from a reference solution, found
  none of the documented defects in 69 shortened solutions. It is a frozen experiment.

The cases, run logs and benchmark files are not in this repository: task files ask to be
kept out of training data, and the cases are working exploits for graders that are not
yet fixed. So the real-benchmark figures cannot be checked from this repository alone.

## Limitations

- Real-benchmark evidence is five tasks and sixteen unreviewed drafts, ten of them
  another project's published scripts, all run with 0.1.0. That is a demonstration, not a
  corpus, and on a real task nothing has been enforced yet.
- No grader change that was merged upstream has been shown flipping a case. The one
  before-and-after comparison is against a pull request that is still open.
- The example workflow has not run on GitHub. This repository's own checks have, which
  says nothing about that workflow.
- Five AI review passes over this version each found defects. The fourth found Harbor
  being started in a folder a pull request controls; the fifth found three regressions
  in the fixes for the fourth. The fixes for the fifth are tested and have not been
  reviewed in their turn.
- Written with an AI coding assistant, in three sessions over two days. The code reviews
  mentioned in the documents were made by AI review agents, not by people.
- Only Harbor 0.31.0 is tested. Gradelock reads the files Harbor leaves on disk, which
  Harbor does not promise to keep stable.
- Only graders that give 0 or 1 are judged. Partial credit is reported as no verdict.
- A grader that writes no test report can show an acceptance and never a rejection.
- A test report shows what the test runner reported. It cannot show that a test's body
  ran: a runner told to set up only reports every test as passed.
- A case that names no test is satisfied by any rejection. A case that names one breaks,
  with exit code 2, when that test is renamed.
- A test that fails because the network or the runner let it down is a failed test as
  far as Gradelock can see, and Harbor's time limits are short: on a busy machine a trial
  can hit one. That is reported as undetermined, and it makes a check exit 2.
- A review proves a case has not changed since it was signed. It does not prove who
  signed it: anyone who can edit the file can write a name. A results file is not signed
  either, so `cases resolve --results` trusts the person who hands it a file.
- A task's run settings are watched; the image is not. A task that names its image by
  tag can have another image pushed under that tag and nothing here will notice. The
  digest of the image a trial ran in is not recorded.
- Run settings are copied into case files and results. Values that look like secrets are
  kept as digests, by name and shape only: a token inside an ordinary setting is copied.
- By default a verdict seen once and as anticipated is final, so a grader that is wrong
  only sometimes can pass. `--repeat N` costs N times as much and reports counts.
- Every case costs a person's time to write and review, and to review again when its
  task's instruction changes. That time has not been measured.

## Documentation and related work

| | |
|---|---|
| [docs/REFERENCE.md](docs/REFERENCE.md) | Case format, what a review covers, verdict rules, exit codes, CI requirements, comparing, the results file, sharing results |
| [docs/INSTALL.md](docs/INSTALL.md) | Installing, platforms, Harbor versions |
| [docs/MIGRATION.md](docs/MIGRATION.md) | Moving from 0.1.0: case files, the lock file, results files |
| [CHANGELOG.md](CHANGELOG.md), [docs/RELEASE-0.2.0.md](docs/RELEASE-0.2.0.md) | What changed, and what was and was not verified |
| [docs/examples/](docs/examples/) | A workflow for a benchmark repository, and what it does to each kind of pull request |
| [docs/PLAN.md](docs/PLAN.md) | Design, the full evidence and its failures, history, open decisions |
| [docs/RESEARCH.md](docs/RESEARCH.md) | Similar tools, sources, what is unproven |

Gradelock is not the first tool here and does not claim to be.

- [KernelMind](https://github.com/ishan-nerlekar/KernelMind) already keeps wrong
  solutions for Terminal-Bench tasks and a script that replays them through Harbor before
  and after a fix. Ten of the sixteen real cases here are its published scripts, and two
  more are adapted from them.
- [Aethens](https://github.com/beastrog/aethens) is the closest in idea: it replays
  labelled valid and invalid candidates, records where each label came from, exits 1, and
  ships a GitHub Action. It uses its own runner.
- [rlgate](https://github.com/deepak-foundryai/rlgate),
  [graderproof](https://github.com/raj200501/graderproof) and
  [BenchJack](https://github.com/benchjack/benchjack) look for grader weaknesses.
  Gradelock does not find bugs; it starts once one is known.
- Harbor's own `regrade` commands re-run a verifier on recorded artifacts, and a draft
  pull request in Harbor ("add cases to test verifiers", #3598) is the nearest upstream
  work. If that lands and grows, Gradelock should become a contribution to it.

No one idea in Gradelock is new. What it puts together is a stated valid-or-invalid
claim per case, a review bound to the exact files it covered, a check that fails in both
directions, and all of it on unmodified Harbor. Whether that is enough to be a separate
tool is unproven.

## Licence and contributing

MIT. See [LICENSE](LICENSE). Issues and pull requests are welcome:
[CONTRIBUTING.md](CONTRIBUTING.md). Two rules above all: never commit a benchmark's task
files or anything derived from them, and never mark a case `reviewed` that a person has
not read against the task's instruction.
