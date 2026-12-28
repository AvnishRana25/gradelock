# Trying Gradelock on a benchmark you maintain

For a maintainer of a Harbor-format benchmark whose graders give 0 or 1. It takes one task you know had a grader defect, and about an hour. Nothing is uploaded anywhere.

The six tasks in [`src/gradelock/examples/`](../src/gradelock/examples/) are original, MIT-licensed and safe to copy: each has an instruction, an environment, a grader, a reference solution, correct alternatives and wrong solutions. Run `uv run gradelock demo --docker --task schema-migrate` to see them judged before trying your own.

## Keep benchmark material out of public git

A case is a working solution, and a wrong one that passes is a working exploit. Task files of some benchmarks also ask to be kept out of training data. Keep task checkouts, cases and results in a folder that git ignores (this repository uses `.gradelock/`) or in a private repository, until the grader is fixed and the licence allows otherwise.

## 1. Pin what you test

Write the commit down. Every verdict is about one commit of the tasks, one Harbor release and one Gradelock release, and the results file records all three.

```bash
git clone https://github.com/harbor-framework/terminal-bench-2-1 .gradelock/tasksets/terminal-bench-2-1
git -C .gradelock/tasksets/terminal-bench-2-1 checkout 12b7565679ce5006230b820666353673a133db93
```

That is the set and commit used for the real-task numbers in [PLAN.md](PLAN.md). It needs Docker, Python 3.12, uv, git 2.38 or newer and network access while images build. Only Harbor 0.31.0 is tested.

## 2. Write the cases, and have a person review them

One wrong solution the grader accepted, and one correct solution that works differently from the reference. Without the second, a stricter grader looks like a better one.

```bash
uv run gradelock cases new .gradelock/cases my-task/accepts-empty-output \
  --taskset .gradelock/tasksets/terminal-bench-2-1 --validity invalid \
  --requirement "The sentence of the instruction it breaks." \
  --justification "What it does instead." --solve draft.sh
uv run gradelock cases review .gradelock/cases my-task/accepts-empty-output --reviewer "Your Name"
```

The reviewer reads the claim against the instruction, not against the grader. An assistant may draft a case; only a person marks it reviewed.

## 3. Replay, and compare a fix

```bash
uv run gradelock replay .gradelock/cases --taskset .gradelock/tasksets/terminal-bench-2-1 --build
uv run gradelock compare .gradelock/cases --taskset .gradelock/tasksets/terminal-bench-2-1 --build \
  --base 12b7565679ce5006230b820666353673a133db93 --head my-fix-branch
```

Exit code 2 means something could not be determined, not that a solution was rejected: read the reason before believing anything else in the run.

## 4. Share a result without the material

```bash
uv run gradelock export results.json --output summary.json
```

The export holds case names, claims, outcomes, digests and versions. It leaves out solution text, test names, logs and folders of your machine. Case and task names remain, so check them before publishing.

## What each kind of evidence is worth

| Kind | Who stands behind the claim | Say it is |
|---|---|---|
| `synthetic` | whoever wrote the task and the solution together | a test of the tool, not of a benchmark |
| `proposed` | nobody yet | a draft: run and reported, never failing a check |
| `reviewed` by the case's author or an owner of the tool | one person | reviewed, not independently |
| `reviewed` by a maintainer who did not write it | one person, independent | independently reviewed. No case here is |

## Proposing it upstream

Start with one defect you can show, not with the tool: the instruction's sentence, a solution that breaks it and gets full marks, and a correct one that must keep passing. Search the existing issues first. Ask whether maintainers want solution scripts in the repository (left out of the published task with `.harborignore`), in a separate private one, or not at all, before sending files. A person writes the comment; some projects, Terminal-Bench among them, require it. Harbor's own drafts in this area are listed in [PLAN.md](PLAN.md#upstream-route).
