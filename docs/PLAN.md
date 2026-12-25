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
| Stop a confirmed defect from coming back | The product | Working on two tasks |
| Reproduce a documented defect | How a case is born | All three false-accept reports tried were reproduced, with four wrong solutions |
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
6. **A regression is caught.** This run used the three invalid cases only. With their
   claims enforced (`--enforce-all`), the proposed fix gives 4 pass, counting the control,
   and exit code 0. The same cases on the current grader, which is what reverting the fix
   would look like, give 3 FAIL, each seen twice, and exit code 1. With all five cases
   enforced the fix would also exit 1, because of the false reject in step 5.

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

In total this session made 19 Harbor runs on real tasks in about 38 minutes, with no
infrastructure failure. Docker was already running and the images' layers were cached.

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

Two independent reviews of the new code, one for correctness and one for security, then
found 23 more problems, most with a script that reproduced them. All were fixed or, in
one case, answered with a warning and documentation. The ones that mattered most:
`compare` exited 1 for a regression on a case nobody had reviewed; a secret written as
`--ve=TOKEN=value` was not redacted; a task whose `solution` folder was a link had the
link's target copied into the run; two cases with ambiguous names could share a Harbor
job folder, so one was judged from the other's result; and `--only` narrowed
`--require-reviewed`. The one answered with a warning: a task that brings its own
docker-compose file, or reads host environment variables, can reach beyond its
container. Gradelock says so and still runs it. See
[REFERENCE.md](REFERENCE.md#what-replaying-a-task-runs).

**What this session did not do.** No case was reviewed by a person. Nothing was pushed, so
the CI workflow has never run and nothing has run on Linux. No new grader defect was
found, and none was looked for.

### Failures that were not verdicts

Of 159 Harbor runs recorded on 25 Dec 2026, 19 gave no verdict. Most would have been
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
  reference solution being rejected, and exited 1. An independent code review found it
  the same hour.
- **A rejection it could not read.** `fix-code-vulnerability`'s grader runs two test
  sessions and writes two reports. The failing test was in the one Gradelock did not
  read, so two real rejections were recorded as undetermined. Every report is now read.

Then 144 of the 159 runs were judged again from their saved folders with the final code.
Those four verdicts changed, as described; the other 140 held. The remaining 15 left no
folder or were not read again.

That count was checked again with version 0.1.0 and could not be reproduced exactly. The
run records itemise 141 of the 159 runs, plus 3 in a rerun file, which is where 144 comes
from. Of those, 135 still have a trial folder that can be read. Judged with the 0.1.0
code, 131 verdicts are the same and 4 differ: the same four. So "144 judged again, 140
held" should read "135 judged again, 131 held"; the conclusion is unchanged.

A second review found that a link placed in a task folder could make the probe write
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
| Replay of 5 cases plus the control, all verdicts as anticipated | 6.4 minutes, 7 runs |
| Replay of the same cases when three verdicts needed confirming | 11.8 minutes, 11 runs |
| Step-removal calibration, 16 shortened solutions | 28 minutes, 26 runs, counting the later rerun |
| Step-removal probe, 8 tasks tried, 53 shortened solutions | 107 minutes, 88 runs |
| The two tests that drive real Harbor on a hand-written task | 11 minutes that afternoon; 4.5 minutes (269 s) that evening with the images' layers cached |
| All Harbor runs recorded today | 159 runs, 3.6 hours: 81 accepted, 59 rejected, 19 no verdict |
| Runs that gave no verdict | 19 of 159; 12 of them from Docker or the network. See the table above |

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
| 6 | A CI run on Linux | 6 | 1 h | Workflow written (`.github/workflows/ci.yml`), with a Linux job that runs real Harbor. **Not yet run**: it runs when the branch is pushed, which is the owner's call |
| 7 | Cases from published reports | 8 | 2 h | Importer written and tested on a hand-written folder (`gradelock cases import-kernelmind`). No case imported yet |
| 8 | Publish, and propose upstream | 4 | none | Repository public on 25 Dec 2026. A proposal is drafted under "Upstream route"; nothing is posted |
| | Reserve | 5 | | |
| | **Total** | **42** | | |

Milestones 0 to 3 were done in one AI-assisted working session; see the effort log.

**Version 0.1.0** (25 Dec 2026, a second AI-assisted session) was not a milestone in this
table. It was a correctness pass on what milestones 1 and 2 built: reviews bound to file
contents, a strict CI policy, evidence classes, repeat runs, the known-defect lifecycle,
`gradelock compare`, a results file with provenance, three synthetic example tasks and
`gradelock demo`. See "Version 0.1.0" under "What has been shown".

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
| Two independent code reviews and their fixes | not estimated | inside the times above. The second returned a blocking verdict with 13 findings: 11 fixed, 1 kept on purpose, 1 recorded as a limit |
| Second task, a third code review and its fixes, and the correction about KernelMind | not estimated | about 0.3 hours (19:25 to 19:45). The review had 9 findings, none high: 6 fixed, 3 low ones left |
| 4 to 8 | 21 hours | not started, apart from the one case above |

- Harbor ran for 3.6 of those hours. No money was spent.
- The owner's own time was not measured. It is the number the budget is about, and
  milestone 4 starts measuring it.
- Milestone 3 had no estimate for unattended time. Measured: a probe of 8 tasks takes
  about 2 hours on this machine.

## Decisions waiting on the owner

1. **Push the `production-readiness` branch.** Version 0.1.0 is committed locally on that
   branch and nothing is pushed. Pushing it is what first runs the CI workflow, including
   the Linux job. Expect the first run to need fixes.
2. **Review the six drafted cases.** Each is an AI-assisted draft. The queue, with the one
   question to answer per case and the command to run, is `.gradelock/REVIEW-QUEUE.md`. The
   weakest claims are `alt-home-not-under-home` and `wal-left-encrypted`; either may be
   better retired. Until a person reviews a case, nothing real is enforced.
3. **Where cases are published.** They contain working exploits for unfixed graders, and
   derived benchmark text. Two of the six are already public in the upstream issues and in
   KernelMind; the other four are not. Today they sit in the git-ignored `.gradelock/cases/`
   with the keep-out-of-training-data marker. Options: a separate repository with the
   marker; hold until the upstream fix merges; or offer them to the maintainers.
4. **Whether to raise this upstream.** The draft is below. Nothing is posted without the
   owner's say.
5. Done on 25 Dec 2026: the code is under the MIT licence. The cases are not covered; they stay unpublished.
6. Done on 25 Dec 2026: the code, tests and these documents are in a public repository.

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
  and failed. Of 159 runs recorded here, 4 wrote reward 0 without running a test.

**The evidence offered.** `configure-git-webserver`: three wrong solutions from
[#133](https://github.com/harbor-framework/terminal-bench-2-1/issues/133) and
[terminal-bench-2 #95](https://github.com/harbor-framework/terminal-bench-2/issues/95) get
full marks at the pinned commit; [PR #37](https://github.com/harbor-framework/terminal-bench-2-1/pull/37)
rejects all three, still accepts a different working design, and still rejects one valid
setup. That is the before-and-after table a maintainer reviewing PR #37 would want, and
it was made by one command.

**What would have to be true first.** The owner has reviewed the cases; the CI workflow
has run on Linux at least once; and the owner has decided whether the case files, which
are working exploits, go to the maintainers privately or in public.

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
