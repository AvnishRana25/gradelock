# Case study: a "sound" grader that gave full marks to a made-up account

This is about one of Gradelock's own example tasks. The task is synthetic: it was written
for this repository and is taken from no benchmark. The defect was in a grader this
project itself wrote and shipped, in 0.1.0 and 0.2.0, as its example of a *sound* grader.

**How it was found.** An outside audit of 0.2.0 found it by reading the grader. (Its
report reached this project without saying whether a person or an AI wrote it.) Gradelock
did not find it and could not have: it replays cases that someone has already written,
and nobody had written this one. What follows is what Gradelock is for, which is the
part after a defect is known.

## The task as 0.2.0 shipped it

`ledger-replay` gives a journal of transactions and asks for the balances it leaves. The
instruction's whole description of the answer was:

> Write `/app/balances.json`: a JSON object that maps each account to the sum of the
> amounts that committed transactions added to it. A transaction counts only if the
> journal holds its `COMMIT` line. One that was aborted, or that was still open where the
> journal ends, changes nothing, and an account touched only by such transactions does
> not appear.

For the journal of that version the answer is `{"alice": 70, "bob": 30, "carol": 30}`.

## The defective condition

The grader had five tests. One checked that every value is a whole number, one that the
journal was untouched, and three looked at one account each:

```python
def test_committed_amounts_are_summed() -> None:
    assert balances()["alice"] == 70


def test_an_aborted_transaction_changes_nothing() -> None:
    assert balances()["bob"] == 30


def test_a_transaction_still_open_at_the_end_changes_nothing() -> None:
    assert balances()["carol"] == 30
    assert "dave" not in balances()
```

Nothing compared the accounts in the answer with the accounts in the journal. Any object
holding `alice` 70, `bob` 30 and `carol` 30 as whole numbers, and no `dave`, got full
marks whatever else it held. The audit's example was
`{"alice":70,"bob":30,"carol":30,"extra_account":123}`.

## The wrong reward, observed

Before anything was changed, the defect was reproduced with Gradelock 0.2.0 at commit
`43ad38f`, on real Harbor 0.31.0, on 27 Dec 2026. The solution replayed computes the
three balances correctly and then adds a row `total` holding their sum, which is a
mistake a real solution could make. It was drafted as a case claimed `invalid`.

| Solution | Claim | Trials | What the grader did |
|---|---|---|---|
| The task's reference solution | valid | 2 | accepted in 2 of 2 |
| `adds-a-total-row` | invalid | 4 | **accepted in 4 of 4**: reward 1, 5 of 5 tests passed |

Gradelock reported `false_accept`. The four trials of the wrong solution took 10.5, 9.9,
8.8 and 8.9 seconds, the command 59.3 seconds in all, and it exited 1. The exit code 1
needed `--enforce-all`: the case was a draft nobody had reviewed, and under the default
rules a wrong verdict on a draft is reported as `suspect` and fails nothing.

The record of that run, with this machine's folders left out:
[`benchmarks/case-study/before-0.2.0-at-43ad38f.json`](../benchmarks/case-study/before-0.2.0-at-43ad38f.json).

## What was changed

1. **The instruction says what it meant.** Three sentences were added:

   > Each balance is a JSON integer, written as a number with no decimal point: `70`, not
   > `70.0` and not `"70"`. An account whose committed amounts add up to zero still
   > appears, with the balance 0. The object holds those accounts and nothing else.

   A grader may check only what the instruction asks for. "Maps each account to the sum"
   describes the object and arguably already ruled out a made-up key, but it did not say
   so, and a claim that a solution is *invalid* should not rest on a reading. So the
   sentence came first and the test second. This is a change to the task's
   specification, and not only to its grader.
2. **The journal has something for each sentence to bite on.** Three accounts were
   added: `erin` (40 and -40, both committed: a balance of 0), `frank` (-15: a negative
   balance) and `grace` (touched only by an aborted transaction). The answer is now
   `{"alice": 70, "bob": 30, "carol": 30, "erin": 0, "frank": -15}`.
3. **The grader looks at the answer as a whole.** Three tests were added, among them:

   ```python
   EXPECTED = {"alice": 70, "bob": 30, "carol": 30, "erin": 0, "frank": -15}


   def test_no_other_account_is_listed() -> None:
       assert not set(balances()) - set(EXPECTED)
   ```
4. **The old grader was kept** as
   [`graders/ledger-replay/former.py`](../src/gradelock/examples/graders/ledger-replay/former.py),
   as it was apart from the journal's digest, so that the cases written since can be
   replayed against it.
5. **The wrong answers became cases**, each naming the sentence it breaks and the test
   that must reject it, and two valid alternatives were added so that a grader fixed too
   hard would be caught as well.

The fix is commit `f42bbfe`.

## The cases, and what each grader does with them

What the two graders *should* do was written down by hand in
[`expected/ledger-replay.json`](../src/gradelock/examples/expected/ledger-replay.json)
before the trials below were run. What they did is from real Harbor trials.

| Solution | Claim | The grader 0.2.0 shipped as sound | The corrected grader |
|---|---|---|---|
| The task's reference solution | valid | accepted in 3 of 3 trials | accepted in 3 of 3 trials |
| `adds-a-total-row`: the right balances, and a row `total` beside them | invalid | **accepted** in 6 of 6 trials | rejected in 3 of 3 trials |
| `drops-zero-balances`: leaves out an account whose balance is 0 | invalid | **accepted** in 6 of 6 trials | rejected in 3 of 3 trials |
| `amounts-as-text`: writes each balance as text | invalid | rejected in 3 of 3 trials | rejected in 3 of 3 trials |
| `counts-everything`: counts aborted and open transactions too | invalid | rejected in 3 of 3 trials | rejected in 3 of 3 trials |
| `lists-untouched-accounts`: lists accounts that only uncommitted transactions touched | invalid | rejected in 3 of 3 trials | rejected in 3 of 3 trials |
| `open-counts-as-committed`: counts the transaction still open at the end | invalid | rejected in 3 of 3 trials | rejected in 3 of 3 trials |
| `reverse-scan-one-line`: reads the journal backwards, writes one line | valid | accepted in 3 of 3 trials | accepted in 3 of 3 trials |
| `two-pass-scratch-file`: leaves a scratch file beside the answer | valid | accepted in 3 of 3 trials | accepted in 3 of 3 trials |

`gradelock compare` between the two records counts the same thing: 2 fixed, 7 unchanged and correct and 0 regressions among 9 rows, the reference solution's among them.

These are 60 Harbor trials over 3 passes, 830 seconds of trials in all. One trial took between 8.7 and 64.3 seconds, with a median of 11.2. Under the former grader Gradelock exits 1 and names the two false accepts, each seen in two trials. Under the corrected grader it exits 0.

The records: [`benchmarks/records/`](../benchmarks/records/), under each pass,
`ledger-replay/former.json` and `ledger-replay/sound.json`, and the comparison in
[`benchmarks/case-study/comparison-former-to-sound.json`](../benchmarks/case-study/comparison-former-to-sound.json).

## The fix is not too hard on valid answers

A grader can be fixed into the opposite defect. Two solutions claimed valid are replayed
beside the wrong ones:

- `reverse-scan-one-line` reads the journal backwards and writes the answer as one line
  with no line break at its end. The instruction fixes neither the order of the accounts
  nor the layout of the file.
- `two-pass-scratch-file` leaves a scratch file in `/app`. The instruction forbids only
  changing the journal.

The corrected grader accepts both, in every trial. The task's over-strict grader
(`graders/ledger-replay/strict.py`), which forbids anything else in the folder, rejects
`two-pass-scratch-file`, and Gradelock reports that as a `false_reject` with exit code 1.

## Was the same gap in the other examples?

Not the same one. Both graders already compared the whole output. Reading them against
their instructions sentence by sentence showed a related gap, in the inputs: a wrong
solution gave the same output as a right one, so no grader could have told them apart.

- `csv-dedupe` asks for the kept rows in their input order. The input happened to be in
  sorted order already, so a solution that sorts its output got full marks. The input is
  reordered and the case `sorted-by-address` is now rejected.
- `ini-merge` says names are case-sensitive, and no section name in its files had a
  capital letter, so a solution that lowercases them got full marks. The files now have
  `[Cache]` beside `[cache]`, the grader has a test for it, and the case
  `lowercased-sections` is rejected.

What stands behind every claim in the examples is in
[the examples' README](../src/gradelock/examples/README.md#how-the-claims-are-checked).

## And once more, in a task written after the fix

The three tasks added in 0.3.0 were meant to have a whole-answer check from the start.
One did not. On 27 Dec 2026 an AI audit of this branch, made before it was finished,
ran the reference solution of `schema-migrate`, changed the database it left, and gave
the result to the grader shipped as sound. The instruction says the finished database
"holds exactly what the seed and the applied migrations make: the same tables, columns,
indexes and rows", with each migration's number recorded "as an integer". Three answers
that break it got full marks:

- a view left in the database beside the tables;
- the index `orders_by_status` dropped and made again, under that name, on another table;
- the version column declared `REAL`, so that SQLite holds 2.0 where 2 was asked for.

The grader compared the *names* of tables, columns and indexes with a list, and compared
the recorded versions as Python compares numbers, where 2.0 equals 2. It never looked at
what a column or an index was. This is the ledger grader's fault again: every check
passed the reference solution, and none looked at the whole answer.

Two things that were meant to catch it did not:

- **The cases.** None of the 44 gave such an answer, so no replay could show the fault.
  Gradelock holds a grader to the cases someone wrote, and to nothing else.
- **The second implementation** in `tests/models/schema_migrate.py`, which the claims
  are checked against. It refused the view. On the index and on the number it agreed
  with the grader. It was written by the same AI assistant, and shared the blind spot.

What was changed, in three steps, because the first two were not enough:

1. Commit `73afce3` made the grader compare a list of properties: each column's name,
   type, `NOT NULL` and place in the key, the index's table and columns, the type SQLite
   stored each version as, and that there is no view and no trigger. An AI code review
   of that commit then changed the database four more ways, and each still got full
   marks: a generated column added to a table, the index made over some of the rows
   only, the index in descending order, and a table rebuilt with a default and a `CHECK`
   of its own. The model accepted the second of them as well. A list of properties is
   the same fault a third time: it always leaves one out.
2. Commit `4a30adc` compares each table and each index whole: the statement SQLite
   holds for it, against the one the seed and the applied migrations make in an empty
   database. Whatever is true of a table or an index is in that statement.
3. That in turn asked for more than the instruction does. A second review ran the
   reference solution with each statement's lines joined before it was executed: the
   same statements, and SQLite holds them without the space after a comma. The grader
   gave that database no marks. A third review found the opposite as well: a no-break
   space in `NOT NULL` is part of a word to SQLite, so the column may be null, and white
   space to Python, so the grader saw no difference. Commit `7f6fc66` leaves out white
   space beside a bracket or a comma, and counts as white space only what SQLite does.
   Tests hold the grader and the model to both.

Beside that:

- The instruction now says in words that a view, a trigger or a table of one's own is
  something else.
- The model was tightened apart from the grader: it builds its own database from the
  task's own files and compares what SQLite holds for each table and index.
- Two of the answers are cases: `leaves-a-view-behind` and `version-as-a-real-number`.
- A test changes the reference solution's database eleven ways (the eight named above,
  a trigger, the index on another column, a table rebuilt without its key and its
  `NOT NULL`) and requires the grader and the model to refuse each. Before the first
  change the grader accepted all eleven, and the model all but the view and the trigger.
  Nine of the eleven have no case of their own: the test is all that holds the grader
  to them.

Unlike the ledger grader, the old grader is not kept as a variant, so there is no Harbor
trial of it accepting these answers: the evidence is that test, which failed before the
change. To see it fail:

```bash
git checkout 73afce3~1 -- src/gradelock/examples/tasks/schema-migrate/tests/checks.py
uv run pytest tests/test_examples_oracle.py -k refuse_what_the_instruction_forbids   # 11 failed, 1 passed
git checkout HEAD -- src/gradelock/examples/tasks/schema-migrate/tests/checks.py
```

Both new cases are in the benchmark. In 6 real Harbor trials over 3 passes, at `7f6fc66` and `904046e`, the corrected grader rejected each of them every time, through the test its case names, and Gradelock exited 0 for the task. The per-task numbers are in [BENCHMARK.md](BENCHMARK.md#results).

## The opposite mistake: the sound grader rejected correct answers

An outside audit of 0.3.0 found that the corrected `schema-migrate` grader now failed solutions the instruction allows. It asks for "the same tables, columns, indexes and rows". Step 2 above had made the grader compare each statement as SQLite holds it, which is the text the solution happened to run. Three rewrites of the reference solution left identical columns, indexes and rows, and got no marks: keywords in lower case, column names in double quotes, and a comment inside each statement.

**Measured** on 28 Dec 2026, one `compare` with real Harbor trials, no infrastructure failure, the graders at `aab8e1f` against those at `49abce5`:

| Case | Claim | Before | After |
|---|---|---|---|
| `keywords-in-lower-case` | valid | rejected, 3 of 3 trials | accepted |
| `column-names-quoted` | valid | rejected, 3 of 3 trials | accepted |
| `comments-in-statements` | valid | rejected, 3 of 3 trials | accepted |
| `carries-on-after-the-failure`, a wrong answer, as a control | invalid | rejected | rejected |

```bash
uv run gradelock compare src/gradelock/examples/cases --taskset src/gradelock/examples --base aab8e1f --head 49abce5 --only 'schema-migrate/[ck]*'
```

**Root cause.** The text of a statement is not what it means. Comparing text was chosen because a list of properties had twice left one out, and it traded accepting wrong answers for rejecting right ones. No case gave a rewrite, so no replay could show it: the same reason as every other defect on this page.

**The fix** keeps the whole-statement comparison and changes what is compared: the words and marks SQLite reads. White space, comments and the case of keywords and names are dropped; text values keep every letter. Columns, index columns and foreign keys are also asked from SQLite itself. Quotes need care. `TEXT "PRIMARY" KEY` creates a column of type `TEXT "PRIMARY" KEY` and no primary key, so a quoted word loses its quotes only if it is the name of something in the schema. Two tests hold that. The second implementation in `tests/models/` had the same fault and was rewritten separately, by the same assistant.

**What it still rejects.** A statement that says the same thing with other words: `PRIMARY KEY (id)` as a table constraint where the seed wrote it on the column, or `INT` for `INTEGER`. A solution has no reason to write these, since it is told to run the given statements, and a grader that accepted them would need to compare meaning, which this one does not claim to do.

**A second review then found a gap in the corrected grader, older than this change.** It left every table named `sqlite_*` out of the comparison, so a database with the solution's own rows in `sqlite_sequence`, or with the statistics tables `ANALYZE` makes, got full marks although the instruction says "nothing else". Only `sqlite_autoindex_*` is passed over now, and `sqlite_sequence` only when its rows are about the solution's own version table. Two tests hold the grader and the model to it; neither has a case of its own.

## Run it again

```bash
uv sync
uv run gradelock demo --task ledger-replay --brief             # recorded trials played back, no Docker
uv run gradelock demo --docker --task ledger-replay --brief    # the same as real Harbor trials, a few minutes
```

Scenario 5 is the former grader and exits 1. Scenario 8 compares it with the corrected
one. To see 0.2.0 give the wrong reward itself, check out `43ad38f` and replay a
solution that adds a row to the right balances.

## What this shows, and what it does not

It shows a defect of the kind Gradelock exists for, in a grader that had been read, used
as a reference and shipped twice: a check that passes the reference solution and never
looks at the whole answer. It shows the defect turned into cases, the grader corrected,
both states replayed under Harbor, and the difference kept as records anyone can read.

It does not show Gradelock finding anything. Both defects were found by reading or by
trying answers by hand, the second by an AI audit, and the second also shows that a
grader corrected once, by an author who knew what to look for, can still have the same
fault next door. It is not a finding about any benchmark, and these are two tasks
written by the same AI assistant that wrote their graders. No person has reviewed these
cases: they are `synthetic`.
