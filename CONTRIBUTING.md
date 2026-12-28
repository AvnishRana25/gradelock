# Contributing

Issues and pull requests are welcome. This is a small project with one maintainer, so a
short issue before a large change saves both of us time.

## Setting up

```bash
git clone https://github.com/AvnishRana25/gradelock
cd gradelock
uv sync
uv run gradelock demo                         # sixteen scenarios from recorded trials, no Docker
uv run pytest -m "not docker"                 # the fast tests
uv run ruff check . && uv run ruff format --check .
```

With Docker running:

```bash
GRADELOCK_REQUIRE_DOCKER=1 uv run pytest -m docker    # four tests that drive real Harbor
uv run gradelock demo --docker                        # the example graders through real Harbor
```

Docker trials run one at a time, and Harbor's time limits are short: on a busy machine a
trial can hit one and be reported as an infrastructure failure. That is the right
report. Run them when the machine is quiet.

## What a change needs

- **A test that fails without it.** A fix for a wrong verdict starts with the smallest
  results or trial that shows the wrong verdict. The tests are named for the behaviour
  they pin, and many say what was "seen in review".
- **No weaker assertion.** If a test has to change, say in the pull request what it used
  to assert and why that was wrong.
- Coverage is measured with branches, and CI fails under 90 per cent.
- `ruff check` and `ruff format --check` clean. Functions have type annotations.
- If it changes what a command prints, writes or exits with, a line in
  [CHANGELOG.md](CHANGELOG.md) and, when a file format moves, in
  [docs/MIGRATION.md](docs/MIGRATION.md).

Where things are: [CLAUDE.md](CLAUDE.md) under "Layout". The verdict rules read top to
bottom: `judge` in `harbor.py`; `settle`, `_outcome`, `_status` and `exit_code` in
`replay.py`; `assess` in `expectation.py`; then `policy.py`. The rules themselves are
written out in [docs/REFERENCE.md](docs/REFERENCE.md), and a change to one changes both.

## Rules that are not negotiable

1. **No benchmark files in this repository.** Not a task, not a test, not a solution,
   and nothing derived from one, cases included. Benchmark task files ask to be kept out
   of training data. Test fixtures are written by hand; the example tasks are original.
2. **Only a person marks a case `reviewed`.** Never sign a case with someone else's name,
   and never mark one reviewed that nobody read against the task's instruction. Use
   `--synthetic` only for a task and solution written together.
3. **A run that did not happen is never a verdict.** No reward, a failed trial, a
   crashed solution script and a grader that ran no test are all "undetermined". A change
   that turns any of them into a rejection or a pass will not be merged.
4. **Exit code 1 means a confirmed wrong verdict and nothing else.** A crash, a bad
   argument and a missing file exit 2.
5. **Say what was measured.** A number in the documentation names what produced it. An
   integration that was not run is described as not run.

## Changing the example tasks

The recorded demo plays back Harbor trials found by the digest of the exact task and
solution they graded. Change any byte of an example task, grader or solution and its
recordings no longer match. Record them again, with Docker, on a quiet machine:

```bash
uv run gradelock demo --docker --task csv-dedupe --record     # one task at a time; each replaces its own recordings
uv run pytest tests/test_demo.py tests/test_examples_oracle.py
```

A trial Harbor marked as failed is never saved as a recording, and one test checks that
the recordings are exactly the trials the demo needs.

A new or changed example needs three things beside its files, and
`tests/test_examples_oracle.py` checks them without Harbor: a model of the task in
`tests/models/` that every solution claimed valid agrees with and every solution claimed
invalid does not; a row for every solution under every grader in
`src/gradelock/examples/expected/<task>.json`, written by hand; and a review made with
`gradelock cases review --synthetic`, never with a person's name. The numbers in
[docs/BENCHMARK.md](docs/BENCHMARK.md) are made from real trials on these tasks: run the
passes again as `benchmarks/summarize.py` describes, or say in the pull request that the
published numbers are older than the change.

## Security

A task is code, and replaying one runs it. See "What replaying a task runs" in the
reference. To report a way to make a check pass that should not, open an issue; there is
nothing here that needs private disclosure, because the tool holds no secrets and runs
nowhere but on your own machine or CI runner.
