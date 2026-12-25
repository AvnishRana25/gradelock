# Gradelock

A Python command-line tool that guards benchmark graders against regressions. It replays
solutions a person has judged right or wrong through Harbor, the official Terminal-Bench
harness, and fails when a grader gets a reviewed case wrong. A grader is the test script
that decides whether an AI agent solved a benchmark task.

- Plan, design, evidence and milestones: [docs/PLAN.md](docs/PLAN.md)
- Similar tools, sources, what is unproven: [docs/RESEARCH.md](docs/RESEARCH.md)
- Private business notes (git-ignored, never publish): `docs/BUSINESS.md`

## Status (25 Dec 2026)

- **Working:** `gradelock replay` on two tasks: `configure-git-webserver` (five drafted
  cases) and `db-wal-recovery` (one). Four wrong solutions from three open upstream reports
  reproduce as false accepts. The fix proposed upstream for the first task rejects all three
  of its wrong solutions and leaves one false reject in place. See "What has been shown" in the plan.
- **Experimental and frozen:** `gradelock discover` (step removal). Measured on 6 tasks:
  69 shortened solutions, none judged a grader defect (an AI reading no person has checked).
  Spend no more time on it.
- **Next:** the owner reviews the six cases; then a CI run on Linux; then more cases from published reports.
- Public on GitHub since 25 Dec 2026, with no licence chosen yet. Nothing has been posted to any
  upstream project. Cases, run logs and benchmark files are not in the repository.
- Open decisions are listed under "Decisions waiting on the owner" in the plan.

## Commands

```bash
uv sync                                    # install
uv run pytest                              # all tests (the Harbor test skips when Docker is down)
uv run pytest -m "not docker"              # fast tests only
uv run pytest --cov=gradelock --cov-report=term-missing
uv run ruff check . && uv run ruff format --check .

# Fetch the task set once, at the pinned commit, and the proposed fix for issue 133
git clone https://github.com/harbor-framework/terminal-bench-2-1 .gradelock/tasksets/terminal-bench-2-1
git -C .gradelock/tasksets/terminal-bench-2-1 checkout 12b7565679ce5006230b820666353673a133db93
git -C .gradelock/tasksets/terminal-bench-2-1 fetch origin pull/37/head:refs/gradelock/pr-37

# Replay every case against the grader as it is in the checkout, or at any git revision
uv run gradelock replay .gradelock/cases --taskset .gradelock/tasksets/terminal-bench-2-1 --build
uv run gradelock replay .gradelock/cases --taskset .gradelock/tasksets/terminal-bench-2-1 --build \
  --ref refs/gradelock/pr-37 --enforce-all --only 'configure-git-webserver/[nsh]*'   # the three invalid cases

# Experimental probe: remove one step at a time from a reference solution
uv run gradelock discover <task> --taskset .gradelock/tasksets/terminal-bench-2-1 --build
```

Exit codes: 0 nothing wrong, 1 a confirmed wrong verdict on a reviewed case (or on the
task's own reference solution), 2 something
could not be determined. On a slow network add `--harbor-args='--ve UV_HTTP_TIMEOUT=300'`.

## Layout

- `src/gradelock/cases.py`: the case file format and its checks
- `src/gradelock/harbor.py`: runs one solution under Harbor and decides whether the result can be believed
- `src/gradelock/replay.py`: the control run, reruns, outcomes, statuses and exit codes
- `src/gradelock/discover.py`: the experimental step-removal probe
- `src/gradelock/cli.py`: the `gradelock` command
- `tests/`: unit tests on a tiny hand-written task, plus two tests that drive real Harbor
- `.gradelock/`: git-ignored working data: task-set checkout, cases, run results, logs,
  and the retired first runner (`retired/`)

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
- **Do not edit `src/` while a background replay is queued.** Each step imports the code afresh.
- **Stay in scope for version 1:** no dashboard, no AI-written attacks, no AI-judged graders,
  no task formats other than Terminal-Bench's, no general mutation engine.
