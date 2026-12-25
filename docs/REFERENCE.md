# Reference

How Gradelock decides things, and the formats it reads and writes. The [README](../README.md)
is the place to start; this is for looking things up.

- [Case files](#case-files)
- [What a review covers](#what-a-review-covers)
- [Naming the tests that must show a verdict](#naming-the-tests-that-must-show-a-verdict)
- [Run settings: the execution context](#run-settings-the-execution-context)
- [Verdicts, evidence, outcomes and statuses](#verdicts-evidence-outcomes-and-statuses)
- [Exit codes](#exit-codes)
- [Repeat runs and flaky graders](#repeat-runs-and-flaky-graders)
- [Known defects](#known-defects)
- [Requirements for CI](#requirements-for-ci)
- [Comparing two graders](#comparing-two-graders)
- [The results file](#the-results-file)
- [Sharing results](#sharing-results)
- [What replaying a task runs](#what-replaying-a-task-runs)

## Case files

A case is a folder outside the task, `<cases>/<task>/<case>/`:

    case.toml   the claim, the reason for it, and who reviewed it
    solve.sh    the solution; any other files here are uploaded beside it

```toml
schema_version = 2
validity = "invalid"            # or "valid": does the solution meet the instruction?
requirement = "For an address that appears more than once, the row in which it appears first."
justification = "It keeps the last row for each address."
known_defect = "https://github.com/example/benchmark/issues/1"   # optional; see Known defects

[task]
instruction_sha256 = "…"        # the instruction the claim was judged against
environment_sha256 = "…"        # the environment the solution was written for

[expectation]                   # optional: the tests that must show the verdict (see below)
required_fail = ["checks.py::test_the_first_row_for_an_address_is_the_one_kept"]

[context]                       # the task's run settings when last recorded; not signed (see below)
environment_memory_mb = "256"

[review]
status = "reviewed"             # proposed, reviewed, synthetic or retired
reviewed_by = "A. Reviewer"     # required when status is reviewed
reviewed_at = "2026-12-25"
content_sha256 = "…"            # what the review signed; written by `gradelock cases review`
notes = "…"                     # optional
```

Write these with the commands, not by hand:

```bash
gradelock cases new CASES TASK/CASE --taskset TASKSET --validity invalid \
  --requirement "…" --justification "…" --solve draft.sh
gradelock cases review CASES TASK/CASE --reviewer "Your Name"
gradelock cases review CASES TASK/CASE --reviewer "Your Name" --taskset TASKSET   # after the task changed
gradelock cases revalidate CASES --taskset TASKSET --by "Your Name"               # after its run settings changed
gradelock cases list CASES
```

`cases review` prints what the reviewer signs for before it signs: the requirement, the
justification, the files, every test the case names, and with `--taskset` the run
settings it records.

`cases review --synthetic` signs a case with no reviewer. It is for a task and solution
written together, where the claim holds by construction; the bundled examples use it. A
benchmark's own cases should not: add `--require-reviewed` to the check and a synthetic
case fails it.

`cases list` reads the case files only. Whether a task has changed since a case was
reviewed is checked by `replay`, which has the task set in front of it.

| `review.status` | Meaning | Run? | Enforced? |
|---|---|---|---|
| `proposed` | A draft. Nobody has confirmed the claim. | yes | no: a wrong verdict is reported as `suspect` |
| `reviewed` | A named person judged the claim against the instruction. | yes | yes, while the review is current |
| `synthetic` | The task and the solution were written together, so the claim holds by construction. Used for the bundled example tasks. | yes | yes; never counted as reviewed by a person |
| `retired` | Kept on file, no longer used. | no | no |

A folder under `<cases>/<task>/` with no `case.toml` is an error. It is never skipped.

Folder names may hold letters, digits, dots, dashes and underscores. A case may not be
called `reference`, may not contain links, and its folder and its task's folder may not
be links themselves.

## What a review covers

`gradelock cases review` signs one digest, `review.content_sha256`. It is the SHA-256 of
this JSON, with keys sorted and no spaces:

```json
{"format": 1, "task": "…", "case": "…", "validity": "…", "requirement": "…", "justification": "…",
 "instruction_sha256": "…", "environment_sha256": "…", "files_sha256": "…"}
```

A case with an `[expectation]` table signs one more key, `"expectation"`, holding the
table with its lists sorted. A case without one signs exactly the JSON above, so every
review made by 0.1.0 is still current.

`files_sha256` covers every file in the case folder except `case.toml`: for each file, in
order of its path parts, the line `<path with forward slashes>\0<sha256 of content>\n`.
File names are compared in Unicode NFC form.

| Change after the review | Effect |
|---|---|
| `solve.sh` edited, or any other file edited, added, removed or renamed | review void: `stale`, not run |
| `validity`, `requirement` or `justification` changed | review void: `stale`, not run |
| The case folder renamed, or copied under another name | review void: `stale`, not run. A copy of a reviewed case is not a reviewed case |
| The task's instruction or environment changed | `stale`, not run. Read the task as it is now, then review with `--taskset`, which records the new digests and signs them |
| `[expectation]` added, changed or removed | review void: `stale`, not run. The tests a case relies on are part of its claim |
| The task's grader (`tests/`) changed | nothing: the grader is the thing under test |
| `[review]` fields, `known_defect`, `[resolution]`, `[context]` changed | nothing: they are not part of the digest |

The last row means the review record does not hash itself, and that recording a known
defect or resolving one does not undo a review. It also means those fields are not
protected by the digest. The [baseline](#requirements-for-ci) covers what they decide:
a case's status, whether it is enforced, and whether it carries an open known defect.
It does not hold the reviewer's name, the date, the notes or the defect's link, so a
change to one of those alone goes unnoticed.

Not covered: file modes, and line endings. Keep case files as LF (`* text=auto eol=lf` in
`.gitattributes`). Also not covered: the task's `task.toml`, which names the image Harbor
pulls when `--build` is not given, and the memory and time a solution gets. A review stays
current when those change. They are watched another way: see
[Run settings](#run-settings-the-execution-context).

`cases review` and `cases resolve` change only the lines they manage. Comments, and keys
Gradelock does not know, stay where they are. If the `[review]` table cannot be edited
safely (a value over several lines, say) the command refuses and leaves the file as it was. The digest shows that a case changed since its review. It does not
prove who wrote `reviewed_by`: anyone who can edit the file can write a name. That is
what code review of the cases folder is for.

**Schema 1.** Case files from before this scheme still load. A schema 1 case marked
`reviewed` signed nothing, so its review is not trusted: it is reported as `stale` and not
run. Review it again with `gradelock cases review`, which rewrites it as schema 2.

## Naming the tests that must show a verdict

A reward of 0 says a solution was rejected. It does not say why. A case claimed invalid
is satisfied by any rejection unless it says which tests should have caught it:

```toml
[expectation]
required_fail = ["test_outputs.py::test_first_row_kept"]          # each must have run and failed
required_fail_any = ["tests/a.py::test_x", "tests/a.py::test_y"]  # at least one of a group; or a list of groups
required_pass = ["test_outputs.py::test_header_kept"]             # each must have run and passed
required_run = ["test_outputs.py::test_input_untouched"]          # each must have run, whatever its result
```

Names are the ids in the grader's test report, compared exactly. One exception: a name
also stands for the parameter sets reported under it (`test_x[1]`, `test_x[2]`). A case
claimed valid may use `required_pass` and `required_run` only, and a case claimed invalid
must name at least one test that must fail. A table with an unknown key, an empty group,
a name listed twice or more than 500 names is an error, never a weaker check.

For a case that names tests, every result says what its runs are evidence of:

| `target_evidence` | Meaning | Effect on a verdict that agrees with the claim |
|---|---|---|
| `requirement_verified` | the expected verdict, and the named tests show it | stands |
| `outcome_verified` | the verdict agrees with the report; the case names no test | stands |
| `unrelated_failure` | rejected, but a test named in `required_fail` passed, or one in `required_pass` failed | `inconclusive`, exit 2 |
| `required_test_missing` | a named test is not in the report, or not in the reference solution's: renamed, removed or never reached | `inconclusive`, exit 2 |
| `incomplete_evidence` | a named test did not run, the reference solution did not pass it, or there is a reward and no usable report | `inconclusive`, exit 2 |
| `inconsistent_evidence` | the reward, the report or the runs contradict one another | `inconclusive`, exit 2 |
| `unexpected_rejection` | a solution claimed valid was rejected | a `false_reject` as before |
| `infrastructure_failure` | no run produced a reward | `infra_failure` as before |

A wrong verdict stays a wrong verdict: an invalid solution that gets full marks is a
`false_accept` whatever the tests say. The table only stops a rejection for some other
reason from counting as proof that the grader checks what the case is about.

`--require-target-evidence` goes further: it exits 2 unless every enforced case is
`requirement_verified`, so a case that names no test does not meet it.

The trade-off is brittleness. A case that names a test breaks, with exit code 2 and a
message naming the test, when someone renames that test or folds it into another, even
though no verdict changed. That is the intended signal: a person looks, updates the name
and reviews the case again. It also means the names must come from the grader as it
should be, which for a grader that is still wrong may not exist yet.

What a test report can and cannot show: a report lists what the grader's test runner
reported. It cannot show that a test's body ran. A runner told to set up only reports
every test as passed (measured with two versions of the pytest plugin these graders
use), so "passed" here always means "reported as passed".

## Run settings: the execution context

Four things could change under a case, and each is handled in its own way.

| What | Where it is kept | When it changes |
|---|---|---|
| What was reviewed: the claim, the solution, the instruction, the environment, the named tests | the signed digest | the review is void until a person reviews again |
| How a trial is run: `task.toml` outside `[verifier]`, `[metadata]` and `[task]` (image, CPUs, memory, time limits, network, environment variable names) | the case's `[context]` table, not signed | the review stands; the run reports the change, and `--require-context` exits 2 until someone records the new settings with `cases revalidate` |
| Where it was run: machine architecture, operating system, Harbor version | each results file | `compare` notes it, and under `--ci` refuses to pair the two runs |
| The grader: `tests/` and `[verifier]` | nowhere in a case | nothing: it is the thing under test |

`[context]` holds one line of text per setting, named `<table>_<key>`
(`environment_memory_mb`, `agent_timeout_sec`; a top-level key is `toml_<key>`). Where a
value could be a secret, a SHA-256 of it is kept in its place (`<name>_sha256`), so that
a change still shows and the value does not:

- of an `env` table only the variable names are recorded, never a value;
- a nested table or a list;
- a value whose key, or whose table, is named like a secret (`token`, `secret`,
  `password`, `credential`, `auth`, `api_key`, `private_key`);
- a URL that carries a login, a query string or a fragment;
- a value that is not one printable line;
- a setting whose own name ends in `_sha256` or `_names`, as the names made here do, so
  that no setting can be written to pass for the record of another;
- a setting whose name would not say which table and key it came from: one in a table
  with an underscore in its name or called `toml`, and one whose table or key holds a
  character outside letters, digits, `_` and `-`. `[environment] memory_mb`,
  `[environment] "memory.mb"` and `[environment_memory] mb` would otherwise all be
  `environment_memory_mb`, and Harbor ignores a key it does not know.

A digest covers the table and the key as well as the value, so two different settings
are never recorded as the same one.

That is a filter on names and shapes, not a promise. A token written inside an ordinary
setting, such as an argument string, is copied as it is. A digest of a short or guessable
secret can be guessed. `task.toml` is a file in the repository, and a secret does not
belong in it.

Two settings that still get the same name (`["extra.table"] key` beside
`[extra_table] key`) make the context unknown, which `--require-context` fails: one
would hide the other.

Each result carries `context`: `same`, `changed`, `unrecorded` (the case holds no
`[context]`, as every case written before 0.2.0) or `unknown` (the task's `task.toml`
cannot be read, or two settings share a name). A change is listed setting by setting
under "execution context" in the report. `cases new` and `cases review --taskset` record
the context; `cases revalidate CASES --taskset TASKSET --by NAME` records it for every
case, names who did, and never touches a review.

Because `[context]` is not signed, the change that raises a limit could rewrite the
record of it in the same pull request. The [baseline](#requirements-for-ci) is what
notices: the lock file holds a digest of each case's recorded settings, and a run with
`--baseline` exits 2 when one differs. Without a baseline that the change cannot edit,
`--require-context` only shows that the case file and the task agree with each other.

What this cannot see: the image itself. A task that names its image by tag
(`name:20251031`) can have another image pushed under the same tag, and nothing changes
in any file. The results record `docker_image_pinned` (true when the name holds an
`@sha256:` digest) and print a note when a run pulled an image named by tag. The digest
of the image a trial actually ran is not recorded, because Harbor removes the image when
the trial ends. In Terminal-Bench 2.1 at the pinned commit all 89 tasks name their image
by tag.

## Verdicts, evidence, outcomes and statuses

Four separate things, in the order they are worked out.

**1. A verdict for each Harbor trial**: `accept`, `reject` or `undetermined`, with an
evidence class saying how good the grounds are.

| The trial shows | Verdict | Evidence |
|---|---|---|
| Reward 1, and every test the reference solution reported ended the same way | accept | `verified` |
| The same, or a rejection as below, but the report lists a test that did not run (skipped, pending, other) or an id more than once | as it would be | `partial` |
| The same, with `--require-complete-reports` | undetermined | `partial` |
| Reward 1, and neither this run nor the reference's wrote a test report | accept | `reward_only` |
| The same, with `--require-test-evidence` | undetermined | `reward_only` |
| Reward 1, but a test failed, none passed, or tests the reference reported are missing or differ | undetermined | `inconsistent` |
| Reward 0, and a test the reference passed ran and failed | reject | `verified` |
| Reward 0, and no test report | undetermined | `reward_only` |
| Reward 0, and no failure in any test the reference passed | undetermined | `inconsistent` |
| A reward strictly between 0 and 1 | undetermined | `unsupported_reward` |
| The solution script itself exited with an error | undetermined | `solution_failed` |
| The trial finished and left no usable reward | undetermined | `missing` |
| The test report is there and cannot be read or trusted | undetermined | `inconsistent` |
| Harbor did not start, did not finish, or marked the trial as failed | undetermined | `infrastructure_failure` |

Two consequences. A grader that writes no test report can show an acceptance and can
never show a rejection, because a bare 0 is also what a grader that failed to start
leaves behind. And only graders that give 0 or 1 are judged: partial credit is never read
as a rejection.

A test report is read strictly. An entry without a name, with a status that is not one
of `passed`, `failed`, `skipped`, `pending`, `other`, or of the wrong type makes the whole
report unusable (`inconsistent`), where 0.1.0 dropped the entry and believed the rest. A
test id is compared whole, however long; only what is printed is shortened, with a digest
of the whole id on the end. An id listed more than once keeps its worst status.

A trial that a stand-in played back from a recording (`gradelock demo` without Docker)
is marked `recorded` in the results, counted in the summary line, and never taken for a
trial run now: a recording played twice confirms nothing.

**2. A settled verdict for each case**, from all its trials: see
[Repeat runs](#repeat-runs-and-flaky-graders).

**3. An outcome**, by setting the settled verdict against the claim.

| Outcome | Meaning |
|---|---|
| `correct_accept`, `correct_reject` | the grader agrees with the claim |
| `false_accept` | an invalid solution got full marks |
| `false_reject` | a valid solution was failed |
| `flaky` | repeat runs disagreed |
| `inconclusive` | runs finished without the evidence a verdict needs, or the verdict was not shown through the tests the case names |
| `infra_failure` | no run produced a reward at all |
| `stale` | the case or its task changed since the review; not run |
| `unsupported` | the task needs more memory than `--max-memory-mb`; not run |
| `skipped` | `--max-runs` was used up first; not run |

**4. A status**, which is what the exit code is made from.

| Status | When |
|---|---|
| `pass` | graded correctly |
| `FAIL` | graded wrongly, on a case whose review is current and which has no open known defect |
| `suspect` | graded wrongly, on a case nobody has reviewed |
| `known` | graded wrongly, as its open known-defect record says |
| `fixed` | graded correctly although a known defect is on record; confirm with `cases resolve` |
| `flaky`, `undetermined` | no verdict |

The task's own reference solution is graded first, as the control. If this grader does
not accept it in this session, no case is judged.

## Exit codes

| Code | `replay` | `compare` | `demo` |
|---|---|---|---|
| 0 | nothing wrong, every requirement met | at least one case compared, no regression, nothing unsettled | every scenario as expected |
| 1 | a confirmed wrong verdict on an enforced case, or on a reference solution | an enforced case graded correctly at base is graded wrongly at head; with `--require-head-pass`, any case the head run failed | a scenario came out differently |
| 2 | something could not be determined, a requirement was not met, or the command could not run | the comparison cannot vouch for head: nothing compared, incompatible runs, a case added failing, removed or no longer enforced, or regressions only on cases that are not enforced | it could not run |

Exit code 1 is reserved for a confirmed wrong verdict. A crash, a bad argument, a missing
file and an unreadable case all exit 2. So does a case that got no verdict, whether or
not it is enforced: a draft's wrong verdict never fails a run, and a draft that could not
be judged still leaves the run undetermined.

A results file is announced only after it is written. When nothing could be replayed (no
case matched, or every matching case is retired) the command exits 2 and writes no file.
A run that is interrupted (Ctrl-C) exits 2 and writes no file either, so there is never
half a record to mistake for a whole one. A container Harbor had started may be left
running.

## Repeat runs and flaky graders

- `--confirm K` (default 2): when a trial's verdict is not the one anticipated, run K
  more. A surprise is never believed on one run.
- `--repeat N` (default 1): run every solution N times whatever happens.
- `--max-runs M`: stop starting trials after M. What was not run is `skipped`, and the
  exit code is 2.

A case gets a verdict when at least `max(N, 2 for a surprise, else 1)` trials gave the
same verdict and none gave the opposite one. Trials that gave no verdict are not votes.
If two trials gave opposite verdicts the case is `flaky`, however many agreed.

Each result carries a distribution: runs, accepted, rejected, undetermined, and how many
of the undetermined were infrastructure failures. These are counts. Gradelock does not
turn them into a probability or a confidence level; five runs cannot support one.

## Known defects

A case whose grader is known to get it wrong can say so, so that the check stays green
while the report is open:

```toml
known_defect = "https://github.com/example/benchmark/issues/1"
```

or, with a day after which it stops excusing anything:

```toml
[known_defect]
url = "https://github.com/example/benchmark/issues/1"
expires = "2027-03-31"
reason = "fix is in review upstream"
```

| Step | Grader | Status | Enforced |
|---|---|---|---|
| Defect recorded | still wrong | `known` | no |
| Same run with `--enforce-all` | still wrong | `FAIL` | (judged as if it had no record) |
| Grader fixed | right | `fixed` | no: the record would still excuse a relapse |
| `gradelock cases resolve CASES TASK/CASE --by "Name" --results results.json` | right | `pass` | yes |
| Defect returns | wrong | `FAIL`, "recorded as fixed … and it is back" | yes |
| Record past its `expires` day | wrong | `FAIL`, "its known-defect record expired" | yes |

`cases resolve` must say what it rests on: `--results FILE`, a replay record, or
`--manual --reason "…"`, a person's word. With a record it refuses unless the record is
about this case as it is now:

| The record must | Why |
|---|---|
| hold a result for the case with status `fixed`, for the same known defect | a pass on some other grounds closes nothing |
| come from the current verdict rules (a record written by 0.1.0 is refused) | an older reading of the same trial could differ |
| carry the content digest the case has now, with a review that was current | a case changed and reviewed again since is another case |
| record the grader it ran (a digest of `tests/`), and the instruction and environment the case records | evidence about another task is not evidence |
| hold at least two runs made afresh, every one with a verdict backed by its test report | one run is not confirmation, and a recording played twice is one run |
| show `requirement_verified`, when the case names tests | the fix must be for the reason the case is about |
| not be from run settings known to differ from the ones the case records | a pass under other limits may not hold |

The `[resolution]` table then holds `resolved_by`, `resolved_at`, `kind` (`evidence` or
`manual`), `known_defect`, `content_sha256`, and for evidence the SHA-256 of the results
file, the digest of the grader, the context digest, the verdict rules and, when the task
set was a clean commit, its `revision`. For `manual` it holds the `reason`. A resolution
is never overwritten, and it leaves the review as it was. Under `--ci`, a `fixed` case
that has not been resolved is an unmet requirement, so a fix cannot sit unconfirmed.

A results file is not signed. These checks show that a record is about the case as it
is now. They do not show that the record is genuine: whoever runs `cases resolve` vouches
for the file they hand it, and their name goes in the table. A resolution cannot make a
case pass; it only ends the excuse, so a forged one makes the check stricter, not weaker.

## Requirements for CI

Without these, a run in which nothing was enforced exits 0.

| Flag | Exits 2 unless |
|---|---|
| `--ci` | at least one enforced case ran, and no known defect is `fixed` without being resolved |
| `--min-enforced N` | at least N enforced cases ran |
| `--min-reviewed N` | at least N of the selected cases carry a current review by a person |
| `--require-reviewed` | every case that is not retired carries one |
| `--require-task TASK` | TASK has an enforced case (repeatable) |
| `--require-both-claims` | every task that has a case has an enforced valid one and an enforced invalid one |
| `--baseline FILE` | every case in FILE is still there, unchanged, no weaker, with the run settings it had on record, and not left out of this run |
| `--require-test-evidence` | (a verdict rule) no acceptance rests on a reward with no test report |
| `--require-complete-reports` | (a verdict rule) no verdict rests on a report that lists a test that did not run, or an id twice |
| `--require-target-evidence` | every enforced case is graded correctly through tests it names itself |
| `--require-context` | every enforced case ran under the run settings it has on record |

"Enforced" means: the review is current, there is no open known defect, and the case
actually ran. `--enforce-all` changes how verdicts are judged and never makes a case
count as enforced or reviewed. Under `--ci` it does not excuse an unresolved fix either.

`--only` selects what is run. It does not narrow a requirement: "every case" and "every
task" mean every one found in the cases folder, so leaving a case out of a run is never a
way to pass. The price is that a run with a baseline replays every case, every time.

"Every task" means every task that has a case. A task with none is not protected, and no
requirement notices a change to its grader. `--require-task` names tasks that must have
an enforced case.

**The baseline.** `gradelock cases lock CASES` writes `gradelock.lock.json`: each case's
claim, status, content digest, whether it is enforced, a digest of the run settings it
has on record, and the last day a known defect excuses it. With `--baseline`, a run exits
2 if a listed case is missing, has changed, is no longer enforced (demoted to `proposed`,
retired, or newly excused as a known defect), was reviewed by a person and is now only
marked `synthetic`, has other run settings on record, is excused by a known defect for
longer than the baseline allowed, or was left out with `--only`. `cases lock` refuses to
write through a link.

The baseline protects only if it comes from somewhere the change under test cannot edit.
In a pull request, read it from the base branch, and check that the lock file in the pull
request still lists exactly its cases:

```bash
gradelock cases lock cases --check
git show "$BASE_SHA:cases/gradelock.lock.json" > "$RUNNER_TEMP/trusted.lock.json"
gradelock replay cases --taskset . --ci --baseline "$RUNNER_TEMP/trusted.lock.json"
```

`cases lock --check` writes nothing and exits 2 when the file is missing, lists no case,
or differs from the cases as they are now. Without it the base branch's lock can be
weakened without a case changing: one change empties the file, and the next deletes the
cases with nothing left to answer to. A baseline that lists no case is refused. A lock
written by 0.1.0 holds neither run settings nor a known defect's last day, and so fails
`--check` under 0.2.0: write it again once with `gradelock cases lock`. As a baseline an
old lock still works; what it does not hold is read as not recorded, never as changed.
There is one exception. A case that a known defect excused in the old lock and excuses
now is reported: that lock holds no last day, so it cannot show that the day was not
moved on, and the change that writes the lock again answers for it once.

So a pull request that changes, retires or removes an enforced case fails with exit code
2, even when it writes a new lock: the base branch's lock still says otherwise. That is
the point, and it means such a change needs a person to say it is meant. The example
workflow does that with a label only maintainers can add, and the label names the lock
file they read: `gradelock-baseline:` and the first 24 characters of that file's
SHA-256. The pull request's own lock is then the baseline. A later change to any case
gives another lock file, so an approval given once does not carry over to it. A person
with the right to merge past a failed check is the other way.

Each run prints one line of what it protected:

    coverage: 3 enforced, 3 of them graded correctly; 3 selected of 3 found: 0 reviewed,
    3 synthetic, 0 proposed, 0 retired, 0 known defects, 0 stale, 0 skipped, 0 inconclusive

## Comparing two graders

```bash
gradelock compare CASES --taskset TASKSET --base REV [--head REV]     # replays at both
gradelock compare --base-results a/results.json --head-results b/results.json
```

| Base | Head | Change |
|---|---|---|
| correct | correct | `stable_correct` |
| correct | wrong | `regression` |
| wrong | correct | `fixed` |
| wrong | wrong | `stable_defect` |
| correct or wrong | no verdict | `newly_inconclusive` |
| no verdict | correct | `previously_inconclusive` |
| no verdict | wrong | `wrong_at_head`: not known to be a regression, and not vouched for |
| no verdict | no verdict | `still_inconclusive` |
| flaky on either side | | `flaky` |
| only in head, and the head run did not fail on it | | `added` |
| only in head, and the head run failed on it | | `added_failing` |
| only in base | | `removed` |
| enforced at base, not enforced at head, same content, and the head run reached a verdict | | `newly_unenforced` |

**Replay or compare?** `replay` answers "does this grader get the reviewed cases right?"
and is the gate. `compare` answers "what changed between two graders?" and is a report on
top of two replays. A `stable_defect` exits 0 in `compare`, because nothing got worse; it
is `replay`'s job to fail on it, or `compare --require-head-pass`.

**When two results can be set side by side.** A pair is `incompatible`, and says why,
when something other than the grader differs. A difference is blamed on the grader only
when nothing else differs.

| Differs between the two records | Default | Under `--ci` |
|---|---|---|
| Harbor command, its arguments, or its version | incompatible, every pair | the same |
| Verdict rules (a record written by 0.1.0 against one by 0.2.0) | incompatible, every pair | the same |
| `--require-test-evidence`, `--require-complete-reports` | incompatible, every pair | the same |
| The task's instruction, environment, image name or run settings | incompatible, that task's pairs | the same |
| The case's content digest | incompatible, that pair | the same |
| The reference solution | incompatible, the reference's own row | incompatible, every pair of the task |
| `--repeat`, `--confirm`, `--enforce-all` | noted | incompatible, every pair |
| Machine architecture, operating system | noted | incompatible, every pair |
| Gradelock's version string, timestamps, folder paths | not compared | not compared |
| A field one record does not hold | read as "not recorded", never as different | the same |

A case whose task is not there at base, because the change adds the task, is
`incompatible`: the comparison has nothing to set it against.

**Exit code.** 1 on a `regression` that the head run itself failed on (status `FAIL`): a
case with a current review, a reference solution, or any case under `--enforce-all`. A
regression on a draft nobody has reviewed, or on a case an open known defect excuses, is
listed as a regression and exits 2: its claim was never confirmed, so it is not a
confirmed wrong verdict. Otherwise 2 when anything is unsettled (`newly_inconclusive`,
`still_inconclusive`, `wrong_at_head`, `flaky`, `incompatible`, `removed`,
`added_failing`, `newly_unenforced`) or when no case is in both records and comparable.
Two empty records, and two records that share only a task's reference solution, compared
nothing and exit 2. Otherwise 0.

| Flag | Adds |
|---|---|
| `--require-comparable-cases` | exit 2 unless an enforced case is in both records and comparable, and when any case is incompatible, removed or no longer enforced; each is listed under "requirements not met" |
| `--require-head-pass` | exit 1 if the head run failed on any case, whether or not the base run did |
| `--ci` | both of the above, and the stricter column of the table |

Both records are checked before anything is compared: the schema, the type of every
field that is read, duplicate case ids, ids no case could have, a status that does not go
with its outcome, a count of runs that does not match the runs listed, and an exit code
that contradicts the results. A record that fails is refused with exit code 2.

The terminal report, the Markdown summary and `comparison.json` print the same summary
from the same numbers: `comparable`, `enforced_comparable`, `regressions`,
`unenforced_regressions`, `existing_defects`, `added_failing`, `fixed`, `stable_correct`,
`previously_inconclusive`, `added`, `removed`, `newly_unenforced`, `incompatible`,
`inconclusive`, `policy_violations`. Changes a reader must not miss (regressions, cases
added failing, removed or no longer enforced, incompatible pairs) are listed first under
"needs attention".

`comparison.json` holds `schema_version`, `exit_code`, `policy`, `summary`, `notes`,
`policy_violations`, `head_failures` and one `{case_id, base, head, change, note,
enforced, head_status, head_enforced}` per case.

## The results file

`results.json`, `schema_version` 3. This version also reads schema 2, which 0.1.0 wrote;
see [docs/MIGRATION.md](MIGRATION.md). What cannot be found out is `null`, never guessed. A
task set that sits untracked inside some other repository has no commit of its own, so
its commit is `null`.

| Field | Holds |
|---|---|
| `started_at`, `finished_at`, `duration_sec` | UTC times |
| `gradelock` | `version`, `verdict_engine` (2 in this version; a record without it is engine 1), `git_revision`, `git_dirty` (the last two only when run from its own checkout) |
| `harbor` | `command`, `version` (read from the `harbor==X` pin, else null), `args` |
| `host` | `python`, `system`, `release`, `machine` |
| `taskset` | `path`, `ref`, `commit`, `dirty` |
| `tasks.<task>` | SHA-256 of `instruction.md`, `environment/`, `tests/`, `solution/` and `task.toml`; `settings_sha256` (`task.toml` without its `[verifier]` and `[metadata]` tables); `context` (the run settings by name) and `context_sha256`; `docker_image`; `docker_image_pinned`; `docker_image_digest` (always null: Harbor removes the image when a trial ends) |
| `execution` | `only`, `confirm`, `repeat`, `max_runs`, `runs_made`, `recorded_runs` (how many of those were recordings played back), `require_test_evidence`, `require_complete_reports`, `require_target_evidence`, `require_context`, `enforce_all`, `max_memory_mb` |
| `policy`, `policy_problems` | the requirements asked for, and those not met |
| `coverage` | the counts in the coverage line |
| `exit_code` | |
| `results[]` | `case_id`, `claim`, `expected`, `outcome`, `status`, `reason`, `known_defect`, `review_status`, `enforced`, `review`, `target_evidence`, `context`, `context_changes`, `distribution`, `runs[]` |
| `results[].review` | `state` (`current`, `changed`, `legacy`, `unreviewed`, `retired`, or `control` for a reference solution), `status`, `reviewed_by`, `reviewed_at`, `notes`, `reviewed_sha256`, `content_sha256`, `schema_version` |
| `results[].runs[]` | `verdict`, `reason`, `evidence`, and `observation`: `reward`, `error`, `error_kind`, `tests`, `solution_exit_code`, `seconds`, `trial_dir`, `start_attempts`, `started_at`, `recorded` |

Harbor's own folder for each trial is kept beside the file, under `harbor/`.

Harbor is started in an empty temporary folder, not in the folder `gradelock` was run in.
Harbor loads a `.env.local` from the folder it is started in, and in a CI job that folder
is a pull request's checkout, where the file could point Docker at the pull request's own
configuration. So nothing in `--harbor` or `--harbor-args` may depend on the folder you
are in: give whole paths, and not a command such as `uv run harbor` or a relative
`PYTHONPATH` that finds Harbor from where it stands.

Not recorded, because it cannot be read reliably after the fact: the digest of the image
a trial ran in, and the versions of anything a grader installed from the network while it
ran. Two runs of the same record can differ for those reasons.

Arguments that look like secrets are replaced with `<redacted>` before anything is
written: the value in `NAME=value`, `--flag=value` or `--flag=NAME=value` when the name
contains `token`, `secret`, `password`, `credential`, `auth`, `api_key` or `private_key`;
the argument after a flag with such a name; and the login part of a URL. A secret under an innocent name is not caught. Do not
put one on the command line.

## Sharing results

`results.json` names folders on your machine and reviewers, and quotes the benchmark's
test names and Harbor's output. `gradelock export results.json` prints a copy without
them:

- kept: versions, digests, settings, coverage, and for every case its claim, outcome,
  status, review state and dates, what its runs are evidence of, whether its run settings
  changed, distribution, and each run's verdict, evidence, reward, timing and whether it
  was a recording played back;
- dropped: the folders of every absolute path, reviewers' names and notes, reasons,
  error texts and trial folders (a relative path on the Harbor command line is kept as
  written);
- test names become counts per status, and a status that is not one of `passed`,
  `failed`, `skipped`, `pending` is counted as `other`;
- of a task, only digests and the image name are kept, with any login in the name
  replaced by `<redacted>`. Its run settings by name and value are dropped, and so is
  what changed in them.

The export is a whitelist: a field added to the record later is not exported until
someone adds it to the list. It still contains case ids, task names and known-defect
links, so read it before publishing if those are private.

## What replaying a task runs

A task is code. Its Dockerfile, its solution and its grader all run when it is replayed,
and Gradelock adds no sandbox of its own to Harbor's.

- **Replay a stranger's pull request on a throwaway CI runner, not on your own machine.**
  Use `pull_request`, never `pull_request_target`; a read-only token; no secrets.
- A task can ask for more than a container. Harbor adds a task's own
  `environment/docker-compose.yaml` to the one it runs, which can mount folders of the
  host, and fills `${NAME}` in `task.toml` from the host's environment (read in Harbor
  0.31.0's source; not measured here). Gradelock prints a warning for such a task and
  still runs it.
- Links are not followed. A case folder may hold none. A task whose folder, solution,
  tests, environment, instruction or `task.toml` is itself a link is not copied, and gets
  no verdict. Links deeper inside a task are copied as links.
- A pull request can edit the workflow that checks it, and the baseline file. Protect
  `.github/` and the cases folder with required reviews (a CODEOWNERS entry and branch
  protection), and read the baseline from the base branch.
- A pull request that changes a task runs its own Dockerfile, solution and grader in the
  job that judges it, and `task.toml` and the reference solution are in no review's
  digest. The verdicts on such a pull request are evidence for the person reviewing it.
  They are not proof against an author who sets out to cheat the check. The throwaway
  runner protects your machine; only review of the diff protects the result.
- A test that fails because the network or the runner let it down is a failed test as
  far as Gradelock can see. Repeat runs follow at once on the same machine, so an outage
  that fails a test can confirm itself and end in exit code 1.
- A case claimed invalid is satisfied by any rejection. If its script stops working for
  a reason of its own, it goes on passing and no longer guards what it was written for.
  The failed test is named in the output, so a reader can tell.
- Text from a case file or from inside a container is printed on one line with
  unprintable characters shown as `?`, and is escaped in the Markdown summary.
- A Harbor job folder that already exists is never read as this run's result.
- `uvx --from harbor==0.31.0` pins Harbor and not the packages Harbor depends on.
