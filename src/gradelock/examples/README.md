# Example tasks

Six small tasks written for Gradelock's demo, its tests and its benchmark
([docs/BENCHMARK.md](../../../docs/BENCHMARK.md)). They are original: nothing here is
copied from, or derived from, any benchmark. They say nothing about how any real
benchmark's graders behave.

**Who wrote them, and who checked.** Every task, solution, grader and claim here was
written by an AI assistant (Claude) working on this repository. No person has reviewed
any of them, and their review status says so: `synthetic`, never `reviewed`. What stands
behind a claim is described under [How the claims are checked](#how-the-claims-are-checked).

| Task | Asks for | Valid alternatives | Invalid solutions |
|---|---|---|---|
| `csv-dedupe` | one row per email address, the first one, in input order | 1 | 3 |
| `ini-merge` | two settings files merged into JSON, names case-sensitive | 1 | 3 |
| `ledger-replay` | balances rebuilt from a journal after a crash | 2 | 6 |
| `event-rollup` | each device's final state from events delivered out of order and more than once | 2 | 6 |
| `checkpoint-resume` | a killed job's count finished from its checkpoint, and its files left as a finished run leaves them | 2 | 8 |
| `schema-migrate` | numbered SQLite migrations applied in order, a failed one rolled back whole, the rest skipped | 5 | 10 |

That is 49 cases: 13 claimed valid and 36 claimed invalid, beside each task's own
reference solution. A valid alternative reaches the answer another way than the reference
does (another tool, another order of work, another layout of the output). Each invalid
solution makes one mistake a plausible implementation makes, and its `case.toml` says
which sentence of the instruction it breaks and names the test that must reject it.

Each task is an ordinary Harbor task (`tasks/<task>/`). Its grader runs the `test_*`
functions in `tests/checks.py` with the Python already in the image, so it needs no
network, and writes the reward and test report Harbor reads.

## The graders

`tasks/<task>/tests/checks.py` is the task's sound grader. `graders/` holds others to
swap in for it:

- `graders/<task>/weak.py` stops checking something the instruction calls for. One or
  more invalid solutions get full marks: **false accepts**.
- `graders/<task>/strict.py` adds one check the instruction does not call for. A valid
  alternative fails: a **false reject**.
- `graders/broken.sh` gives up before running a test and still writes a reward of 0. That
  is **no verdict**, and must never be read as a rejection.
- `graders/csv-dedupe/` has three more: `unrelated.py` (rejects a wrong solution for a
  reason that has nothing to do with what is wrong with it), `merged.py` (the test a case
  names is folded into another) and `reworded.py` (rewritten, checking the same things).
- `graders/ledger-replay/former.py` is the grader Gradelock 0.2.0 shipped as this task's
  sound one. It was not sound: see [docs/CASE-STUDY.md](../../../docs/CASE-STUDY.md).

## How the claims are checked

`cases/` holds the alternative and invalid solutions as Gradelock cases. Two things are
checked about them by `tests/test_examples_oracle.py`, and neither asks a grader under
test, or Gradelock, what the right answer is:

1. **Is each claim true?** `tests/models/<task>.py` is a second implementation of the
   task's instruction, written apart from the solutions and the graders. A solution
   claimed valid must give the model's answer on the task's own input and on generated
   inputs. A solution claimed invalid must give a different answer on the task's own
   input. The model and the task were written by the same assistant, so this guards
   against a slip in one of them and not against a shared misreading of the instruction.
2. **Does each grader judge each solution as written down?** `expected/<task>.json` says
   how every case should come out under each grader. It is a file of literals, written
   before the runs it is compared with.

Checking these claims found one that was wrong: the valid alternative
`ini-merge/configparser-compact` mishandled a section name with spaces around it on 40 of
40 generated inputs, and was corrected.

## Recordings

`recordings.json` holds the Harbor trials `gradelock demo` plays back when Docker is not
used. It is made by `gradelock demo --docker --record`, and each trial in it is found by
the digest of the exact task and solution it graded, so an edited file has no recording.
A recording played back is a demonstration. It is never evidence about a grader as it is
now, and outside `--simulation` it gets no verdict.
