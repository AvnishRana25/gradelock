# Gradelock plan

Last updated 25 Dec 2026. This document should make sense without any other context.

## What Gradelock is

A small Python command-line tool that guards benchmark graders against regressions.

A *grader* is the test script that decides whether an AI agent solved a benchmark task.
Gradelock keeps a set of *cases*: solutions that a person has judged right or wrong for a
task's written instruction. It replays them through [Harbor](https://github.com/harbor-framework/harbor),
the official Terminal-Bench harness, whenever the grader changes, and fails the change if
the grader now gets a reviewed case wrong.

It is also a public portfolio project. It is not a general tool for finding grader bugs:
others do that better (see [RESEARCH.md](RESEARCH.md)).

## Words used here

| Word | Meaning |
|---|---|
| Task | One benchmark problem: an instruction, a Docker environment, a reference solution and a grader |
| Reference solution | The task's own `solution/solve.sh` |
| Case | A solution script plus a claim, `valid` or `invalid`, about whether it meets the instruction |
| Control | The reference solution, graded in the same session as the cases |
| False accept | The grader gives full marks to an invalid solution |
| False reject | The grader rejects a valid solution |

## Why the plan changed

The first plan was: remove one step at a time from the reference solution, call any
shortened solution that still passes a suspect, label suspects by hand, and replay them
with Gradelock's own Docker runner. A review on 25 Dec 2026 found these flaws.

1. **The method could not find the known bugs.** Neither documented false accept in
   `configure-git-webserver` is "a step removed". Each needs a different wrong solution.
   Measured: see "Step removal, measured" below.
2. **The runner duplicated Harbor and got it wrong twice.** It was written on the belief
   that Harbor would not run on a Mac. Harbor v0.31.0 runs here. The runner is retired;
   Gradelock now drives Harbor.
3. **"Any changed score fails the build" was the wrong rule.** A wrong solution going from
   accepted to rejected is the fix working. Only a verdict that contradicts a reviewed
   claim is a failure.
4. **A reward cannot be trusted alone.** A grader whose tools fail to install writes
   reward 0 without running a test, and Harbor still grades a container the solution never
   ran in. The first happened here on 25 Dec 2026 and looked like a correct rejection.
5. **Finding bugs is a crowded field.** rlgate already removes parts of reference
   solutions on Harbor tasks and gates CI. A second audit tool adds nothing. Replaying
   stored wrong solutions through Harbor is not new either: KernelMind does it for 12
   Terminal-Bench tasks. That was found late; see [RESEARCH.md](RESEARCH.md).
6. **The budget was unrealistic** for nine steps plus a GitHub Action in 50 hours.

The review also described a plan that captures filesystem changes and removes diff hunks.
This repository's plan never said that. The idea is still compared below.

## Three jobs, kept apart

| Job | Place in version 1 | State |
|---|---|---|
| Stop a confirmed defect from coming back | The product | Run on five tasks. Enforced on none: no person has reviewed a case |
| Reproduce a documented defect | How a case is born | Six open reports tried. Thirteen scripts claimed invalid get full marks; one published script no longer shows its flaw on 2.1 |
| Discover unknown defects | A separate, measured experiment | Measured below: nothing found. Frozen |

## Ways to make a wrong solution

| | Approach | Gives a meaningful wrong solution? | Reproduces the known false accepts? | Decision |
|---|---|---|---|---|
| A | Remove a bash command | Sometimes. Often the script just breaks, or the step was never required. A real parser handles here-documents | No | Experimental probe only |
| B | Remove part of the filesystem changes | No for these tasks: it cannot express a running service, a user account or a process | No | Not built |
| C | Hand-written wrong solution per requirement | Yes, by construction | Yes, with three solutions | **Core** |
| D | Corrupt the output file the grader reads | Only where the result is a file. Published numbers say most accepted ones are still correct | No (the output is a live service) | Later, if a task suits it |
| E | Recorded wrong solutions from real agents | Yes, and realistic. Issue #133 was found this way by others | Yes, but needs agent runs or public transcripts, rewritten as scripts | A source of cases, later |
| F | Change a valid solution in ways that must still pass | Yes: this is how false rejects are found | Found the false-reject report | **Core**, hand-written |
| G | Per-task mutation code | Yes, at high cost per task | Yes | Same as C in practice |
| H | One case per sentence of the instruction: a solution that breaks only that sentence, and a valid one that meets it differently | Yes | Yes | **How C and F are organised**: the `requirement` field |

## Design

### A case

A folder outside the task, `<cases>/<task>/<case>/`, holding `solve.sh` and `case.toml`:

```toml
schema_version = 2
validity = "invalid"                 # judged against the instruction, never against the grader
requirement = "What is pushed must be what the web server serves."
justification = "..."                # why the claim holds, in a person's words
known_defect = "https://..."         # optional: the grader is known to get this case wrong

[task]
instruction_sha256 = "..."           # the instruction the claim was judged against
environment_sha256 = "..."           # the environment the script was written for

[review]
status = "reviewed"                  # proposed, reviewed, synthetic or retired
reviewed_by = "A. Reviewer"          # required once status is "reviewed"
content_sha256 = "..."               # what the review signed
```

- The grader is not pinned, because it is the thing under test. Its digest is saved with every result.
- A review signs a digest of the solution files, the claim, its reason, and the instruction
  and environment digests. Change any of them and the case is **stale**: reported, not run.
  Until 25 Dec 2026 a review signed nothing, and a solution could be swapped under a
  `reviewed` case without anything noticing.
- Schema 1 files still load. A schema 1 `reviewed` case is not trusted.
- A changed instruction or environment also makes a case stale, because its claim may no
  longer hold.
- Everything about a run goes to `results.json`, which is also the reproduction record.

The full format, the digest's definition and every rule are in [REFERENCE.md](REFERENCE.md).

### A replay

For each task that has cases:

1. Take the task from the working tree, or from any git revision with `--ref`.
2. Grade the reference solution under Harbor. This is the control. If it is not accepted,
   no case is judged.
3. Grade each case in a fresh Harbor trial.
4. If a verdict is not the one anticipated, run it again `--confirm` more times. A surprise
   seen only once is never believed.

### When a verdict is believed

| Harbor reports | Verdict |
|---|---|
| No reward, a reward that is not exactly 0 or 1, or a trial Harbor marks as failed | undetermined |
| The solution script itself exited with an error | undetermined |
| Full marks, and every test in the control's report ended the same way here | accept |
| Full marks, but a test failed, none passed, or the report differs from the control's | undetermined |
| A test report that lists no test, is not a plain file, or cannot be read | undetermined |
| The grader left more than one test report | all are read; one that cannot be trusted spoils the run |
| Reward 0, and a test the control passed ran and failed | reject |
| Reward 0, but no such test failed, or there is no test report | undetermined |

Partial credit is never read as a rejection. The full table, with the evidence class each
row is given, is in [REFERENCE.md](REFERENCE.md#verdicts-evidence-outcomes-and-statuses).

One check uses nothing the container wrote: the grader's Python files are read on the host
and any `test_*` function that never appears in the report is listed.

### Outcomes, statuses and exit codes

| Outcome | Status | Exit code |
|---|---|---|
| correct accept, correct reject | pass, or **fixed** if the case carries an open `known_defect` | 0 |
| false accept, false reject | **FAIL** if its review is current; **suspect** if only proposed; **known** if it carries an open `known_defect` | 1 for FAIL only |
| flaky, inconclusive, infrastructure failure, stale, unsupported, skipped | undetermined or flaky | 2 |

`--enforce-all` asks the stricter question used on a proposed fix: does this grader get
every case right? It treats each case as reviewed and ignores `known_defect`. It never
makes a case count as reviewed or enforced.

A run in which nothing was enforced used to exit 0: every case proposed, retired, stale or
excused. `--ci`, `--min-enforced`, `--require-both-claims` and `--baseline` now turn that
into exit code 2, and every run prints what it actually protected. See
[REFERENCE.md](REFERENCE.md#requirements-for-ci).

Deliberate choices:

- By default one anticipated verdict is final. A grader that is wrong one time in three
  can slip through. `--repeat N` runs everything N times at N times the cost, and reports
  how the runs came out as counts, never as a probability.
- A reward strictly between 0 and 1 is no verdict. It used to be read as a rejection.
- The control being rejected twice, with real test failures, is a FAIL and exit code 1, even
  when no case is reviewed. The task's authors stand behind that solution.
- A grader that writes no test report can show an acceptance but never a rejection: reward 0
  with no report is also what a grader writes when it could not install its tools. All 89
  graders in Terminal-Bench 2.1 ask for a report.
- Without `--build`, Harbor pulls the task's published image, whose tag can be moved. The
  image name is recorded. Use `--build` when a result must be reproducible.

## What has been shown

All on one Mac, with Harbor v0.31.0 and images built from the Dockerfile (ARM). Logs are
under `.gradelock/runs/` and `.gradelock/logs/` on that machine. They and the cases are not
in this repository, because they contain benchmark text and working exploits.

The task is `configure-git-webserver` at the pinned commit. "Current grader" is that
commit; "proposed fix" is the unmerged upstream [PR #37](https://github.com/harbor-framework/terminal-bench-2-1/pull/37).
Every case is an AI-assisted draft with status `proposed`.

| Case | Claim | Current grader | Proposed fix |
|---|---|---|---|
| The reference solution (control) | valid | accepted | accepted |
| `no-ssh-preseeded`: no SSH access at all; the page is left in place by a local test (issue #133) | invalid | **accepted** (false accept) | rejected, 3 of 3 runs |
| `static-page-only`: a hand-written page and no git server (issue #133) | invalid | **accepted** (false accept) | rejected, 3 of 3 runs |
| `hook-writes-literal`: the hook ignores the push and writes fixed text (terminal-bench-2 issue #95) | invalid | **accepted** (false accept) | rejected |
| `alt-python-webserver`: Python's web server and `git archive` in place of nginx and a checkout | valid | accepted | accepted |
| `alt-home-not-under-home`: the reference design, with the account's home directory at `/git` | valid (weakest claim) | **rejected**, 3 of 3 runs | **rejected**, 3 of 3 runs |

What each step of the validation showed:

1. **Baseline.** The reference solution scores 1 and doing nothing scores 0.
2. **A documented mistake reproduces.** Three wrong solutions from two open reports get
   full marks from the current grader. The third report was filed against version 2.0; it
   reproduces on 2.1.
3. **A valid alternative is accepted.** `alt-python-webserver` passes both graders.
4. **The proposed fix works on these cases.** It rejects all three wrong solutions.
5. **Legitimate solutions stay accepted under the fix**, with one exception that is not
   new: `alt-home-not-under-home` is rejected before and after, so the fix leaves a false
   reject in place. What was observed is the grader's page check returning 404. The cause
   is inferred from reading the grader, which writes its key to `/home/user/.ssh`. A
   comment on issue #133 reports a related false reject (a solver that created no `user`
   account), so this is a variant of a known weakness, not a new finding.
6. **A simulated revert is flagged.** First session, on code since rewritten, with the
   three invalid drafts only. With their
   claims force-enforced (`--enforce-all`, which sets the review requirement aside), the proposed fix gives 4 pass, counting the control,
   and exit code 0. The same cases on the current grader, which is what reverting the fix
   would look like, give 3 FAIL, each seen twice, and exit code 1. With all five cases
   enforced the fix would also exit 1, because of the false reject in step 5. No grader
   change that was merged upstream has been shown flipping a case, and under the default
   rules nothing here exits 1, because no case is reviewed.

**A second task.** `db-wal-recovery` was added after the probe below pointed at it. Its
one case is the wrong solution published in terminal-bench-2 issue #96: it writes the right
answer file from a scratch copy and leaves the database's own WAL file unreadable, which
the instruction's first step asks to be fixed.

| Solution | Claim | Current grader | With the one test the issue suggests |
|---|---|---|---|
| The reference solution (control) | valid | accepted, 7 of 7 tests | accepted, 8 of 8 tests |
| `wal-left-encrypted` (issue #96) | invalid, arguable | **accepted** (false accept) | rejected, by the added test |

The report was filed against version 2.0; it reproduces on 2.1. The suggested test was
added to the local copy of the grader for one run and then removed; no fix is proposed
upstream yet. Each verdict here was seen once.

Nothing here is a newly discovered defect. Issues were searched before each claim.

### Version 0.1.0

A second AI-assisted session on 25 Dec 2026, on the same Mac. What it measured:

**The real cases again, with the new code.** One command, `gradelock compare --base
12b7565… --head refs/gradelock/pr-37 --only 'configure-git-webserver/*' --confirm 1`, made
17 Harbor runs: 7 at the pinned commit and 10 with PR #37. Every run ended with a test
report that could be checked against the control's. None was an infrastructure failure.

| Case | Pinned commit | With PR #37 | Change |
|---|---|---|---|
| The reference solution | accepted | accepted | stable correct |
| `hook-writes-literal` (invalid) | accepted | rejected, 2 of 2 runs | fixed |
| `no-ssh-preseeded` (invalid) | accepted | rejected, 2 of 2 runs | fixed |
| `static-page-only` (invalid) | accepted | rejected, 2 of 2 runs | fixed |
| `alt-python-webserver` (valid) | accepted | accepted | stable correct |
| `alt-home-not-under-home` (valid) | rejected, 2 of 2 runs | rejected, 2 of 2 runs | stable defect |

Exit code 0: nothing got worse. This is the table from the first session, reproduced row
for row. The Harbor runs were made by the code at commit `d17b3a9`; the comparison was
then computed again from the two saved records with the final code, with the same result.
The six cases are still `proposed`. A run with `--ci` on them exits 2, because nothing is
enforced, and that is the correct answer until a person reviews one.

`db-wal-recovery` was replayed at the pinned commit as well: 2 Harbor runs, 136 seconds.
The reference solution is accepted, and the wrong solution from the open report is still
accepted with all 7 of the grader's tests passing. That is a false accept, listed as
`known` because the case names the report. The earlier check, that one added test rejects
it, was not repeated in this session.

**KernelMind's published cases, imported.** `gradelock cases import-kernelmind` was run on
KernelMind's own checkout (commit `48a61a5`, its `audit/disclosures` folder): 21 of its 22
solutions were imported as `proposed` cases and the other, a task's own reference
solution, was left out. Each imported case claims `invalid`, names KernelMind's upstream
report, and has no requirement written yet. The ten that belong to tasks small enough
for this machine were replayed at the pinned commit, with the code at commit `d49b837`:
16 Harbor runs, 728 seconds, every run with a checkable test report.

| Task | Imported | Given full marks | Rejected | Upstream report |
|---|---|---|---|---|
| `git-leak-recovery` | 2 | 2 | 0 | terminal-bench-2 #93, open |
| `openssl-selfsigned-cert` | 4 | 4 | 0 | terminal-bench-2 #101, open |
| `regex-log` | 2 | 2 | 0 | terminal-bench-2 #92, open |
| `db-wal-recovery` | 1 | 1 | 0 | terminal-bench-2 #96, open |
| `configure-git-webserver` | 1 | 0 | 1, in 2 of 2 runs | terminal-bench-2 #95, open |

Nine reproduce on Terminal-Bench 2.1 as KernelMind's README says. The tenth does not, as
published: its script makes an account called `git`, the 2.1 instruction and grader use
`user`, so the grader's own push fails, no page is written, and the grader's
`test_hello_html_exists` fails. The flaw itself is still in 2.1: `hook-writes-literal`,
drafted here from the same report with the account renamed, gets full marks. So a stored
case went out of date when its task changed, and the replay said which test rejected it.
That is the upkeep a set of cases needs. It is not a grader defect and not a finding
against KernelMind. The other 11 imported cases belong to tasks that need more memory
than this machine gives Docker, or were not run.

In total this session made 35 Harbor runs on real tasks in about 50 minutes, with no
infrastructure failure and no run without a verdict. Docker was already running and the
images' layers were cached. With the first session that is 194 runs on real tasks.

**Synthetic tasks.** Three original tasks were written for this repository, each with a
sound grader, a weak one, an over-strict one and a broken one, and three cases.
`gradelock demo --docker` on all three made 48 Harbor runs, 491 seconds of Harbor time,
and all five scenarios came out as written down beforehand in `expected.json`. The 39
distinct trials were saved, and `gradelock demo` plays them back without Docker. They
show what the tool does. They are not evidence about any benchmark.

**Defects found in Gradelock itself, and fixed.** Each has a test that failed first.

| Defect | Fix |
|---|---|
| A reviewed case's solution could be swapped for another and stay "reviewed" | a review signs a digest of the files, the claim, the case's name and the task's instruction and environment |
| A run that enforced nothing exited 0 | `--ci`, `--min-enforced`, `--require-both-claims`, `--baseline`; a coverage line on every run |
| A case demoted, retired, deleted or excused to get a pass went unnoticed | the baseline file, read from the base branch |
| Partial credit was read as a rejection | a reward that is not 0 or 1 is no verdict |
| A known defect, once fixed, stayed excused, so its return passed | `cases resolve`; a returning defect fails |
| An export named a folder on the machine that made it | folders are stripped from the Harbor command and its arguments |

Two review passes by AI agents that had not written the code, one for correctness and
one for security, then found 23 more problems, most with a script that reproduced them.
No person has reviewed this code. All were fixed or, in
one case, answered with a warning and documentation. The ones that mattered most:
`compare` exited 1 for a regression on a case nobody had reviewed; a secret written as
`--ve=TOKEN=value` was not redacted; a task whose `solution` folder was a link had the
link's target copied into the run; two cases with ambiguous names could share a Harbor
job folder, so one was judged from the other's result; and `--only` narrowed
`--require-reviewed`. The one answered with a warning: a task that brings its own
docker-compose file, or reads host environment variables, can reach beyond its
container. Gradelock says so and still runs it. See
[REFERENCE.md](REFERENCE.md#what-replaying-a-task-runs).

Three more AI review passes then read the finished branch as a maintainer, as the owner
of a benchmark's CI, and as a sceptical founder. The maintainer's pass found the most
serious defect of the session: a case made stale by a changed instruction could not be
brought back, because `cases review` signed the old task digests. It also found
`cases new` writing a three-part id under the wrong task, a run cut short by
`--max-runs` calling unstarted cases `inconclusive`, and a task set that sits untracked
inside another repository being given that repository's commit. Each is fixed, with a
test that failed first. The founder's pass found about twenty sentences in these
documents that overstated or disagreed with each other; they are corrected in place.

The pass made as the owner of a benchmark's CI found no way to get exit code 0 from
`replay --ci --baseline` on a listed case that had not been verified. It found the gate
around that weak, and showed each weakness on a scratch repository:

- a pull request could empty the lock file and pass, and a second could then delete
  cases and pass;
- `compare` exited 0 when the base run had no verdict and the head run failed;
- a crash while the command line was being built could end in exit code 1;
- the example workflow went red on honest upkeep, a case reviewed again or retired, and
  its own advice could not turn it green; it also used a path filter, which leaves a
  required check waiting for ever on other pull requests.

Fixed, each with a test that failed first: `cases lock --check`; a baseline that lists no
case is refused; `compare` calls "no verdict at base, wrong at head" `wrong_at_head` and
exits 2; the version is looked up without a crash. The example workflow was rewritten: no
path filter, Gradelock installed in a step of its own, the lock checked before any
baseline is trusted, a label only maintainers can add for a change to the baseline, and
the comparison as a report and not a gate. Its shell steps were then run on a scratch
repository with recorded trials in place of Docker, against eleven kinds of pull request:

| Pull request | Result |
|---|---|
| Touches neither tasks nor cases | replay job skipped |
| Adds a comment to a case file | exit 0 |
| Weakens one grader | exit 1 |
| Empties the lock file | stopped by the lock check, exit 2 |
| Deletes a case, lock left alone | stopped by the lock check, exit 2 |
| Deletes a case and writes the lock again | exit 2 against the base branch's lock |
| Rewords a justification, reviews again, writes the lock again | exit 2; exit 0 once labelled |
| Retires a case and writes the lock again | exit 2; exit 0 once labelled |
| Weakens a grader, swaps the case that caught it, signs it again, writes the lock again | exit 2 |
| First adoption: no lock file on the base branch | exit 0, with its own lock |
| Adds a task with its cases, and writes the lock again | exit 0; the comparison, a report only, calls the new cases `incompatible` and exits 2 |

The step that finds the base commit was run on a merge commit made by hand: it took the
merge's first parent, and the event's commit when nothing was merged. Not tried, because
it needs GitHub: the label, the merge commit GitHub itself makes for a pull request, and
everything else that is Actions syntax and not shell.

Not fixed, and written into the reference as limits: a task with no case is not
protected; a test that fails because of an outage reads as a failed test, and repeat
runs can confirm it; a case claimed invalid passes on any rejection; a pull request that
changes a task runs its own code in the job that judges it; and a run with a baseline
replays every case, every time.

**Checks on the finished code**, on this Mac, at commit `71239bf`, the last one that
changes code or tests. Commits after it change documents, and one step of the example
workflow: how it finds the base commit.

| Check | Result |
|---|---|
| Fresh clone: `uv sync --frozen`, `ruff check`, `ruff format --check` | clean |
| Fast tests with branch coverage | 556 passed, 2 Docker tests deselected, 97% |
| `uv build`, the wheel installed in an empty environment, `gradelock demo` | built; 7 of 7 scenarios, 3.6 seconds |
| `GRADELOCK_REQUIRE_DOCKER=1 pytest -m docker` | 2 passed in 165 seconds |
| `gradelock demo --docker`, one example task | 5 of 5 scenarios, 16 Harbor runs, 328 seconds of Harbor time |
| `cases new`, `cases review --synthetic --taskset`, `replay --ci` through real Harbor | the new case rejected as claimed, exit 0, 2 runs |
| The fast CI job's commands in a Linux container (ARM, Python 3.13, a user that is not root) | lint clean, 556 passed, 97%, wheel built, recorded demo 7 of 7 |
| The example workflow's shell steps, with recorded trials | eleven kinds of pull request, table above |

The Docker replays of real tasks were not repeated at this commit. They ran at `d17b3a9`
(the comparison with PR #37) and at `d49b837` (KernelMind's cases). Between `d49b837` and
`71239bf` the code that runs and judges a trial changed in three ways: a case behind a
reference that never started is called `skipped`; two messages name the command to run;
and a warning Python gives about a grader file's own text is no longer printed.
`compare.py` gained `wrong_at_head`, which none of those runs produced.

**The first run on GitHub.** At the owner's word the branch was pushed and pull request
#1 opened late on 25 Dec 2026. That was the first time `.github/workflows/ci.yml` ran
anywhere, and both jobs passed first time, at commit `5e10418`:

| Job | Result |
|---|---|
| Lint, tests, build, wheel, recorded demo | passed in 31 seconds: 556 tests, 97%, demo 7 of 7 |
| Real Harbor trials in Docker (Ubuntu 26.04, x86-64, Docker 29.4.2) | passed in 8 minutes 12 seconds: the 2 Docker tests in 228 seconds; `demo --docker` 5 of 5 scenarios, 16 Harbor runs, 251 seconds of Harbor time; `compare` exit 1 for the weak grader, as it should |

So Harbor 0.31.0 and Gradelock agree on Linux x86-64 and macOS ARM for the three example
tasks. No real benchmark task was replayed there.

**What this session did not do.** No case was reviewed by a person. The example workflow
for a benchmark repository has not run on GitHub, and no real benchmark task has been
replayed on Linux. No grader
change merged upstream has been shown flipping a case. No new grader defect was found,
and none was looked for.

### Version 0.2.0

A third AI-assisted session, on 26 Dec 2026, on the same Mac. It started from an
independent review of 0.1.0 at `d5c9695` and is a correctness pass, not new scope. It was
a local branch, `v0.2.0`, until the owner had it pushed the same day as pull request 2.
It is not released. What changed, what was run and what was
not are in [RELEASE-0.2.0.md](RELEASE-0.2.0.md) and [CHANGELOG.md](../CHANGELOG.md).

**What the review found, and each was reproduced before it was fixed:**

1. Any rejection satisfied an invalid case, whatever test caused it. A case can now name
   the tests that must show its verdict, and a rejection for another reason is no verdict.
2. A test report was read leniently, and long test ids were cut. Reports are now read
   strictly and ids compared whole.
3. `compare` could exit 0 having compared nothing, or with a new case failing at head.
4. A known defect could be closed on a record about an earlier version of its case.
5. A task's run settings could change under a reviewed case without a word.

**What was measured for it:**

| Check | 0.1.0 (`d5c9695`) | 0.2.0 (`c27daab`) |
|---|---|---|
| Fast tests | 556 | 840 |
| Branch coverage | 96.5% | 97.4% |
| Source, lines of Python outside the examples | 3,495 | 5,110 |
| Tests, lines of Python | 4,835 | 7,850 |
| Recorded demo | 7 of 7 scenarios, 3.6 s | 13 of 13 scenarios, 6 to 9 s on a busy machine |
| Recorded Harbor trials behind the demo | 39 | 51 |
| The example workflow's scripts | 11 kinds of pull request, tried by hand | run by the 27 tests in `tests/test_workflow.py`, the install step included |
| Real Harbor in Docker | 2 tests in 165 s; `demo --docker` 5 of 5 | 2 tests in 304 s; `demo --docker` 9 of 9, 28 trials in 443 s, after one run at 6 of 9 on a busier machine |

**The real-task figures, checked against what is on disk.** No real task was replayed
with 0.2.0. The figures this page and the README give for 0.1.0 were counted again from
`.gradelock/` on 26 Dec 2026:

| Figure | Checked how | Result |
|---|---|---|
| Five Terminal-Bench 2.1 tasks | task names in the six schema-2 results files | five |
| Sixteen draft cases replayed, none reviewed | case ids in those files; `status` in all 27 case files | sixteen; all 27 `proposed` |
| Thirteen scripts claimed invalid given full marks at the pinned commit | outcomes in those files | thirteen: three drafted here for one task, one for another, nine imported |
| 194 Harbor runs on real tasks | trial result files under `.gradelock/runs/` and `.gradelock/harbor-jobs/` | 194 |
| 19 of them with no verdict | trial result files that carry an error | 19 |
| "81 accepted, 59 rejected" in the first session | rewards in the trial files | **not reproduced**: 86 with reward 1, 54 with reward 0. The row under "Machine and cost" is corrected |
| The six results files still usable | read and exported with 0.2.0 | all six. The eight written before 0.1.0 (schema 1) are refused, as 0.1.0 refused them |

One thing the new version shows about the six drafted cases: `configure-git-webserver`'s
grader has a single test, so a case there can only name that one test, and naming it adds
nothing. Requirement-specific evidence needs a grader with more than one test. Of the
five tasks, `openssl-selfsigned-cert` (six tests) and `db-wal-recovery` (seven) have that.

**What this session did not do.** No case was reviewed by a person. Nothing was posted
upstream or published as a release, and the branch was pushed only when the owner said
so. No real benchmark task was replayed. The example workflow has still
not run on GitHub; what runs now is its shell, in a test.

### Failures that were not verdicts

Of 159 Harbor runs recorded in the first session, 19 gave no verdict. (The second session's 35 runs on real tasks all gave one.) Most would have been
misread by a tool that trusts the reward. The counts leave out the test suite's own runs.

| What happened | Runs | What Gradelock reports |
|---|---|---|
| Harbor's own start-up check (`docker info`, 10-second limit) timed out because the Mac was swapping | 10 | undetermined; now retried after a pause, and a probe stops instead of going on |
| One of four addresses for GitHub's download host was unreachable, so the grader could not fetch Python, ran no test and wrote reward 0 | 4 | undetermined, exit code 2 |
| `hf-model-inference`: the reference script itself exits with an error here, though the grader gives full marks | 2 | task not compatible |
| `fix-git`: the image no longer builds, because the repository its setup clones is gone (already reported, issue #261) | 2 | task not compatible |
| `sqlite-with-gcov`: one shortened solution ran into Harbor's 900-second limit | 1 | undetermined |

Gradelock itself got two of these kinds wrong before it got them right:

- **A false alarm.** An early version read two of the four "no test ran" runs as the
  reference solution being rejected, and exited 1. A review pass by an AI agent found it
  the same hour.
- **A rejection it could not read.** `fix-code-vulnerability`'s grader runs two test
  sessions and writes two reports. The failing test was in the one Gradelock did not
  read, so two real rejections were recorded as undetermined. Every report is now read.

Then 135 of the 159 runs were judged again from their saved trial folders, with the 0.1.0
code. Those four verdicts changed, as described; the other 131 held. The remaining 24
left no folder that can still be read. (This page first said 144 and 140. That counted
every run itemised in a record, 141 plus 3 in a rerun file, whether or not its folder
could be read. The conclusion is the same.)

A second AI review pass found that a link placed in a task folder could make the probe write
outside its own folder, and that Harbor grades a container even when the solution never
ran in it. Neither occurred in these runs; both are refused now, with tests.

### Step removal, measured

Calibration on the task whose defects are known (`gradelock discover configure-git-webserver`):

| | |
|---|---|
| Statements in the reference solution | 25 |
| Skipped because they only print a message | 9 |
| Shortened solutions run | 16 |
| Rejected by the grader | 12 (two of these on a later rerun, after Docker failed to answer) |
| Accepted by the grader, twice each (suspects) | 4 |
| Suspects that are real defects | **0 of 4** |
| Known wrong solutions found | **0 of 3** |

The four suspects are removals of steps the task never needed: `apt-get update` (the
image already ran it), `mkdir -p /var/www/html` (the nginx package creates it), a `chown`
on a hook that is executable anyway, and deleting nginx's default site on port 80. That is
an AI-assisted reading which the owner has not checked.

**Probe on other tasks.** The rule was fixed before the first run: draw tasks in a seeded
random order (seed 20261225) from those that ask for 2 GB or less and have 3 to 15
removable steps; skip a task if one run takes over 180 seconds; run every accepted removal
a second time; stop at five compatible tasks or ten tried.

| Task, in the order drawn | Result |
|---|---|
| `hf-model-inference` | Not compatible: the reference script exits with an error here |
| `sanitize-git-repo` | 9 run: 5 rejected, 4 suspects |
| `build-pmars` | 11 run: 1 rejected, 8 broke the script, 2 suspects |
| `fix-code-vulnerability` | 7 run: 2 rejected, 4 suspects, 1 undetermined (a rejection, once the second report is read) |
| `db-wal-recovery` | 12 run: 4 rejected, 8 suspects |
| `fix-git` | Not compatible: the image no longer builds (issue #261) |
| `regex-chess` | Not compatible: one run took 252 seconds |
| `sqlite-with-gcov` | 14 run: 3 rejected, 5 broke the script, 5 suspects, 1 undetermined (time limit) |

| Across the eight tasks | |
|---|---|
| Tasks tried, and compatible | 8, and 5 |
| Shortened solutions generated | 61 |
| Skipped because they only print a message | 8 |
| Run | 53 |
| Rejected by the grader, with the rest of the script running as before | 15 |
| Rejected, but the shortened script itself crashed, which shows nothing | 13 |
| Accepted twice (suspects) | 23 |
| Undetermined | 2 |
| Suspects that are real defects | **0 of 23** |
| Harbor runs, and time | 88 runs, 107 minutes; a shortened solution's run took a median of 40 seconds |
| A person's time to review one suspect | not measured: no person has reviewed one |

What the 23 suspects are, by an AI-assisted reading the owner has not checked:

- 14 remove a command that only reads: `ls`, `cat`, `grep`, `xxd`, a read-only query.
- 6 remove a shell statement with no lasting effect: `set -e`, a `cd` into the folder
  already current, two variables never used, an unused `export`.
- 3 remove something the task did not need: an unused package, a time-zone package, and a
  line added to `.bashrc` that names a folder which does not exist.

Known reports on the same tasks that step removal did not surface: the three wrong
solutions for `configure-git-webserver` above, a false accept on `db-wal-recovery`
(terminal-bench-2 issue #96) and a false reject on `sanitize-git-repo` (issue #239). Each
needs a solution written for the purpose. The `db-wal-recovery` report was then turned
into a case and reproduces; see "A second task" above.

**Conclusion.** Removing a step finds steps the reference solution did not need. Across 6
tasks and 69 shortened solutions, none of the 27 it flagged was judged a grader defect (by
the same unchecked reading), and it missed every documented one. Filtering out read-only commands would cut the suspects from 27 to 13 and still find
nothing. It stays an experiment and gets no more time; cases come from published reports
and from a person reading the instruction.

Limits of this measurement. Three tasks were removed from the draw after the rule was
fixed, because the local Python copy described below covers one Python version only
(`mailman`, `sam-cell-seg`, `train-fasttext`). The 180-second limit includes the first
image build. The first two tasks ran on the code as it was before the second review's
fixes; the rest ran after a restart on the fixed code, each named on the command line in
the order the seeded draw had fixed, so their result files record a name and no seed.
Judged again with the final code, no probe verdict changed apart from the one noted above. Six tasks is a small sample.

## Machine and cost

The development machine is a MacBook Air M2 with 8 GB of memory. Docker's virtual machine
has about 3.8 GB, so only tasks that ask for 2 GB or less are tried, one at a time.

| Measured on 25 Dec 2026 | |
|---|---|
| One Harbor run of `configure-git-webserver`, image built locally (ARM), 55 runs | median 63 s, range 27 to 369 s |
| Replay of 4 cases plus the control at the pinned commit; one verdict was a surprise and was run twice more | 6.4 minutes, 7 runs |
| Replay of the same cases with PR #37; three verdicts were run twice more | 11.8 minutes, 11 runs |
| Step-removal calibration, 16 shortened solutions | 28 minutes, 26 runs, counting the later rerun |
| Step-removal probe, 8 tasks tried, 53 shortened solutions | 107 minutes, 88 runs |
| The two tests that drive real Harbor on a hand-written task | 11 minutes that afternoon; 4.5 minutes (269 s) that evening with the images' layers cached |
| All Harbor runs on real tasks in the first session | 159 runs, 3.6 hours. Counted again on 26 Dec 2026 from the trial folders still on disk: 140 ended with a reward and no error (86 with reward 1, 54 with reward 0) and 19 with an error. This row first said "81 accepted, 59 rejected"; that split could not be reproduced from what is stored, and the count above replaces it |
| All Harbor runs on real tasks in the second session | 35 runs, 50 minutes, all with a verdict |
| Runs that gave no verdict | 19 of 159 in the first session; 14 of them from Docker or the network. See the table above |

What was learned about running here:

- **Build the image locally.** Published images are AMD64 and would run under emulation.
  Harbor deletes the image after each trial, but Docker's build cache makes the rebuild
  take about 10 seconds. Whether a locally built ARM image always grades like the published
  one is unproven; `results.json` records which was used.
- **Nothing is cached between trials on purpose.** Each run is a fresh container, so each
  run is an independent trial. The one exception was forced: a local copy of the Python
  build that graders download, served to the containers, after GitHub's address failed.
  The file's checksum matches the upstream list, uv checks it again, and the setting is
  recorded in `results.json` as `harbor_args`.
- **Memory pressure breaks the harness before it breaks a task.** With the owner's usual
  programs open, swap reached 8.6 GB and `docker info` took over 5 seconds; Harbor allows 10.
- **Reruns are selective.** A verdict is rerun only when it is not the anticipated one,
  and a harness that never started is retried after 30 seconds, up to three times.
- **Nothing was cleaned up beyond Gradelock's own trial containers.** Harbor removes its
  containers; one was left behind when a job was stopped by hand and was removed by name.
- **A long batch belongs on a Linux CI runner**: native AMD64, no competing programs, and
  the published images. That is milestone 6.

## Milestones

The budget is 50 owner-hours in total. This plan uses 42, including a 5-hour reserve. Riskiest questions come first.

| # | Milestone | Active hours | Unattended | State |
|---|---|---|---|---|
| 0 | Falsification experiment on one task | 3 estimated | 10 min | Done |
| 1 | Replay engine and verdict rules | 8 estimated | 5 min | Done |
| 2 | Before and after a real fix | 3 estimated | 45 min | Done |
| 3 | Measure step removal | 2 estimated | 2.3 h measured | Done: nothing found, frozen |
| 4 | Owner reviews the six cases, timed | 2 | none | **Next.** The queue is in `.gradelock/REVIEW-QUEUE.md` on the development machine |
| 5 | A second task | 1 left of 5 | 10 min | Partly done: one report reproduced on `db-wal-recovery`, before and after a suggested fix |
| 6 | A CI run on Linux | 6 | 1 h | Workflow written (`.github/workflows/ci.yml`), with a Linux job that runs real Harbor. **Ran on GitHub on 25 Dec 2026** (pull request #1): both jobs passed, real Harbor on Linux x86-64 for the example tasks. Still open: the "done when" below, a pull request in a benchmark repository that weakens a grader and goes red, which needs the example workflow to run somewhere |
| 7 | Cases from published reports | 8 | 2 h | Importer written (`gradelock cases import-kernelmind`) and run on KernelMind's checkout: 21 drafts, 10 of them replayed on five tasks. None has a requirement written or a review |
| 8 | Publish, and propose upstream | 4 | none | Repository public on 25 Dec 2026. A proposal is drafted under "Upstream route"; nothing is posted |
| | Reserve | 5 | | |
| | **Total** | **42** | | |

Milestones 0 to 3 were done in one AI-assisted working session; see the effort log.

**Version 0.1.0** (25 Dec 2026, a second AI-assisted session) was not a milestone in this
table. It was a correctness pass on what milestones 1 and 2 built: reviews bound to file
contents, a strict CI policy, evidence classes, repeat runs, the known-defect lifecycle,
`gradelock compare`, a results file with provenance, three synthetic example tasks and
`gradelock demo`. See "Version 0.1.0" under "What has been shown".

**Version 0.2.0** (26 Dec 2026, a third AI-assisted session) was not a milestone either.
It answered an independent review of 0.1.0: requirement-specific evidence, strict test
reports, a `compare` that refuses what it cannot vouch for, known defects closed only on
evidence about the case as it is, and run settings watched apart from the review. See
"Version 0.2.0" under "What has been shown". Milestone 4 is still next, and still the
owner's.

**4. Owner reviews the six cases.**
Objective: turn drafts into reviewed claims. Resolves: how long a review takes, and whether
the claims survive a careful reader. Tasks: read each instruction, script and
justification; set `status` and `reviewed_by`; time each one. Depends on: nothing. Done
when: every case is reviewed, retired or relabelled, with minutes recorded. Fails if: a
claim cannot be decided from the instruction. Fallback: label it "unclear", retire it, and
count how often that happens. Evidence: the case files and a time per case.

**5. A second task.**
Objective: show the engine is not fitted to one task. Resolves: whether a case can be
taken from a published report at low cost. Done so far: the wrong solution from
terminal-bench-2 issue #96 was copied into a case for `db-wal-recovery`, reproduced on the
current grader, and rejected once the issue's suggested test was added. That took about
15 minutes, 4 Harbor runs. Left: one valid alternative solution for that task, so a false
reject would be noticed too. Depends on: 4. Done when: the alternative is accepted by both
graders, or its rejection is recorded. Fails if: no second valid design exists for the
task. Fallback: record the task as having invalid cases only. Evidence: `results.json`.

**6. A CI run on Linux.**
Objective: the check works where it would really run. Resolves: AMD64 against ARM, cold
start time, and whether untrusted task code can run safely in CI. Tasks: one workflow in
the owner's own repository, triggered by `pull_request`, with a read-only token and no
secrets, that runs `gradelock replay --ref` on the changed graders. Depends on: a
repository (owner's decision) and 5. Done when: a pull request that weakens a grader goes
red and its fix goes green. Fails if: a hosted runner cannot build or run the tasks in its
time limit. Fallback: run on a schedule or by hand, and say so. Evidence: two workflow runs.

**7. Cases from published reports.**
Objective: a corpus of at least 12 cases over 4 tasks that the owner did not think up
alone. Resolves: whether published findings convert into cases cheaply, and whether
Gradelock's stricter verdict rules change any published result. Tasks: let `replay` read
KernelMind's `audit/disclosures` folder as it stands (same layout, Apache-2.0), treating
each solution as an unreviewed invalid claim; run the tasks that fit this machine, before
and after each suggested fix; add `sanitize-git-repo` (#239, a false reject) and
`git-multibranch` (terminal-bench #2172, fix in PR #2466) by hand. Depends on: 4.
Done when: each converted case reproduces its report or is recorded as not reproducing.
Fails if: fewer than half convert. Fallback: keep hand-written cases only and report the
conversion rate. Evidence: the cases, and a table of reports tried against reports reproduced.

**8. Publish, and propose upstream.**
Objective: someone outside can check the work. Resolves: whether maintainers care. Tasks:
public repository; a short write-up of method, results and limits; a note for issue #2135
or #2198. Depends on: the owner's decisions 1, 2 and 4. Done when: a stranger can
reproduce one result from the README. Fails if: publishing the cases is judged unsafe.
Fallback: publish the tool and the toy demonstration, and share cases with maintainers
privately. Evidence: the repository and any reply.

### Effort log

The estimates are hours for a person working alone. The actual figures are clock time in
one AI-assisted session on 25 Dec 2026, so the two columns measure different things.

| Milestone | Estimate | Actual, clock time |
|---|---|---|
| 0 and 1: first runs, replay engine, verdict rules | 11 hours | about 1.1 hours (13:46 to 14:22 and 14:47 to 15:15) |
| 2: before and after a real fix, and a regression caught | 3 hours | about 1.5 hours (15:15 to 16:45), part of it lost to Docker and the network |
| 3: step removal, calibration and probe | 2 hours | about 2.7 hours (16:45 to 19:25), nearly all of it Harbor running unattended |
| Two AI code-review passes and their fixes | not estimated | inside the times above. The second returned a blocking verdict with 13 findings: 11 fixed, 1 kept on purpose, 1 recorded as a limit |
| Second task, a third code review and its fixes, and the correction about KernelMind | not estimated | about 0.3 hours (19:25 to 19:45). The review had 9 findings, none high: 6 fixed, 3 low ones left |
| 4 to 8 | 21 hours | not started, apart from the one case above |

- Harbor ran for 3.6 of those hours. No money was spent.
- The owner's own time was not measured. It is the number the budget is about, and
  milestone 4 starts measuring it.
- Milestone 3 had no estimate for unattended time. Measured: a probe of 8 tasks takes
  about 2 hours on this machine.

## Decisions waiting on the owner

1. Done on 25 Dec 2026: the owner had the `production-readiness` branch pushed and merged
   through pull request #1. Its CI run was the first anywhere and passed.
2. **Review the six drafted cases.** Each is an AI-assisted draft. The queue, with the one
   question to answer per case and the command to run, is `.gradelock/REVIEW-QUEUE.md`. The
   weakest claims are `alt-home-not-under-home` and `wal-left-encrypted`; either may be
   better retired. Until a person reviews a case, nothing real is enforced.
3. **Where cases are published.** They contain working exploits for unfixed graders, and
   derived benchmark text. Two of the six are adapted from scripts already public in the
   upstream issues and in KernelMind; the other four are not. Today they sit in the
   git-ignored `.gradelock/cases/` with the keep-out-of-training-data marker. The 21
   imported drafts in `.gradelock/imported/kernelmind/` are KernelMind's own published
   scripts (Apache-2.0) and are already public there. Options: a separate repository with the
   marker; hold until the upstream fix merges; or offer them to the maintainers.
4. **Raising this upstream.** The owner asked for it on 25 Dec 2026. Nothing was posted,
   because Terminal-Bench asks that comments be written by a person who has checked what
   they report. The owner writes it, after reviewing the cases behind it. Notes are below.
5. **Whether to publish the redacted results.** `gradelock export` copies of this
   session's results on real tasks are in `.gradelock/exports/`. They hold verdicts,
   digests, case names and report links, and no test name, path or log. Until one is
   published, nobody outside can check a real-benchmark figure in these documents.
6. **Whether to tell KernelMind's author** that the published script for
   `configure-git-webserver` is rejected by the 2.1 grader because of the account name.
   Nothing is posted without the owner's say.
7. Done on 25 Dec 2026: the code is under the MIT licence. The cases are not covered; they stay unpublished.
8. Done on 25 Dec 2026: the code, tests and documents are in a public repository, version
   0.0.1 first and 0.1.0 the same day.
9. Done on 26 Dec 2026: the `v0.2.0` branch was pushed as pull request 2 and, once CI
   had passed on it (first at `40e6a8c`), merged into `main` as `4bdc5c8`, both at the
   owner's word. It carries the fixes for two holes in 0.1.0: the 0.1.0 example workflow
   can be made to run a replaced Gradelock by a `uv.toml` in a pull request, and 0.1.0
   itself starts Harbor in the folder it is run in, where Harbor loads a `.env.local`.
   Nothing in it has been released.
10. **Whether to run the example workflow on GitHub**, which needs a public repository to
    run it in. What that repository would hold and which pull requests to open are written
    out in [examples/DEMONSTRATION.md](examples/DEMONSTRATION.md). Until then the workflow
    is tested only as shell scripts.
11. **Whether to release**: a tag, a GitHub release, PyPI. The checklist is in
    [RELEASE-0.2.0.md](RELEASE-0.2.0.md). The package metadata names no author yet.
12. **Leftovers on the development machine** from 25 Dec: two stopped containers and
    seven images (`docker images` on 26 Dec). They were left alone; removing them is the
    owner's call. The 0.2.0 runs left none.
13. **Replays against two more open upstream pull requests** (terminal-bench-2-1 #263 and
    #3) were not made. Each is about an hour of Docker time.

## Upstream route

The strongest outcome may not be a separate tool. Sources for every statement here were
re-read on 25 Dec 2026 and are listed in [RESEARCH.md](RESEARCH.md).

**The proposal, drafted and not posted.** A comment on
[terminal-bench #2135](https://github.com/harbor-framework/terminal-bench/issues/2135)
("Regression protection on verifier hardening", open), offering one thing: *solution-script
cases*.

- A case is a stored `solve.sh` and the reward it should get, 1 or 0. Harbor's own `oracle`
  agent runs it, so nothing new is needed in the harness. This works for graders that run
  inside the agent's container, which `harbor job regrade` refuses and which is every
  Terminal-Bench 2.1 task.
- Cases live outside the published task, or inside it and left out with `.harborignore`,
  so that they do not reach agents. That respects the `no-cheat-dir` lint rule and the
  reason in-task verifier tests were removed (PR #2531).
- The check fails in both directions: a wrong solution that passes, and a valid
  alternative that fails.
- A reward of 0 counts as a rejection only when a test that passed for the reference ran
  and failed. Of 159 runs recorded here in the first session, 4 wrote reward 0 without running a test.

**The evidence offered.** `configure-git-webserver`: three wrong solutions from
[#133](https://github.com/harbor-framework/terminal-bench-2-1/issues/133) and
[terminal-bench-2 #95](https://github.com/harbor-framework/terminal-bench-2/issues/95) get
full marks at the pinned commit; [PR #37](https://github.com/harbor-framework/terminal-bench-2-1/pull/37)
rejects all three, still accepts a different working design, and still rejects one setup
claimed valid (the weakest claim). That is a before-and-after table a maintainer
reviewing PR #37 might want, and it was made by one command. No person has confirmed
any of the five claims.

**What would have to be true first.** The owner has reviewed the cases; the CI workflow
has run on Linux at least once (it has, on 25 Dec 2026, for the example tasks); and the
owner has decided whether the case files, which are working exploits, go to the
maintainers privately or in public.

**Who writes it.** The owner, by hand. Terminal-Bench's contribution guide asks that
comments be written by a person, with the first and the last draft theirs, that agent use
be disclosed with tools and models, and that the person understands and has checked what
they report. An AI-written comment posted from the owner's account would break that rule,
so none was posted when the owner asked for this on 25 Dec 2026. The points above are
notes to write from, not text to paste.

**What is already open upstream** (searched 25 Dec 2026). No pull request is linked to
#2135. Two are near it: Harbor's draft
[#3598](https://github.com/harbor-framework/harbor/pull/3598), cases for RewardKit
verifiers, untouched since 9 Oct; and Terminal-Bench 2.1's
[#241](https://github.com/harbor-framework/terminal-bench-2-1/pull/241), unit tests for
one verifier plus a CI job, open since 29 Sep with no review. Neither replays stored
solution scripts through Harbor. A comment should name both and say how this differs.

Two smaller contributions that would make part of Gradelock unnecessary:

- Offer KernelMind's replay script a verdict that needs a failed test, not only a reward of
  0, and an exit code that says whether every solution got the verdict it should.
- Give `harbor job regrade` expected rewards and a failing exit code.

## Rules

- Public tasks only. Never use private material from anyone's past employers.
- Before calling a bug new, search the existing issues.
- Report failures and skipped tasks plainly. Few findings is a valid result.
- A person makes the final call on every case.
- Do not claim to be first.
- Benchmark files, and anything derived from them, stay under the git-ignored `.gradelock/`.
- Ask the owner before committing, creating a repository, posting anything, or spending money.
- One Docker job at a time on the development machine.
