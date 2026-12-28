# Gradelock in CI

What a check can be required to have enforced, and the one command that runs a pull
request's whole check. The verdict rules are in [REFERENCE.md](REFERENCE.md); the files a
run writes, and comparing two of them, are in [RECORDS.md](RECORDS.md). Example
workflows: [examples/](examples/).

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
| `--require-complete-reports` | (a verdict rule) no verdict rests on a test report with a gap; the kinds of gap are in [REFERENCE.md](REFERENCE.md#verdicts-evidence-outcomes-and-statuses) |
| `--require-target-evidence` | every enforced case is graded correctly through tests it names itself |
| `--require-context` | every enforced case ran under the run settings it has on record |

"Enforced" means: the review is current, there is no open known defect, and the case
actually ran. `--enforce-all` changes how verdicts are judged and never makes a case
count as enforced or reviewed. Under `--ci` it does not excuse an unresolved fix either.

`--only` selects what is run. It does not narrow a requirement: "every case" and "every
task" mean every one found in the cases folder, so leaving a case out of a run is never a
way to pass. The price is that a run with a baseline replays every case, every time.

"Every task" means every task that has a case. A task with none is not protected, and no
requirement notices a change to its grader.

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
cases with nothing left to answer to. A baseline that lists no case is refused. For a
lock written by 0.1.0, see [MIGRATION.md](MIGRATION.md#from-010-to-020).

So a pull request that changes, retires or removes an enforced case fails with exit code
2, even when it writes a new lock: the base branch's lock still says otherwise. Such a
change needs a person to say it is meant: a label only maintainers can add, which
[`gradelock gate`](#the-pull-request-gate) reads in its step 4, or a person with the
right to merge past a failed check.

Each run prints one line of what it protected:

    coverage: 3 enforced, 3 of them graded correctly (3 through tests the case names);
    3 selected of 3 found: 0 reviewed, 3 synthetic, 0 proposed, 0 retired, 0 known defects,
    0 stale, 0 skipped, 0 inconclusive

## The first runs on GitHub

On 28 Dec 2026 the action, pinned to `8e5a7c0`, ran in a private repository made for it,
with one synthetic task (`csv-dedupe`), its four cases and
[`grader-check.yml`](examples/grader-check.yml) with `allow-unreviewed: "true"` added,
since no person has reviewed those cases. Trials were real Harbor trials on
`ubuntu-latest`. What each pull request should do was written down before it was opened,
and each did that:

| Pull request | Exit code | Why | Job took |
|---|---|---|---|
| changes only the README | 0 | no task and no case differs; nothing replayed | 12 s |
| rewrites the grader, checking the same things | 0 | 5 of 5 pass | 116 s |
| weakens the grader | 1 | 2 false accepts, each seen three times | 181 s |
| makes the grader over-strict, with `compare-base` | 1 | 1 false reject, and the comparison calls it a regression | 244 s |
| removes a case and writes the lock file again | 2 | the case is in the base's lock file | 104 s |
| the same, with the label the gate named | 0 | baseline `own (approved)` | 97 s |
| the same label, and one more case removed | 2 | the label names another lock file | 87 s |
| takes `allow-unreviewed` out | 2 | no case has a person's review | 117 s |
| adds a task with no case | 2 | a new task needs an enforced case | 111 s |
| uses [`grader-check-advanced.yml`](examples/grader-check-advanced.yml) instead | 0 | 5 of 5 pass | 116 s |

`gate.json`, the results files and the comparison were in the uploaded artifact each time.
The base commit was read from GitHub's merge checkout, the label reached the gate through
`toJSON`, and adding it started a new run.

Not tried: a pull request from a fork, a public repository, a required check, a run cut
short by `max-seconds` or by a cancelled job, more than one task, and a real benchmark. The
repository is private, so these runs cannot be checked from here.

## The pull request gate

`gradelock gate CASES --taskset DIR --base REV` is a pull request's whole check in one
command, run in a git checkout of the pull request. It judges nothing itself: it runs
`cases lock --check` (above), `replay` ([REFERENCE.md](REFERENCE.md)) and `compare`
([RECORDS.md](RECORDS.md#comparing-two-graders)). In order:

1. **The base commit.** When what is checked out is a merge commit, as GitHub's checkout
   of a pull request is, the base is its first parent. Otherwise it is `--base`. A base
   that is not a commit in the checkout exits 2: a workflow needs `fetch-depth: 0`.
2. **Is the change relevant?** When nothing under the task folders (`--tasks-dir`,
   default `tasks`), the cases folder or the lock file (`--lock`) differs between the
   base and `HEAD`, the gate says so, exits 0 and replays nothing. A cases folder or a
   folder of task folders that is not there exits 2: it would read as unchanged. So does
   one that is not in the commit, and a lock file that is not: each must be tracked by
   git and reached through folders only, and so must the task set's own folder. git
   compares what a commit holds, and of a link it holds the link, not what the link
   leads to. `--tasks-dir` is `tasks` or `.`, the two places a replay looks for a task.
   The gate finds each task that has a case which is not retired, as a replay will,
   links followed. With
   `tasks` it must be found under `tasks/`: one found at the top of the task set would
   be replayed and not watched. With `.` it must be in one of the two places only: a
   replay would take the copy under `tasks/` and never run the other. Either way the
   `task.toml` that was found must be a file of the commit, reached through no link. A
   change to a `.gitattributes` anywhere in the repository is a relevant change.
3. **The lock file** must list exactly the cases, as `cases lock --check` has it, or the
   gate exits 2.
4. **The baseline** is the lock file as the base commit has it, read with git. The
   checkout's own lock file is the baseline in three cases: the base has none, the two
   are the same file, or `--labels-json` holds the label `gradelock-baseline:` followed
   by the first 24 hex digits of the SHA-256 of the checkout's lock file. A later change
   to any case gives another lock file, so an approval given once does not carry over,
   short of a collision prepared in advance (see below).
   `--labels-json` takes the pull request's labels as a JSON list of names. They are
   parsed and compared, never run. Nothing, `null` and `[]` are no labels. Anything else
   that is not such a list exits 2. "The base has none" means that the file, or a folder
   on the way to it, is not in the base commit. A link there exits 2: git answers for a
   link as it does for nothing.
5. **New tasks.** A folder under the task folders that `HEAD` has and the base did not
   must have an enforced case (`--require-task`). A renamed task is new. A plain file
   beside the task folders is not a task; a link or a submodule there is, whatever a
   `.gitmodules` tells git to ignore. A folder, a link or a submodule where the base had
   a file is new. A new task whose name holds a line break, or another
   character that cannot be printed, exits 2. With `--tasks-dir .`, for task folders at
   the top of the task set, a folder added there is a new task only if it holds a
   `task.toml`, so that a new `docs` folder is not taken for one.
6. **The replay** of every case against the graders in the checkout, with `--ci
   --require-reviewed --require-both-claims --require-context --require-complete-reports
   --baseline` and one `--require-task` for each new task. `--allow-unreviewed` leaves
   out `--require-reviewed`, for a repository of synthetic examples.
   `--allow-incomplete-reports` leaves out `--require-complete-reports`, for graders that
   stop at their first failed test (`pytest -x`). Such a grader's report of a rejected
   solution lacks every test after the failed one, which is a gap, so without the option
   each such rejection is no verdict and the gate exits 2. With it a verdict may rest on
   a report with a gap of any kind, a skipped test among them, and the
   record marks that evidence `partial`. A wrong verdict on an enforced case still exits 1.
7. **The comparison**, only with `--compare-base`: the same cases replayed against the
   base commit's graders under the same evidence rules, then `compare --ci`. It doubles
   the Harbor runs. It is a report: whatever it finds, and whether or not it could be
   made, the exit code stays the replay's. Only an interrupt while it is being made
   turns a 0 into a 2, as an interrupt does everywhere.

The exit code is the replay's (0, 1 or 2), or 2 when an earlier step stopped the gate.
The run options of `replay` apply to both replays: `--build`, `--harbor`,
`--harbor-args`, `--confirm`, `--repeat`, `--max-runs`, `--max-seconds`,
`--trial-timeout` and `--simulation`. A simulation is never the default: the gate tells
the replays and the comparison that the run is one only when it was told so itself.
`--max-seconds` is for the two replays together. The replay of the head gets all of it.
The comparison gets what is left of it, counted from the gate's start, and is not made
when nothing is: the terminal and the summary then say so, and `gate.json` has no
`comparison`.
The example workflows pass 3000, under their job's 60 minutes, so that a slow run ends
with its records and exit code 2, where GitHub would stop the job and upload nothing.

Everything is written under `--out` (default `.gradelock/gate`): the runs in `head/` and
`base/`, `comparison.json`, the baseline that was used (`trusted.lock.json`) and
`gate.json`:

| Field | Holds |
|---|---|
| `schema_version` | 1 |
| `exit_code` | what the gate exited with |
| `relevant` | whether a task or a case differs from the base |
| `base` | the base commit |
| `baseline` | `base`, `own (no lock on base)`, `own (identical)` or `own (approved)` |
| `approval_label` | the label that approves the lock file in the checkout |
| `required_tasks` | the tasks the pull request adds |
| `complete_reports_required` | false when the gate was run with `--allow-incomplete-reports` |
| `head_results`, `base_results`, `comparison` | where each file is, or null when it was not written |

A field no step reached is null, and `required_tasks` is then empty. A `gate.json` left
by an earlier run in the same folder is removed first. The gate compares two commits and
replays the files in the checkout, so it is meant for a clean checkout: a change that is
not committed is replayed, and is not seen by steps 2 and 5.

## What a change reaches, and what a full check costs

The gate replays every case. That is the only mode that enforces anything, because a change can reach a case in ways a diff does not show: a new Harbor release, a moved image tag, a run option in the workflow.

`gradelock plan` shows what a change touches before you run anything, so that you can replay those cases first. It runs no trial and gates nothing.

```bash
uv run gradelock plan cases --taskset . --base main --times-from results.json
```

A task is selected when a file under `tasks/<task>/` or `cases/<task>/` differs from the base, committed or not, and there also when git ignores it. The cases have to be tracked by the same repository as the tasks: otherwise there is no plan, and exit code 2. Any other change selects every task: a shared file, a workflow, a lock file with no changed case. Only Markdown outside the tasks and the cases is left out. `--times-from` adds how long each task's trials took in an earlier record. That is history, not a forecast.

Planning cost, measured on 28 Dec 2026 on an Apple-silicon laptop with **synthetic** corpora (copies of one example task, no trial run):

| Tasks | One grader changed: selected, fewest trials | A shared file changed | Time to plan, median of 3 |
|---:|---:|---:|---:|
| 6 | 1 task, 5 of 30 | 30 of 30 | 0.17 s |
| 60 | 1 task, 5 of 300 | 300 of 300 | 0.25 s |
| 600 | 1 task, 5 of 3,000 | 3,000 of 3,000 | 1.05 s |

Trials run one at a time. Running several at once was not tried: the example tasks give a trial 60 seconds, and load has turned real trials into time-outs before. The gate has no way to split its work, and `--only` cannot be used to make one: with `--baseline`, every enforced case that a shard leaves out is reported as missing. A scheduled run that only reports can be split by task with `replay --only 'task/*'` and no baseline, which then enforces nothing about which cases exist. To run everything whether or not anything changed:

```yaml
on:
  schedule:
    - cron: "17 3 * * 1" # weekly, whatever changed or did not
```

In the scheduled job, run `gradelock replay cases --taskset . --ci --baseline cases/gradelock.lock.json` with the same options the pull request check uses.

### What the gate relies on, and what it does not catch

An AI security review attacked the gate on 27 Dec 2026 in five passes, with throwaway
repositories and a stand-in for Harbor, each pass after the fixes for what the one
before had found. Each of the first four found at least two ways to exit 0 with a grader
weakened or a case removed and no approval. Each of those is now a test that failed
before its fix. The second, third and fourth found the same kind of thing. The gate asks
git which files matter, git follows no link, and the replay follows the file system:
where the two disagreed about which folder a task is in, the gate watched one folder and
the replay ran another. Since the fourth pass both find a task by one rule
(`replay.task_places`).

An AI code review, reading those fixes, then found one more way through of the same kind
(a task set that is a link to the top of its own repository), and one way the gate was
too strict: cases kept as `retired` after their task was removed stopped every pull
request. Both are fixed and tested. The fifth pass of the security review, after all of
that, found no way through. Four limits are still there.

Five of those six reviews found something, so one clean pass is weak evidence, and no
person has reviewed the gate. Take it as a check that has been attacked and repaired
several times in one day, not as one that has been shown to hold. What a person should
read first: `replay.task_at`, and what reaches Docker from outside a task's folder.

Fixed:

- **A repository's files committed into the task set.** `HEAD`, `config`, `objects` and
  `refs` are ordinary files to a commit. A git started in the folder that holds them
  takes them for the repository, reads the history they hold and runs what their config
  names. Every git command Gradelock starts against a task set now carries
  `-c safe.bareRepository=explicit`, with which git refuses such a folder. git before
  2.38 ignores the setting, so the gate exits 2 with an older git. `replay --ref` and
  the provenance in a record carry the setting too, and with an older git are not
  protected.
- **Cases behind a link** (step 2 and step 4 above).
- **A task moved out of `tasks/`**, to the top of the task set, where a replay still
  finds it and the gate did not look; the same with a file left behind in its old
  folder; and, with `--tasks-dir .`, a second copy under `tasks/` that was replayed in
  place of the task itself, placed there directly or reached through a link (step 2).
- **A task set that is itself a link**, to a folder nobody watches or to the top of its
  own repository (step 2).
- Smaller ones: a submodule that a `.gitmodules` told git to ignore, a file replaced by
  a link, a change to `.gitattributes` alone, a link left where the gate writes
  `trusted.lock.json`, and an interrupt during `--compare-base` that left exit code 0.

Still there:

- **Run the gate in GitHub's merge checkout**, which is what `actions/checkout` gives a
  `pull_request` job by default. Step 1 takes the first parent of any merge commit for
  the base. In a workflow that checks out the pull request's own head commit instead, a
  head that is itself a merge commit names its own first parent, so the pull request
  chooses what it is compared with. Read in the code, and not tried on GitHub. With the
  default checkout the base was the right commit in each of the runs below.
- **The approval label is 96 bits of a SHA-256.** Finding a lock file to match a label
  someone else was given is out of reach. Preparing two lock files with the same 24
  digits, having the harmless one approved and pushing the other, takes about 2^48
  hashes: costly, not impossible. GitHub accepts the label at its 43 characters. It was
  not made longer because the longest label GitHub accepts was not confirmed.
- **What a task reaches outside its own folder is not watched.** The gate watches the
  task folders, the cases and the lock file. A link deeper inside a task, or an absolute
  path in a task's compose file, can lead to a file the gate never compares. Not tried.
- **The default `--out` is inside the checkout.** A pull request can commit files there.
  The gate replaces a link left in place of `trusted.lock.json`, and checks nothing else
  in that folder. In CI give `--out` a folder outside the checkout, as the action does.

And as everywhere: a pull request can edit the workflow that calls the gate. See
[What replaying a task runs](REFERENCE.md#what-replaying-a-task-runs).
