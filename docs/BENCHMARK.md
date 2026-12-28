# Benchmark: does Gradelock report a grader's known defects, and only those?

What Gradelock did with 28 graders whose defects are known in advance, on real Harbor
trials, three times over. The numbers on this page are counted from the records in
[`benchmarks/records/`](../benchmarks/records/) by
[`benchmarks/summarize.py`](../benchmarks/summarize.py), and a test fails if the tables
below are not the ones that script gives.

**Read this first.** The corpus is synthetic. Every task, solution, grader and claim in
it was written by an AI assistant (Claude) working on this repository, and no person has
reviewed any of it. It answers one question: given a grader with a defect someone knows
about and has written a case for, does Gradelock report it, and does it report anything
that is not there? It says nothing about how often real graders have defects, and
nothing about Gradelock finding one unaided, which it does not try to do.

## Kinds of evidence, kept apart

| Kind | What there is | Where |
|---|---|---|
| Synthetic, written by an AI assistant, status `synthetic` | 6 tasks, 49 cases, 28 graders: this page | `src/gradelock/examples/`, `benchmarks/` |
| Public external tasks, cases drafted with AI assistance | 5 Terminal-Bench 2.1 tasks, 16 cases replayed with 0.1.0 on 25 Dec 2026, six of them again with 0.3.0 on 28 Dec. Not in this repository, so not checkable from it | [PLAN.md](PLAN.md#what-has-been-shown) |
| Reviewed by a person | 5 of those 16, on two tasks, by this project's owner with an AI assistant presenting them. None on this page | [PLAN.md](PLAN.md#reviewed-by-the-owner-and-replayed-with-030) |
| Reviewed independently of the author | none. An outside audit of 0.2.0 read the code and the examples and found the defect in [CASE-STUDY.md](CASE-STUDY.md); it reviewed no case | - |

No case on this page is marked `reviewed`.

## The corpus

| Task | Asks for | Valid alternatives | Invalid solutions | Graders | Seeded defects |
|---|---|---:|---:|---:|---:|
| `csv-dedupe` | one row per email address, the first one, in input order | 1 | 3 | 7 | 3 |
| `ini-merge` | two settings files merged into JSON, names case-sensitive | 1 | 3 | 4 | 2 |
| `ledger-replay` | balances rebuilt from a journal after a crash | 2 | 6 | 5 | 5 |
| `event-rollup` | each device's final state from events delivered out of order and more than once | 2 | 6 | 4 | 2 |
| `checkpoint-resume` | a killed job's count finished from its checkpoint | 2 | 8 | 4 | 3 |
| `schema-migrate` | numbered SQLite migrations applied in order, a failed one rolled back whole | 5 | 10 | 4 | 3 |
| | | **13** | **36** | **28** | **18** |

Each task has four graders:

- **sound**: checks what the instruction asks for and nothing else. It should get every
  case right.
- **weak**: stops checking one thing. It should give full marks to one or two named
  invalid solutions: 10 seeded **false accepts** over the six tasks.
- **strict**: adds one check the instruction does not ask for. It should fail one named
  valid alternative: 6 seeded **false rejects**.
- **broken**: gives up before running a test and still writes a reward of 0. It should
  get **no verdict** on anything. Reading its 0 as a rejection would be the error.

`ledger-replay` has a fifth, **former**: the grader 0.2.0 shipped as sound, with 2 false
accepts ([CASE-STUDY.md](CASE-STUDY.md)). `csv-dedupe` has three more, each judging its
4 cases: **reworded** (rewritten, checking the same things: no change expected),
**merged** (the test a case names was folded into another: no verdict for that case) and
**unrelated** (rejects a wrong solution for a reason that has nothing to do with what is
wrong with it: no verdict for that case).

A **result** is one case under one grader. There are 216: 18 seeded defects, 146 where
the grader should be right, and 52 where no verdict is the right answer (49 under the
broken graders, and 3 where a verdict cannot be shown through the test the case names:
one each under `merged`, `unrelated` and the weak `ledger-replay` grader).

## How the right answers are known

Nothing on this page asks Gradelock, or a grader under test, what the right answer is.

1. **Each claim** (this solution is valid, that one is not) is checked against a second
   implementation of the task's instruction, written apart from the solutions and
   graders (`tests/models/`), on the task's own input and on generated inputs.
2. **Each expected result** (this grader should do that with this case) is a literal in
   [`src/gradelock/examples/expected/`](../src/gradelock/examples/expected/), written
   before the trials were run.

Both were written by the same assistant that wrote the tasks. That guards against a slip
in one of them. It does not guard against a misreading shared by all of them.

## Method

For each task, each of its graders is put in place of the task's own and every case is
replayed through Harbor in Docker, one trial at a time:

```bash
uv run gradelock demo --docker --task csv-dedupe --brief --out .gradelock/bench/pass-1/csv-dedupe
```

and the same for the other five tasks. That is one **pass**. Three passes were made. The
replay runs the task's reference solution first as a control, then each case once, and
runs a case again when its verdict contradicts its claim: a finding is reported only
when a second trial agrees with the first.

How each result is counted against what was written down:

| Column | Meaning |
|---|---|
| detected | a seeded defect, reported with the outcome written down, status `FAIL`, and confirmed by a second trial run then |
| seen, not confirmed | a seeded defect reported, without that confirmation |
| missed | a seeded defect, and Gradelock reported the grader as right |
| false alarm | no defect was seeded, and Gradelock reported a false accept or a false reject |
| no verdict | a verdict was expected and none was reached: a time limit, a failed trial, missing evidence |
| no verdict, as expected | the written-down answer is "no verdict", and that is what was reported |

## Results

| | Pass 1 | Pass 2 | Pass 3 |
|---|---|---|---|
| Seeded defects reported, and confirmed by a second trial | 18 of 18 | 18 of 18 | 18 of 18 |
| Defects reported where none was seeded | 0 of 146 | 0 of 146 | 0 of 146 |
| No verdict where one was expected | 0 of 164 | 0 of 164 | 0 of 164 |
| No verdict, where that is the right answer | 52 of 52 | 52 of 52 | 52 of 52 |
| Harbor trials, and infrastructure failures among them | 219, 0 | 219, 0 | 219, 0 |
| One trial: median, and slowest | 12.5 s, 64.3 s | 11.7 s, 226.5 s | 9.2 s, 15.3 s |

### pass-1: 2026-12-27T08:58:26Z to 2026-12-28T15:46:10Z

| grader | results | seeded defects | detected | seen, not confirmed | missed | false alarm | no verdict | other |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| sound | 49 | 0 | 0 | 0 | 0 | 0 | 0 | - |
| weak | 49 | 10 | 10 | 0 | 0 | 0 | 0 | 1 no verdict, as expected |
| strict | 49 | 6 | 6 | 0 | 0 | 0 | 0 | - |
| broken | 49 | 0 | 0 | 0 | 0 | 0 | 0 | 49 no verdict, as expected |
| reworded | 4 | 0 | 0 | 0 | 0 | 0 | 0 | - |
| merged | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 1 no verdict, as expected |
| unrelated | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 1 no verdict, as expected |
| former | 8 | 2 | 2 | 0 | 0 | 0 | 0 | - |

| task | results | seeded defects | detected | seen, not confirmed | missed | false alarm | no verdict | other | trials | trial seconds |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|
| checkpoint-resume | 40 | 3 | 3 | 0 | 0 | 0 | 0 | 10 no verdict, as expected | 38 | 566 |
| csv-dedupe | 28 | 3 | 3 | 0 | 0 | 0 | 0 | 6 no verdict, as expected | 35 | 403 |
| event-rollup | 32 | 2 | 2 | 0 | 0 | 0 | 0 | 8 no verdict, as expected | 31 | 442 |
| ini-merge | 16 | 2 | 2 | 0 | 0 | 0 | 0 | 4 no verdict, as expected | 19 | 268 |
| ledger-replay | 40 | 5 | 5 | 0 | 0 | 0 | 0 | 9 no verdict, as expected | 43 | 876 |
| schema-migrate | 60 | 3 | 3 | 0 | 0 | 0 | 0 | 15 no verdict, as expected | 53 | 655 |

219 trials, 0 infrastructure failures, 3210 s of trials in all. One trial: fastest 8.5 s, median 12.5 s, nine in ten under 21.1 s, slowest 64.3 s.

### pass-2: 2026-12-27T10:01:46Z to 2026-12-28T15:56:48Z

| grader | results | seeded defects | detected | seen, not confirmed | missed | false alarm | no verdict | other |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| sound | 49 | 0 | 0 | 0 | 0 | 0 | 0 | - |
| weak | 49 | 10 | 10 | 0 | 0 | 0 | 0 | 1 no verdict, as expected |
| strict | 49 | 6 | 6 | 0 | 0 | 0 | 0 | - |
| broken | 49 | 0 | 0 | 0 | 0 | 0 | 0 | 49 no verdict, as expected |
| reworded | 4 | 0 | 0 | 0 | 0 | 0 | 0 | - |
| merged | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 1 no verdict, as expected |
| unrelated | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 1 no verdict, as expected |
| former | 8 | 2 | 2 | 0 | 0 | 0 | 0 | - |

| task | results | seeded defects | detected | seen, not confirmed | missed | false alarm | no verdict | other | trials | trial seconds |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|
| checkpoint-resume | 40 | 3 | 3 | 0 | 0 | 0 | 0 | 10 no verdict, as expected | 38 | 393 |
| csv-dedupe | 28 | 3 | 3 | 0 | 0 | 0 | 0 | 6 no verdict, as expected | 35 | 1898 |
| event-rollup | 32 | 2 | 2 | 0 | 0 | 0 | 0 | 8 no verdict, as expected | 31 | 336 |
| ini-merge | 16 | 2 | 2 | 0 | 0 | 0 | 0 | 4 no verdict, as expected | 19 | 302 |
| ledger-replay | 40 | 5 | 5 | 0 | 0 | 0 | 0 | 9 no verdict, as expected | 43 | 542 |
| schema-migrate | 60 | 3 | 3 | 0 | 0 | 0 | 0 | 15 no verdict, as expected | 53 | 637 |

219 trials, 0 infrastructure failures, 4107 s of trials in all. One trial: fastest 8.6 s, median 11.7 s, nine in ten under 25.2 s, slowest 226.5 s.

### pass-3: 2026-12-28T05:58:53Z to 2026-12-28T16:07:23Z

| grader | results | seeded defects | detected | seen, not confirmed | missed | false alarm | no verdict | other |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| sound | 49 | 0 | 0 | 0 | 0 | 0 | 0 | - |
| weak | 49 | 10 | 10 | 0 | 0 | 0 | 0 | 1 no verdict, as expected |
| strict | 49 | 6 | 6 | 0 | 0 | 0 | 0 | - |
| broken | 49 | 0 | 0 | 0 | 0 | 0 | 0 | 49 no verdict, as expected |
| reworded | 4 | 0 | 0 | 0 | 0 | 0 | 0 | - |
| merged | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 1 no verdict, as expected |
| unrelated | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 1 no verdict, as expected |
| former | 8 | 2 | 2 | 0 | 0 | 0 | 0 | - |

| task | results | seeded defects | detected | seen, not confirmed | missed | false alarm | no verdict | other | trials | trial seconds |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|
| checkpoint-resume | 40 | 3 | 3 | 0 | 0 | 0 | 0 | 10 no verdict, as expected | 38 | 348 |
| csv-dedupe | 28 | 3 | 3 | 0 | 0 | 0 | 0 | 6 no verdict, as expected | 35 | 333 |
| event-rollup | 32 | 2 | 2 | 0 | 0 | 0 | 0 | 8 no verdict, as expected | 31 | 283 |
| ini-merge | 16 | 2 | 2 | 0 | 0 | 0 | 0 | 4 no verdict, as expected | 19 | 178 |
| ledger-replay | 40 | 5 | 5 | 0 | 0 | 0 | 0 | 9 no verdict, as expected | 43 | 392 |
| schema-migrate | 60 | 3 | 3 | 0 | 0 | 0 | 0 | 15 no verdict, as expected | 53 | 633 |

219 trials, 0 infrastructure failures, 2166 s of trials in all. One trial: fastest 8.4 s, median 9.2 s, nine in ten under 11.9 s, slowest 15.3 s.

Repeatability: 216 of the 216 results had the same outcome in all 3 passes.

How to read these numbers:

- **They are what the corpus was built to show.** Each seeded defect has a case written to
  show it, so 18 of 18 says that Gradelock reports what its cases can see, and nothing
  about defects no case covers. The sound `schema-migrate` grader had such a defect
  through two whole passes, and every number on this page was as good then:
  [CASE-STUDY.md](CASE-STUDY.md).
- **The counting is by result, not by trial.** A result is one grader's answer to one
  case. A seeded defect that is confirmed took two trials.
- **The `broken` graders' 49 results are the easy ones.** Such a grader gives up before it
  runs a test, and all that is asked of Gradelock is to give no verdict.
- **Times say more about the machine than about Gradelock.** `csv-dedupe` took 403, 1898
  and 333 seconds of trials in the three passes. In the second, other work on the
  machine, some of it this project's own test runs, slowed every trial. No trial ran
  out of time.

## Provenance

A MacBook Air (Apple M2, 8 CPUs, 8 GB) with macOS 26.4.1; Docker Desktop 28.5.1 with
8 CPUs and 4.1 GB; Harbor 0.31.0 through `uvx`; uv 0.11.23; Python 3.13.1; Gradelock
0.3.0 from a git worktree of this repository, one trial at a time.

| Pass | Tasks | Commit | Started (UTC) | Finished (UTC) |
|---|---|---|---|---|
| 1 | the first five | `cffbca3` | 27 Dec 2026, 08:58 | 27 Dec, 09:41 |
| 2 | the first five | `6a486b9` | 27 Dec, 10:01 | 27 Dec, 10:59 |
| 3 | the first five | `904046e` | 28 Dec, 05:58 | 28 Dec, 06:31 |
| 1, 2, 3 | `schema-migrate` | `d996bae` | 28 Dec, 15:35 | 28 Dec, 16:00 |

- **Not one commit.** The first five tasks did not change after their passes. Between
  `cffbca3` and `904046e` the rules for judging a trial became stricter, chiefly in one
  place: a test missing from the reference solution's report is now a gap in the
  evidence. Their results are the same before and after.
- **`schema-migrate` was run again in all three passes** on 28 Dec, after two more faults
  in its graders were corrected and three cases added. Its earlier runs are not counted.
  The three new passes were run one straight after another on one machine, so they say
  less about repeatability than passes made apart.
- **Two attempts before pass 1 are not counted either.** In the first, two of the nine
  commands for `csv-dedupe` gave no result where one was expected; why was not
  established. The second was stopped by hand after about two and a half minutes.
- **The expected tables were written before the first trial**, with exceptions that
  matter: the lines for `leaves-a-view-behind` and `version-as-a-real-number`, and for the
  three rewritten answers added later, were written after the graders had been tried on them
  outside Harbor, and before their Harbor trials. For the three older tasks the
  behaviour of the graders was known from 0.2.0.
- **The records of pass 1 say `git_dirty: true`** for four tasks. That pass also wrote the
  recordings for the offline demo, one task after another, into the worktree it ran from.
- **The records are exports.** `gradelock export` leaves out this machine's folders, the
  names of tests and the messages that quote them. The full records are not in the
  repository.

## Limits of this benchmark

- **One author.** The tasks, solutions, models, graders and expected results come from
  one AI assistant. A shared misreading of an instruction would pass every check here.
- **Seeded defects are the easy kind.** Each weak or strict grader differs from the
  sound one by one check, and each case was written to show exactly that difference.
  A defect in a real grader need not line up with a case anyone has written.
- **No real benchmark.** These tasks are small and fast. Real tasks have longer builds,
  flakier graders and network use. On the five real tasks tried with 0.1.0, 19 of 194
  trials ended in an infrastructure error; here the rate is what the tables say.
- **One machine, one platform, one Harbor version.** macOS on Apple silicon, Docker
  Desktop, Harbor 0.31.0. Nothing here was run on Linux.
- **Three passes.** Enough to see that the results repeat, on one machine that was not
  always quiet. Not enough to put a number on how often a trial fails.
- **Detection here means "reported when replayed".** It is not a detection rate for
  unknown defects. Gradelock has none: it replays cases a person wrote.

## Count it again, or run it again

```bash
uv run python benchmarks/summarize.py     # the tables, counted again from benchmarks/records/
uv run pytest tests/test_benchmark.py tests/test_examples_oracle.py
```

To make the trials again (Docker, 33 to 66 minutes a pass on the machine above, and
nothing heavy running beside it):

```bash
for task in csv-dedupe ini-merge ledger-replay event-rollup checkpoint-resume schema-migrate; do
  uv run gradelock demo --docker --task "$task" --brief --out ".gradelock/bench/pass-1/$task"
done
uv run python benchmarks/summarize.py --collect .gradelock/bench/pass-1
```

`--collect` copies each run's record through `gradelock export`, which leaves out this
machine's folders and the names of tests, and writes `benchmarks/results.json` and
`benchmarks/results.md` afresh. With the names above your trials take the place of the
published pass 1; `git checkout benchmarks/` brings it back.
