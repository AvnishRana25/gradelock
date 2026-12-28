# Reference

How Gradelock decides things, and the formats it reads and writes. The [README](../README.md)
is the place to start; this is for looking things up. Comparing two graders is in
[RECORDS.md](RECORDS.md#comparing-two-graders).

- [Case files](#case-files)
- [What a review covers](#what-a-review-covers)
- [Naming the tests that must show a verdict](#naming-the-tests-that-must-show-a-verdict)
- [Run settings: the execution context](#run-settings-the-execution-context)
- [Verdicts, evidence, outcomes and statuses](#verdicts-evidence-outcomes-and-statuses)
- [Exit codes](#exit-codes)
- [Repeat runs and flaky graders](#repeat-runs-and-flaky-graders)
- [Time limits and stopping](#time-limits-and-stopping)
- [Known defects](#known-defects)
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
settings it records. `cases review --synthetic` signs a case with no reviewer. A
benchmark's own cases should not use it: add `--require-reviewed` to the check and a
synthetic case fails it.

`cases list` reads the case files only. Whether a task has changed since a case was
reviewed is checked by `replay`, which has the task set in front of it.

| `review.status` | Meaning | Run? | Enforced? |
|---|---|---|---|
| `proposed` | A draft. Nobody has confirmed the claim. | yes | no: a wrong verdict is reported as `suspect` |
| `reviewed` | A named person judged the claim against the instruction. | yes | yes, while the review is current |
| `synthetic` | The task and the solution were written together, so the claim holds by construction. Used for the bundled example tasks. | yes | yes; never counted as reviewed by a person |
| `retired` | Kept on file, no longer used. | no | no |

A folder under `<cases>/<task>/` with no `case.toml` is an error, never skipped. Folder
names may hold letters, digits, dots, dashes and underscores. A case may not be called
`reference`, may not contain links, and its folder and its task's folder may not be
links themselves.

## What a review covers

`gradelock cases review` signs one digest, `review.content_sha256`. It is the SHA-256 of
this JSON, with keys sorted and no spaces:

```json
{"format": 1, "task": "…", "case": "…", "validity": "…", "requirement": "…", "justification": "…",
 "instruction_sha256": "…", "environment_sha256": "…", "files_sha256": "…"}
```

A case with an `[expectation]` table signs one more key, `"expectation"`, holding the
table with its lists sorted. A case without one signs exactly the JSON above.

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

The fields in the last row are therefore not protected by the digest. The
[baseline](CI.md#requirements-for-ci) covers what they decide: a case's status, whether
it is enforced, and whether it carries an open known defect. It does not hold the
reviewer's name, the date, the notes or the defect's link, so a change to one of those
alone goes unnoticed.

Not covered: file modes and line endings (keep case files as LF: `* text=auto eol=lf` in
`.gitattributes`), and the task's `task.toml`, which names the image Harbor pulls when
`--build` is not given, and the memory and time a solution gets. A review stays current
when those change: see [Run settings](#run-settings-the-execution-context).

`cases review` and `cases resolve` change only the lines they manage. Comments, and keys
Gradelock does not know, stay where they are. If the `[review]` table cannot be edited
safely (a value over several lines, say) the command refuses and leaves the file as it
was. The digest shows that a case changed since its review. It does not prove who wrote
`reviewed_by`: anyone who can edit the file can write a name. That is what code review of
the cases folder is for.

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
also stands for the parameter sets reported under it (`test_x[1]`, `test_x[2]`), and what is
asked of the name is asked of all of them:

- one failed set shows the test failing;
- `required_pass` and `required_run` need every set the reference solution's report lists to
  be there and to have run;
- an id under the name listed with two statuses is `inconsistent_evidence`. Two different
  sets that ended differently contradict nothing.

A name that ends in `]` is one parameter set and stands for nothing else. The ids of
parameter sets have to be the same from run to run, or a set the reference solution ran
reads as missing. Tests of the same name in two report files are two tests: the second
file's are listed under its name, `second-ctrf: …`, and a contradiction between files is
not looked for.

A case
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
`false_accept` whatever the tests say. A case that names no test is never made
`inconclusive` by this table: accepted on a bare reward under `--allow-reward-only`, it
is `incomplete_evidence` and its verdict stands. `--require-target-evidence` exits 2
unless every enforced case is `requirement_verified`, so a case that names no test does
not meet it.

A case breaks, with exit code 2 and a message naming the test, when someone renames a
test it names or folds it into another, though no verdict changed: a person updates the
name and reviews the case again. The names must come from the grader as it should be,
which for a grader that is still wrong may not exist yet.

A report lists what the grader's test runner reported. It cannot show that a test's body
ran: a runner told to set up only reports every test as passed (measured with two
versions of the pytest plugin these graders use), so "passed" here always means
"reported as passed".

## Run settings: the execution context

Four things could change under a case, and each is handled in its own way.

| What | Where it is kept | When it changes |
|---|---|---|
| What was reviewed: the claim, the solution, the instruction, the environment, the named tests | the signed digest | the review is void until a person reviews again |
| How a trial is run: `task.toml` outside `[verifier]`, `[metadata]` and `[task]` (image, CPUs, memory, time limits, network, environment variable names) | the case's `[context]` table, not signed | the review stands; the run reports the change, and `--require-context` exits 2 until someone records the new settings with `cases revalidate` |
| Where it was run: machine architecture, operating system, Harbor version | each results file | [`compare`](RECORDS.md#comparing-two-graders) never pairs two runs made with different Harbor versions. Another architecture or operating system it notes, and under `--ci` or `--require-comparable-cases` refuses to pair |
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

Each result carries `context`: `same`, `changed`, `unrecorded` (the case holds no
`[context]`, as every case written before 0.2.0) or `unknown`, which `--require-context`
fails: the task's `task.toml` cannot be read, or two settings still get the same name
(`["extra.table"] key` beside `[extra_table] key`), where one would hide the other. A
change is listed setting by setting under "execution context" in the report. `cases new`
and `cases review --taskset` record the context; `cases revalidate CASES --taskset
TASKSET --by NAME` records it for every case, names who did, and never touches a review.

Because `[context]` is not signed, the change that raises a limit could rewrite the
record of it in the same pull request. The [baseline](CI.md#requirements-for-ci) is what
notices: it holds a digest of each case's recorded settings. Without a baseline that the
change cannot edit, `--require-context` only shows that the case file and the task agree
with each other.

What this cannot see: the image itself. A task that names its image by tag
(`name:20251031`) can have another image pushed under the same tag, and nothing changes
in any file. The results record `docker_image_pinned` (true when the name holds an
`@sha256:` digest) and print a note when a run pulled an image named by tag. The digest
of the image a trial ran is [not recorded](RECORDS.md#the-results-file). In
Terminal-Bench 2.1 at the pinned commit all 89 tasks name their image by tag.

## Verdicts, evidence, outcomes and statuses

Four separate things, in the order they are worked out.

**1. A verdict for each Harbor trial**: `accept`, `reject` or `undetermined`, with an
evidence class saying how good the grounds are.

| The trial shows | Verdict | Evidence |
|---|---|---|
| Reward 1, and every test the reference solution reported ended the same way | accept | `verified` |
| The same, or a rejection as below, but the report has a gap (see below) | as it would be | `partial` |
| The same, with `--require-complete-reports` | undetermined | `partial` |
| Reward 1, and neither this run nor the reference's wrote a test report | undetermined | `reward_only` |
| The same, with `--allow-reward-only` (and without `--require-complete-reports`) | accept | `reward_only` |
| Reward 1, but a test failed, none passed, or tests the reference reported are missing or differ | undetermined | `inconsistent` |
| Reward 0, and a test the reference passed ran and failed | reject | `verified` |
| Reward 0, and no test report | undetermined | `reward_only` |
| Reward 0, and no failure in any test the reference passed | undetermined | `inconsistent` |
| Reward 0, and every test listed as failed is also listed with another status | undetermined | `inconsistent` |
| A recording played back, not a trial run now (see [Recordings](#recordings-and-simulation)) | undetermined | `recording_refused` |
| A reward strictly between 0 and 1 | undetermined | `unsupported_reward` |
| The solution script itself exited with an error | undetermined | `solution_failed` |
| The trial finished and left no usable reward | undetermined | `missing` |
| The test report is there and cannot be read or trusted | undetermined | `inconsistent` |
| Harbor did not start, did not finish, or marked the trial as failed | undetermined | `infrastructure_failure` |

So a grader that writes no test report gives no verdict unless `--allow-reward-only` is
passed, and then it can show an acceptance and never a rejection: a bare 0 is also what
a grader that failed to start leaves behind.

**A report with a gap.** Four things are a gap:

| The report | Why it is a gap |
|---|---|
| lists a test as `skipped`, `pending` or `other` | the test did not run |
| lists an id more than once | which entry is the test's is not known |
| lacks a test the reference solution's report lists | a grader that stops at its first failure, or one that lost a test |
| lists a test the reference solution's report lacks | tests made from the solution's own output, or a second report only this run wrote |

The reference solution's own report has no other report to be set against, only the
grader's files. So for it a fifth thing is a gap: a test function in a Python file its
report names that the report never lists. The file is read by pytest's default rules:
`test*` functions that are not fixtures, at the top of the file and in its test classes
(`Test*` with no `__init__`, or a subclass of a `TestCase`), and nothing switched off
with `__test__ = False`. A test left out of that report counts for no more than one it
calls skipped. A report names a grader's file as pytest does from the grader's folder,
from the folder above it or from one beside it (`test_x.py`, `tests/test_x.py`,
`../tests/test_x.py`); a file of the same name anywhere else is not the grader's.

The limits of this reading:

- A grader that collects by rules of its own, or leaves tests out with `-k`, has a gap.
- A file the report never names is not read, nor is one that cannot be parsed.
- What a class inherits is not followed. A test case whose `TestCase` is a base of its
  base is not seen, nor are tests a class gets from a mixin; a `Test*` class that
  inherits an `__init__` is read as one pytest collects.
- A test function is known by its name: one that ran in one class of a file stands for
  one of the same name in another.
- A test missing from both the reference solution's report and a case's lowers the
  evidence of the reference solution only.

A test listed both as failed and as something else never counts as a failure a rejection
can rest on. A grader that stops at its first failure still gives a rejection, as
`partial`: the failed test is there. Do not combine such a grader with
`--require-complete-reports`, and run the gate for it with `--allow-incomplete-reports`
([CI.md](CI.md#the-pull-request-gate)). Parameterised ids (`test_x[case-1]`) are compared whole,
and a case's `[expectation]` may name the test without its parameters.

A test report is read strictly. An entry without a name, with a name longer than 2,000
characters, with a status that is not one of `passed`, `failed`, `skipped`, `pending`,
`other`, or of the wrong type makes the whole report unusable (`inconsistent`). A test id
is compared whole; only what is printed is shortened, with a digest of the whole id on
the end. An id listed more than once keeps its worst status.

### The evidence policy

One policy holds for a whole run. It is printed with the report (`evidence policy: ...`)
and written into the record (`execution.require_test_evidence`, `require_complete_reports`,
`recordings`). Two records that differ in either of the first two are `incompatible` in a
[comparison](RECORDS.md#comparing-two-graders). The third is not compared: a record in
which a recording was given a verdict is refused there unless `--simulation` is passed
(see [Recordings](#recordings-and-simulation)).

| Question | `replay`, with or without `--ci` | To change it |
|---|---|---|
| Do full marks need a test report? | yes | `--allow-reward-only`, for a grader that only ever writes a reward |
| Is a report with a gap believed? | yes, as `partial` | `--require-complete-reports` |
| Is a recording played back a verdict? | never | `--simulation`, for demonstrations |

`--require-test-evidence` is accepted and changes nothing: what it asked for has been
the default since 0.3.0. It is refused together with `--allow-reward-only`. The
recommended command for a job that gates a merge is
`replay --ci --require-complete-reports`, without `--allow-reward-only`.

### Recordings and simulation

Only a trial run now is an observation. A trial that a stand-in for Harbor played back
from a recording (`gradelock demo` without Docker) is marked `recorded`, gets no verdict
(`recording_refused`), and the run exits 2 with "fresh trials are required" among the
requirements not met.

The mark is the stand-in's own word. A command given as `--harbor` that writes results
without it is taken to be Harbor, and its verdicts count as trials run now: Gradelock
cannot tell the two apart. Whoever chooses that command is trusted.

`--simulation` is the one way to give a recording a status, and exists for demonstrations
and for testing Gradelock itself. The report then begins with a `SIMULATION` line, and:

- a result's `independent` counts only trials run now, so a verdict that rests on
  recordings is never `confirmed`, however often a recording was played;
- `compare` refuses a record in which a recording was given a verdict, unless it is
  itself told `--simulation`; its output and `comparison.json` (`"simulation": true`)
  then say so;
- `cases resolve` never closes a [known defect](#known-defects) on such a record.

Whether a record holds recordings is read from its runs, never from one count in its
header.

Every report states what the verdicts rest on:

```text
trials: 12 fresh, 0 recordings played back, 0 infrastructure failures; 5 verdicts confirmed by trials run now, 0 findings not confirmed
```

`fresh` and `recordings played back` count runs. `infrastructure failures` counts trials
run now in which the harness or the trial failed. A verdict is `confirmed` when as many
trials run now agree with it as it needed: one if it was anticipated, two if not, and N
under `--repeat N` when that is more. A `finding not confirmed` is a verdict against a
claim (or a rejection of a reference solution) that was seen and not confirmed.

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
| `skipped` | `--max-runs` or `--max-seconds` was used up first, or the run was interrupted; not run |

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
be judged still leaves the run undetermined. For `gate`, see
[the pull request gate](CI.md#the-pull-request-gate).

A results file is announced only after it is written, and is written whole or not at
all (to a temporary file beside it, then renamed). When nothing could be replayed (no
case matched, or every matching case is retired) the command exits 2 and writes no file.

A run that is interrupted (Ctrl-C, `kill`, a hang-up, a cancelled CI job) stops Harbor,
exits 2, and writes what it had judged to `results.partial.json`, marked `"partial":
true`. Nothing reads that file as a result: `compare`, `cases resolve` and `export`
refuse it. See [Time limits and stopping](#time-limits-and-stopping).

## Repeat runs and flaky graders

- `--confirm K` (default 2): when a trial's verdict is not the one anticipated, run K
  more. A surprise is never believed on one run.
- `--repeat N` (default 1): run every solution N times whatever happens.

A case gets a verdict when at least `max(N, 2 for a surprise, else 1)` trials gave the
same verdict and none gave the opposite one. Trials that gave no verdict are not votes.
If two trials gave opposite verdicts the case is `flaky`, however many agreed.

Each result carries a distribution: runs, accepted, rejected, undetermined, how many of
the undetermined were infrastructure failures, and how many runs were fresh and how many
recordings. These are counts. Gradelock does not turn them into a probability or a
confidence level; five runs cannot support one.

## Time limits and stopping

| Option | Default | What it bounds |
|---|---|---|
| `--trial-timeout SECONDS` | 3600 | one Harbor run, from its start |
| `--max-seconds SECONDS` | none | the whole replay: no trial is started once it has gone by, and the trial running then gets only what is left |
| `--max-runs N` | none | how many Harbor runs are started |

A run that `--max-runs` or `--max-seconds` cut short exits 2.

Harbor runs in a process group of its own. When a trial passes its deadline, the whole
group is sent an interrupt, which Harbor answers by cancelling the trial and taking its
containers down. If it has not ended within a minute the group is killed. Either way the
run is `infrastructure_failure`, never a verdict, and its reason says which happened.

Containers a stopped trial left behind are then removed, and only those: Gradelock reads
the names of the trial folders in the job folder this run itself made, and takes down
the Docker Compose projects Harbor names after them (`<trial>__env`). It never lists,
stops or removes any other container, image, network or volume. If Docker cannot be
asked, the reason says how to look by hand.

Harbor's output is written to a file and only its last 20,000 bytes are read, so a
grader that prints without end cannot fill memory. When Harbor cannot start a trial at
all, the run is tried three times, 30 seconds apart; once that has failed for one run,
later runs in the same replay are tried once each. A trial that started and failed is
never tried again: a retry would hide a failure, not explain one.

Measured on real Harbor 0.31.0 (27 Dec 2026, macOS, Docker Desktop): see
[docs/BENCHMARK.md](BENCHMARK.md).

## Known defects

A case whose grader is known to get it wrong can say so, so that the check stays green
while the report is open: `known_defect = "<link>"`, as in [Case files](#case-files), or
a table with a day after which it stops excusing anything:

```toml
[known_defect]
url = "https://github.com/example/benchmark/issues/1"
expires = "2027-03-31"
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
| come from the current verdict rules (a record written by 0.1.0 or 0.2.0 is refused) | an older reading of the same trial could differ |
| carry the content digest the case has now, with a review that was current | a case changed and reviewed again since is another case |
| record the grader it ran (a digest of `tests/`), and the instruction and environment the case records | evidence about another task is not evidence |
| hold at least two runs made afresh, and every run it lists has evidence `verified` | one run is not confirmation, and a recording played twice is one run |
| show `requirement_verified`, when the case names tests | the fix must be for the reason the case is about |
| not be from run settings known to differ from the ones the case records | a pass under other limits may not hold |

The `[resolution]` table then holds `resolved_by`, `resolved_at`, `kind` (`evidence` or
`manual`), `known_defect`, `content_sha256`, and for evidence the SHA-256 of the results
file, the digest of the grader, the context digest, what the runs were evidence of
(`target_evidence`), the verdict rules and, when the task set was a clean commit, its
`revision`. For `manual` it holds the `reason`. A resolution is never overwritten, and it
leaves the review as it was. Under `--ci`, a `fixed` case that has not been resolved is
an [unmet requirement](CI.md#requirements-for-ci).

A results file is not signed. These checks show that a record is about the case as it
is now. They do not show that the record is genuine: whoever runs `cases resolve` vouches
for the file they hand it, and their name goes in the table. A resolution cannot make a
case pass; it only ends the excuse, so a forged one makes the check stricter, not weaker.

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
- Links are not followed. A task whose folder, solution, tests, environment, instruction
  or `task.toml` is itself a link is not copied, and gets no verdict. Links deeper inside
  a task are copied as links.
- A pull request can edit the workflow that checks it, and the baseline file. Protect
  `.github/` and the cases folder with required reviews (a CODEOWNERS entry and branch
  protection), and take the baseline [from the base branch](CI.md#requirements-for-ci).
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
