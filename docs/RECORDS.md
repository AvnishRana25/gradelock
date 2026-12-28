# The files a run writes, and comparing two of them

`results.json`, what is in it, how `gradelock compare` sets two of them side by side,
and how to share one without the names it holds. The verdict rules are in
[REFERENCE.md](REFERENCE.md); moving between versions is in [MIGRATION.md](MIGRATION.md).

## The results file

`results.json`, `schema_version` 4. This version also reads schema 2, which 0.1.0 wrote,
and schema 3, which 0.2.0 wrote; see [docs/MIGRATION.md](MIGRATION.md). A field an older
record lacks is "not recorded", never zero and never false. A record made under older
verdict rules can be read and exported, and is `incompatible` in a
[comparison](#comparing-two-graders) with one made under these. What cannot
be found out is `null`, never guessed: a task set that sits untracked inside some other
repository has no commit of its own, so its commit is `null`.

| Field | Holds |
|---|---|
| `started_at`, `finished_at`, `duration_sec` | UTC times |
| `partial`, `interrupted` | only in `results.partial.json`: the run was cut short, and why |
| `gradelock` | `version`, `verdict_engine` (4 in this version; a record without it is engine 1), `git_revision`, `git_dirty` (the last two only when run from its own checkout) |
| `harbor` | `command`, `version` (read from the `harbor==X` pin, else null), `args` |
| `host` | `python`, `system`, `release`, `machine` |
| `taskset` | `path`, `ref`, `commit`, `dirty` |
| `tasks.<task>` | SHA-256 of `instruction.md`, `environment/`, `tests/`, `solution/` and `task.toml`; `settings_sha256` (`task.toml` without its `[verifier]` and `[metadata]` tables); `context` (the run settings by name) and `context_sha256`; `docker_image`; `docker_image_pinned`; `docker_image_digest` (always null: Harbor removes the image when a trial ends) |
| `execution` | `only`, `confirm`, `repeat`, `max_runs`, `max_seconds`, `trial_timeout_sec`, `runs_made`, `fresh_runs`, `recorded_runs` (how many were trials run then, and how many recordings played back), `require_test_evidence` (false only when `--allow-reward-only` was given), `require_complete_reports`, `recordings` (`refused` or `simulated`), `require_target_evidence`, `require_context`, `enforce_all`, `max_memory_mb` |
| `policy`, `policy_problems` | the requirements asked for, and those not met |
| `coverage` | the counts in the coverage line |
| `exit_code` | |
| `results[]` | `case_id`, `claim`, `expected`, `outcome`, `status`, `reason`, `known_defect`, `review_status`, `enforced`, `independent` (trials run then that agree with the verdict), `confirmed`, `review`, `target_evidence`, `context`, `context_changes`, `distribution`, `runs[]` |
| `results[].review` | `state` (`current`, `changed`, `legacy`, `unreviewed`, `retired`, or `control` for a reference solution), `status`, `reviewed_by`, `reviewed_at`, `notes`, `reviewed_sha256`, `content_sha256`, `schema_version` |
| `results[].runs[]` | `verdict`, `reason`, `evidence`, and `observation`: `reward`, `error`, `error_kind`, `tests`, `solution_exit_code`, `seconds`, `trial_dir`, `start_attempts`, `never_started` (Harbor could not be started, or left no trial folder at all: the harness's trouble, not the task's), `started_at`, `recorded` |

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
the argument after a flag with such a name; and the login part of a URL. A secret under
an innocent name is not caught. Do not put one on the command line.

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
| enforced at base, not enforced at head, same content, unless the row is `regression`, `newly_inconclusive`, `wrong_at_head`, `still_inconclusive` or `flaky`, which keep their names | | `newly_unenforced` |

**Replay or compare?** `replay` answers "does this grader get the reviewed cases right?"
and is the gate. `compare` answers "what changed between two graders?" and is a report on
top of two replays. A `stable_defect` exits 0 in `compare`, because nothing got worse; it
is `replay`'s job to fail on it, or `compare --require-head-pass`.

**When two results can be set side by side.** A pair is `incompatible`, and says why,
when something other than the grader differs.

| Differs between the two records | Default | Under `--ci` or `--require-comparable-cases` |
|---|---|---|
| Harbor command, its arguments, or its version | incompatible, every pair | the same |
| Verdict rules (a record written by 0.2.0 against one by 0.3.0) | incompatible, every pair | the same |
| Whether a bare reward was believed (`--allow-reward-only`), `--require-complete-reports` | incompatible, every pair | the same |
| The task's instruction, environment, image name or run settings | incompatible, that task's pairs | the same |
| The case's content digest | incompatible, that pair | the same |
| The reference solution | incompatible, the reference's own row | incompatible, every pair of the task |
| `--repeat`, `--confirm`, `--enforce-all` | noted | incompatible, every pair |
| Machine architecture, operating system | noted | incompatible, every pair |
| Gradelock's version string, timestamps, folder paths | not compared | not compared |
| A setting one record holds and the other does not | a difference in that setting, shown as "not recorded" on that side | the same |

A case whose task is not there at base, because the change adds the task, is
`incompatible`: the comparison has nothing to set it against.

**Exit code**, further to [the table](REFERENCE.md#exit-codes). The regression that
exits 1 is one the head run itself failed on (status `FAIL`): a case with a current
review, a reference solution, or any case under `--enforce-all`. One on a draft nobody
has reviewed, or on a case an open known defect excuses, is listed as a regression and
exits 2: its claim was never confirmed. Also unsettled, and so 2, are
`newly_inconclusive`, `still_inconclusive`, `wrong_at_head` and `flaky`. Two empty
records, and two records that share only a task's reference solution, compared nothing.

| Flag | Adds |
|---|---|
| `--require-comparable-cases` | exit 2 unless an enforced case is in both records and comparable, and when any case is incompatible, removed or no longer enforced; each is listed under "requirements not met". Also the stricter column of the table, and both records must say of every run whether it was a trial (a 0.1.0 record does not) |
| `--require-head-pass` | exit 1 if the head run failed on any case, whether or not the base run did |
| `--ci` | both of the above |
| `--simulation` | compare two records in which recordings were given verdicts, as a demonstration; without it such records are refused |

Under `--ci` each record must also say, run by run, whether a run was a trial run then or
a recording played back. A record whose runs carry no such mark (one written by 0.1.0),
or in which a verdict lists no run at all, does not say, and is refused. Without `--ci`
that is a note.

With two saved records, an option that only a replay can obey (`--allow-reward-only`,
`--require-test-evidence`, `--require-complete-reports`, `--enforce-all`, `--repeat`,
`--only`, `--max-runs`, `--max-seconds`, `--max-memory-mb`, `--build`) is refused and not
ignored.

Both records are checked before anything is compared: the schema, the type of every
field that is read, duplicate case ids, ids no case could have, a status that does not go
with its outcome, a count of runs, of fresh runs or of recordings that does not match the
runs listed, a result that claims more trials behind its verdict than it lists, a run
that does not say whether it was a trial (schema 4), a record marked partial, and an exit
code that contradicts the results. A record that fails is refused with exit code 2.

The terminal report, the Markdown summary and `comparison.json` print the same summary
from the same numbers: `comparable`, `enforced_comparable`, `regressions`,
`unenforced_regressions`, `existing_defects`, `added_failing`, `fixed`, `stable_correct`,
`previously_inconclusive`, `added`, `removed`, `newly_unenforced`, `incompatible`,
`inconclusive`, `policy_violations`. Changes a reader must not miss (regressions, cases
added failing, removed or no longer enforced, incompatible pairs) are listed first under
"needs attention".

`comparison.json` holds `schema_version`, `exit_code`, `simulation`, `policy`, `summary`,
`notes`, `policy_violations`, `head_failures` and one `{case_id, base, head, change, note,
enforced, head_status, head_enforced}` per case.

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
