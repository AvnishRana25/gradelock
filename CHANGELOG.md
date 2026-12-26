# Changelog

What changed in each version, for someone who already uses Gradelock. Entries marked
**changed** alter what a command prints, writes or exits with.

## 0.2.0 (unreleased)

Not tagged and not published. This version was prepared after an independent review of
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
