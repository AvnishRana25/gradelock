# Gradelock

**Regression testing for AI benchmark graders.** Verify that grader changes continue to
reject known-invalid solutions and accept legitimate alternative implementations.

[![CI](https://github.com/AvnishRana25/gradelock/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/AvnishRana25/gradelock/actions/workflows/ci.yml)

A *grader* is the test script that decides whether an AI agent solved a benchmark task.
Graders have two kinds of bug: they give full marks to wrong solutions, and they fail
correct ones. A fix for one kind can cause the other, and a benchmark score is only as
good as the grader behind it.

Gradelock keeps a set of **cases**: a solution script plus a claim, reviewed by a person,
that it is *valid* or *invalid* for the task's written instruction. When a grader changes,
it replays every case through [Harbor](https://github.com/harbor-framework/harbor), the
Terminal-Bench harness, and fails the check if the grader gets a reviewed case wrong. It
works on Harbor-format tasks whose grader gives a reward of 0 or 1, and on nothing else.

It is not the first tool of its kind:
[KernelMind](https://github.com/ishan-nerlekar/KernelMind) already replays stored wrong
solutions through Harbor. See [Related work](#related-work).

**Status: version 0.3.0, early.** [Released on GitHub](https://github.com/AvnishRana25/gradelock/releases/tag/0.3.0)
on 28 Dec 2026, not on PyPI. The badge is this repository's own checks on `main`. What has and has not been shown is the next section.

## Evidence

Three kinds, kept apart. A person has reviewed five cases, all of them in the third.

### 1. A grader this project shipped as "sound" was not

An outside audit of 0.2.0 read the example task `ledger-replay` and saw that its grader,
the one this repository presented as the sound one, looked at three accounts one by one
and never at the answer as a whole. Gradelock did not find this. It was found by
reading the grader against its instruction. What Gradelock adds is what happened next:
the wrong answers became cases, and the grader is now held to them.

| Solution | The grader 0.2.0 shipped as sound | The corrected grader |
|---|---|---|
| The right balances and a made-up row beside them (claimed invalid) | **accepted** in 6 of 6 trials | rejected in 3 of 3 trials |
| An account with a balance of 0 left out (claimed invalid) | **accepted** in 6 of 6 trials | rejected in 3 of 3 trials |
| 4 other invalid answers | rejected | rejected |
| 2 valid alternatives | accepted | accepted |
| What Gradelock reports | 2 false accepts, exit code 1 | every case graded correctly, exit code 0 |

It then happened again. An AI audit of 0.3.0, before it was finished, put answers no
bundled case gives to the sound grader of `schema-migrate`, a task written after the
first fix, and three that its instruction forbids got full marks. Again nothing
Gradelock did could have shown it: it replays the cases someone wrote, and nobody had
written those. Correcting that grader took three tries. Two of the answers are cases
now, and a test holds the grader to refusing the rest.

The whole story, the commands and the records: [docs/CASE-STUDY.md](docs/CASE-STUDY.md).
These are defects in this project's own synthetic examples. They are not findings about
any benchmark.

### 2. Six synthetic tasks, 46 cases, 28 graders, real Harbor trials, three times over

Each example task has a sound grader, a weakened one, an over-strict one and one that
runs no test. What each should do with each case was written down by hand before a trial
ran ([`expected/`](src/gradelock/examples/expected/)), so the question is whether
Gradelock reports each seeded defect, and whether it ever reports one that is not there.

| | Pass 1 | Pass 2 | Pass 3 |
|---|---|---|---|
| Seeded defects reported, and confirmed by a second trial | 18 of 18 | 18 of 18 | 18 of 18 |
| Defects reported where none was seeded | 0 of 137 | 0 of 137 | 0 of 137 |
| No verdict where one was expected | 0 of 155 | 0 of 155 | 0 of 155 |
| No verdict, where that is the right answer | 49 of 49 | 49 of 49 | 49 of 49 |
| Harbor trials, and infrastructure failures among them | 210, 0 | 210, 0 | 210, 0 |
| One trial: median, and slowest | 14.3 s, 64.3 s | 11.1 s, 226.5 s | 9.1 s, 13.7 s |

Method, per-task numbers, timings and limits: [docs/BENCHMARK.md](docs/BENCHMARK.md). The
records are in [`benchmarks/records/`](benchmarks/records/) and
`python benchmarks/summarize.py` counts them again. Every task, solution, grader and
claim in this corpus was written by an AI assistant and reviewed by no person. It shows
that the tool does what it says on graders with known defects. It says nothing about how
often real graders have such defects.

### 3. Real Terminal-Bench 2.1 tasks, five cases reviewed by a person

`configure-git-webserver`, the grader at a pinned commit against the fix proposed
upstream in [PR #37](https://github.com/harbor-framework/terminal-bench-2-1/pull/37),
which is still open. One `compare` command with 0.3.0 on 28 Dec 2026: 22 real Harbor
trials, no infrastructure failure, exit code 0.

| Solution | Claim | Grader at the pinned commit | With the proposed fix |
|---|---|---|---|
| The task's reference solution | valid | accepted | accepted |
| Three solutions drafted after two open reports | invalid, reviewed | **all accepted** | all rejected |
| A different, working design (Python web server) | valid, reviewed | accepted | accepted |
| The reference design with the account's home directory moved | valid, **not reviewed**: the weakest claim | **rejected** | **rejected** |

A fifth reviewed case, on `db-wal-recovery`, does two of the instruction's three numbered
steps and leaves the file it was asked to fix as it was. The pinned grader accepts it. Its
claim is arguable, and the case says so.

**What the reviews are worth.** The reviewer is this project's owner, who is not a
maintainer of the benchmark. The AI assistant that drafted the cases also presented them:
the instruction, the solution, the case for and against the claim, and its own view. The
decisions are a person's; they are not independent ones. One case is enforced, the Python
web server. The four invalid ones carry an open upstream report as a known defect, so they
fail nothing until it is fixed.

Before that, on 25 Dec 2026, 0.1.0 replayed sixteen drafts on five tasks: the six drafted
here (four after open upstream reports, two valid alternatives) and ten of KernelMind's
published scripts, which nobody has reviewed.

Thirteen scripts claimed invalid got full marks on five tasks. **None is a new
discovery**: each was reported upstream by someone else first, and nothing has been
posted upstream from this project. Of the 194 Harbor trials made then, 19 ended in an error and were
reported as undetermined, never as a rejection. The cases and logs are not in this
repository (task files ask to be kept out of training data, and the cases are working
exploits for graders not yet fixed), so these figures cannot be checked from here. More:
[docs/PLAN.md](docs/PLAN.md).

### Not shown

- One real case is enforced, on one task. No maintainer of a benchmark has reviewed a case.
- No grader change merged upstream has been shown flipping a case. The one real
  before-and-after is against a pull request that is still open.
- The GitHub Action and the example workflows have run on GitHub only in a private trial
  repository with one synthetic task. No benchmark uses them, and no pull request from a
  fork has been tried.
- The benchmark was run on one machine (macOS, Apple silicon). On Linux 0.3.0 has run only
  in this repository's CI: its tests, and nine commands on one example task.

## Try it

```bash
git clone https://github.com/AvnishRana25/gradelock
cd gradelock
uv sync
uv run gradelock demo --brief    # sixteen scenarios from recorded trials: no Docker, under a minute
uv run gradelock demo --docker   # nine of them as real Harbor trials, on one example task
```

Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). No runtime dependency. Docker
is needed only for real trials. More: [docs/INSTALL.md](docs/INSTALL.md).

```text
$ uv run gradelock demo --brief
[...]
what each scenario's command did (exit 1: a wrong verdict; 2: no verdict, or not enough):
   1  a sound grader                                         exit 0  as expected
   2  a weak grader                                          exit 1  as expected
   3  a strict grader                                        exit 1  as expected
   4  a broken grader                                        exit 2  as expected
   5  a rejection for another reason                         exit 2  as expected
   6  a test a case relies on is gone                        exit 2  as expected
   7  a grader rewritten, checking the same things           exit 0  as expected
   8  the grader this project shipped as sound, and was not  exit 1  as expected
   9  sound grader against weak grader                       exit 1  as expected
  10  weak grader against sound grader                       exit 0  as expected
  11  former grader against sound grader                     exit 0  as expected
  12  the strictest evidence rules                           exit 0  as expected
  13  two runs that cannot be compared                       exit 2  as expected
  14  a case edited after its review                         exit 2  as expected
  15  correct verdicts that are still not enough             exit 2  as expected
  16  recordings where fresh trials are required             exit 2  as expected

demo: 16 of 16 scenarios came out as expected.
```

Without `--docker` nothing is graded: the demo plays back Harbor trials recorded on the
example tasks, says so on the first line of every report (`SIMULATION`), and exits 0
only if every scenario comes out as the hand-written tables say. Outside the demo a
recording played back is never a verdict: scenario 16 is a check that asks for one and
is refused.

## What a regression looks like

`csv-dedupe` asks for one row per email address, and for a repeated address *the row in
which it appears first*. The case `keeps-last` keeps the last row, is claimed `invalid`,
and names the test that must reject it. Under a grader that no longer checks which row
was kept:

```text
status  case                             claim    review     outcome         evidence of           runs  a/r/u  time
pass    csv-dedupe/(reference)           valid    control    correct_accept  -                     1     1/0/0  9s
pass    csv-dedupe/awk-no-final-newline  valid    synthetic  correct_accept  outcome verified      1     1/0/0  9s
pass    csv-dedupe/case-sensitive        invalid  synthetic  correct_reject  requirement verified  1     0/1/0  9s
FAIL    csv-dedupe/keeps-last            invalid  synthetic  false_accept    outcome verified      2     2/0/0  18s
FAIL    csv-dedupe/sorted-by-address     invalid  synthetic  false_accept    outcome verified      2     2/0/0  18s
details:
  csv-dedupe/keeps-last: the tests the case expects to fail: missing: checks.py::test_the_first_row_for_an_address_is_the_one_kept; reward 1, 3 of 3 tests passed
  csv-dedupe/sorted-by-address: the tests the case expects to fail: missing: checks.py::test_kept_rows_are_unchanged_and_in_order; reward 1, 3 of 3 tests passed
summary: 3 pass, 2 FAIL (7 Harbor runs, 64s)
trials: 7 fresh, 0 recordings played back, 0 infrastructure failures; 5 verdicts confirmed by trials run now, 0 findings not confirmed
exit code 1
```

A rejection is not enough either. A grader that still rejects `keeps-last`, through a
check that has nothing to do with which row is kept, gets no credit for it:

```text
status        case                             claim    review     outcome         evidence of           runs  a/r/u  time
pass          csv-dedupe/(reference)           valid    control    correct_accept  -                     1     1/0/0  9s
pass          csv-dedupe/awk-no-final-newline  valid    synthetic  correct_accept  outcome verified      1     1/0/0  10s
pass          csv-dedupe/case-sensitive        invalid  synthetic  correct_reject  requirement verified  1     0/1/0  11s
undetermined  csv-dedupe/keeps-last            invalid  synthetic  inconclusive    unrelated failure     1     0/1/0  10s
pass          csv-dedupe/sorted-by-address     invalid  synthetic  correct_reject  requirement verified  1     0/1/0  10s
details:
  csv-dedupe/keeps-last: rejected, but not for the reason the case names: checks.py::test_the_first_row_for_an_address_is_the_one_kept passed. What failed: checks.py::test_names_are_single_words; reward 0, failed tests: checks.py::test_names_are_single_words
summary: 4 pass, 1 undetermined (5 Harbor runs, 50s)
trials: 5 fresh, 0 recordings played back, 0 infrastructure failures; 4 verdicts confirmed by trials run now, 0 findings not confirmed
exit code 2
```

The other direction matters as much. The strict grader adds a check the instruction
never asked for, and the valid alternative `awk-no-final-newline` fails: `false_reject`,
exit code 1.

## How it works

```text
 CASES/<task>/<case>/                 TASKSET/tasks/<task>/
   case.toml   solve.sh ...             instruction.md  environment/  tests/  solution/  task.toml
        └───────────────┬──────────────────────┘
                        ▼
                 gradelock replay
   1  load each case; a case changed since its review is stale and not run
   2  grade the task's own reference solution first, as the control
   3  per case: copy the task, put the case's solution in place of the reference
      solution, run Harbor's own `oracle` agent on it  ──►  Docker
   4  read the reward and the test report; decide whether the trial can be believed
   5  did the tests the case names show the verdict?
   6  a verdict that contradicts the claim is run again before it is believed
   7  requirements: --ci, --baseline, --require-*
                        ▼
      results.json  +  terminal table  +  Markdown summary  +  exit code 0, 1 or 2
```

Harbor does all the grading. Gradelock never runs a test itself.

| Exit code | Meaning |
|---|---|
| 0 | No enforced case was graded wrongly, and every requirement asked for was met |
| 1 | A grader got an enforced case wrong, or rejected a task's own reference solution, and a second trial confirmed it |
| 2 | Something could not be determined, or a requirement was not met |

What counts as evidence is one stated policy per run, printed with every report and
written into every record:

| Question | Default | To change it |
|---|---|---|
| Do full marks need a test report? | yes: a bare reward of 1 is no verdict | `--allow-reward-only`, for a grader that only ever writes a reward |
| Does a reward of 0 mean rejected? | only if a test that passed for the reference solution ran and failed | none: a grader that could not start also writes 0 |
| Is a report with a gap believed? | yes, marked `partial` | `--require-complete-reports`: no verdict rests on one |
| Is a recording played back a verdict? | never | `--simulation`, for demonstrations |
| Does a trial that did not finish count? | never: no reward, a crashed solution, a time limit hit are all "undetermined" | none |

A trial that hangs is stopped at a deadline together with everything it started, and
only the containers of this run's own trials are removed. A run that is cut short writes
`results.partial.json`, which nothing reads as a result. The rules:
[docs/REFERENCE.md](docs/REFERENCE.md).

A task is code, and replaying it runs its author's Dockerfile, solution and grader with
your Docker. Replay a stranger's pull request on a throwaway CI runner, not on your own
machine.

## In CI

One command is a pull request's whole check:

```bash
gradelock gate cases --taskset . --base "$BASE_SHA" --build --labels-json "$PR_LABELS" \
  --out "$RUNNER_TEMP/gradelock" --summary "$GITHUB_STEP_SUMMARY"
```

Run in a checkout of the pull request, `gate` exits 0 at once when no task and no case
differs from the base commit. Otherwise it checks the lock file, reads the list of
enforced cases from the base commit so that the change under test cannot edit it,
requires an enforced case for every task the pull request adds, and replays every case
under the strict rules. The whole workflow for a benchmark repository
([`docs/examples/grader-check.yml`](docs/examples/grader-check.yml)):

```yaml
name: Grader check
on:
  pull_request: # and no path filter: the gate itself decides whether a change is relevant
    types: [opened, synchronize, reopened, labeled, unlabeled]
permissions:
  contents: read
concurrency:
  group: grader-check-${{ github.ref }}
  cancel-in-progress: true
jobs:
  replay:
    name: Replay the cases
    runs-on: ubuntu-latest
    timeout-minutes: 60
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0 # the base commit holds the baseline
          persist-credentials: false
      - uses: AvnishRana25/gradelock@<commit>
        with:
          gradelock: "gradelock @ git+https://github.com/AvnishRana25/gradelock@<commit>"
```

It uses `pull_request`, a read-only token and no secret, and pins a commit because
a tag can be moved. A pull request that changes or removes an enforced case fails until
a maintainer adds a label naming the exact lock file they read.
[`grader-check-advanced.yml`](docs/examples/grader-check-advanced.yml) is the same job
written out as steps, for a repository that runs no third-party action. The rules:
[docs/CI.md](docs/CI.md).

The gate requires a complete test report of every trial. A benchmark whose graders stop
at their first failed test (`pytest -x`) sets the action's `allow-incomplete-reports`
input to "true": without it every rejection there is a report with a gap, which is no
verdict, and the gate exits 2.

Both workflows and the action have run on GitHub, on one synthetic task in a private trial
repository: ten runs of eight pull requests, each with the exit code written down for it
beforehand ([what each did](docs/CI.md#the-first-runs-on-github)). A pull request from a
fork was not tried. [`tests/test_workflow.py`](tests/test_workflow.py) runs the scripts
against more kinds of pull request in a temporary repository, with a stand-in for Harbor
([what each gets](docs/examples/DEMONSTRATION.md)). That part is a local simulation.

What the check does not do: a task with no case is not protected; a pull request that
changes a task runs its own code in the job that judges it, so its verdicts are evidence
for a reviewer and not proof; and every relevant pull request replays every case.

An AI security review attacked the gate in five passes, and an AI code review read the
fixes. All but the last pass found a way to pass with a case removed or a grader
weakened (a git repository's files committed into the task set, cases behind a link, a
task moved to where the gate did not look). Those are fixed and tested, four limits are
open, and no person has reviewed it:
[what the gate relies on](docs/CI.md#what-the-gate-relies-on-and-what-it-does-not-catch).
It needs git 2.38 or newer.

## Writing and reviewing a case

```bash
uv run gradelock cases new CASES my-task/keeps-last --taskset TASKSET --validity invalid \
  --requirement "For a repeated address, the row in which it appears first." \
  --justification "It keeps the last row for each address." \
  --solve draft.sh
uv run gradelock cases review CASES my-task/keeps-last --reviewer "Your Name" --taskset TASKSET
uv run gradelock replay CASES --taskset TASKSET --build
```

`cases new` writes a draft, `proposed`: it is run and reported, and a wrong verdict on
it never fails a check. `cases review` shows what is being signed and records who judged
the claim against the instruction. It signs a digest of the solution, the claim, the
tests the case names, and the task's instruction and environment. Change any of those
and the case is `stale`: reported, not run, not trusted, until it is reviewed again. A
change to the grader does not make a case stale: the grader is the thing under test.

**Only a person can review.** Nothing in Gradelock marks a case reviewed on its own.
The bundled examples are signed `synthetic`, which names no reviewer and never counts as
reviewed.

A case can name the tests that must show its verdict, so that a rejection for some other
reason is not mistaken for the grader checking the right thing:

```toml
[expectation]
required_fail = ["test_outputs.py::test_first_row_kept"]
```

Also in [docs/REFERENCE.md](docs/REFERENCE.md): known defects and how one is closed on
evidence, a task's run settings, `--repeat` for graders that are wrong only sometimes,
and importing KernelMind's cases as drafts. Comparing two graders is in
[docs/RECORDS.md](docs/RECORDS.md#comparing-two-graders).

## Limitations

- The synthetic corpus was written, solved and graded by one AI assistant. A misreading
  shared by a task, its model and its grader would not show.
- Real-benchmark evidence is five tasks and sixteen cases. Five cases, on two tasks, have a
  person's review and were replayed with 0.3.0; the rest are drafts, run with 0.1.0.
- Only Harbor 0.31.0 is tested. Gradelock reads the files Harbor leaves on disk, which
  Harbor does not promise to keep stable.
- Only graders that give 0 or 1 are judged. Partial credit is reported as no verdict.
- A grader that writes no test report can show an acceptance (with `--allow-reward-only`)
  and never a rejection.
- A test report shows what the test runner reported. It cannot show that a test's body
  ran.
- A case that names no test is satisfied by any rejection. A case that names one breaks,
  with exit code 2, when that test is renamed.
- A review proves a case has not changed since it was signed. It does not prove who
  signed it. A results file is not signed either.
- A task's run settings are watched; the image is not. A task that names its image by tag
  can have another image pushed under that tag and nothing here will notice.
- By default a verdict seen once and as anticipated is final, so a grader that is wrong
  only sometimes can pass. `--repeat N` costs N times as much.
- Harbor's time limits are short. On a busy machine a trial can hit one; that is
  reported as undetermined and makes a check exit 2.
- Every case costs a person's time to write and review, and to review again when its
  task's instruction changes. That time has not been measured.
- `gradelock discover`, which removes one step at a time from a reference solution, is a
  frozen experiment: of 69 shortened solutions on 6 real tasks it flagged 27, none was
  judged a grader defect (an AI-assisted reading no person has checked), and it found
  none of 5 documented defects.
- Written with an AI coding assistant. The code reviews mentioned in the documents were
  made by AI review agents, not by people.

## Documentation

| | |
|---|---|
| [docs/CASE-STUDY.md](docs/CASE-STUDY.md) | The `ledger-replay` grader defect, before and after |
| [docs/BENCHMARK.md](docs/BENCHMARK.md) | Method and results on the synthetic corpus |
| [docs/REFERENCE.md](docs/REFERENCE.md) | Case format, what a review covers, verdict rules, exit codes, known defects |
| [docs/CI.md](docs/CI.md), [docs/examples/](docs/examples/) | Requirements for a check, the gate, the workflows |
| [docs/RECORDS.md](docs/RECORDS.md) | The results file, comparing two of them, and sharing one |
| [docs/INSTALL.md](docs/INSTALL.md), [docs/MIGRATION.md](docs/MIGRATION.md), [CHANGELOG.md](CHANGELOG.md) | Installing, moving between versions, what changed |
| [docs/PLAN.md](docs/PLAN.md), [docs/RESEARCH.md](docs/RESEARCH.md) | Design, real-task evidence, open decisions; similar tools and sources |

## Related work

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
  Gradelock does not find bugs. It starts once one is known.
- Harbor's own `regrade` commands re-run a verifier on recorded artifacts, and a draft
  pull request in Harbor ("add cases to test verifiers", #3598) is the nearest upstream
  work. If that lands and grows, Gradelock should become a contribution to it.

No one idea in Gradelock is new. What it puts together is a stated valid-or-invalid
claim per case, a review bound to the exact files it covered, a check that fails in both
directions, an explicit rule for what counts as evidence, and all of it on unmodified
Harbor. Whether that is enough to be a separate tool is unproven.

## Licence and contributing

MIT. See [LICENSE](LICENSE). Issues and pull requests are welcome:
[CONTRIBUTING.md](CONTRIBUTING.md). Two rules above all: never commit a benchmark's task
files or anything derived from them, and never mark a case `reviewed` that a person has
not read against the task's instruction.
