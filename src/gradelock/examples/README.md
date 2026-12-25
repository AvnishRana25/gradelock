# Example tasks

Three small tasks written for Gradelock's demo and its tests. They are original: nothing
here is copied from, or derived from, any benchmark. They are small on purpose, and say
nothing about how any real benchmark's graders behave.

| Task | Asks for | Valid alternative | Invalid solutions |
|---|---|---|---|
| `csv-dedupe` | one row per email address, the first one | `awk-no-final-newline` | `case-sensitive`, `keeps-last` |
| `ini-merge` | two settings files merged into JSON | `configparser-compact` | `shallow-merge`, `lowercased-keys` |
| `ledger-replay` | balances rebuilt from a journal after a crash | `two-pass-scratch-file` | `counts-everything`, `open-counts-as-committed` |

Each task is an ordinary Harbor task (`tasks/<task>/`). Its grader runs the `test_*`
functions in `tests/checks.py` with the Python already in the image, so it needs no
network, and writes the reward and test report Harbor reads.

`graders/` holds three more graders to swap in for the sound one:

- `graders/<task>/weak.py` stops checking one thing the instruction calls for (one or two
  test functions are gone). One invalid solution gets full marks: a **false accept**.
- `graders/<task>/strict.py` adds one check the instruction does not call for. The valid
  alternative fails: a **false reject**.
- `graders/broken.sh` gives up before running a test and still writes a reward of 0. That
  is **no verdict**, and must never be read as a rejection.

`cases/` holds the alternative and invalid solutions as Gradelock cases. Their review
status is `synthetic`: each claim holds because the task and the solution were written
together, so nobody had to judge it. They are enforced, and they are never counted as
reviewed by a person.

`expected.json` says how every case should come out under each grader. `recordings.json`
holds the Harbor trials `gradelock demo` plays back when Docker is not used; it is made by
`gradelock demo --docker --record` and each trial in it is found by the digest of the exact
task and solution it graded.
