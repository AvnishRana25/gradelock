# Changelog

What changed in each version, for someone who already uses Gradelock. Entries marked
**changed** alter what a command prints, writes or exits with.

## Unreleased

- New: `gradelock plan` lists the tasks a change touches, why, and how many trials replaying them
  takes. It runs nothing and enforces nothing; the gate still replays every case.
- **changed** A named test that stands for parameter sets is checked for contradictions across
  all of them. A report listing `test_x[1]` as both passed and failed used to give
  `requirement_verified` for `required_fail = ["test_x"]`, exit 0. It is now
  `inconsistent_evidence`, exit 2.
- **changed** `required_pass` and `required_run` on such a name need every parameter set the
  reference solution ran. A set that was missing or skipped used to be hidden by the others.
- **changed** The example task `schema-migrate`'s graders no longer reject a correct answer for how
  its statements are written: keywords or names in another case, names in double quotes,
  backticks or brackets, comments. Each table and index is still compared whole, as the words
  SQLite reads, and now with what SQLite says it made of it. Three such answers are new cases;
  the corpus has 49. A name in single quotes is still read as a text value and rejected.
- **changed** The same graders no longer give full marks to a database with data of the
  solution's own in `sqlite_sequence`, or with `ANALYZE`'s statistics tables.
- **changed** A named test that ends in `]` no longer also stands for ids that add `[…]` to it.
- Parameter set ids must be the same from run to run: one the reference solution ran and a
  later run does not list is now missing evidence where it used to be passed over.

## 0.3.0 (28 Dec 2026)

Released on GitHub as the tag `0.3.0`, the first release; not on PyPI. This version was
prepared after an outside audit of 0.2.0.
It found, and each of these was reproduced on `43ad38f` before anything was changed:

- the example grader shipped as *sound* for `ledger-replay` gave full marks to an answer
  with a made-up account ([docs/CASE-STUDY.md](docs/CASE-STUDY.md));
- `replay --ci` exited 0 on recordings played back, with no trial run;
- full marks from a grader that wrote no test report were believed by default;
- a test the grader simply did not report counted for as much as one that passed;
- a Harbor run that hung was killed alone, and what it had started kept running (seen
  with a stand-in for Harbor: its containers would have been left too);
- the example workflow was 263 lines, most of it shell inside `run:` blocks.

An AI audit of this branch, made on 27 Dec 2026 before it was finished, found more.
Each was reproduced by a test that failed before the fix:

- the example grader shipped as *sound* for `schema-migrate`, a task new in this
  version, gave full marks to three answers its instruction forbids
  ([docs/CASE-STUDY.md](docs/CASE-STUDY.md#and-once-more-in-a-task-written-after-the-fix));
- a test missing from the reference solution's report counted for more than one it
  called skipped;
- `compare --ci` passed a simulated record edited to list no runs;
- the gate could not be passed at all by a grader that stops at its first failed test.

Upgrading: [docs/MIGRATION.md](docs/MIGRATION.md). Measurements:
[docs/BENCHMARK.md](docs/BENCHMARK.md).

### Added

- **An evidence policy**, one for a whole run, printed with every report and written into
  every record: whether full marks need a test report, whether a report with a gap is
  believed, and whether a recording may stand in for a trial. The table is in
  [docs/REFERENCE.md](docs/REFERENCE.md#the-evidence-policy).
- `--allow-reward-only`, for a grader that only ever writes a reward. Without it such a
  grader gives no verdict.
- `--simulation`, the one way to give a recording played back a status, for
  demonstrations. The report begins by saying so, nothing in it is counted as confirmed,
  and `compare` reads such a record only when it is told `--simulation` too.
- **Every report says what its verdicts rest on**: how many runs were fresh trials, how
  many were recordings, how many infrastructure failures, how many verdicts were
  confirmed by trials run now and how many findings were not. A result carries
  `independent` and `confirmed`.
- `--trial-timeout SECONDS` (default 3600) and `--max-seconds SECONDS`. A trial past its
  deadline is stopped with its whole process group; Harbor is asked first, so that it
  takes its containers down, and killed after a minute if it has not ended. Containers a
  stopped trial left behind are removed, and only those of trials this run started.
- **`gradelock gate`**: a pull request's whole check in one command, where the example
  workflow had shell. In a checkout of the pull request it finds the base commit, exits 0
  when no task and no case differs from it, checks the lock file, takes the baseline
  from the base commit (or from the checkout when the base has none, the two are the
  same, or a `gradelock-baseline:` label approves exactly that file), requires an
  enforced case for every task the pull request adds, and replays every case with `--ci
  --require-reviewed --require-both-claims --require-context
  --require-complete-reports`. `--compare-base` adds a report of what changed since the
  base. `--allow-unreviewed` leaves out the review requirement, for synthetic examples,
  and `--allow-incomplete-reports` the complete reports, for graders that stop at their
  first failed test. What it found is written to `gate.json`. The cases, the task folders and the
  lock file must be in the commit and reached through folders only, and the gate needs
  git 2.38 or newer. What an AI security review found in it, what was fixed and what was
  not: [docs/CI.md](docs/CI.md#what-the-gate-relies-on-and-what-it-does-not-catch).
- `action.yml`: a composite action that installs Gradelock outside the checkout, runs
  `gradelock gate` and uploads what it wrote. It gives the gate 3000 seconds
  (`max-seconds`), under the job's 60 minutes, so that a slow run ends with its records
  and exit code 2 and is not cut off by GitHub with nothing. In the gate `--max-seconds`
  is for both replays together: the comparison with the base gets what the replay of
  the head left, and is not made when nothing is. Tried on GitHub on ten runs of eight
  pull requests: [docs/CI.md](docs/CI.md#the-first-runs-on-github).
- `docs/examples/grader-check-advanced.yml`: the same job written out as steps, for a
  repository that runs no third-party action.
- Three more example tasks (`event-rollup`, `checkpoint-resume`, `schema-migrate`) and
  more cases for the first three: six tasks and 46 cases, each claim checked against a
  second implementation of the task (`tests/models/`). All of it is synthetic and
  written by an AI assistant; no person has reviewed it.
- `benchmarks/summarize.py` and [docs/BENCHMARK.md](docs/BENCHMARK.md): what the tool did
  on those tasks in real Harbor trials, counted against tables written by hand.
- `gradelock demo` has sixteen scenarios where there were thirteen: the grader this
  project shipped as sound and was not, that grader against its correction, and a run on
  recordings where fresh trials are required.

### Changed

- **changed** Full marks from a grader that wrote no test report are no verdict
  (`reward_only`, exit 2). 0.2.0 accepted them unless `--require-test-evidence` was
  passed. That flag is still accepted and does nothing; `--allow-reward-only` restores
  the old reading and says so in the report.
- **changed** A test the reference solution's report lists and a run's report lacks, or
  the other way round, is a gap: the verdict is `partial`, and no verdict under
  `--require-complete-reports`. 0.2.0 read such a report as complete. A missing test now
  never counts for more than one the report calls skipped. That holds for the reference
  solution's own report too, which is set against the grader's files: a test function
  pytest would collect there by its default rules, and that the report never lists, is a
  gap, where it used to be a note.
- **changed** A test listed both as failed and with another status no longer supports a
  rejection.
- **changed** A recording played back is never a verdict: the run exits 2 with "fresh
  trials are required". 0.2.0 gave it a status and marked it as a recording. This is the
  default with or without `--ci`.
- **changed** `compare` refuses a record in which a recording was given a verdict, unless
  told `--simulation`; under `--ci` it refuses a record whose runs do not say whether
  they were trials (one written by 0.1.0, or one whose verdicts list no runs); and with
  two saved records it refuses an
  option that only a replay can obey, where it ignored it.
- **changed** `cases resolve` counts only trials that were run then, and a run that does
  not say what it was counts neither way.
- **changed** The results file is `schema_version` 4 and the verdict engine is 3. New:
  `execution.fresh_runs`, `recordings`, `max_seconds`, `trial_timeout_sec`, and for each
  result `independent`, `confirmed` and `distribution.fresh`. Schema 2 and 3 files are
  still read; what they lack is "not recorded". A schema 4 record whose counts disagree
  with the runs it lists, or that does not list its runs, is refused.
- **changed** Every git command Gradelock starts in a task set (`replay --ref`,
  `compare --base/--head`, `gate`, and the commit a record names) carries
  `-c safe.bareRepository=explicit`. A folder that holds the files of a git repository
  committed as ordinary files is refused, where it was read as the repository. So is a
  task set that really is a bare repository.
- **changed** A results file is written whole or not at all. An interrupted run (Ctrl-C,
  `kill`, a hang-up, a cancelled CI job) stops Harbor, exits 2 and writes
  `results.partial.json`, which no command reads as a result. 0.2.0 wrote nothing, and a
  terminated run left Harbor running.
- **changed** A Harbor run past its deadline is stopped with everything it started. 0.2.0
  had the same one-hour limit, fixed, and killed only the first process, so what
  that had started ran on.
- **changed** When Harbor cannot start a trial at all, the run is tried three times; once
  that has failed for one run, later runs in the same replay are tried once each.
- **changed** Harbor's output is kept in a file and only its end is read.
- **changed** The `ledger-replay` example's sound grader checks the whole answer, its
  instruction says in words that the object holds the accounts and nothing else, and its
  journal has three more accounts. The grader as 0.2.0 shipped it is kept as
  `graders/ledger-replay/former.py`. The inputs of `csv-dedupe` and `ini-merge` can now
  show two wrong solutions they used to hide (one that sorts the rows, one that
  lowercases section names), and a valid alternative for `ini-merge` that was wrong on
  padded section names was corrected. The `schema-migrate` grader compares each table and
  index whole, as the statement SQLite holds for it but for white space that means
  nothing, and refuses a view or a trigger.
- **changed** `gradelock demo --docker` runs `csv-dedupe` when no task is named.
- **changed** `gradelock export` copies `independent` and `confirmed` only when they are a
  whole number and a boolean, and a run's verdict and evidence only when they are known
  words.
- **changed** `docs/PLAN.md` no longer holds the session-by-session history of 0.1.0 and
  0.2.0. It is in git: `git show 43ad38f:docs/PLAN.md`. `docs/REFERENCE.md` is three
  documents: the requirements for a check and the gate are in `docs/CI.md`, and the
  results file in `docs/RECORDS.md`. `docs/RELEASE-0.2.0.md` gave way to
  `docs/RELEASE.md`.
- **changed** An interrupted `gradelock demo` stops there and records nothing. It used to
  go on to the next grader.
- **changed** `docs/examples/grader-check.yml` is a 26-line workflow that calls the
  action, where it was 263 lines. There is one job where there were two. `REVIEW_RULE`
  is gone: use the action's `allow-unreviewed` input. The comparison with the base is
  off unless `compare-base` is "true". A base commit that is not in the checkout stops
  the check with exit code 2, where the shell read it as "the base has no lock file".

### Not changed

- Case files and the lock file: the case schema is still 2, the lock schema 1, and no
  review made by 0.2.0 is void.
- Exit codes keep their meaning: 0, 1 a confirmed wrong verdict, 2 not determined or a
  requirement not met.
- Zero runtime dependencies. Harbor 0.31.0 is the only version tested.
- `gradelock discover` is still an experiment, and frozen. It uses the default evidence
  policy and so cannot probe a grader that writes only a reward.

## 0.2.0 (26 Dec 2026)

Merged to `main` as `4bdc5c8`; not tagged and not published. This version was prepared after an independent review of
0.1.0 found that a rejection was believed whatever caused it, that a test report was read
leniently, that `compare` could exit 0 having compared nothing, that a known defect could
be closed on evidence about another version of the case, and that a task's run settings
could change under a reviewed case unnoticed. Each is reproduced by a test and fixed.
Upgrading: [docs/MIGRATION.md](docs/MIGRATION.md).

### Added

- **A case can name the tests that must show its verdict.** An `[expectation]` table
  (`required_fail`, `required_fail_any`, `required_pass`, `required_run`) is part of what
  a review signs. Every result now says what its runs are evidence of
  (`target_evidence`). A rejection that is not through the named tests is `inconclusive`,
  exit code 2, and never counts as the grader checking what the case is about.
  `--require-target-evidence` asks that every enforced case names its tests.
- **Run settings are watched.** `cases new` and `cases review --taskset` record the task's
  run settings (image, CPUs, memory, time limits, environment variable names) in an
  unsigned `[context]` table. A replay reports when they have changed;
  `--require-context` makes that exit 2; `cases revalidate` records the new settings
  without touching a review. The lock file holds a digest of them, so a baseline notices
  a change that rewrites its own record.
- **`compare --ci`**, `--require-comparable-cases` and `--require-head-pass`.
- **`cases resolve --manual --reason`**, for a fix a person vouches for without a run.
- `--require-complete-reports`: believe no verdict from a report in which a test did not
  run or an id is listed twice.
- `gradelock demo --brief`, and thirteen demo scenarios where there were seven: a
  rejection for an unrelated reason, a test a case relies on that is gone, a grader
  rewritten without changing what it checks, a corrected grader, the strictest evidence
  rules, and two runs that cannot be compared.
- A recording played back by the demo's stand-in for Harbor is marked as one, in the
  results file (`recorded`, `execution.recorded_runs`), in the summary line and in an
  export.
- `docs/examples/grader-check.yml`: an approval label bound to the exact lock file a
  maintainer read; a new or renamed task must come with a case; evidence rules on both
  replays. `tests/test_workflow.py` runs its scripts as written in a temporary repository.
- **Security, if you copied the 0.1.0 example workflow:** its install step ran `uv` inside
  the pull request's checkout, where a `uv.toml` from the pull request could name its own
  package index and build tools and so replace Gradelock itself. The step now runs
  outside the checkout with `--no-config`, and the workflow sets `UV_NO_CONFIG`. Its
  replay job could also be skipped, and so pass as a required check, when the job before
  it failed; it now runs in that case. The action that installs `uv` took the version to
  install from the pull request's files; the workflow now names one, and keeps the
  action's cache outside the checkout. Copy the new file.
- **Security, in 0.1.0 itself:** Harbor was started in the folder `gradelock` was run in.
  Harbor 0.31.0 loads a `.env.local` from that folder, and a `DOCKER_CONFIG` set there
  points Docker at a folder of the pull request's own, plugins included. That the file is
  loaded and the folder resolved was confirmed by reading Harbor's source; that a planted
  plugin then runs was not tried. Harbor is now started in an empty temporary folder.

### Changed

- **changed** Harbor is started in an empty temporary folder. Nothing in `--harbor` or
  `--harbor-args` may depend on the folder you are in: a relative path, `uv run harbor`
  or a relative `PYTHONPATH` no longer finds what it found.
- **changed** Against a lock file written by 0.1.0, a case that a known defect excuses is
  reported by `--baseline`: that lock holds no last day, so it cannot show the day was
  not moved on. Write the lock again in a change someone approves.
- **changed** A test report with an entry that has no name, a status outside `passed`,
  `failed`, `skipped`, `pending`, `other`, or a field of the wrong type is refused whole
  (the trial is `undetermined`). 0.1.0 dropped the entry and believed the rest.
- **changed** A report that lists a test that did not run, or an id more than once, gives
  evidence class `partial`. The verdict stands unless `--require-complete-reports`.
- **changed** A test id is compared whole. 0.1.0 cut ids at 200 characters, so two long
  ids could be taken for one. What is printed is still shortened, now with a digest.
- **changed** `compare` exits 2 when no case is in both records and comparable: two empty
  records, a lone added case, or two records that share only a reference solution.
  0.1.0 exited 0.
- **changed** `compare` reports a case that is only in the head record and failed there
  as `added_failing` (exit 2), and a case that was enforced at base and is not at head as
  `newly_unenforced` (exit 2), including one the base run already failed.
- **changed** `compare` refuses to pair two runs made with different Harbor versions,
  different verdict rules, or different `--require-complete-reports`. It notes, and under
  `--ci` refuses, differences in `--repeat`, `--confirm`, `--enforce-all`, machine
  architecture and operating system.
- **changed** `compare` checks both records before using them and refuses one that
  contradicts itself, has duplicate case ids, or has an id no case could have.
- **changed** `compare` prints a "needs attention" block and one summary line, the same
  in the terminal, the Markdown summary and `comparison.json`, which gains `policy`,
  `summary`, `notes`, `policy_violations` and `head_failures`.
- **changed** `cases resolve` needs `--results FILE` or `--manual --reason`. With a
  results file it refuses evidence that is not about the case as it is now: a record
  from 0.1.0's verdict rules, another content digest, a review that was not current, one
  run, runs without test evidence, recordings played back, other run settings. The
  `[resolution]` table records what the resolution rests on.
- **changed** `cases lock` writes a `context_sha256` and an `excused_until` for every
  case, and `cases lock --check` fails on a lock without them. Write a 0.1.0 lock again
  once. A baseline now also notices a known defect whose last day was moved on or removed.
- **changed** The results file is `schema_version` 3 and holds `gradelock.verdict_engine`,
  the run settings and their digest for each task, `docker_image_pinned`, and for each
  result `target_evidence`, `context` and `context_changes`. Schema 2 files are still
  read by `compare` and `export`.
- **changed** `cases new` writes a `[context]` table. `cases list` has a "names tests"
  column. The replay table has an "evidence of" column, a coverage line that counts cases
  graded through tests they name, and an "execution context" block when settings changed.
- **changed** The reason for an acceptance reads "N of N tests passed" where it read "N
  of N tests reported".
- **changed** An interrupted run (Ctrl-C) prints one line and exits 2. 0.1.0 printed a
  traceback and exited 130.
- **changed** Error messages are printed on one line with unprintable characters shown
  as `?`.
- **changed** A case folder, or its task's folder, that is a link is refused.
- **changed** `gradelock demo` writes `comparison-<base>-to-<head>.json` files where it
  wrote `comparison.json`, and with `--record` saves recordings only when every scenario
  came out as expected.
- **changed** `gradelock export` keeps of a task only its digests and image name, hides a
  login in the image name, and copies `target_evidence` and `context` only when they hold
  one of their known words.

### Not changed

- The case file's `schema_version` is still 2, and a case without `[expectation]` signs
  exactly what it signed in 0.1.0: no review made by 0.1.0 is void.
- Exit codes keep their meaning: 0, 1 a confirmed wrong verdict, 2 not determined or a
  requirement not met.
- Zero runtime dependencies. Harbor 0.31.0 is the only version tested.

## 0.1.0 (25 Dec 2026)

First version: `replay`, `compare`, `cases {new, review, list, lock, resolve,
import-kernelmind}`, `export`, `demo`, and the experimental `discover`. Reviews bound to a
digest of what was reviewed; `--ci` and `--baseline`; three synthetic example tasks with
recorded Harbor trials.
