# Gradelock

A Python command-line tool that guards benchmark graders against regressions. It replays
solutions a person has judged right or wrong through Harbor, the official Terminal-Bench
harness, and fails when a grader gets a reviewed case wrong. A grader is the test script
that decides whether an AI agent solved a benchmark task.

- Formats and rules: [docs/REFERENCE.md](docs/REFERENCE.md)
- Plan, design, evidence and milestones: [docs/PLAN.md](docs/PLAN.md)
- Similar tools, sources, what is unproven: [docs/RESEARCH.md](docs/RESEARCH.md)
- Private business notes (git-ignored, never publish): `docs/BUSINESS.md`

## Status (26 Dec 2026, version 0.2.0, not released)

- **0.2.0 is on `main`.** It was pushed as pull request 2 (branch `v0.2.0`) and merged
  as `4bdc5c8` on 26 Dec 2026, both at the owner's word. Not tagged, not published.
  0.1.0 is `d5c9695`. What changed: [CHANGELOG.md](CHANGELOG.md). What was
  and was not verified: [docs/RELEASE-0.2.0.md](docs/RELEASE-0.2.0.md).
- **Working:** `replay`, `compare`, `cases {new,review,list,lock,resolve,revalidate,import-kernelmind}`,
  `export` and `demo`. New in 0.2.0: a case can name the tests that must show its verdict
  (`[expectation]`); test reports are read strictly; `compare` refuses what it cannot
  vouch for (`compare --ci`); a known defect is closed only on evidence about the case as
  it is now; a task's run settings are watched apart from the review (`[context]`,
  `--require-context`, `cases revalidate`). The rules are in [docs/REFERENCE.md](docs/REFERENCE.md).
- **Synthetic evidence:** three original example tasks in `src/gradelock/examples/`, and
  seven graders for `csv-dedupe` (four for the other two). `gradelock demo` plays 51
  recorded Harbor trials back without Docker: thirteen scenarios.
- **Real evidence, all from 0.1.0:** five Terminal-Bench 2.1 tasks and sixteen draft
  cases: six drafted here (`.gradelock/cases/`) and ten of KernelMind's published
  scripts, imported (`.gradelock/imported/kernelmind/`). All are `proposed`: no person
  has reviewed one, so none is enforced. Thirteen scripts claimed invalid get full marks
  at the pinned commit, after six open upstream reports; none is a new finding. No real
  task has been replayed with 0.2.0.
- **Two holes in 0.1.0 are fixed in 0.2.0.** The example
  workflow installed Gradelock with `uv` inside the pull request's checkout (a `uv.toml`
  there could replace it), and Gradelock started Harbor in the folder it was run in
  (Harbor loads a `.env.local` from it). Five AI review passes each found defects; the
  last fixes (`c27daab`) are tested and not reviewed again.
- **CI:** `.github/workflows/ci.yml` ran on GitHub for 0.1.0 (pull request 1) and for
  0.2.0 (pull request 2 at `40e6a8c`, and `main` at `4bdc5c8`, on 26 Dec 2026). Both
  jobs passed each time.
- **Not yet run:** the example workflow (`docs/examples/grader-check.yml`) on GitHub.
  `tests/test_workflow.py` runs its shell scripts locally; that is a simulation and is
  always described as one.
- **Experimental and frozen:** `gradelock discover` (step removal). Measured on 6 tasks:
  69 shortened solutions, none judged a grader defect (an AI reading no person has checked).
  Spend no more time on it.
- **Next:** the owner reviews the six cases (`.gradelock/REVIEW-QUEUE.md`), then writes
  the upstream comment by hand: Terminal-Bench's contribution guide asks that comments be
  written by a person. See "Upstream route" in the plan.
- Public on GitHub under the MIT licence since 25 Dec 2026. Nothing has been posted to
  any upstream project. Cases, run logs and benchmark files are not in the repository.
- Open decisions are listed under "Decisions waiting on the owner" in the plan.

## Commands

```bash
uv sync                                    # install
uv run gradelock demo                      # thirteen scenarios from recorded trials, no Docker, a few seconds
uv run gradelock demo --brief              # the same, without the reports
uv run gradelock demo --docker             # nine of them through real Harbor, one example task
uv run pytest -m "not docker"              # fast tests, the example workflow's scripts among them
uv run pytest -m docker                    # two tests that drive real Harbor (skipped when Docker is down)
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
# Exits 2 here for now: no lock file has been written, because no case is reviewed yet.
uv run gradelock cases lock .gradelock/cases --check

# After a task's run settings changed on purpose: record them, leaving every review as it is.
# The owner runs this, not an assistant: it writes a person's name into each case file.
uv run gradelock cases revalidate .gradelock/cases --taskset .gradelock/tasksets/terminal-bench-2-1 --by "Owner's Name"

# Record new Harbor trials for the offline demo, after changing an example task.
# Run it with the machine quiet: a trial that hits Harbor's time limit is left out, and its scenario fails.
uv run gradelock demo --docker --task csv-dedupe --task ini-merge --task ledger-replay --record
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
- `src/gradelock/replay.py`: the control run, reruns, outcomes, statuses and exit codes
- `src/gradelock/policy.py`: what a run must have protected before it may pass; the baseline
- `src/gradelock/records.py`: which results files can be read, and whether one agrees with itself
- `src/gradelock/compare.py`: what changed between two replay records, and when they can be compared
- `src/gradelock/resolution.py`: what evidence may close a known defect
- `src/gradelock/meta.py`: provenance for the results file, redaction, the export
- `src/gradelock/report.py`: the terminal table and the Markdown summary
- `src/gradelock/importers.py`: drafts cases from KernelMind's folder layout
- `src/gradelock/demo.py`, `playback.py`: the demo, and the stand-in that plays recorded trials back
- `src/gradelock/examples/`: three original example tasks, their graders, cases and recordings
- `src/gradelock/discover.py`: the experimental step-removal probe
- `src/gradelock/cli.py`, `cli_replay.py`, `cli_cases.py`, `cli_common.py`: the `gradelock` command
- `tests/`: unit tests on a tiny hand-written task, two tests that drive real Harbor, and
  `test_workflow.py`, which runs the example workflow's scripts in a temporary repository
- `.github/workflows/ci.yml`: this repository's checks; `docs/examples/grader-check.yml`: a workflow for a benchmark repository
- `CHANGELOG.md`, `docs/MIGRATION.md`, `docs/INSTALL.md`, `docs/RELEASE-0.2.0.md`, `CONTRIBUTING.md`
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
