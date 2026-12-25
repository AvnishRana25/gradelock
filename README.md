# Gradelock

**Status: an early, working prototype, tried on two benchmark tasks.**

A *grader* is the test script that decides whether an AI agent solved a benchmark task.
Graders have bugs of two kinds: they give full marks to wrong solutions, and they reject
correct ones. When a maintainer fixes one kind, nothing checks that the fix did not cause
the other, or that a later change does not undo it.

Gradelock is a regression test for the grader itself:

1. Keep a set of **cases**. A case is a solution script plus a claim, written and reviewed
   by a person: this solution is *valid*, or *invalid*, for the task's written instruction.
2. When the grader changes, **replay** every case through
   [Harbor](https://github.com/harbor-framework/harbor), the official Terminal-Bench harness.
3. **Fail** if the grader gets a reviewed case wrong. Report, without failing, a known bug
   that is now fixed, and anything that could not be determined.

## What it has shown so far

Two tasks from Terminal-Bench 2.1, on 25 Dec 2026. The six cases are AI-assisted drafts
that a person has not yet reviewed, and the graders are public.

`configure-git-webserver`:

| Solution | Claim | Grader today | With the fix proposed upstream |
|---|---|---|---|
| The task's reference solution | valid | accepted | accepted |
| Three wrong solutions taken from two open bug reports | invalid | **all accepted** | all rejected |
| A different, working design (Python web server) | valid | accepted | accepted |
| The reference design with the account's home directory moved | valid | **rejected** | **rejected** |

`db-wal-recovery`: the wrong solution published in an open report writes the right answer
file and leaves the database itself unreadable. Today's grader **accepts** it. With the one
test that report suggests added, the grader rejects it and still accepts the reference solution.

- The three wrong solutions enforced against the fix: exit code 0. Against today's grader,
  which is what undoing the fix would look like: 3 FAIL, exit code 1.
- The fix leaves one false reject in place. A comment on the upstream issue already
  reports a related one, so nothing here is a new discovery. Every defect above was
  reported by someone else first.
- 19 of 159 recorded Harbor runs gave no verdict: Docker not answering, a download that
  timed out, a task whose image no longer builds. Gradelock reports each as
  "undetermined", never as a rejection. It did not at first. An early version read two of
  them as the reference solution being rejected, and until the last change it could not
  read a rejection from a grader that writes two test reports. Both are fixed, and 144 of the
  159 runs were judged again from their saved folders with the final code.
- `gradelock discover`, which removes one step at a time from a reference solution, was
  measured on 6 tasks: 69 shortened solutions, 27 accepted by the grader. **None was
  judged a grader defect**, by an AI-assisted reading that no person has checked, and it
  found none of the documented defects. It is kept as an experiment only.

Method, every run and the measured costs are in [docs/PLAN.md](docs/PLAN.md).

## Try it

You need Docker, [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer. Harbor is
fetched by `uvx` on first use.

```bash
uv sync
uv run pytest -m "not docker"   # fast tests
uv run pytest -m docker         # drives real Harbor on a tiny hand-written task: about 11 minutes on an 8 GB Mac
```

The second command is the quickest honest demonstration. It grades the same wrong
solution with a sound grader (exit code 0), a weak grader (false accept, exit code 1) and
an over-strict grader (false reject of a valid solution, exit code 1).

On a real benchmark:

```bash
git clone https://github.com/harbor-framework/terminal-bench-2-1 tb
uv run gradelock replay <your-cases> --taskset tb --build              # the graders as they are
uv run gradelock replay <your-cases> --taskset tb --build --ref <rev>  # as they are in a branch or pull request
```

```text
status        case                                        claim    expected outcome         runs
pass          my-task/(reference)                         valid    accept   correct_accept     1
pass          my-task/alternative-that-should-pass        valid    accept   correct_accept     1
known         my-task/wrong-but-accepted                  invalid  reject   false_accept       1
```

| Exit code | Meaning |
|---|---|
| 0 | No reviewed case was judged wrongly |
| 1 | The grader got a reviewed case wrong, or rejected the task's own reference solution; confirmed by a second run |
| 2 | Something could not be determined: a failed run, a flaky verdict, a stale case |

A case is a folder, `<cases>/<task>/<case>/`, with `solve.sh` and a `case.toml`. The
format is described in [docs/PLAN.md](docs/PLAN.md).

## How it decides

A reward is never believed on its own.

- The task's own reference solution is graded first, in the same session. If it is not
  accepted, nothing else is judged.
- A rejection counts only if a test that passed for the reference ran and failed. A
  grader that could not install its tools also writes reward 0; that is "undetermined".
  So a grader that writes no test report can show an acceptance, never a rejection.
- An acceptance counts only if every test in the reference's report ended the same way in this run.
- A run where the solution script crashed, or Harbor reports a failed trial, is "undetermined".
- A verdict that contradicts the claim is run again before it is believed.

## What this is not

- **Not the first to replay wrong solutions through Harbor.**
  [KernelMind](https://github.com/ishan-nerlekar/KernelMind) already keeps 24 wrong
  solutions for 12 Terminal-Bench tasks and a script that replays them before and after a
  fix. Two of the six cases here come from its published reports. What Gradelock adds is
  small: a stated claim per case that is enforced with an exit code, valid solutions in
  the same set, and rules for when a reward can be believed.
- **Not a way to find grader bugs.** Other tools do that, and more broadly: KernelMind,
  [rlgate](https://github.com/deepak-foundryai/rlgate),
  [graderproof](https://github.com/raj200501/graderproof),
  [BenchJack](https://github.com/benchjack/benchjack) and others. Gradelock starts where
  they stop: once a bug is known, it keeps the fix honest. `gradelock discover` is a small
  experiment in finding bugs. Measured result: nothing found.
- **Not new as an idea.** Replaying known-bad solutions is ordinary regression testing.
  See [docs/RESEARCH.md](docs/RESEARCH.md) for what exists and what is left.
- **Not a harness.** Harbor does all the grading.
- **Not a copy of any benchmark.** No benchmark file is in this repository.

## Limits

- Tried on two Terminal-Bench 2.1 tasks, six cases in all. They are AI-assisted drafts that a person has not yet reviewed.
- Run only on a Mac with an ARM processor so far, never on Linux or in CI.
- It reads the files Harbor 0.31.0 leaves on disk, which Harbor does not promise to keep stable.
- A grader whose reward depends on something outside its test reports can show an acceptance but not a rejection.
- Every case costs a person's time to write and review, and must be re-reviewed when the instruction changes.
- A verdict seen once and as anticipated is final, so a grader that is wrong only sometimes can pass.
- Graders fetch their tools from the network on every run, so a bad network produces "undetermined" results.
- No GitHub Action yet.

## More

- [docs/PLAN.md](docs/PLAN.md): design, evidence, measured costs and milestones
- [docs/RESEARCH.md](docs/RESEARCH.md): similar tools, sources, and what is unproven

## Licence

MIT. See [LICENSE](LICENSE).
