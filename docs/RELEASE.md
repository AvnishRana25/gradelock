# Gradelock 0.3.0: what was checked, and what was not

0.3.0 came to `main` through pull request 4, on top of `43ad38f` (0.2.0). It was released on
GitHub on 28 Dec 2026 as the tag `0.3.0`, and is not on PyPI. What changed for a user is in [CHANGELOG.md](../CHANGELOG.md); how to upgrade is in
[MIGRATION.md](MIGRATION.md). This page says what stands behind it. The notes for 0.2.0
are in git: `git show 43ad38f:docs/RELEASE-0.2.0.md`.

Everything here was written and run by an AI coding assistant on 27 and 28 Dec 2026, on
one machine and in CI. The reviews named below were made by AI review agents. No person has
reviewed the code or the examples. The owner has reviewed five cases on real tasks.

## Why this version exists

An outside audit of 0.2.0 scored it 7.1 out of 10 and named these defects. Each was
reproduced on `43ad38f` before anything was changed. The audit's report did not say
whether a person or an AI wrote it.

| What the audit found | Seen on `43ad38f` | What holds it now |
|---|---|---|
| The `ledger-replay` grader shipped as *sound* accepted an answer with a made-up account | reward 1 in 4 of 4 real Harbor trials, 5 of 5 tests passed | the grader checks the whole answer; the old one is kept as `former.py` with two cases that fail it; `tests/test_examples_oracle.py`; [CASE-STUDY.md](CASE-STUDY.md) |
| `replay --ci` passed on recordings played back, with no trial run | exit 0 | a recording is no verdict unless `--simulation`, and never confirms anything; `tests/test_recordings.py` |
| Full marks from a grader that wrote no test report were believed | accepted by default | no verdict unless `--allow-reward-only`; `tests/test_harbor.py`, `tests/test_replay.py` |
| A test the report simply left out counted for as much as one that passed | evidence `verified` | a gap makes the evidence `partial`, and no verdict under `--require-complete-reports`; `tests/test_expectation.py` |
| A Harbor run that hung was killed alone | with a stand-in for Harbor: the first process was killed and its child kept running. That containers would be left was inferred, not seen | the whole process group is stopped at a deadline, and this run's own containers removed; `tests/test_process.py`, `tests/test_reliability.py`, two of them on real Docker |
| The example workflow was 263 lines, most of it shell | read | `gradelock gate` and a 26-line workflow around `action.yml`; `tests/test_gate.py`, `tests/test_workflow.py` |

## What was run

All on a MacBook Air M2 with 8 GB, macOS 26.4.1, Docker Desktop 28.5.1 with 4.1 GB,
Python 3.13.1, uv 0.11.23, Harbor 0.31.0.

| Check | 0.2.0 at `43ad38f` | 0.3.0 |
|---|---|---|
| Fast tests | 840 passed, 131 s | 1185 passed in a fresh clone, 153 s in four parallel parts |
| Branch coverage (floor in CI: 90) | 97% (2714 statements) | 97% (3493 statements) |
| `ruff check`, `ruff format --check` | clean | clean |
| Tests on real Harbor in Docker | 2 passed, 229 s | 4 passed, 279 s |
| `gradelock demo` (recordings, no Docker) | 13 of 13 | 16 of 16 |
| `gradelock demo --docker` on `csv-dedupe` | 9 of 9, 351 s | 9 of 9 in each of three passes: 405, 1902 and 334 s |
| Wheel built, installed into an empty environment, demo run from it outside the tree | yes | yes: 204 files, 16 of 16, 32 s |
| Real Harbor trials on all six example tasks | - | three passes, 630 trials, no infrastructure failure: [BENCHMARK.md](BENCHMARK.md) |

The Docker tests and the third pass of the benchmark ran at `904046e`. Every commit after
it changes documents, the benchmark's records and script, and two test files that check
those; nothing under `src/gradelock` but the examples' README. The first two passes ran on
earlier commits, which are named with what changed since in
[BENCHMARK.md](BENCHMARK.md#provenance).

Docker's containers, networks and volumes were listed before and after the trials of each
day. Containers were the same on both days, networks and volumes on the second; on the
first they were not compared afterwards. No image of these trials is left either: the
newest image Harbor built is of 25 Dec. The build cache was not listed before. It holds
13 GB, some of it from these builds, and was left alone.

On GitHub (pull request 4 at `91d63f9`, 28 Dec 2026; `ubuntu-latest`: Ubuntu 26.04, x86-64,
Python 3.14.4, Docker 29.4.2) both jobs of this repository's CI passed at the first try:

| Check | Result |
|---|---|
| Fast tests | 1185 passed, 214 s; coverage 97% |
| Wheel built, installed clean, recorded demo from it | 16 of 16 |
| Tests on real Harbor in Docker, the two of the deadline among them | 4 passed, 397 s |
| `gradelock demo --docker` on `csv-dedupe` | 9 of 9 |

On two real Terminal-Bench 2.1 tasks, on the Mac, 28 Dec 2026: the five cases the owner had
reviewed that day and one draft, replayed at the pinned commit, and for
`configure-git-webserver` also with the fix proposed upstream. 24 trials, no infrastructure
failure, and each verdict on a reviewed case was as written down before the run: [PLAN.md](PLAN.md#reviewed-by-the-owner-and-replayed-with-030).

## Reviews, all by AI agents

| Review | Found | Now |
|---|---|---|
| Correctness of the new code, by reading | `gate --compare-base` exited 0 when interrupted during the base replay; a schema 4 record with `runs` removed was accepted; the benchmark script kept an earlier collection's records and overstated repeatability; a second interrupt lost its message | each reproduced by a test that failed, and fixed |
| Security of `gradelock gate`, with throwaway repositories and a stand-in for Harbor, in five passes | the first four each found ways to exit 0 with a grader weakened or a case removed and no approval: a git repository's files committed into the task set (which also ran code of the pull request's choosing), cases behind a link, a task moved or copied to where the gate did not look, a task set that is a link. The fifth found none | fixed and tested; four limits are open: [CI.md](CI.md#what-the-gate-relies-on-and-what-it-does-not-catch) |
| Correctness of those fixes, by reading | the gate passed a task set linked to the top of its own repository; it stopped every pull request of a repository that keeps the retired cases of a removed task; the benchmark script could delete kept records when given the wrong folder; nothing tested that the gate checks git's version | each reproduced by a test that failed, and fixed |
| The documents against the code | some twenty statements that the code contradicts, or that leave something out | corrected in the documents; the code was right |
| The whole version, as a skeptical outside auditor would read it | the sound `schema-migrate` grader gave full marks to three answers its instruction forbids; a test missing from the reference solution's report was only a note; `compare --ci` took a record that lists no runs; the gate could never pass for a grader that stops at its first failed test | each reproduced by a test that failed, and fixed: [CASE-STUDY.md](CASE-STUDY.md) |
| Correctness of those fixes, in three passes | the first correction of that grader let four more wrong answers through; the second refused an honest one over white space and let one more wrong one through; healthy pytest reports were called incomplete, and some real gaps missed; the gate's time limit was given to each of its two replays whole | each reproduced by a test that failed, and fixed; what is left is listed under [REFERENCE.md](REFERENCE.md) and [CI.md](CI.md) as limits |

Most passes found something the pass before had not, in code written the same day. That
is a version still being found out, not one shown to hold. The gate is the part to read
first.

## Not run, and why

| Check | Status |
|---|---|
| The benchmark on Linux | **Not run.** CI ran one of the six example tasks there |
| `action.yml` on a fork's pull request, in a public repository, or on a real benchmark | **Not run.** It ran, with both example workflows, in ten runs of eight pull requests in a private trial repository, each as written down beforehand: [CI.md](CI.md#the-first-runs-on-github) |
| The other three real tasks with 0.3.0, and any real task on Linux | **Not run.** For those three the evidence is from 0.1.0 |
| A second Harbor version, Windows | **Never run** |
| GitHub's limit on the length of a label | **Unverified.** GitHub accepted the approval label at its 43 characters |
| A person's review of the code, the gate, the examples or the benchmark | **None** |

## The release checklist

The owner released it with two of these open.

- [x] Version is 0.3.0 in `pyproject.toml` and `gradelock --version`
- [x] Changelog, migration guide, install notes, contribution guide
- [x] Fast tests, lint and format pass locally; coverage above the 90 per cent floor
- [x] Wheel builds, installs clean, and runs the demo outside the source tree
- [x] Records written by 0.1.0 and 0.2.0 are still read; no review made by 0.2.0 is void
- [x] The four Docker tests and `demo --docker` pass on this machine
- [x] The branch pushed and CI green on GitHub
- [x] `action.yml` run on GitHub, in a repository made for it
- [x] At least one real case reviewed by a person and replayed with this version
- [ ] A person's review of `gradelock gate`
- [ ] An author in the package metadata, and a decision on PyPI
- [x] A tag and a GitHub release, at the owner's word

## Limits that remain

The README lists them. The ones most worth knowing before relying on this version:

- One real case is enforced. The reviews are the owner's, made with the help of the AI
  assistant that drafted the cases; no maintainer of a benchmark has made one.
- The benchmark is synthetic and has one author. It shows the tool reports defects it
  was given cases for. It is not a detection rate for defects nobody knows about.
- `gradelock gate` has four open limits, and five of the first six AI reviews of it
  found a way through: [CI.md](CI.md#what-the-gate-relies-on-and-what-it-does-not-catch).
- A results file is not signed, and a review does not prove who signed it.
- The image a trial ran in is not identified.
- Only Harbor 0.31.0, on one Mac and GitHub's Linux runner.
