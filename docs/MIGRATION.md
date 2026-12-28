# Moving between versions

What happens to files written by an older Gradelock, and the few commands to run once.
Nothing here is automatic, and nothing rewrites a file you did not ask it to.

- [From 0.3.0 to the next release](#from-030-to-the-next-release)
- [From 0.2.0 to 0.3.0](#from-020-to-030)
- [From 0.1.0 to 0.2.0](#from-010-to-020)

## From 0.3.0 to the next release

Case files, the lock file and the results file keep their formats, and reviews stay valid. The verdict rules changed, so `verdict_engine` is 4: `compare` will not set a record of engine 3 beside one of engine 4 as if only the grader differed, and `cases resolve` asks for a new replay. The benchmark records in this repository were made just before the number was raised and still say 3. Two verdicts can change on the same trials, both from exit 0 to exit 2, and only for an `[expectation]` that names a test with parameter sets:

- an id under the name listed with two statuses is now `inconsistent_evidence`;
- `required_pass` and `required_run` now need every parameter set the reference solution ran.

The example task `schema-migrate` has new graders and three more cases, so a results file made on the old graders cannot be compared case for case with a new one for that task.

## From 0.2.0 to 0.3.0

Case files and the lock file are unchanged: the case schema is still 2, the lock schema
still 1, and a review made under 0.2.0 is still current. What changed is what a run must
show before its verdict is believed, so a check that passed can now exit 2.

| File | Written by 0.2.0 | Under 0.3.0 |
|---|---|---|
| `case.toml`, `gradelock.lock.json` | still load | nothing to do |
| `results.json`, schema 3 | read by `compare` and `export` | cannot resolve a known defect; `incompatible` in a comparison with a 0.3.0 record |
| `results.json`, schema 2 (0.1.0) | read by `compare` and `export` | as before, and refused by `compare --ci`: its runs do not say whether they were trials |
| `results.partial.json` | not written | written by an interrupted run; refused by every command that reads a record |

### Results files

`schema_version` is 4, and the verdict engine is 3.

| New | Where | A schema 3 file |
|---|---|---|
| `fresh_runs`, `recordings`, `max_seconds`, `trial_timeout_sec` | `execution` | has none: "not recorded" |
| `independent`, `confirmed` | `results[]` | has none: "not recorded", never 0 and never false |
| `fresh` | `results[].distribution` | has none |
| `partial`, `interrupted` | top level, only in `results.partial.json` | never has them |

- Nothing is rewritten. A schema 2 or 3 record is read as it is, and what it lacks is
  reported as not recorded. There is no command that converts one, because nothing could
  fill in what the older run did not write down.
- `gradelock compare` pairs a record only with one judged by the same rules: a 0.2.0
  record with a 0.2.0 record, never with a 0.3.0 one (the same trial can be read
  differently: full marks without a test report were a verdict in 0.2.0). To compare
  across the upgrade, replay the base again with 0.3.0.
- A schema 4 record is checked more closely than older ones: every run must say whether
  it was a trial, the counts of fresh and recorded runs must match the runs listed, and
  a result cannot claim more confirming trials than it lists. Older records are held to
  what their own version wrote.
- `gradelock cases resolve --results` refuses a 0.2.0 record, as 0.2.0 refused a 0.1.0
  one. Replay the case with 0.3.0.

### Behaviour that changed

The full list is in [CHANGELOG.md](../CHANGELOG.md). The ones most likely to change the
exit code of a check you already run:

1. **A grader that writes no test report gives no verdict** (exit 2) where full marks
   from it were an acceptance. If the grader can only ever write a reward, pass
   `--allow-reward-only`: the run then says so in its report and its record.
   `--require-test-evidence` is still accepted and now changes nothing. It is refused
   together with `--allow-reward-only`.
2. **A test the reference solution's report lists and this run's report lacks is a gap.**
   The verdict is `partial` where it was `verified`, and no verdict under
   `--require-complete-reports`. A grader that stops at its first failure is the usual
   cause.
3. **A recording played back is never a verdict.** This only concerns `gradelock demo`
   and anyone who pointed `--harbor` at the demo's stand-in: such a run exits 2 unless it
   is told `--simulation`, and a comparison of such records needs `--simulation` too.
4. **The deadline on a Harbor run can be set** (`--trial-timeout`, one hour as before),
   and a trial that passes it is now stopped with its containers, where only the first
   process was killed. It is an infrastructure failure, as it was.
5. **An interrupted run writes `results.partial.json`** where it wrote nothing. Do not
   upload it as a result; nothing in Gradelock will read it as one.
6. `kill`, a hang-up and a cancelled CI job now stop Harbor as Ctrl-C does, and exit 2.

## From 0.1.0 to 0.2.0

### In short

| File | Written by 0.1.0 | Under 0.2.0 |
|---|---|---|
| `case.toml`, schema 2, reviewed | still loads, **review still current** | optional: name tests, record run settings |
| `case.toml`, schema 1 | still loads; a schema 1 review was never trusted | review it again, as before |
| `gradelock.lock.json` | still works as a `--baseline` | **fails `cases lock --check`**: write it again once |
| `results.json`, schema 2 | read by `compare` and `export` | cannot resolve a known defect; cannot be compared with a 0.2.0 record |
| `results.json`, schema 1 (before 0.1.0) | not read by 0.1.0 either | not read; replay again |
| `comparison.json` | not read back by any command | new keys; see below |

### Case files

The case schema number is still 2. No field was removed or renamed, and a case that does
not use the new tables signs exactly the digest it signed in 0.1.0. A test pins that
digest to a literal, so a change to it cannot slip in.

Three tables are new, all optional:

- `[expectation]`: the tests that must show the verdict. **Adding one voids the review**,
  because it changes the claim: add it, then run `gradelock cases review` again.
- `[context]`: the task's run settings when last recorded. Not signed. Record it for
  every case at once, without touching a review, with the first command below. Until
  you do, each case reports `unrecorded`, and `--require-context` exits 2.
- `[resolution]` gained `kind`, `known_defect`, `content_sha256` and, for a resolution
  made on a results file, what that file was. A `[resolution]` written by 0.1.0 holds
  none of them and still counts: its kind is left empty, never guessed.

The top-level `known_defect = "url"` form and the `[known_defect]` table both still load.

```bash
gradelock cases revalidate CASES --taskset TASKSET --by "Your Name"   # record run settings; reviews untouched
gradelock cases lock CASES                                            # write the lock file again, once
gradelock cases lock CASES --check                                    # exits 0 again
```

### The lock file

`gradelock cases lock` now writes two more keys for every case: `context_sha256` (null
for a case that records no run settings) and `excused_until` (the last day a known defect
excuses the case; null when none does).

- As a baseline, a 0.1.0 lock still works. What it does not hold is read as not
  recorded, never as changed, so the base branch's old lock does not fail a pull request.
- `cases lock --check` compares whole entries, so it fails on a 0.1.0 lock. That is on
  purpose: a lock that leaves out what this version watches would let the next change
  alter it unseen. Run `gradelock cases lock CASES` once and commit the result. In the
  example workflow that pull request passes without an approval label, because adding a
  field removes no case and weakens none. The exception is a lock that lists a case
  as excused by a known defect: 0.1.0 did not record the excuse's last day, so the old
  lock cannot show it was left alone, and that one pull request needs the label.

### Results files under 0.2.0

`schema_version` is 3. What is new, and how a reader that only knows schema 2 fares:

| New | Where | A schema 2 file |
|---|---|---|
| `verdict_engine` | `gradelock` | has none, and is read as engine 1 |
| `context`, `context_sha256`, `docker_image_pinned` | `tasks.<task>` | has none: "not recorded" |
| `recorded_runs`, `require_complete_reports`, `require_target_evidence`, `require_context` | `execution` | has none: "not recorded" |
| `target_evidence`, `context`, `context_changes` | `results[]` | has none |
| `recorded` | `results[].runs[].observation`, and counted in `distribution` | has none |

- `gradelock export` reads schema 2 and 3.
- `gradelock compare` reads schema 2 and 3, and refuses to pair a record from 0.1.0's
  verdict rules with one from 0.2.0's: the same trial can be read differently (a
  malformed test report was partly believed in 0.1.0). Two 0.1.0 records can still be
  compared with each other.
- `gradelock cases resolve --results` refuses a 0.1.0 record. Replay the case with 0.2.0
  and use that record, or use `--manual --reason`.
- Records are checked before use. A file that contradicts itself (a status that does not
  go with its outcome, a count of runs that does not match the runs listed, an exit code
  that does not match its results) is refused with exit code 2. The six schema 2 records
  made here with 0.1.0 all pass that check.
- Schema 1 files, written before 0.1.0 was released, were not read by 0.1.0 and are not
  read now. They are left where they are.

### Behaviour that changed in 0.2.0

The full list is in [CHANGELOG.md](../CHANGELOG.md). The ones most likely to change the
exit code of a check you already run:

1. A grader whose test report has a malformed entry now gives no verdict (exit 2) where
   it gave one.
2. `gradelock compare` exits 2 where it exited 0 when it compared nothing, when a case
   was added failing, and when the two runs used different Harbor versions.
3. `gradelock cases lock --check` exits 2 on a lock written by 0.1.0.
4. `gradelock cases resolve` needs `--results` or `--manual --reason`.
5. A script that read `comparison.json` as a list of changes: the changes are under
   `changes`, as in 0.1.0, beside the new keys.
6. Harbor is started in an empty temporary folder. Whatever in `--harbor` or
   `--harbor-args` depended on the folder you were in must stop doing so: a relative
   path becomes a whole one, and `uv run harbor` or a relative `PYTHONPATH` no longer
   finds Harbor.
