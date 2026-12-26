# Gradelock 0.2.0: release notes

**Not released.** 0.2.0 was pushed on 26 Dec 2026, at the owner's word, as pull request 2
(branch `v0.2.0`, on top of 0.1.0 at `d5c9695`) and merged into `main` the same day as
`4bdc5c8`. It has not been tagged, published to PyPI or made a GitHub release. Those are the owner's decisions. This page says what the version changes, what was run to
check it, and what was not.

## Why this version exists

An independent review of 0.1.0 found five ways it could report more confidence than it
had. Each was first reproduced as a failing test against 0.1.0's behaviour, then fixed.

| # | What 0.1.0 did | Reproduction | What 0.2.0 does |
|---|---|---|---|
| 1 | Counted any rejection of an invalid case as correct, whatever test caused it. A wrong solution that failed for an unrelated reason kept a grader "passing" on that case. | A case about file `b`, rejected only by the test for file `a`: `correct_reject`, exit 0 | A case may name the tests that must show its verdict. A rejection through another test is `unrelated_failure`, `inconclusive`, exit 2 |
| 2 | Read a test report leniently: an entry with no name or an unknown status was dropped and the rest believed; ids were cut at 200 characters, so two long ids could become one | A report with one malformed entry beside one passing test: accepted as verified | A malformed entry spoils the whole report. Ids are compared whole. A report with a test that did not run is `partial` |
| 3 | `compare` exited 0 when it had compared nothing, when a new enforced case failed at head, and when the two runs had been made under different rules | Two empty records: exit 0. A lone failing new case: `added`, exit 0 | Exit 2 for each, named in a "needs attention" block. `--ci` adds stricter pairing and fails on any case the head run fails |
| 4 | `cases resolve --results` looked only at the word `fixed` in the file, so a run of an earlier revision of the case, or a single run, or a played-back recording, could close a known defect | Edit the case, review it again, resolve it with the old record: accepted | The record must be about the case as it is now: same content digest, current review, current rules, two fresh runs with test evidence, same run settings |
| 5 | Did not notice a change to how a trial is run. A pull request could raise a memory limit or swap an image name under a reviewed case and nothing was said | Change `memory_mb` in `task.toml`: the replay output is identical | Run settings are recorded beside each case, a change is reported, `--require-context` fails on it, and the baseline notices a record rewritten to match |

Five review passes over the fixes, by AI review agents and not by people, then found
thirty-one further defects. Each is fixed, one of them in part: the pattern that hides
logins still hides one unusual shape of harmless text. All but one have a test that
failed first; the exception is an error message that went to the wrong stream. Three of
those tests only read the workflow's YAML (the condition on the replay job, the `uv`
version, the cache setting), because nothing here can execute that part of a workflow.
The lists are in the commits `a40611b`, `0fe0712`, `e3e856b` and `c27daab`. The three
that matter most:

- **The example workflow could be made to run a replaced Gradelock.** Its install step
  ran `uv` inside the pull request's checkout, so a `uv.toml` in the pull request could
  name its own package index and build tools. The reviewer got a planted program that
  passed everything. **The 0.1.0 workflow has this hole**; the fix reached
  `main` with this version on 26 Dec 2026. Anyone who copied that file before then
  should copy the new one.
- **Harbor was started in the pull request's checkout**, and Harbor 0.31.0 loads a
  `.env.local` from the folder it is started in. A `DOCKER_CONFIG` set there points
  Docker at a folder of the pull request's own. That the file is loaded and the folder
  resolved was read in Harbor's source; that a planted Docker plugin then runs was not
  tried. Gradelock now starts Harbor in an empty temporary folder. **0.1.0 has this too**,
  in the tool itself and not only in the example workflow.
- `compare` still exited 0 when a case the base run failed stopped being enforced at
  head, which is how a failure goes quiet.

Every one of the five passes found something. The fourth found the second of those in
the fixes for the third; the fifth found no critical defect, confirmed that Harbor no
longer reads the folder it is started from, and found three regressions that the fourth
round's own fixes had introduced (two shapes of password that escaped redaction again,
and a task brought in as a link that needed no case). The fixes for the fifth
(`c27daab`) are tested and have not been reviewed in their turn, so the honest reading
is that more remains to be found. One lead from the fifth pass was not followed up: what
`docker compose` reads from a task's own `environment/` folder beyond its compose file.

Every change to output or behaviour is in [CHANGELOG.md](../CHANGELOG.md). Moving files
from 0.1.0: [MIGRATION.md](MIGRATION.md).

## What was run

All on one MacBook Air (M2, 8 GB, macOS 26, Python 3.13.1, uv 0.11.23, Docker 28.5.1
with about 4 GB) on 26 Dec 2026, at commit `c27daab`; the commits after it change documents only. The machine was busy with other,
unrelated work throughout (load average 10 to 27), which matters for the Docker rows.

### Executed, and passed

| Check | Result |
|---|---|
| `uv sync --frozen` | clean |
| `uv run ruff check .` and `uv run ruff format --check .` | clean |
| `uv run pytest -m "not docker" --cov=gradelock --cov-branch --cov-fail-under=90` | 840 passed, 97.37% of lines and branches (the floor CI enforces is 90%) |
| `uv build` | wheel (82 files) and source archive (115 files); neither holds a benchmark file, a file from `.gradelock/`, or the private notes |
| The wheel installed into an empty environment, `gradelock demo` run from a folder outside the source tree | 13 of 13 scenarios, 7 seconds |
| `uv run gradelock demo` from the checkout | 13 of 13 scenarios, 6 to 9 seconds across runs |
| `tests/test_workflow.py`: 27 tests, nearly all of which run the example workflow's scripts, the install step included, against each kind of pull request in [examples/DEMONSTRATION.md](examples/DEMONSTRATION.md) | passed (part of the fast tests) |
| Every `gradelock` command in the README, the reference and the other documents, against the argument parser | all accepted (part of the fast tests) |
| The tests named under "The sixteen properties" below, run as one group | 100 passed: the 29 named tests with their parameters, and all of `test_review.py` |
| The six results files made with 0.1.0 on real tasks, read and exported with 0.2.0 | all six read; exports hold no path, name, test id or setting value |

### Executed with real Harbor in Docker

Five attempts, all reported. One Docker job ran at a time.

| Attempt | What | Result |
|---|---|---|
| 1 | A recording batch for the three new example graders, at an earlier commit | **Spoiled, and not by the machine's other work.** The fast tests were run beside it and a trial hit Harbor's 60-second limit. The batch was stopped and started again; nothing from it was kept |
| 2 | `gradelock demo --docker --task csv-dedupe --record`, nine scenarios, 28 trials, 1,452 seconds, at an earlier commit | **6 of 9 as expected.** Both trials of one wrong solution under the weak grader ended in `AgentTimeoutError` and `VerifierTimeoutError`. Gradelock reported them as an infrastructure failure and exited 2, which is the right report for a run that did not happen; the scenario did not show what it is there to show, and the two comparisons that read its result were off as well. The twelve clean trials of the three new graders became recordings; no failed trial was kept |
| 3 | `GRADELOCK_REQUIRE_DOCKER=1 uv run pytest -m docker`, then `uv run gradelock demo --docker`, at `38b6f74`, nothing else of this project running | **Both clean.** 2 tests passed in 377 seconds. The demo: 9 of 9 scenarios as expected, 28 trials, 537 seconds, no time-out |
| 4 | The same two checks at `e3e856b`, because that commit changes the folder Harbor is started in | **Both clean.** 2 tests passed in 321 seconds. The demo: 9 of 9, 28 trials, 405 seconds |
| 5 | The same two checks at `c27daab`, the last commit that changes code | **Both clean.** 2 tests passed in 304 seconds. The demo: 9 of 9, 28 trials, 443 seconds, no time-out |

Per scenario in attempt 5: a sound grader, 4 runs in 77 s; a weak grader, 5 runs in 109 s;
a strict grader, 5 runs in 77 s; a broken grader, 2 runs in 23 s; a rejection for another
reason, 4 runs in 54 s; a lost test, 4 runs in 50 s; a rewritten grader, 4 runs in 48 s; and
the two comparisons, which read those results and run nothing.

For 0.1.0 on 25 Dec the same two tests took 165 seconds here and 228 seconds on GitHub's
runner. The difference tonight is most likely the machine's load: the trials are the
same Harbor runs, and the times fell as the night went on (377, 321, 304 seconds). What attempt 2 shows about the tool is that a time limit under load
produces "undetermined" and exit 2, never a wrong verdict. What it shows about adopting it
is that a runner with short limits will sometimes need a rerun.

### Run on GitHub

This repository's own checks (`.github/workflows/ci.yml`) ran once the branch was pushed,
on pull request 2 at `40e6a8c`, on 26 Dec 2026. The runner was Ubuntu 26.04 on x86-64
with Docker 29.4.2 and Python 3.14.4. Both jobs passed. The commits after `40e6a8c`
change documents only. The checks ran twice more that day, on the pull request's last
commit (`bfb640b`) and on `main` after the merge (`4bdc5c8`), and passed with the same
result in every scenario; the figures below are from the first run.

| Job | Result |
|---|---|
| Lint, tests, build, wheel, recorded demo | lint and format clean; 840 passed, 97.37%; wheel installed into an empty environment and the recorded demo run from it, 13 of 13; about 1 minute |
| Real Harbor trials in Docker | the two Harbor tests passed in 234 seconds; `demo --docker` 9 of 9 with 28 trials, each scenario ending as it did on the Mac, in about 7 minutes; no trial hit a time limit |

This is the first run of 0.2.0 on Linux. It says nothing about the example workflow
below, which is a different file.

### Not run, and why

| Check | Status |
|---|---|
| The example workflow (`docs/examples/grader-check.yml`) on GitHub | **Never run.** The local harness executes its shell scripts only. The Actions syntax, the `${{ }}` expressions, the `if:` conditions, the permissions block, and how a fork's pull request receives labels are untested |
| Any real benchmark task with 0.2.0 | **Not run.** The real-task evidence is from 0.1.0. Replaying it would take about an hour of Docker time on this machine and was left for the owner, whose review of the cases comes first |
| `gradelock demo --docker` on all three example tasks | **Not run** for 0.2.0 (one task was). It was run for 0.1.0: 48 trials, all as expected |
| Linux, x86-64 | **Not run** for 0.2.0. 0.1.0 passed there once |
| Windows | **Never run** |
| Any Harbor version but 0.31.0 | **Never run** |
| GitHub's limit on the length of a label name | **Unverified.** The approval label is 43 characters. No official source for the limit was found; 50 is the figure usually given |

## The sixteen properties, and the tests that hold them

| Property | Held by |
|---|---|
| A rejection that lacks the intended failing test is not strong evidence | `test_expectation.py::test_3_a_named_test_that_is_not_in_the_report_is_missing`, `test_4_…skipped_is_incomplete_evidence` |
| A failure for an unrelated reason is identified | `test_expectation.py::test_2_a_rejection_only_through_another_test_is_an_unrelated_failure_and_no_verdict`; demo scenario 5, recorded from real Harbor |
| An unknown test status never yields a verified acceptance | `test_harbor.py::test_an_entry_that_is_not_a_named_test_with_a_known_status_spoils_the_report`, `test_full_marks_with_no_test_that_passed_is_not_trusted` |
| Duplicate test ids are explicit | `test_harbor.py::test_an_id_listed_twice_keeps_its_worst_status_and_is_named_as_repeated`, `test_expectation.py::test_a_named_test_listed_twice_with_two_statuses_is_inconsistent` |
| A required test that is missing is detected | `test_expectation.py::test_3_…`; demo scenario 6; `test_workflow.py::test_a_rejection_that_is_not_through_the_test_a_case_names_fails` |
| An empty comparison fails | `test_compare.py::test_two_records_with_no_results_are_refused`, `test_a_comparison_in_which_no_case_is_in_both_records_is_never_a_pass`, `test_a_reference_solution_alone_is_not_a_case_that_was_compared` |
| A case added failing is prominent | `test_compare.py::test_a_new_enforced_case_the_head_run_fails_on_is_shown_and_is_not_a_pass` |
| Incompatible policies are identified | `test_compare.py::test_runs_made_or_judged_differently_are_never_set_side_by_side`; demo scenario 11 |
| Stale evidence cannot resolve a known defect | `test_resolve.py::test_evidence_that_is_not_about_this_case_as_it_is_now_is_refused`, `test_the_whole_life_of_a_known_defect_when_the_case_changes_on_the_way` |
| A change of execution context is visible | `test_context.py::test_a_changed_run_setting_is_seen_and_needs_an_acknowledgement_not_a_new_review`, `test_policy.py::test_run_settings_rewritten_since_the_baseline_are_noticed` |
| A grader regression fails the check | demo scenarios 2 and 8; `test_workflow.py::test_a_weakened_grader_fails_the_job_with_exit_code_1`; with real Harbor, see above |
| A corrected grader passes | demo scenario 9; `test_workflow.py::test_a_fix_to_a_grader_passes_and_the_comparison_calls_it_fixed` |
| Missing Docker cannot claim an integration success | `test_repo.py::test_docker_tests_that_cannot_run_are_an_error_where_they_are_required`, `test_this_repositorys_docker_tests_cannot_pass_by_being_skipped`; `test_demo.py::test_a_recording_played_back_is_never_passed_off_as_a_trial_run_now` |
| Historical evidence survives the schema change | `test_compare.py::test_a_record_written_by_0_1_0_is_still_read_and_compared_with_another_of_its_kind`, `test_meta.py::test_a_record_written_by_0_1_0_can_still_be_exported`, `test_expectation.py::test_the_digest_of_a_case_without_an_expectation_is_what_0_1_0_signed`; the six real records |
| An export excludes restricted data | `test_meta.py::test_the_exported_copy_keeps_the_verdicts_and_drops_what_is_private`, `test_the_exported_copy_names_no_folder_on_this_machine`, `test_an_edited_record_cannot_carry_text_of_its_own_into_an_export` |
| The review-integrity protections still work | all of `test_review.py`; `test_policy.py::test_a_copy_of_a_reviewed_case_is_not_a_reviewed_case`; demo scenarios 12 and 13 |

## Before this could be a release

- [x] Version is 0.2.0 in `pyproject.toml` and `gradelock --version`
- [x] Changelog, migration guide, install notes, contribution guide
- [x] Wheel builds, installs clean, and runs outside the source tree
- [x] Wheel and source archive hold no benchmark file and nothing private
- [x] Fast tests, lint and format pass locally; coverage above the 90 per cent floor
- [x] Files written by 0.1.0 are still read, and a 0.1.0 review is still current
- [x] CI green on GitHub at `40e6a8c` (pull request 2); the commits after it change documents only
- [ ] The example workflow run once on GitHub (needs a repository to run it in)
- [ ] At least one real case reviewed by a person and replayed with 0.2.0
- [x] `demo --docker` clean on this machine at `c27daab` (9 of 9)
- [x] `demo --docker` clean on a CI runner for this version (9 of 9, in that same run)
- [ ] An author in the package metadata, and a decision on PyPI (the name is not reserved)
- [ ] A tag and a GitHub release, by the owner

## Limits that remain

The full list is in the README. The ones this version does not change:

- No person has reviewed a real case, so nothing real is enforced.
- A results file is not signed. `cases resolve --results` checks that a record is about
  the case as it is now, and cannot check that the record is genuine.
- A review does not prove who signed it.
- The image a trial ran in is not identified. All 89 Terminal-Bench 2.1 tasks at the
  pinned commit name their image by tag.
- A test report shows what a test runner reported, and cannot show that a test's body ran.
- A case that names a test must be updated when that test is renamed.
- Harbor's short time limits turn a busy machine into undetermined results.
