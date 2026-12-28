# Gradelock research notes

Checked on 25 Dec 2026. These projects change weekly, so re-check before relying on any of it.

How each fact was checked:

- **ran**: run on the development Mac; the logs are under `.gradelock/`.
- **read**: the source code, issue thread or README was read directly.
- **reported**: found by a research pass and not re-read; treat as a lead.

## The gap, in one paragraph

Finding grader bugs is well served: several tools already do it, some far more broadly than
Gradelock. The step after a bug is found is partly served too.
[KernelMind](https://github.com/ishan-nerlekar/KernelMind) keeps 22 wrong solutions for 12
Terminal-Bench 2.0 tasks (counted at commits `410a382` and `48a61a5`; its README says 24) and 8 more for
Terminal-Bench 4.0, one folder per case, and a script that replays them through
Harbor before and after a suggested test fix. The first research pass here missed it; it
was found on 25 Dec 2026 by following the author of issue #96. What is left for Gradelock
is narrower than first claimed:

- **A verdict that can be believed.** KernelMind's script reads the reward and the
  solution's exit code. When it checks a fix, a reward of 0 is the wanted result, so one
  run where the grader could not install its tools looks like the fix working. A grader
  wrote reward 0 without running a test 4 times in the first 159 runs here. Whether
  this changes any result KernelMind has published was not tested. Gradelock needs a test that the reference passed to have run and failed.
- **A stated claim per case, enforced.** Each case says valid or invalid, why, and against
  which instruction; the command exits 1 when the grader contradicts a reviewed claim.
  KernelMind's script prints a table for a person to read.
- **Valid solutions in the same set**, so a fix that starts rejecting correct work is caught.
- **A review bound to what was reviewed.** A reviewed case carries a digest of its solution
  files, its claim and the task's instruction and environment. Edit any of them and the
  review is void. [Aethens](https://github.com/beastrog/aethens) records where each label
  came from (`human`, `oracle` or `llm-unreviewed`); neither it nor KernelMind binds a
  label to the file contents (read: both READMEs).

No one of these ideas is new. What no other tool read here combines is all of them on
unmodified Harbor, for tasks whose grader runs inside the agent's container.

Terminal-Bench maintainers have asked for regression protection
([#2135](https://github.com/harbor-framework/terminal-bench/issues/2135), open) and have
not settled where such cases should live
([#2198](https://github.com/harbor-framework/terminal-bench/issues/2198), open). These four
points are a small addition to existing work, not a product. They may fit better as a
contribution to KernelMind or to Harbor than as a separate tool.

## What already exists

| Capability | Harbor and Terminal-Bench's own workflows | Other tools | Gradelock today |
|---|---|---|---|
| Discovery of grading mistakes | `/cheat` runs an AI agent told to cheat; results vary from run to run (read) | KernelMind: near-miss solutions and a model that reads the tests; 12 of 26 Terminal-Bench 2.0 tasks, filed as issues #92 to #103 (read: README). rlgate: 76 rules in six steps (read). EnvCheck: 82 published findings (read). nudi, BenchJack: AI attackers (reported) | Not its job. One experimental probe, measured in the plan |
| Mutation generation | None | rlgate removes each part of the fix, stubs and mutates it (read). graderproof mutates reference solutions (read). KernelMind uses mutants of the reference among its probes (read: README) | Step removal only, experimental |
| Known-invalid solution replay | Removed: `cheat/` folders were deleted and banned from task folders (PRs #2058, #2072, #2531; lint rule `no-cheat-dir`; read) | **KernelMind's `audit/disclosures/repro.sh` runs the reference and each stored wrong solution under Harbor, and again with the suggested fix applied (read: the script).** EnvCheck ships a reproduction script per finding, pinned to two commits (read). Aethens check C003 runs every solution in `candidates/valid` and `candidates/invalid` and exits 1, with its own runner; for Harbor tasks it only scans the files (read: README) | Yes, through Harbor itself |
| Known-valid alternative replay | None | KernelMind, for its own tasks: admitted only if a second correct fix passes (read: README). Aethens, own runner (read: README) | Yes |
| False-accept detection | `/validate` checks only "full solution scores 1, doing nothing scores 0" (read) | rlgate, EnvCheck, graderproof, nudi | Yes, for stored cases |
| False-reject detection | None | A hardening study found fixed graders rejecting 11 points more correct solutions (reported, arXiv 2606.08960) | Yes, for stored cases |
| Flakiness detection | `/flaky`, run by a maintainer on request (reported) | rlgate runs the baseline five times (read) | Reruns when a verdict surprises; `--repeat N` runs everything N times and reports counts; opposite verdicts are `flaky` |
| Expected verdict management | None. `harbor regrade` has no expected rewards (read in source) | KernelMind: implied by the mode it is run in, printed and not compared (read: the script). rlgate stores waivers for its own findings (read). EnvCheck stores expected rewards, with no compare step (read). Aethens stores a label and its source per candidate (read: README) | Yes: the case file, with a review digest |
| Automatic regression enforcement | None. `/regrade` is "advice, not a merge check" (reported). `harbor regrade` has no failing exit code (read) | KernelMind has a workflow file, `validate.yml`, for its own tasks (seen, not read); its replay script for Terminal-Bench has no failing exit code (read: the script). rlgate fails CI on its own rules (read). `kernelmind validate` gates its own tasks in both directions with its own Docker runner (read: README). Aethens has an Action for its own runner (read: README) | Exit code 1 on a confirmed wrong verdict; exit code 2 when nothing was enforced (`--ci`) or a case in the baseline was removed or weakened |
| Integration with existing CI | Maintainer slash-commands on pull requests, in `terminal-bench` only (read) | rlgate: GitHub Action and pre-commit hook (read). Aethens: GitHub Action (read: README) | A command with exit codes, a Markdown job summary, an Action, and example workflows for a benchmark repository. The Action has run on GitHub in one private trial |
| Maintenance overhead | None for maintainers | rlgate re-derives its checks each run, so little upkeep | High per case: a person must write and review each one, and re-review when the instruction changes |

Points that decide the design:

- **`harbor regrade` cannot do this job today.** `harbor job regrade` and `harbor trial
  regrade` re-grade recorded output only, take no expected reward, exit 0 when a reward
  changes, and refuse any task whose grader runs inside the agent's container: "Regrade needs
  separate-mode verifiers because the live agent environment no longer exists" (read in
  Harbor v0.31.0, `trial/regrade.py`). All 89 Terminal-Bench 2.1 tasks are that kind: none has a `tests/Dockerfile` (ran: counted).
- **KernelMind is the closest prior work.** Same case layout (`<task>/<case>/solve.sh`),
  same harness, four times the cases, and tested fixes. Two of Gradelock's six drafted
  cases are adapted from that author's published scripts. Its README says all 12 gaps are
  still present in Terminal-Bench 2.1.
  Apache-2.0. Its `repro.sh` runs `harbor trial start -a oracle` and prints a table; its
  only non-zero exit is for Harbor not being installed, never for a verdict (read: the
  script, again at commit `48a61a5`). `gradelock cases import-kernelmind` reads that
  folder layout and drafts one `proposed` case per solution. Run on KernelMind's checkout
  at `48a61a5`, it imported 21 of the 22 solutions. Ten were replayed on five tasks at the
  pinned 2.1 commit: nine get full marks, as that README says; the published script for
  `configure-git-webserver` is rejected, because it makes an account called `git` and the
  2.1 grader uses `user` (ran; see the plan). The reproductions confirm KernelMind's
  findings and add nothing new to them.
- **rlgate overlaps most of the original plan.** It reads Harbor tasks, removes parts of the
  reference solution, gates CI and stores waivers. It grades with its own runner, and its
  README describes no set of human-reviewed solutions. Building a second general audit tool
  would be pointless. Its findings could feed Gradelock cases.
- **Aethens is the closest in idea.** Labelled valid and invalid candidates, a recorded
  label source, exit code 1 and a GitHub Action (read: README, v0.4.1, Apache-2.0). It
  runs candidates with its own runner and does not replay through Harbor.
- **Draft Harbor PR #3598, "add cases to test verifiers"**, is the nearest upstream work
  (read: open, still a draft, last updated 9 Oct 2026; it works only inside the RewardKit
  library and grades a stored directory). If it
  lands and grows, Gradelock should become a contribution to it.
- **Terminal-Bench 2.1 has an open pull request that adds verifier regression tests and a
  CI job for them** ([#241](https://github.com/harbor-framework/terminal-bench-2-1/pull/241),
  open since 29 Sep 2026, no review; read: its description, not its diff). It unit-tests
  one task's verifier by calling it with made-up program output. That is a different
  method from replaying a stored solution through Harbor, aimed at the same gap, inside
  the benchmark's own repository.
- **On #2135 itself** a contributor reported checking one stored cheat against two
  versions of a task by hand, and offered a RewardKit check that a named test really ran
  (comments of 23 and 24 Oct 2026). No pull request is linked to the issue, and none for
  that check was found in Harbor (searched 25 Dec 2026).
- **Published numbers argue against step removal.** In the Veritas paper's appendix B
  (arXiv 2611.13336, reported), graders accepted 44 of 133 shortened or corrupted solutions,
  and 34 of those 44 were still correct. Most suspects are false alarms.

Not verified: what the maintainers intend for #3598 or #241, and whether anyone wants an
outside tool.

Terminal-Bench's contribution guide (read 25 Dec 2026) asks that issues, pull request
descriptions and comments be written by a person, with the first and the last draft
theirs, that agent use be disclosed with tools and models, and that a bug be understood
and checked by the person before it is reported. Anything Gradelock's owner posts there
has to meet that.

Open fixes upstream for tasks that have cases here, as of 25 Dec 2026, none merged:
`configure-git-webserver` [#37](https://github.com/harbor-framework/terminal-bench-2-1/pull/37),
`regex-log` [#263](https://github.com/harbor-framework/terminal-bench-2-1/pull/263),
`db-wal-recovery` [#3](https://github.com/harbor-framework/terminal-bench-2-1/pull/3).
Only #37 has been replayed against.

## Known grader defects used here

The cases drafted here for `configure-git-webserver` come from these three sources. None
has been fixed in Terminal-Bench 2.1.

| Report | The flaw | State |
|---|---|---|
| [terminal-bench-2-1 #133](https://github.com/harbor-framework/terminal-bench-2-1/issues/133) | The grader does not stop when its SSH clone or push fails, and passes if the page already says "hello world" | Open. Fix proposed in [PR #37](https://github.com/harbor-framework/terminal-bench-2-1/pull/37), not merged |
| A comment on #133 (25 Sep 2026) | The grader needs a `user` account and installs its key in `/home/user/.ssh`, while the instruction says login "will be set up" for the solver. The commenter's solver created no account and was rejected. The case here is a variant: the account exists with its home elsewhere | Open. PR #37 does not address it |
| [terminal-bench-2 #95](https://github.com/harbor-framework/terminal-bench-2/issues/95) | A hook that ignores the push and writes a fixed "hello world" passes | Open, reported against version 2.0 |

A second task, `db-wal-recovery`, has one open report, reproduced here on 25 Dec 2026:
[terminal-bench-2 #96](https://github.com/harbor-framework/terminal-bench-2/issues/96). The
grader reads only the answer file, so a solution that never repairs the database passes.

Issues #92, #93, #95, #96 and #101 in terminal-bench-2 come from KernelMind's audit,
described above; all five were open on 25 Dec 2026 (read). The wrong solutions, the issue
texts and the suggested test fixes are kept in that repository. Its scripts for
`git-leak-recovery` (#93), `openssl-selfsigned-cert` (#101), `regex-log` (#92) and
`db-wal-recovery` (#96) were replayed here unchanged and get full marks (ran).

Open reports on other tasks, not run here: `git-multibranch`
([terminal-bench #2172](https://github.com/harbor-framework/terminal-bench/issues/2172), fix
proposed in PR #2466), `sanitize-git-repo`
(terminal-bench-2-1 #239, a false reject), `fix-git` (#261, the image no longer builds;
seen here too).

**None of the reproduced defects can be found by removing a step from the reference
solution.** Each needs a different wrong solution. Measured on 6 tasks; see the plan.

## The task set and the harness

- [terminal-bench-2-1](https://github.com/harbor-framework/terminal-bench-2-1), pinned at
  `12b7565679ce5006230b820666353673a133db93`, Apache-2.0. 89 tasks; 68 ask for 2 GB of memory
  or less (ran: counted). Every file carries a marker asking that it stay out of AI training data.
- Harbor v0.31.0 is run with `uvx`, not installed. It grades even when the solution
  failed to start, timed out or exited with an error, and records which in
  `exception_info` and `reward_valid` (read in `models/trial/error_policy.py`). A tool that
  reads only the reward will mistake those runs for rejections.
- Graders download uv and Python from the network on every run. When that download fails,
  `test.sh` still writes reward 0 (ran: seen on 25 Dec 2026; see the plan).

## Other tools, briefly

| Tool | What it is |
|---|---|
| [KernelMind](https://github.com/ishan-nerlekar/KernelMind) | Agent tasks whose graders are checked with correct and wrong solutions, plus an audit of Terminal-Bench 2.0 and 4.0 graders with stored wrong solutions, suggested fixes and a Harbor replay script. Apache-2.0 (read: README and `repro.sh`; its code beyond that was not read) |
| [rlgate](https://github.com/deepak-foundryai/rlgate) | A six-step audit of a task with 76 rules, mutation, waivers, exit codes and a GitHub Action. MIT (read) |
| [envcheck-findings](https://github.com/tokenless-ai/envcheck-findings) | Tokenless's published findings, each with a reproduction script and expected rewards. Its inputs could be imported as cases (read) |
| [Aethens](https://github.com/beastrog/aethens) | Checks verifiers for being broken, flaky or gameable. Check C003 replays labelled valid and invalid candidates, records each label's source, and has an Action. Own runner. Apache-2.0. Closest in idea (read: README) |
| [graderproof](https://github.com/raj200501/graderproof) | Mutation testing of graders, judged by a model. Reports 15 of 40 sampled HumanEval graders accepting a broken solution (read) |
| nudi (`standardnormal-ai/nudi`), [BenchJack](https://github.com/benchjack/benchjack) | AI agents that attack tasks (reported) |

## What is unproven

- That Gradelock adds enough to KernelMind's replay script, or to Aethens, to deserve to be a separate tool.
- That anyone would pay for this, or adopt it. There is no evidence either way.
- That maintainers want cases kept outside the task folder.
- That the replay engine works widely. Five real tasks have cases, sixteen drafts in all
  and ten of them KernelMind's scripts, from one benchmark; two of the tasks were run again
  with 0.3.0. Beside them are six synthetic example tasks written for this repository ([BENCHMARK.md](BENCHMARK.md)).
- That the check works where it matters: one case is enforced on one real task, by this
  project's owner, and no merged grader change has been shown flipping a case.
- That the action works in a real benchmark's repository. It has run on GitHub in one
  private trial with a synthetic task ([CI.md](CI.md#the-first-runs-on-github)), and never on
  a fork's pull request. This repository's own CI has passed for each version, with real
  Harbor on a Linux runner; no real benchmark task has been replayed on Linux.
- That the KernelMind importer's drafts are worth reviewing: none has its requirement written.
- That a person can review a case quickly, or without help. Five have been, on one day, with
  an AI assistant presenting each; no review has been timed.
- That results on a locally built ARM image match the published AMD64 image for these cases.
