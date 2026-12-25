# Moving from 0.1.0 to 0.2.0

What happens to files written by Gradelock 0.1.0, and the few commands to run once.
Nothing here is automatic, and nothing rewrites a file you did not ask it to.

## In short

| File | Written by 0.1.0 | Under 0.2.0 |
|---|---|---|
| `case.toml`, schema 2, reviewed | still loads, **review still current** | optional: name tests, record run settings |
| `case.toml`, schema 1 | still loads; a schema 1 review was never trusted | review it again, as before |
| `gradelock.lock.json` | still works as a `--baseline` | **fails `cases lock --check`**: write it again once |
| `results.json`, schema 2 | read by `compare` and `export` | cannot resolve a known defect; cannot be compared with a 0.2.0 record |
| `results.json`, schema 1 (before 0.1.0) | not read by 0.1.0 either | not read; replay again |
| `comparison.json` | not read back by any command | new keys; see below |

## Case files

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

## The lock file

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

## Results files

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

## Behaviour that changed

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
