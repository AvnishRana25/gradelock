# Gradelock

**Regression tests for AI benchmark graders:** a grader change must keep rejecting known-wrong solutions and keep accepting legitimate ones.

[![CI](https://github.com/AvnishRana25/gradelock/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/AvnishRana25/gradelock/actions/workflows/ci.yml)

A *grader* is the test script that decides whether an agent solved a benchmark task. It can give full marks to a wrong answer, or none to a right one, and a fix for one mistake can cause the other. Gradelock keeps a set of **cases** (a solution script plus a claim that it is *valid* or *invalid* for the task's written instruction), replays each one through [Harbor](https://github.com/harbor-framework/harbor), and fails the check when the grader gets one wrong. It is not the first to replay known-wrong solutions: [KernelMind](https://github.com/ishan-nerlekar/KernelMind) already does that through Harbor ([what differs](#related-work)).

## A failure it pins down

The example task `schema-migrate` asks for "the same tables, columns, indexes and rows". Its grader compared each table's SQL text, ignoring only spacing. An audit wrote the same migration three other legal ways:

| Solution, same columns, indexes and rows | Old grader | Fixed grader |
|---|---|---|
| Keywords in lower case | **rejected** | accepted |
| Column names in double quotes | **rejected** | accepted |
| Comments inside the statements | **rejected** | accepted |
| Wrong databases: a view left behind, an index on another table, a key hidden in a type name, and others | rejected | rejected |

The three rewrites are now cases, so no later change to this grader can reject them again unnoticed. Root cause, fix and limits: [docs/CASE-STUDY.md](docs/CASE-STUDY.md).

## Try it

Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). No runtime dependency. Docker only for real trials.

```bash
git clone https://github.com/AvnishRana25/gradelock
cd gradelock
uv sync
uv run gradelock demo --brief    # sixteen scenarios from recorded trials: no Docker, under a minute
```

```bash
uv run gradelock demo --docker   # nine of them as real Harbor trials, on one example task
```

Without `--docker` nothing is graded: the demo plays back recorded Harbor trials and says `SIMULATION` on every report. Outside the demo a recording is never a verdict.

## What a regression looks like

`csv-dedupe` asks that, of rows sharing an email address, the first is kept. Under a grader that stopped checking which row was kept:

```text
status  case                             claim    review     outcome         evidence of           runs  a/r/u  time
pass    csv-dedupe/(reference)           valid    control    correct_accept  -                     1     1/0/0  9s
pass    csv-dedupe/awk-no-final-newline  valid    synthetic  correct_accept  outcome verified      1     1/0/0  9s
pass    csv-dedupe/case-sensitive        invalid  synthetic  correct_reject  requirement verified  1     0/1/0  9s
FAIL    csv-dedupe/keeps-last            invalid  synthetic  false_accept    outcome verified      2     2/0/0  18s
FAIL    csv-dedupe/sorted-by-address     invalid  synthetic  false_accept    outcome verified      2     2/0/0  18s
exit code 1
```

A rejection is not enough either. A case can name the test that has to catch it, and a grader that rejects `keeps-last` for an unrelated reason gets `inconclusive` and exit code 2.

| Exit code | Meaning |
|---|---|
| 0 | No enforced case was graded wrongly, and every requirement asked for was met |
| 1 | A grader got an enforced case wrong, confirmed by a second trial |
| 2 | Something could not be determined, or a requirement was not met. Never counted as a rejection |

## What has been measured

**Six synthetic tasks, 49 cases, 28 graders, 18 seeded defects, three passes of real Harbor trials.** What each grader should do was written down by hand first ([`expected/`](src/gradelock/examples/expected/)).

| | Pass 1 | Pass 2 | Pass 3 |
|---|---|---|---|
| Seeded defects reported, and confirmed by a second trial | 18 of 18 | 18 of 18 | 18 of 18 |
| Defects reported where none was seeded | 0 of 146 | 0 of 146 | 0 of 146 |
| No verdict where one was expected | 0 of 164 | 0 of 164 | 0 of 164 |
| No verdict, where that is the right answer | 52 of 52 | 52 of 52 | 52 of 52 |
| Harbor trials, and infrastructure failures among them | 219, 0 | 219, 0 | 219, 0 |
| One trial: median, and slowest | 12.5 s, 64.3 s | 11.7 s, 226.5 s | 9.2 s, 15.3 s |

Method and limits: [docs/BENCHMARK.md](docs/BENCHMARK.md). Count it again with `uv run python benchmarks/summarize.py`. All of this corpus was written by an AI assistant and reviewed by no person: it shows the tool does what it says, not how often real graders are wrong.

**Real Terminal-Bench 2.1, five cases reviewed by a person** (the project's owner, not a maintainer of the benchmark). On `configure-git-webserver`, one `compare` with 0.3.0, 22 real trials:

| Solution | Claim | Grader at the pinned commit | With the fix proposed in [PR #37](https://github.com/harbor-framework/terminal-bench-2-1/pull/37), still open |
|---|---|---|---|
| Three solutions drafted after two open reports | invalid, reviewed | **all accepted** | all rejected |
| A different, working design | valid, reviewed | accepted | accepted |
| The reference design with a home directory moved | valid, **not reviewed** | **rejected** | **rejected** |

None of these is a new finding: each grader defect was reported upstream by someone else first. One real case is enforced. More, with what each number rests on: [docs/PLAN.md](docs/PLAN.md#real-tasks-terminal-bench-21-at-the-pinned-commit-12b7565).

## How it works

```text
 CASES/<task>/<case>/                 TASKSET/tasks/<task>/
   case.toml   solve.sh                 instruction.md  environment/  tests/  solution/  task.toml
        └───────────────┬──────────────────────┘
                        ▼
   the reference solution is graded first, as the control
   each case replaces it, and Harbor's own `oracle` agent runs it in Docker
   the reward and the test report must agree before a verdict is believed
   a verdict against the claim is run again
                        ▼
      results.json  +  terminal table  +  Markdown summary  +  exit code
```

Harbor does all the grading. The hard part is deciding when not to believe it: a crashed solution, a grader that ran no test, a missing or contradicting test report and a time limit are all "undetermined". A review signs a digest of the solution, the claim and the task's instruction and environment, so changing any of them makes the case stale. The rules: [docs/REFERENCE.md](docs/REFERENCE.md). The code, in reading order: [`harbor.py`](src/gradelock/harbor.py), [`replay.py`](src/gradelock/replay.py), [`expectation.py`](src/gradelock/expectation.py), [`policy.py`](src/gradelock/policy.py), [`gate.py`](src/gradelock/gate.py).

## Add it to a benchmark repository

Write a case, have a person review it, then run it:

```bash
uv run gradelock cases new CASES my-task/keeps-last --taskset TASKSET --validity invalid \
  --requirement "For a repeated address, the row in which it appears first." \
  --justification "It keeps the last row for each address." \
  --solve draft.sh
uv run gradelock cases review CASES my-task/keeps-last --reviewer "Your Name" --taskset TASKSET
uv run gradelock replay CASES --taskset TASKSET --build
```

In CI, one step is a pull request's whole check:

```yaml
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0 # the base commit holds the baseline
          persist-credentials: false
      - uses: AvnishRana25/gradelock@<commit>
        with:
          gradelock: "gradelock @ git+https://github.com/AvnishRana25/gradelock@<commit>"
```

The whole workflow: [`docs/examples/grader-check.yml`](docs/examples/grader-check.yml). It uses `pull_request`, a read-only token and no secret. The gate reads the list of enforced cases from the base commit, so the change under test cannot edit it. What it relies on and what gets past it: [docs/CI.md](docs/CI.md#what-the-gate-relies-on-and-what-it-does-not-catch).

To see what a change touches before running anything, `gradelock plan CASES --base main` lists the affected tasks and the number of trials. It enforces nothing: the gate replays every case ([docs/CI.md](docs/CI.md#what-a-change-reaches-and-what-a-full-check-costs)).

A task is code, and replaying it runs its author's Dockerfile, solution and grader. Replay a stranger's pull request on a throwaway CI runner, not on your own machine.

## Limitations

- Version 0.3.0, early, not on PyPI. No benchmark uses it.
- Real-benchmark evidence is five tasks and sixteen cases, five of them reviewed by a person, none independently.
- The synthetic corpus was written, solved and graded by one AI assistant, so a shared misreading would not show.
- Gradelock does not find grader bugs. It starts once one is known, and holds a grader only to the cases someone wrote.
- Only Harbor 0.31.0 is tested, and only graders that give 0 or 1.
- The action has run on GitHub in one private trial repository, on synthetic data, and never on a pull request from a fork. The benchmark has run on one machine (macOS, Apple silicon).
- A test report shows what the runner reported, not that a test's body ran. Results files and reviews are not signed.
- A verdict seen once and as anticipated is final unless `--repeat N`, so an intermittently wrong grader can pass.
- A full check replays every case, so its cost grows with the corpus: one pass of this benchmark is 219 trials, 36 to 68 minutes of trial time.
- `gradelock discover` (step removal) is a frozen experiment that has found no grader defect.
- Written with an AI coding assistant. The code reviews named in the documents were by AI agents.

## Documentation

| | |
|---|---|
| [docs/CASE-STUDY.md](docs/CASE-STUDY.md) | The grader defects found in this project's own examples |
| [docs/BENCHMARK.md](docs/BENCHMARK.md) | Method and results on the synthetic corpus |
| [docs/REFERENCE.md](docs/REFERENCE.md) | Case format, reviews, verdict and evidence rules |
| [docs/CI.md](docs/CI.md), [docs/examples/](docs/examples/) | The gate, the action, the workflows |
| [docs/RECORDS.md](docs/RECORDS.md) | The results file, comparing two graders, sharing |
| [docs/INTEGRATION.md](docs/INTEGRATION.md) | Trying it on a benchmark you maintain |
| [docs/INSTALL.md](docs/INSTALL.md), [docs/MIGRATION.md](docs/MIGRATION.md), [CHANGELOG.md](CHANGELOG.md) | Installing and upgrading |
| [docs/PLAN.md](docs/PLAN.md), [docs/RESEARCH.md](docs/RESEARCH.md) | Design and open decisions; similar tools |

## Related work

Gradelock is not the first tool here. [KernelMind](https://github.com/ishan-nerlekar/KernelMind) already replays stored wrong solutions through Harbor, and ten of the sixteen real cases here are its published scripts. [Aethens](https://github.com/beastrog/aethens) is close in idea, with its own runner. What Gradelock puts together is a claim per case, a review bound to the exact files, a check that fails in both directions and a stated rule for what counts as evidence, on unmodified Harbor. Whether that is enough to be a separate tool is unproven: [docs/RESEARCH.md](docs/RESEARCH.md).

## Licence and contributing

MIT. See [LICENSE](LICENSE). Issues and pull requests are welcome: [CONTRIBUTING.md](CONTRIBUTING.md). Two rules above all: never commit a benchmark's task files or anything derived from them, and never mark a case `reviewed` that a person has not read against the task's instruction.
