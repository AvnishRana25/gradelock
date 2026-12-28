# Gradelock

A Python command-line tool that guards benchmark graders against regressions. It replays
solutions a person has judged right or wrong through Harbor, the official Terminal-Bench
harness, and fails when a grader gets a reviewed case wrong. A grader is the test script
that decides whether an AI agent solved a benchmark task.

- Formats and rules: [docs/REFERENCE.md](docs/REFERENCE.md); checks in CI and `gradelock gate`:
  [docs/CI.md](docs/CI.md); the results file and `compare`: [docs/RECORDS.md](docs/RECORDS.md)
- Measured evidence: [docs/BENCHMARK.md](docs/BENCHMARK.md), [docs/CASE-STUDY.md](docs/CASE-STUDY.md)
- Plan, design, evidence and milestones: [docs/PLAN.md](docs/PLAN.md)
- Similar tools, sources, what is unproven: [docs/RESEARCH.md](docs/RESEARCH.md)
- Private business notes (git-ignored, never publish): `docs/BUSINESS.md`

## Status (28 Dec 2026, version 0.3.0, released on GitHub)

- **0.3.0 came to `main` through pull request 4** (branch `v0.3.0`) on 28 Dec 2026, at the owner's
  word, and was released on GitHub the same day as the tag `0.3.0`, with no `v`: a merged branch is
  already called `v0.3.0`, and a tag of that name would be ambiguous. Not on PyPI. It was written on 27 and 28 Dec after an outside audit of 0.2.0
  (`43ad38f`). What changed: [CHANGELOG.md](CHANGELOG.md). What was and was not verified, with the
  numbers: [docs/RELEASE.md](docs/RELEASE.md).
- **Working:** `replay`, `compare`, `gate`, `cases {new,review,list,lock,resolve,revalidate,import-kernelmind}`,
  `export` and `demo`. New in 0.3.0: an evidence policy (full marks need a test report unless
  `--allow-reward-only`; a recording is never a verdict unless `--simulation`); a trial that hangs
  is stopped at a deadline with everything it started; `gradelock gate`, a pull request's whole
  check in one command, and `action.yml` around it (`--allow-incomplete-reports` for graders that
  stop at their first failed test).
- **Synthetic evidence:** six original example tasks in `src/gradelock/examples/`, 46 cases and 28
  graders, with every expected result written by hand in `examples/expected/`. `gradelock demo`
  plays recorded Harbor trials back without Docker: sixteen scenarios. Three passes of real Harbor
  trials over all of it are counted in [docs/BENCHMARK.md](docs/BENCHMARK.md) from the records in
  `benchmarks/records/`. All of it was written by an AI assistant; no person has reviewed it.
- **Two example graders shipped as sound were not.** The audit of 0.2.0 found that the
  `ledger-replay` grader gave full marks to an answer with a made-up account; it is kept as
  `graders/ledger-replay/former.py`. An AI audit of this branch then found the same kind of gap
  in `schema-migrate`, a task written after that fix, and AI code reviews found the first two
  corrections of it wrong. Both are written up in [docs/CASE-STUDY.md](docs/CASE-STUDY.md).
  Each was found by reading or by trying answers by hand; Gradelock found neither.
- **Real evidence:** five Terminal-Bench 2.1 tasks and sixteen cases, replayed with 0.1.0: six
  drafted here (`.gradelock/cases/`) and ten of KernelMind's published scripts, imported
  (`.gradelock/imported/kernelmind/`, all still `proposed`). Thirteen scripts claimed invalid get
  full marks at the pinned commit, after six open upstream reports; none is a new finding.
- **The owner reviewed five of the six drafted cases on 28 Dec 2026,** and 0.3.0 replayed them on
  two tasks. `alt-python-webserver` is enforced; the four invalid ones are `known`, each naming an
  open upstream report. `alt-home-not-under-home` was left `proposed` on purpose. The lock file is
  written. See [docs/PLAN.md](docs/PLAN.md#reviewed-by-the-owner-and-replayed-with-030).
- **The gate was attacked by an AI security review in five passes, and its fixes read by an AI
  code review.** All but the last pass found a way through. Those are fixed and tested. Four
  limits are open and listed in
  [docs/CI.md](docs/CI.md#what-the-gate-relies-on-and-what-it-does-not-catch). No person has reviewed it.
- **CI:** `.github/workflows/ci.yml` passed for 0.3.0 on pull request 4 at `91d63f9` (28 Dec 2026),
  both jobs: the first run of 0.3.0 on Linux. The benchmark has run on the owner's Mac only.
- **The action has run on GitHub in one private trial repository** (28 Dec 2026, synthetic data):
  ten runs of eight pull requests, each as written down beforehand
  ([docs/CI.md](docs/CI.md#the-first-runs-on-github)). Never on a fork's pull request or a real
  benchmark. `tests/test_workflow.py` runs the shell locally; that is a simulation and is always
  described as one.
- **Experimental and frozen:** `gradelock discover` (step removal). Measured on 6 tasks:
  69 shortened solutions, none judged a grader defect (an AI reading no person has checked).
  Spend no more time on it.
- **Next:** the owner writes the upstream comment by hand: Terminal-Bench's contribution guide
  asks that comments be written by a person. See "Upstream route" in the plan.
- Public on GitHub under the MIT licence since 25 Dec 2026. Nothing has been posted to
  any upstream project. Cases, run logs and benchmark files are not in the repository.
- Open decisions are listed under "Decisions waiting on the owner" in the plan.

## Commands

```bash
uv sync                                    # install
uv run gradelock demo                      # sixteen scenarios from recorded trials, no Docker
uv run gradelock demo --brief              # the same, without the reports
uv run gradelock demo --docker             # nine of them through real Harbor, on csv-dedupe
uv run pytest -m "not docker"              # fast tests, the example workflow's scripts among them
uv run pytest -m docker                    # four tests that drive real Harbor (skipped when Docker is down)
GRADELOCK_REQUIRE_DOCKER=1 uv run pytest -m docker   # the same, and an error if Docker is down
uv run pytest -m "not docker" --cov=gradelock --cov-branch --cov-report=term-missing
uv run ruff check . && uv run ruff format --check .

# Fetch the task set once, at the pinned commit, and the proposed fix for issue 133
git clone https://github.com/harbor-framework/terminal-bench-2-1 .gradelock/tasksets/terminal-bench-2-1
git -C .gradelock/tasksets/terminal-bench-2-1 checkout 12b7565679ce5006230b820666353673a133db93
git -C .gradelock/tasksets/terminal-bench-2-1 fetch origin pull/37/head:refs/gradelock/pr-37

# Replay every case against the grader as it is in the checkout, or at any git revision
uv run gradelock replay .gradelock/cases --taskset .gradelock/tasksets/terminal-bench-2-1 --build
uv run gradelock replay .gradelock/cases --taskset .gradelock/tasksets/terminal-bench-2-1 --build \
  --ref refs/gradelock/pr-37 --enforce-all --only 'configure-git-webserver/[nsh]*'   # the three invalid cases

# What changed between the pinned grader and the proposed fix
uv run gradelock compare .gradelock/cases --taskset .gradelock/tasksets/terminal-bench-2-1 --build \
  --base 12b7565679ce5006230b820666353673a133db93 --head refs/gradelock/pr-37 --only 'configure-git-webserver/*'

# Does the lock file still list exactly the cases? (what a CI job runs before it trusts a baseline)
# After a new review the owner writes it again: the same command without --check.
uv run gradelock cases lock .gradelock/cases --check

# After a task's run settings changed on purpose: record them, leaving every review as it is.
# The owner runs this, not an assistant: it writes a person's name into each case file.
uv run gradelock cases revalidate .gradelock/cases --taskset .gradelock/tasksets/terminal-bench-2-1 --by "Owner's Name"

# A pull request's whole check, as the action runs it (in a checkout of the pull request)
uv run gradelock gate cases --taskset . --base "$BASE_SHA" --build --labels-json "$PR_LABELS"

# Record new Harbor trials for the offline demo, after changing an example task: one task at a time.
# Run it with the machine quiet: a trial that hits Harbor's time limit is left out, and its scenario fails.
uv run gradelock demo --docker --task csv-dedupe --record

# The benchmark's tables, counted again from benchmarks/records/ (no Docker)
uv run python benchmarks/summarize.py
```

Exit codes: 0 nothing wrong and every requirement met, 1 a confirmed wrong verdict on an
enforced case (or on the task's own reference solution), 2 something could not be
determined or a requirement was not met. On a slow network add
`--harbor-args='--ve UV_HTTP_TIMEOUT=300'`.

## Layout

- `src/gradelock/cases.py`: the case file format, its checks and the review digest
- `src/gradelock/casefile.py`: writes case files: new, review, resolve, revalidate
- `src/gradelock/expectation.py`: whether the tests a case names showed its verdict
- `src/gradelock/context.py`: a task's run settings, kept apart from what a review signed
- `src/gradelock/harbor.py`: runs one solution under Harbor and decides whether the result can be believed
- `src/gradelock/evidence.py`: the evidence policy of a run
- `src/gradelock/process.py`, `leftovers.py`: a child process with a deadline, stopped with everything it
  started; the containers a stopped trial left, and only those
- `src/gradelock/replay.py`: the control run, reruns, outcomes, statuses and exit codes
- `src/gradelock/policy.py`: what a run must have protected before it may pass; the baseline
- `src/gradelock/records.py`: which results files can be read, and whether one agrees with itself
- `src/gradelock/compare.py`: what changed between two replay records, and when they can be compared
- `src/gradelock/resolution.py`: what evidence may close a known defect
- `src/gradelock/meta.py`: provenance for the results file, redaction, the export
- `src/gradelock/report.py`: the terminal table and the Markdown summary
- `src/gradelock/importers.py`: drafts cases from KernelMind's folder layout
- `src/gradelock/demo.py`, `playback.py`: the demo, and the stand-in that plays recorded trials back
- `src/gradelock/examples/`: six original example tasks, their graders, cases, expected results and recordings
- `src/gradelock/discover.py`: the experimental step-removal probe
- `src/gradelock/gate.py`: `gradelock gate`, a pull request's whole check
- `src/gradelock/cli.py`, `cli_replay.py`, `cli_cases.py`, `cli_common.py`: the `gradelock` command
- `action.yml`: a composite action around `gradelock gate`
- `benchmarks/`: `summarize.py`, the exported records of three passes of real trials, and the tables counted from them
- `tests/`: unit tests on a tiny hand-written task, four tests that drive real Harbor,
  `tests/models/` (a second implementation of each example task, to check each case's claim), and
  `test_workflow.py`, which runs the example workflows' scripts in a temporary repository
- `.github/workflows/ci.yml`: this repository's checks; `docs/examples/grader-check.yml` and
  `grader-check-advanced.yml`: workflows for a benchmark repository
- `CHANGELOG.md`, `docs/MIGRATION.md`, `docs/INSTALL.md`, `docs/RELEASE.md`, `CONTRIBUTING.md`
- `.gradelock/`: git-ignored working data: task-set checkout, cases, imported cases, a
  checkout of KernelMind (`sources/`), run results, redacted exports, logs, the owner's
  review queue, and the retired first runner (`retired/`)

## Rules

- **Work only inside this folder.**
- **Public tasks only.** Never ask for or use private material from the owner's past employers.
- **Ask the owner first** before committing, creating a GitHub repository, posting an issue
  or comment, or spending money.
- **A person decides every case.** Draft cases as `proposed`; only the owner marks one `reviewed`.
- **Search existing issues** before calling a bug new.
- **Report failures and skipped tasks plainly.** Few new bugs is a valid result.
- **Do not claim to be first.** Similar tools exist. KernelMind already replays stored wrong
  solutions through Harbor; say so wherever Gradelock is described. See docs/RESEARCH.md.
- **Benchmark files never enter git.** Task files carry a keep-out-of-training-data marker.
  Keep them, and anything derived from them (cases included), under `.gradelock/`, each
  with the marker. Write test fixtures by hand.
- **A run that did not happen is never a verdict.** No reward, a failed trial, a solution
  script that crashed, or a grader that ran no test all mean "undetermined", never "rejected".
- **One Docker job at a time.** Docker here has about 3.8 GB of memory; use tasks that need 2 GB or less.
- **Nothing heavy beside a Docker job.** The example tasks give a trial 60 seconds. On 26 Dec 2026 a test
  run beside one, and later other work on the machine, turned real trials into time-outs.
- **Do not edit `src/` while a background replay is queued.** Each step imports the code afresh.
- **Stay in scope for version 1:** no dashboard, no AI-written attacks, no AI-judged graders,
  no task formats other than Terminal-Bench's, no general mutation engine.
