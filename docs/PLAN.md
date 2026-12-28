# Gradelock plan

The session-by-session history of versions 0.1.0 and 0.2.0 was removed from this file in 0.3.0
and can be read in git at commit `43ad38f` (`git show 43ad38f:docs/PLAN.md`).

## What Gradelock is

A small Python command-line tool that guards benchmark graders against regressions. A *grader*
is the test script that decides whether an AI agent solved a benchmark task. Gradelock keeps a
set of *cases*: solutions that a person has judged right or wrong for a task's written
instruction. It replays them through [Harbor](https://github.com/harbor-framework/harbor), the
official Terminal-Bench harness, whenever the grader changes, and fails the change if the
grader now gets a reviewed case wrong.

It is not the first tool of its kind. KernelMind already replays stored wrong solutions through
Harbor, for 12 Terminal-Bench tasks. It is not a general tool for finding grader bugs: others
do that better (see [RESEARCH.md](RESEARCH.md)). It is also a public portfolio project.

## Words used here

| Word | Meaning |
|---|---|
| Task | One benchmark problem: an instruction, a Docker environment, a reference solution (the task's own `solution/solve.sh`) and a grader |
| Case | A solution script plus a claim, `valid` or `invalid`, about whether it meets the instruction |
| Control | The reference solution, graded in the same session as the cases |
| False accept | The grader gives full marks to an invalid solution |
| False reject | The grader rejects a valid solution |

## Three jobs, kept apart

| Job | Place in version 1 | State |
|---|---|---|
| Stop a confirmed defect from coming back | The product | Run on five tasks. Five cases reviewed by the owner, one of them enforced |
| Reproduce a documented defect | How a case is born | Six open reports tried. Thirteen scripts claimed invalid get full marks; one published script no longer shows its flaw on 2.1 |
| Discover unknown defects | A separate, measured experiment | Measured below: nothing found. Frozen |

## Design in brief

This is the shape only. The file formats and every rule are in [REFERENCE.md](REFERENCE.md).

- **A case** is a folder outside the task, `<cases>/<task>/<case>/`, holding `solve.sh` and
  `case.toml`: a claim, `valid` or `invalid`, judged against the instruction and never against
  the grader, with the reason in a person's words. Cases go by sentence of the instruction
  (`requirement`): a solution that breaks only that sentence, and a valid one that meets it
  differently. The review status is `proposed`, `reviewed`, `synthetic` or `retired`. A review
  signs a digest of what was reviewed; change any of that and the case is **stale**: reported,
  not run. The grader is not pinned: it is the thing under test.
- **A replay** takes each task that has cases from the working tree, or from any git revision,
  and grades the reference solution under Harbor: the control. If it is not accepted, no case
  is judged. Each case is then graded in a fresh Harbor trial. A verdict that is not the one
  anticipated is run again: a surprise seen only once is never believed.
- **A verdict** is accept, reject or undetermined. A reward cannot be trusted alone: a grader
  whose tools fail to install writes reward 0 without running a test, and Harbor still grades a
  container the solution never ran in. What a trial must show is in
  [REFERENCE.md](REFERENCE.md#verdicts-evidence-outcomes-and-statuses).
- **Outcomes, statuses and exit codes.** A false accept or false reject is a **FAIL** if the
  case's review is current, **suspect** if it is only proposed, and **known** if it carries an
  open `known_defect`. Exit code 1 is for FAIL only; anything undetermined is 2. What a CI run
  can be required to have enforced is in [CI.md](CI.md#requirements-for-ci).

## What has been shown

Unless a line says GitHub, all of it was measured on one MacBook Air M2 with 8 GB of memory,
with Harbor v0.31.0 and images built from the Dockerfile (ARM). Docker's virtual machine has
about 3.8 GB, so only tasks that ask for 2 GB or less are tried, one at a time; one Harbor run
of `configure-git-webserver` took a median of 63 s (55 runs). Whether a locally built ARM image
always grades like the published one is unproven. The logs and the cases are not in this
repository, because they contain benchmark text and working exploits. The code reviews were AI
review passes: no person has reviewed this code.

### Real tasks: Terminal-Bench 2.1 at the pinned commit `12b7565`

Measured on 25 Dec 2026 in two AI-assisted sessions, and counted again on 26 Dec 2026 from the
files on disk. What was replayed with 0.3.0 is [below](#reviewed-by-the-owner-and-replayed-with-030).
Nothing here is a newly discovered defect. Issues were searched before each claim.

| Measured | Result |
|---|---|
| Tasks and draft cases | five tasks; sixteen cases replayed, six drafted here with AI assistance and ten of KernelMind's published scripts, imported. All 27 case files were `proposed` then |
| Scripts claimed invalid, given full marks | thirteen, from six open reports. Drafted: three for `configure-git-webserver` (terminal-bench-2-1 #133, terminal-bench-2 #95), one for `db-wal-recovery` (terminal-bench-2 #96). Imported, nine (terminal-bench-2): 2 of 2 for `git-leak-recovery` (#93), 4 of 4 for `openssl-selfsigned-cert` (#101), 2 of 2 for `regex-log` (#92), 1 of 1 for `db-wal-recovery` (#96) |
| KernelMind's cases, imported | `gradelock cases import-kernelmind`, run on KernelMind's checkout at commit `48a61a5`, imported 21 of its 22 solutions as `proposed` cases, none with a requirement written. The ten on tasks small enough for this machine were replayed: 16 Harbor runs, 728 seconds. The other 11 were not run |
| The tenth imported script | rejected, in 2 of 2 runs: for `configure-git-webserver` (terminal-bench-2 #95). It makes an account called `git`, and the 2.1 instruction and grader use `user`. A stored case went out of date when its task changed: not a grader defect, and not a finding against KernelMind |
| `db-wal-recovery`, with the one test its report suggests | `wal-left-encrypted` (invalid, arguable) is the wrong solution published in terminal-bench-2 issue #96. The pinned grader accepts it with all 7 of its tests passing. With the suggested test added to a local copy of the grader, that test rejected it: seen once, in the first session |
| Harbor runs | 194: 159 in the first session, 35 in the second. 19 ended with an error and gave no verdict, all in the first session: 10 when Harbor's start-up check timed out, 4 when the grader could not fetch Python, ran no test and wrote reward 0, 4 on two tasks not compatible here, 1 at Harbor's 900-second limit |

[PR #37](https://github.com/harbor-framework/terminal-bench-2-1/pull/37) is the unmerged
upstream fix for `configure-git-webserver`. One `compare` command made 17 Harbor runs, 7 at the
pinned commit and 10 with the fix, and exited 0: nothing got worse. Each rejection was seen in
2 of 2 runs.

| Case | Claim (unreviewed) | Pinned commit | With PR #37 |
|---|---|---|---|
| The reference solution (control) | valid | accepted | accepted |
| `no-ssh-preseeded`, `static-page-only` (issue #133), `hook-writes-literal` (terminal-bench-2 issue #95) | invalid | all **accepted** | all rejected |
| `alt-python-webserver`: Python's web server and `git archive` in place of nginx and a checkout | valid | accepted | accepted |
| `alt-home-not-under-home`: the reference design, with the account's home directory at `/git` | valid (weakest claim) | **rejected** | **rejected** |

- The fix leaves a false reject in place: `alt-home-not-under-home` is rejected before and
  after. The cause is inferred from reading the grader. A comment on issue #133 reports a
  related false reject, so this is a variant of a known weakness, not a new finding.
- A simulated revert, in the first session, on code since rewritten: with the three invalid
  drafts force-enforced (`--enforce-all`, which sets the review requirement aside), the
  proposed fix gives exit code 0 and the current grader 3 FAIL, each seen twice, and exit
  code 1. Under the default rules nothing here exited 1, because no case was reviewed. No grader
  change that was merged upstream has been shown flipping a case.

### Reviewed by the owner, and replayed with 0.3.0

On 28 Dec 2026 the owner reviewed five of the six cases drafted here, against the task's
instruction, and signed each one. The sixth, `alt-home-not-under-home`, was left `proposed` on
purpose: both graders reject it, and nobody has reported that upstream.

| Case | Claim signed | Now |
|---|---|---|
| `alt-python-webserver` | valid | enforced |
| `static-page-only`, `no-ssh-preseeded`, `hook-writes-literal` | invalid | `known`: each names an open upstream report |
| `wal-left-encrypted` | invalid, and arguable | `known`, the same |

- **How they were reviewed.** The AI assistant that drafted the cases presented each one: the
  instruction, the solution, the arguments for and against the claim, and its own view. For four
  of the five it also ran the solution, and gave what happened. The decisions are the owner's.
  They are not independent, and no maintainer of the benchmark has made one.
- **One case was wrong and was corrected before it was signed.** Run beside the reference
  solution, `alt-python-webserver` went on serving a file whose deletion had been pushed. Its
  hook now clears the web folder first.
- **The replay.** `compare` between the pinned commit and PR #37, for the five cases of
  `configure-git-webserver`: 8 trials and 14, 942 seconds, no infrastructure failure, exit code 0.
  Every verdict is the one in the table above. Each rejection was seen in 3 of 3 trials.
- **`db-wal-recovery`** at the pinned commit: the reference solution was accepted, and so was
  `wal-left-encrypted`, with 7 of 7 tests passed: 2 trials, 101 seconds, exit code 0. No fix has
  been proposed upstream to replay it against.
- A lock file lists the six cases and the one that is enforced. It stays with them, outside this
  repository.

### Synthetic examples, and this repository's own checks

Three original example tasks were written for this repository in 0.1.0, each with a sound
grader, a weak one, an over-strict one and a broken one. They show what the tool does. They are
not evidence about any benchmark. The two versions in the table are of 25 and 26 Dec 2026.

0.3.0 (27 Dec 2026) has six tasks, 46 cases and 28 graders, and is not in the table: what
was measured on them is in [BENCHMARK.md](BENCHMARK.md), the defect an outside audit found
in one of the first three is in [CASE-STUDY.md](CASE-STUDY.md), and the rest of what was
and was not checked for that version is in [RELEASE.md](RELEASE.md).

| Check | 0.1.0 | 0.2.0 |
|---|---|---|
| Fast tests, and branch coverage, at `d5c9695` and at `c27daab` | 556, 96.5% | 840, 97.4% |
| Recorded demo, without Docker | 7 of 7 scenarios, 39 recorded Harbor trials | 13 of 13 scenarios, 51 recorded Harbor trials |
| `gradelock demo --docker`, real Harbor | 5 of 5 scenarios; run on all three tasks, 48 Harbor runs | 9 of 9, 28 trials in 443 s, after one run at 6 of 9 on a busier machine |
| The example workflow for a benchmark repository | its shell only: 11 kinds of pull request, tried by hand with recorded trials in place of Docker | its shell in `tests/test_workflow.py`; for 0.3.0 also on GitHub, with the action, in ten runs of eight pull requests: [CI.md](CI.md#the-first-runs-on-github) |
| This repository's CI on GitHub | first run late on 25 Dec 2026 (pull request #1, commit `5e10418`): both jobs passed, one of them real Harbor trials in Docker on Linux x86-64 for the example tasks. No real benchmark task was replayed there | passed on pull request 2, first at `40e6a8c`, and for 0.3.0 on pull request 4 at `91d63f9` |

## Step removal, measured

`gradelock discover` removes one step at a time from a reference solution and calls a shortened
solution that the grader accepts twice a suspect. It is experimental and frozen.

| | Calibration | Probe |
|---|---|---|
| Tasks | `configure-git-webserver`, whose defects are known | 8 tried in a seeded random order (seed 20261225), by a rule fixed before the first run; 5 compatible |
| Shortened solutions run | 16 | 53 |
| Rejected by the grader | 12 | 15; 13 more where the shortened script itself crashed, which shows nothing; 2 undetermined, one of them a rejection once the grader's second report is read |
| Accepted twice (suspects) | 4 | 23 |
| Suspects that are real defects (no person has reviewed one) | **0 of 4** | **0 of 23** |
| Harbor runs, and time | 26 runs, 28 minutes | 88 runs, 107 minutes; a shortened solution's run took a median of 40 seconds |

Removing a step finds steps the reference solution did not need. Across 6 tasks and 69
shortened solutions, none of the 27 it flagged was judged a grader defect, and it missed every
documented one: the three wrong solutions for `configure-git-webserver`, a false accept on
`db-wal-recovery` (terminal-bench-2 issue #96) and a false reject on `sanitize-git-repo`
(issue #239). The judging is an AI-assisted reading which the owner has not checked: the
calibration's 4 suspects and 3 of the probe's remove something the task did not need, 14 a
command that only reads, and 6 a shell statement with no lasting effect. Six tasks is a small
sample, and three tasks were removed from the draw after the rule was fixed. It gets no more
time; cases come from published reports and from a person reading the instruction.

## Decisions waiting on the owner

1. Done on 25 Dec 2026: the owner had the `production-readiness` branch pushed and merged
   through pull request #1. Its CI run was the first anywhere and passed.
2. **The sixth case, and the imported ones.** Five of the six drafted cases were reviewed on
   28 Dec 2026. `alt-home-not-under-home` waits: signed as valid it would fail under both
   graders until upstream changes something nobody has reported there. The KernelMind drafts
   have no requirement written, and nobody has reviewed one.
3. **Where cases are published.** They contain working exploits for unfixed graders, and
   derived benchmark text. Two of the six are adapted from scripts already public in the
   upstream issues and in KernelMind; the other four are not. Today they sit in the git-ignored
   `.gradelock/cases/` with the keep-out-of-training-data marker. The 21 imported drafts are
   KernelMind's own published scripts (Apache-2.0). Options: a separate repository with the
   marker; hold until the upstream fix merges; or offer them to the maintainers.
4. **Raising this upstream.** The owner asked for it on 25 Dec 2026. Nothing was posted. The
   owner writes it, after reviewing the cases behind it. See "Upstream route".
5. **Whether to publish the redacted results.** `gradelock export` copies of the results on
   real tasks are in `.gradelock/exports/`, with no test name, path or log. Until one is
   published, nobody outside can check a real-benchmark figure in these documents.
6. **Whether to tell KernelMind's author** that the published script for
   `configure-git-webserver` is rejected by the 2.1 grader because of the account name.
7. Done on 25 Dec 2026: the code is under the MIT licence. The cases are not covered.
8. Done on 25 Dec 2026: the code, tests and documents are in a public repository.
9. Done on 26 Dec 2026: the `v0.2.0` branch was pushed as pull request 2 and, once CI had
   passed on it (first at `40e6a8c`), merged into `main` as `4bdc5c8`, both at the owner's
   word. Not released. It fixes two holes in 0.1.0: see [CHANGELOG.md](../CHANGELOG.md).
10. Done on 28 Dec 2026: the action and both example workflows ran on GitHub, in a private trial
    repository: [CI.md](CI.md#the-first-runs-on-github). A pull request from a fork needs a public
    one, and was not tried.
11. **Whether to publish on PyPI.** The checklist is in [RELEASE.md](RELEASE.md). The package
    metadata names no author yet.
12. **Leftovers on the development machine** from 25 Dec: two stopped containers and seven
    images (`docker images` on 26 Dec). Removing them is the owner's call.
13. **Replays against two more open upstream pull requests** (terminal-bench-2-1 #263 and #3)
    were not made. Each is about an hour of Docker time.
14. Done on 28 Dec 2026: 0.3.0 came to `main` through pull request 4 and was released on GitHub
    as the tag `0.3.0`, at the owner's word. Its action has run in one private trial repository, which can be deleted.
    What it changes is in
    [CHANGELOG.md](../CHANGELOG.md); what was and was not checked is in
    [RELEASE.md](RELEASE.md).

## Upstream route

The strongest outcome may not be a separate tool. Sources for every statement here were re-read
on 25 Dec 2026 and are listed in [RESEARCH.md](RESEARCH.md).

- **The proposal, drafted and not posted.** A comment on
  [terminal-bench #2135](https://github.com/harbor-framework/terminal-bench/issues/2135)
  ("Regression protection on verifier hardening", open), offering *solution-script cases*:
  - A case is a stored `solve.sh` and the reward it should get, 1 or 0. Harbor's own `oracle`
    agent runs it, so the harness needs nothing new. It works for graders that run inside the
    agent's container, which `harbor job regrade` refuses: every Terminal-Bench 2.1 task.
  - Cases live outside the published task, or inside it and left out with `.harborignore`, so
    that they do not reach agents. That respects the `no-cheat-dir` lint rule and the reason
    in-task verifier tests were removed (PR #2531).
  - The check fails in both directions: a wrong solution that passes, and a valid alternative
    that fails. A reward of 0 alone is not a rejection: of 159 runs recorded here in the first
    session, 4 wrote reward 0 without running a test.
- **The evidence offered** is the `configure-git-webserver` table above, made by one command and
  made again with 0.3.0. The owner has reviewed four of its five claims.
- **What would have to be true first.** The owner has reviewed the cases (five of six, on 28 Dec
  2026); the CI workflow has
  run on Linux once (it has, on 25 Dec 2026, for the example tasks); and the owner has decided
  whether the case files, working exploits, go to the maintainers privately or in public.
- **Who writes it.** The owner, by hand: the points above are notes to write from, not text to
  paste. Terminal-Bench's contribution guide asks that comments be written by a person, with
  the first and the last draft theirs, that agent use be disclosed with tools and models, and
  that the person understands and has checked what they report. An AI-written comment posted
  from the owner's account would break that rule.
- **What is already open upstream** (searched 25 Dec 2026). No pull request is linked to the
  issue. Two are near it: Harbor's draft
  [#3598](https://github.com/harbor-framework/harbor/pull/3598), cases for RewardKit verifiers,
  untouched since 9 Oct; and Terminal-Bench 2.1's
  [#241](https://github.com/harbor-framework/terminal-bench-2-1/pull/241), unit tests for one
  verifier plus a CI job, open since 29 Sep with no review. Neither replays stored solution
  scripts through Harbor. A comment should name both and say how this differs.
- **Two smaller contributions** would make part of Gradelock unnecessary: offer KernelMind's
  replay script a verdict that needs a failed test, not only a reward of 0, and an exit code
  that says whether every solution got the verdict it should; and give `harbor job regrade`
  expected rewards and a failing exit code.

## Rules

- Public tasks only. Never use private material from anyone's past employers.
- Before calling a bug new, search the existing issues.
- Report failures and skipped tasks plainly. Few findings is a valid result.
- A person makes the final call on every case.
- Do not claim to be first.
- Benchmark files, and anything derived from them, stay under the git-ignored `.gradelock/`.
- Ask the owner before committing, creating a repository, posting anything, or spending money.
- One Docker job at a time on the development machine.
