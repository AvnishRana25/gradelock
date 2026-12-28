# The workflow on a small benchmark repository

[`grader-check.yml`](grader-check.yml) is a GitHub Actions workflow for a repository that
keeps Harbor tasks under `tasks/` and Gradelock cases under `cases/`. It calls this
repository's action ([`action.yml`](../../action.yml)), which runs `gradelock gate`.
[`grader-check-advanced.yml`](grader-check-advanced.yml) is the same job written out as
steps. This page shows that job at work on one of Gradelock's own example tasks, and
says exactly how far that showing goes.

All three have run on GitHub since, in one private trial:
[CI.md](../CI.md#the-first-runs-on-github). This page is not about those runs. Everything
below was run on a developer's
machine by `tests/test_workflow.py`, which takes each `run:` block out of
`grader-check-advanced.yml` and executes it with bash, as written, in a temporary git
repository checked out the way GitHub checks out a pull request (at a merge of the pull
request into the base branch). The action holds the same two scripts word for word, and
a test holds it to that. Harbor is replaced by a stand-in that runs each solution and the
grader as local processes, there and then: no trial here ran in a container. Not
executed here: the action itself, the `uses:` steps (checkout, setup-uv,
upload-artifact), the `${{ }}` expressions, the action's inputs, the `if:` conditions,
the permissions and the concurrency group.

## Run it yourself

```bash
uv sync
uv run pytest tests/test_workflow.py -v
```

To try the replay by hand with real Harbor (this needs Docker, and exits 1 because the
weak graders in `tasksets/weak` give full marks to ten wrong solutions, on six tasks):

```bash
uv run gradelock demo --out /tmp/gradelock-demo          # leaves cases and one task set per grader
uv run gradelock cases lock /tmp/gradelock-demo/cases
uv run gradelock replay /tmp/gradelock-demo/cases --taskset /tmp/gradelock-demo/tasksets/weak \
  --build --ci --require-both-claims --require-context --require-complete-reports \
  --baseline /tmp/gradelock-demo/cases/gradelock.lock.json
```

## What the repository holds

One task, `csv-dedupe` (keep one row per email address, the first one), with four
cases marked `synthetic`: a valid alternative solution and three invalid ones. Each
invalid case names the test that must reject it. The base branch holds the sound grader
and a lock file listing the four cases.

Because the cases are synthetic, the tests set the workflow's `ALLOW_UNREVIEWED` to
`"true"`, as the file says to do for a repository of examples. With the workflow's own
setting every scenario below fails with exit code 2, which is right: no person has
reviewed these cases, and one test checks exactly that. The tests also set
`COMPARE_BASE` to `"true"`, which the workflow leaves off: the comparison is a report,
and whatever it finds, the exit code is the replay's.

## What each kind of pull request gets

| A pull request that | `gradelock gate` | Job | What it is told |
|---|---|---|---|
| rewrites the grader without changing what it checks | exit 0 | passes | 5 stable correct: the reference solution and the four cases |
| weakens the grader, so a wrong solution gets full marks | exit 1 | fails | `REGRESSION`, the case and the test names |
| makes the grader reject a valid alternative solution | exit 1 | fails | `false_reject` on the valid case |
| fixes a grader that the base branch has wrong | exit 0 | passes | the comparison reports 2 fixed |
| removes an enforced case and writes the lock again | exit 2 | fails | "in the baseline and no longer among the cases", and the label that would approve it |
| edits a reviewed solution without a new review | exit 2 | fails | the case is `stale` |
| adds a case and does not write the lock again | exit 2, nothing replayed | fails | the lock does not list the cases |
| adds a task with no case, whatever the task is called | exit 2 | fails | the task has no enforced case |
| renames a task that has no case | exit 2 | fails | a renamed task is a new task |
| puts a task folder where the base branch had a file | exit 2 | fails | that is a new task too |
| adds a task folder whose name holds a line break | exit 2, nothing replayed | fails | a new task's name cannot be printed |
| adds a file beside the task folders | exit 0 | passes | a file is not a task |
| adds a task as a link to a folder elsewhere | exit 2 | fails | a link under `tasks/` is a new task, and a task is never copied through a link |
| brings back a defect that was recorded as fixed | exit 1 | fails | "recorded as fixed … and it is back" |
| changes a case on purpose and signs it again | exit 2, then exit 0 with the approval label, then exit 2 after a further change | fails, passes, fails | an approval names one lock file |
| is interrupted while Harbor runs | exit 2 | fails | no results file is left |
| swaps in a grader that runs no test | exit 2 | fails | no verdict; the comparison counts 5 inconclusive and no regression |
| folds away the test a case relies on | exit 2 | fails | `required_test_missing` |
| makes a wrong solution fail for an unrelated reason | exit 2 | fails | `unrelated_failure` |
| raises a memory limit and rewrites the record of it | exit 2 | fails | run settings changed since the baseline |
| leaves a lock file written by 0.1.0 as it is | exit 2, nothing replayed | fails | the lock does not match; writing it again passes, and needs no approval |
| touches no task and no case | exit 0, nothing replayed | passes | no task and no case differs from the base commit |

Three more things are checked without a pull request of their own. The step that installs
Gradelock is run beside a `uv.toml` and a `pyproject.toml` planted in the checkout, and
must not read either: a pull request that could configure `uv` could replace Gradelock
itself. The workflow has one job, with no `needs:` and no `if:`, because a skipped job
satisfies a required check and a pull request could break a job that came before it (how
the job is declared: read by a test, executed by nothing). And a new task needs a case
whatever it is called, `-n` included.

Two more are outside the scripts. The step that installs `uv` names the version, because
the action otherwise takes one from the pull request's `uv.toml` or `pyproject.toml`, and
keeps its cache outside the checkout (a `with:` block: read by a test, executed by
nothing). And Gradelock starts Harbor in an
empty folder, because Harbor loads a `.env.local` from the folder it is started in, which
in this job is the pull request's checkout; `tests/test_harbor.py` holds that.

## The approval, and what it is tied to

A pull request that changes, retires or removes an enforced case fails against the base
branch's lock file even when it writes a new lock. The job summary then names one label,
`gradelock-baseline:` followed by the first 24 characters of the SHA-256 of the lock file
in the checkout. A maintainer who has read the change adds that label, and the pull
request's own lock becomes the baseline.

The label names the inventory that was read. Push another change to any case and the
lock file is another file: the old label approves nothing, and the summary names a new
one. Only people with triage rights can label a pull request. The labels reach the
script through an environment variable and are never pasted into it.

Two things this does not do. It does not check who added the label. And what is checked
out is GitHub's merge of the pull request into the base branch, so if another change to
the cases lands on the base branch first, the approval has to be given again.

## The proposed public demonstration

Not done. It needs a public repository, which only the owner can decide to create. What
it would be, so that it can be run without further design:

1. A new public repository holding `tasks/csv-dedupe`, `cases/csv-dedupe/*` and their
   lock file from `src/gradelock/examples/`, a copy of `grader-check.yml` with both
   `<commit>`s replaced and `allow-unreviewed: "true"`, and a README saying the
   task is synthetic and the cases were reviewed by nobody.
2. One pull request per row of the table above that needs no secret and no approval:
   the rewritten grader (expected: passes), the weakened grader (expected: fails, exit
   1), the over-strict grader (fails, exit 1), the folded-away test (fails, exit 2), the
   removed case (fails, exit 2; then passes once the named label is added).
3. Expected cost: each run builds one small image and makes about ten Harbor trials.
   The first real run of this repository's own CI, for 0.1.0, made 16 trials of the
   example tasks of that time in about 8 minutes on a GitHub runner.
4. What it would settle that nothing here does: whether the Actions syntax is right,
   whether a fork's pull request gets the labels and a read-only token as assumed, and
   whether Harbor 0.31.0 behaves on the runner as it did for 0.1.0.

Until that has run, this workflow is an example that passes its own tests, and no more.
