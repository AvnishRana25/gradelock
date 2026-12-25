# Gradelock

**Regression testing for AI benchmark graders.** Verify that grader changes continue to
reject known-invalid solutions and accept legitimate alternative implementations.

A *grader* is the test script that decides whether an AI agent solved a benchmark task.
Graders have two kinds of bug: they give full marks to wrong solutions, and they fail
correct ones. Fixing one kind often causes the other, and nothing checks that a later
change does not undo the fix.

Gradelock keeps a set of **cases**: a solution script plus a claim, reviewed by a person,
that it is *valid* or *invalid* for the task's written instruction. When a grader changes,
it replays every case through [Harbor](https://github.com/harbor-framework/harbor), the
Terminal-Bench harness, and fails the check if the grader gets a reviewed case wrong.

It is for people who maintain Harbor tasks, and for anyone reviewing a pull request that
touches a task's tests.

**Status: version 0.1.0, early.** The example tasks below are synthetic. On a real
benchmark it has been tried on two tasks with six drafted cases that no person has
reviewed yet. The CI workflow in this repository has been written and has not yet run on
GitHub. See [Measured evidence](#measured-evidence) and [Limitations](#limitations).

## What a regression looks like

Output of `gradelock demo`, second scenario. The grader for each example task was
weakened by leaving out one check, so one wrong solution per task now gets full marks:

```text
status  case                                    claim    review     outcome         runs  a/r/u  time
pass    csv-dedupe/(reference)                  valid    control    correct_accept  1     1/0/0  11s
pass    csv-dedupe/awk-no-final-newline         valid    synthetic  correct_accept  1     1/0/0  10s
pass    csv-dedupe/case-sensitive               invalid  synthetic  correct_reject  1     0/1/0  13s
FAIL    csv-dedupe/keeps-last                   invalid  synthetic  false_accept    2     2/0/0  20s
pass    ini-merge/(reference)                   valid    control    correct_accept  1     1/0/0  10s
pass    ini-merge/configparser-compact          valid    synthetic  correct_accept  1     1/0/0  8s
FAIL    ini-merge/lowercased-keys               invalid  synthetic  false_accept    2     2/0/0  18s
pass    ini-merge/shallow-merge                 invalid  synthetic  correct_reject  1     0/1/0  9s
pass    ledger-replay/(reference)               valid    control    correct_accept  1     1/0/0  9s
pass    ledger-replay/counts-everything         invalid  synthetic  correct_reject  1     0/1/0  9s
FAIL    ledger-replay/open-counts-as-committed  invalid  synthetic  false_accept    2     2/0/0  17s
pass    ledger-replay/two-pass-scratch-file     valid    synthetic  correct_accept  1     1/0/0  10s

details:
  csv-dedupe/keeps-last: reward 1, 3 of 3 tests reported
  ini-merge/lowercased-keys: reward 1, 4 of 4 tests reported
  ledger-replay/open-counts-as-committed: reward 1, 4 of 4 tests reported

summary: 9 pass, 3 FAIL (15 Harbor runs, 144s)
coverage: 9 enforced, 6 of them graded correctly; 9 selected of 9 found: 0 reviewed, 9 synthetic, 0 proposed, 0 retired, 0 known defects, 0 stale, 0 skipped, 0 inconclusive
--> as expected: exit code 1
```

That is from real Harbor trials in Docker (`gradelock demo --docker`, all three tasks, on
25 Dec 2026). Without `--docker` the demo plays the same trials back from a recording and
shows the same table with times near zero.

## Install

Gradelock is not on PyPI. Install it from a checkout:

```bash
git clone https://github.com/AvnishRana25/gradelock
cd gradelock
uv sync
```

| Needs | For | Notes |
|---|---|---|
| Python 3.12 or newer, [uv](https://docs.astral.sh/uv/) | everything | no other runtime dependency |
| Docker | real Harbor trials | not needed for `gradelock demo` or the fast tests |
| Harbor 0.31.0 | real Harbor trials | fetched by `uvx` on first use; the only version tested |

Run so far on macOS with an ARM processor only. Linux is what the CI workflow targets and
is untested. Windows is untested.

## Quick start

```bash
uv run gradelock demo            # seven scenarios from recorded trials: no Docker, a few seconds
uv run gradelock demo --docker   # the same graders in real Harbor trials, on one example task
```

The demo runs three small example tasks against four graders each: a sound one, a weak
one (a false accept), an over-strict one (a false reject of a valid solution) and a broken
one (no verdict). It then compares two graders, shows that a case edited after its review
is no longer trusted, and shows a run with correct verdicts that still fails because no
person reviewed the cases. It exits 0 only if every scenario comes out as
[`expected.json`](src/gradelock/examples/expected.json) says.

Without `--docker`, nothing is graded afresh: the demo plays back 39 Harbor trials
recorded on this repository's example tasks. Each recording is found by the digest of the
exact task and solution it graded, so an edited file has no recording and gets no verdict.

The example tasks are original and synthetic. They were written with their solutions, for
this demo. They show what the tool does. They say nothing about any real benchmark.

## Example regression

`csv-dedupe` asks for one row per email address, and for a repeated address *the row in
which it appears first*. The case `keeps-last` is a solution that keeps the last row. Its
claim is `invalid`.

- The sound grader rejects it: `correct_reject`, exit code 0.
- The weak grader no longer checks which row was kept. It gives full marks:
  `false_accept`. Gradelock runs it again, sees the same, and exits 1.
- `gradelock compare` between the two graders names exactly what got worse:

```text
case                                    base            head            change
csv-dedupe/case-sensitive               correct_reject  correct_reject  STABLE CORRECT
csv-dedupe/keeps-last                   correct_reject  false_accept    REGRESSION
```

The other direction matters as much. The strict grader adds a check the instruction never
asked for, and the valid alternative `awk-no-final-newline` fails: `false_reject`, exit 1.

## Real Harbor integration

```bash
uv run gradelock replay CASES --taskset TASKSET --build --ci              # the graders in the working tree
uv run gradelock replay CASES --taskset TASKSET --build --ci --ref REV    # as they are at a git revision
uv run gradelock compare CASES --taskset TASKSET --build --base REV       # base revision against the working tree
```

`TASKSET` is a checkout holding `tasks/<task>/`, each an ordinary Harbor task. For each
task with cases, Gradelock copies the task, puts the case's solution in place of the
reference solution, and runs Harbor's own `oracle` agent on it. Harbor does all the
grading. The task's reference solution is always graded first, as the control: if this
grader does not accept it in this session, no case is judged.

A reward is never believed on its own. A rejection counts only when a test that passed
for the reference ran and failed, because a grader that could not start also writes 0.
A verdict that contradicts the claim is run again before it is believed. Runs go one at a
time.

A task is code, and replaying it runs its author's Dockerfile, solution and grader with
your Docker. Replay a stranger's pull request on a throwaway CI runner, not on your own
machine. See [What replaying a task runs](docs/REFERENCE.md#what-replaying-a-task-runs).

To try all this on the example tasks, `gradelock demo --out demo` leaves `demo/cases` and
`demo/tasksets/` behind.

## Creating a reviewed case

```bash
uv run gradelock cases new CASES my-task/keeps-last --taskset TASKSET --validity invalid \
  --requirement "For a repeated address, the row in which it appears first." \
  --justification "It keeps the last row for each address." \
  --solve draft.sh
uv run gradelock cases review CASES my-task/keeps-last --reviewer "Your Name"
uv run gradelock cases list CASES
```

`cases new` writes a draft with status `proposed`. A draft is run and reported and never
fails a check. `cases review` records who judged the claim against the instruction and
signs a digest of the solution files, the claim and the task's instruction and
environment. Change any of those afterwards and the case is `stale`: reported, not run,
not trusted, until it is reviewed again. A change to the grader does not make a case
stale, because the grader is the thing under test.

Only a person can review. Nothing in Gradelock marks a case reviewed on its own, and the
bundled example cases are marked `synthetic`, never `reviewed`.

Cases written elsewhere can be imported as drafts:
`gradelock cases import-kernelmind SOURCE CASES --taskset TASKSET` reads a folder laid out
as `<task>/<case>/solve.sh`, the layout [KernelMind](https://github.com/ishan-nerlekar/KernelMind)
publishes. Every imported case is `proposed`.

## CI integration

```bash
gradelock replay cases --taskset . --build --ci --require-both-claims --baseline trusted.lock.json
```

Without `--ci`, a run in which nothing was enforced exits 0. With it, the run exits 2
unless at least one enforced case actually ran. `--baseline` takes the list of enforced
cases written by `gradelock cases lock`, and fails the run if a case was removed, edited,
demoted or left out. In a pull request, read that file from the base branch, so the
change under test cannot edit it.

- [`docs/examples/grader-check.yml`](docs/examples/grader-check.yml): a workflow for a
  benchmark repository. It uses `pull_request`, a read-only token and no secrets.
- [`.github/workflows/ci.yml`](.github/workflows/ci.yml): this repository's own checks,
  including a Linux job that runs real Harbor and fails if its Docker tests are skipped.

Neither workflow has run on GitHub yet. There is no marketplace action.

## Verdicts and exit codes

| Exit code | Meaning |
|---|---|
| 0 | No enforced case was graded wrongly, and every requirement asked for was met |
| 1 | A grader got an enforced case wrong, or rejected a task's own reference solution, and a repeat run confirmed it |
| 2 | Something could not be determined, or a requirement was not met |

| Outcome | Meaning |
|---|---|
| `correct_accept`, `correct_reject` | the grader agrees with the claim |
| `false_accept`, `false_reject` | the grader is wrong about a solution |
| `flaky` | repeat runs disagreed |
| `inconclusive`, `infra_failure` | no verdict: a failed run, a grader that ran no test, partial credit |
| `stale` | the case or its task changed since its review; not run |

A wrong verdict is `FAIL` only on a case whose review is current. On a draft it is
`suspect`; on a case with an open `known_defect` record it is `known`. A run that did not
happen is never a verdict. The full rules, the case format, the known-defect lifecycle,
`--repeat` and the results file are in [docs/REFERENCE.md](docs/REFERENCE.md).

## Measured evidence

Everything here was measured on one MacBook Air (M2, 8 GB) on 25 Dec 2026.

**Synthetic: the three example tasks.** `gradelock demo --docker` on all three ran 48
Harbor trials in five scenarios, 491 seconds of Harbor time, and every scenario came out
as expected: 12 of 12 correct under the sound graders; 3 false accepts under the weak
ones; 3 false rejects under the strict ones; no verdict at all under the broken one.

**Real: two Terminal-Bench 2.1 tasks, six cases.** All six cases are AI-assisted drafts
with status `proposed`. No person has reviewed them, so none is enforced.

`configure-git-webserver`, the grader at the pinned commit against the fix proposed
upstream in [PR #37](https://github.com/harbor-framework/terminal-bench-2-1/pull/37):

| Solution | Claim | Grader today | With the proposed fix |
|---|---|---|---|
| The task's reference solution | valid | accepted | accepted |
| Three wrong solutions from two open reports | invalid | **all accepted** | all rejected |
| A different, working design (Python web server) | valid | accepted | accepted |
| The reference design with the account's home directory moved | valid | **rejected** | **rejected** |

`db-wal-recovery`: the wrong solution published in an open report leaves the database
unreadable and is **accepted** today. With the one test that report suggests added, it is
rejected and the reference solution is still accepted.

So four wrong solutions from three open upstream reports reproduce as false accepts, the
proposed fix rejects the three it targets, and it leaves one false reject in place.

- None of these defects is a new discovery. Each was reported upstream by someone else
  first. Nothing has been posted upstream from this project.
- Of 159 Harbor runs recorded on real tasks, 19 gave no verdict: Docker not answering, a
  download that timed out, an image that no longer builds. Each is reported as
  undetermined, never as a rejection.
- `gradelock discover`, which removes one step at a time from a reference solution, was
  measured on 6 tasks: 69 shortened solutions, 27 accepted by the grader, **none judged a
  grader defect** (by an AI-assisted reading no person has checked). It found none of the
  documented defects. It is kept as a frozen experiment.

The cases, run logs and benchmark files are not in this repository: task files ask to be
kept out of training data, and the cases are working exploits for graders that are not yet
fixed. Method and every run are in [docs/PLAN.md](docs/PLAN.md).

## Limitations

- Real-benchmark evidence is two tasks and six unreviewed drafts. That is a demonstration,
  not a corpus.
- Never run on Linux or in CI. The workflows are written and untested.
- Only Harbor 0.31.0 is tested. Gradelock reads the files Harbor leaves on disk, which
  Harbor does not promise to keep stable.
- Only graders that give 0 or 1 are judged. Partial credit is reported as no verdict.
- A grader that writes no test report can show an acceptance and never a rejection.
- A review proves a case has not changed since it was signed. It does not prove who
  signed it: anyone who can edit the file can write a name.
- By default a verdict seen once and as anticipated is final, so a grader that is wrong
  only sometimes can pass. `--repeat N` costs N times as much and reports counts, not a
  probability.
- The digest of the image a trial ran in is not recorded, and graders that fetch tools
  from the network can differ from run to run.
- The recorded demo shows what Harbor did on 25 Dec 2026. It does not test your Docker.
- Every case costs a person's time to write and review.

## Related work

Gradelock is not the first tool here and does not claim to be.

- [KernelMind](https://github.com/ishan-nerlekar/KernelMind) already keeps wrong
  solutions for Terminal-Bench tasks and a script that replays them through Harbor before
  and after a fix. Two of the six real cases here come from its published reports.
- [Aethens](https://github.com/beastrog/aethens) is the closest in idea: it replays
  labelled valid and invalid candidates, records where each label came from, and ships a
  GitHub Action. It uses its own runner.
- [rlgate](https://github.com/deepak-foundryai/rlgate),
  [graderproof](https://github.com/raj200501/graderproof) and
  [BenchJack](https://github.com/benchjack/benchjack) look for grader weaknesses.
  Gradelock does not find bugs; it starts once one is known.
- Harbor's own `regrade` commands re-run a verifier on recorded artifacts.

What Gradelock adds is narrow: a stated valid-or-invalid claim per case, a review bound
to the exact files it covered, a check that fails in both directions with an exit code,
and all of it on unmodified Harbor. Sources and details are in
[docs/RESEARCH.md](docs/RESEARCH.md).

## Licence and contributing

MIT. See [LICENSE](LICENSE).

```bash
uv sync
uv run pytest -m "not docker"                 # fast tests
uv run pytest -m docker                       # real Harbor on a tiny hand-written task; needs Docker
uv run ruff check . && uv run ruff format --check .
```

Issues and pull requests are welcome. Two rules: never commit a benchmark's task files or
anything derived from them, and never mark a case `reviewed` that a person has not read
against the task's instruction.
