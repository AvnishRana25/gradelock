"""The example workflow's own scripts, run as written against a small benchmark repository.

What this is: every `run:` block of docs/examples/grader-check.yml, executed by bash in the
order the job lists them, in a temporary git repository built from the bundled example task.
The repository is checked out the way GitHub checks out a pull request: at a merge of the
pull request into the base branch. Harbor is stood in for by a `uvx` that runs the task's
solution and its grader as local processes, there and then (tests/examples_lab.py). The
workflow asks for fresh trials, so a recording played back would be refused, as it should be.

What this is not: a GitHub Actions run. The `uses:` steps are skipped, and so is the step
that installs Gradelock from the network. `${{ }}` expressions are not evaluated: the test
sets the values they would give. Of `if:` only "runs after a failure too" is honoured.
And no trial here ran in a container: this shows what the workflow does with verdicts, and
is no evidence about any grader under Harbor.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

from gradelock import demo
from gradelock.cli import main

WORKFLOW = yaml.safe_load((Path(__file__).parent.parent / "docs" / "examples" / "grader-check.yml").read_text())
TASK = "csv-dedupe"
# It downloads, so the Gradelock under test is put on PATH instead. One test runs it by itself, from a wheel.
NOT_RUN_HERE = ("Install Gradelock",)
BASH = ("bash", "--noprofile", "--norc", "-eo", "pipefail", "-c")  # what `shell: bash` means on a runner
ROOT = Path(__file__).parent.parent
LOCK_CHECK = "The lock file in this pull request lists exactly its cases"
REPLAY = "Replay every case against the graders in this pull request"
COMPARE = "What changed between the two"
NEW_TASKS = "Tasks this pull request adds must come with a case"
STEP_TIMEOUT_SEC = 120
GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "A. Contributor",
    "GIT_AUTHOR_EMAIL": "contributor@example.test",
    "GIT_COMMITTER_NAME": "A. Contributor",
    "GIT_COMMITTER_EMAIL": "contributor@example.test",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}
# Stands in for `uvx --from harbor==<version> harbor`. Told to, it interrupts the replay that started it.
FAKE_UVX = """#!/bin/sh
if [ -n "$HARBOR_INTERRUPTS" ]; then kill -INT "$PPID"; sleep 5; exit 130; fi
shift 3
exec "{python}" -P "{lab}" "$@"
"""


@dataclass(frozen=True)
class JobRun:
    relevant: bool  # what the first job decided: does the pull request touch a task or a case?
    steps: dict[str, int]  # the exit code of each script that ran, by step name
    failed: bool  # what GitHub would show: a step failed, and it was not one that is allowed to
    summary: str  # the job summary the steps wrote
    temp: Path

    def record(self, side: str) -> dict:
        (results,) = (self.temp / "gradelock" / side).glob("*/results.json")
        return json.loads(results.read_text())

    def outcomes(self, side: str = "head") -> dict[str, str]:
        return {row["case_id"].split("/")[1]: row["outcome"] for row in self.record(side)["results"]}

    def comparison(self) -> dict:
        return json.loads((self.temp / "gradelock" / "comparison.json").read_text())


def git(repo: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *arguments], capture_output=True, text=True, env={**os.environ, **GIT_IDENTITY}
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def grade_with(repo: Path, variant: str) -> None:
    """Swap the task's grader for one of the bundled ones."""
    tests = repo / "tasks" / TASK / "tests"
    if variant == "sound":
        shutil.copyfile(demo.EXAMPLES / "tasks" / TASK / "tests" / "checks.py", tests / "checks.py")
    elif variant == "broken":
        shutil.copyfile(demo.EXAMPLES / "graders" / "broken.sh", tests / "test.sh")
    else:
        shutil.copyfile(demo.EXAMPLES / "graders" / TASK / f"{variant}.py", tests / "checks.py")


def lock(repo: Path) -> None:
    assert main(["cases", "lock", str(repo / "cases")]) == 0


def case_file(repo: Path, case: str) -> Path:
    return repo / "cases" / TASK / case / "case.toml"


@pytest.fixture
def benchmark(tmp_path: Path) -> Callable[..., Path]:
    """A benchmark repository with one task, its three cases and their lock file, committed on `main`."""

    def build(grader: str = "sound", prepare: Callable[[Path], None] = lambda repo: None) -> Path:
        repo = tmp_path / "benchmark"
        compiled = shutil.ignore_patterns("__pycache__")
        shutil.copytree(demo.EXAMPLES / "tasks" / TASK, repo / "tasks" / TASK, ignore=compiled)
        shutil.copytree(demo.EXAMPLES / "cases" / TASK, repo / "cases" / TASK, ignore=compiled)
        (repo / "README.md").write_text("A benchmark.\n")
        grade_with(repo, grader)
        prepare(repo)
        lock(repo)
        git(repo, "init", "--quiet", "--initial-branch", "main")
        git(repo, "add", "--all")
        git(repo, "commit", "--quiet", "--message", "The benchmark as it stands")
        return repo

    return build


@pytest.fixture(scope="session")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """This checkout built as a wheel, which installs without a network: Gradelock depends on nothing."""
    if shutil.which("uv") is None:
        pytest.skip("uv is not installed, so the install step cannot be run")
    out = tmp_path_factory.mktemp("wheel")
    subprocess.run(["uv", "build", "--quiet", "--wheel", "--out-dir", str(out), str(ROOT)], check=True)
    (built,) = out.glob("gradelock-*.whl")
    return built


def pull_request(repo: Path, change: Callable[[Path], None]) -> None:
    """Commit `change` on the pull request's branch, and check out its merge into `main` as GitHub does."""
    branches = git(repo, "branch", "--list", "change")
    git(repo, "checkout", "--quiet", *(["change"] if branches else ["-b", "change", "main"]))
    change(repo)
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--message", "A change")
    git(repo, "checkout", "--quiet", "--detach", "main")
    git(repo, "merge", "--quiet", "--no-ff", "--message", "Merge of the pull request into main", "change")


def _exported(env_file: Path) -> dict[str, str]:
    """What earlier steps wrote to $GITHUB_ENV, in its simple NAME=value form."""
    lines = env_file.read_text().splitlines() if env_file.is_file() else []
    return dict(line.split("=", 1) for line in lines if "=" in line)


def _run_job(job: dict, repo: Path, env: dict[str, str]) -> tuple[dict[str, int], bool]:
    codes: dict[str, int] = {}
    failed = False
    for step in job["steps"]:
        name = step.get("name") or step.get("id")
        if "run" not in step or name in NOT_RUN_HERE:
            continue
        if failed and "!cancelled()" not in str(step.get("if", "")):
            continue  # once a step has failed, GitHub skips every later step that does not ask to run anyway
        assert WORKFLOW["defaults"]["run"]["shell"] == "bash"  # which is what makes it -e and -o pipefail
        done = subprocess.run(
            [*BASH, step["run"]],
            cwd=repo,
            env={**env, **_exported(Path(env["GITHUB_ENV"]))},
            capture_output=True,
            text=True,
            timeout=STEP_TIMEOUT_SEC,
        )
        codes[name] = done.returncode
        failed = failed or (done.returncode != 0 and not step.get("continue-on-error"))
    return codes, failed


def run_workflow(repo: Path, tmp_path: Path, labels: tuple[str, ...] = (), **settings: str) -> JobRun:
    """Run both jobs on what is checked out. `settings` replace values from the workflow's own `env:`.

    The example cases are marked synthetic, so unless a test says otherwise the review
    requirement is emptied, as the workflow tells a repository of examples to do.
    """
    temp = tmp_path / f"runner-{len(list(tmp_path.glob('runner-*')))}"
    shims = temp / "bin"
    shims.mkdir(parents=True)
    (shims / "uvx").write_text(FAKE_UVX.format(python=sys.executable, lab=Path(__file__).parent / "examples_lab.py"))
    (shims / "uvx").chmod(0o755)
    literal = {name: value for name, value in WORKFLOW["env"].items() if "${{" not in value}
    env = {
        **GIT_IDENTITY,
        **literal,
        "REVIEW_RULE": "",
        "PATH": os.pathsep.join([str(shims), str(Path(sys.executable).parent), os.environ["PATH"]]),
        "HOME": str(temp),
        "RUNNER_TEMP": str(temp),
        "GITHUB_ENV": str(temp / "env"),
        "GITHUB_OUTPUT": str(temp / "output"),
        "GITHUB_STEP_SUMMARY": str(temp / "summary.md"),
        # The two values the workflow takes from expressions.
        "EVENT_BASE_SHA": git(repo, "rev-parse", "main"),
        "PR_LABELS": json.dumps(list(labels), indent=2),
        **settings,
    }
    first, _ = _run_job(WORKFLOW["jobs"]["changes"], repo, env)
    assert set(first.values()) == {0}
    relevant = "relevant=true" in (temp / "output").read_text()
    (temp / "env").unlink()  # a new job starts with a new environment
    steps, failed = _run_job(WORKFLOW["jobs"]["replay"], repo, env) if relevant else ({}, False)
    summary = (temp / "summary.md").read_text() if (temp / "summary.md").is_file() else ""
    return JobRun(relevant, steps, failed, summary, temp)


def approval_asked_for(run: JobRun) -> str:
    """The label the job summary tells a maintainer to add."""
    (label,) = set(re.findall(r"`(gradelock-baseline:[0-9a-f]{24})`", run.summary))
    return label


def without_context(entry: dict) -> dict:
    return {key: value for key, value in entry.items() if key not in ("context_sha256", "excused_until")}


def reword(repo: Path, case: str) -> None:
    """Change what a case claims, sign it again and write the lock again: a deliberate change to a case."""
    path = case_file(repo, case)
    path.write_text(path.read_text().replace('justification = "', 'justification = "Reworded. ', 1))
    notes = "Written together with the task, for the demo. Nobody had to judge this claim."
    assert main(["cases", "review", str(repo / "cases"), f"{TASK}/{case}", "--synthetic", "--notes", notes]) == 0
    lock(repo)


def test_the_workflow_asks_for_no_secret_and_no_write_access() -> None:
    """A pull request from a fork runs its own Dockerfile and grader in this job."""
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert "pull_request" in WORKFLOW[True] and "pull_request_target" not in WORKFLOW[True]  # YAML reads `on` as true
    text = json.dumps(WORKFLOW)
    assert "secrets." not in text
    for job in WORKFLOW["jobs"].values():
        checkout = next(step for step in job["steps"] if "actions/checkout@" in step.get("uses", ""))
        assert checkout["with"]["persist-credentials"] is False
        assert all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"]) for step in job["steps"] if "uses" in step)
        # Nothing from the event is pasted into a script: it could carry a command.
        assert all("${{" not in step["run"] for step in job["steps"] if "run" in step)


def test_a_grader_rewritten_without_changing_what_it_checks_passes(benchmark: Callable, tmp_path: Path) -> None:
    repo = benchmark()
    pull_request(repo, lambda repo: grade_with(repo, "reworded"))

    run = run_workflow(repo, tmp_path)

    assert (run.relevant, run.failed, run.steps[REPLAY], run.steps[COMPARE]) == (True, False, 0, 0)
    assert set(run.outcomes().values()) == {"correct_accept", "correct_reject"}
    assert run.comparison()["summary"]["stable_correct"] == 4
    made = run.record("head")["execution"]
    assert (made["fresh_runs"], made["recorded_runs"], made["recordings"]) == (4, 0, "refused")  # trials made now


def test_a_weakened_grader_fails_the_job_with_exit_code_1(benchmark: Callable, tmp_path: Path) -> None:
    repo = benchmark()
    pull_request(repo, lambda repo: grade_with(repo, "weak"))

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[REPLAY], run.steps[COMPARE]) == (True, 1, 1)
    assert run.outcomes()["keeps-last"] == "false_accept"
    assert "REGRESSION" in run.summary and f"{TASK}/keeps-last" in run.summary


def test_a_grader_that_rejects_a_valid_alternative_fails_with_exit_code_1(benchmark: Callable, tmp_path: Path) -> None:
    repo = benchmark()
    pull_request(repo, lambda repo: grade_with(repo, "strict"))

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[REPLAY]) == (True, 1)
    assert run.outcomes()["awk-no-final-newline"] == "false_reject"


def test_a_fix_to_a_grader_passes_and_the_comparison_calls_it_fixed(benchmark: Callable, tmp_path: Path) -> None:
    repo = benchmark(grader="weak")
    pull_request(repo, lambda repo: grade_with(repo, "sound"))

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[REPLAY], run.steps[COMPARE]) == (False, 0, 0)
    assert run.outcomes("base")["keeps-last"] == "false_accept"
    assert (run.comparison()["summary"]["fixed"], run.comparison()["summary"]["regressions"]) == (1, 0)


def test_a_removed_case_fails_until_a_maintainer_approves_that_inventory(benchmark: Callable, tmp_path: Path) -> None:
    repo = benchmark()

    def remove(repo: Path) -> None:
        shutil.rmtree(repo / "cases" / TASK / "keeps-last")
        lock(repo)

    pull_request(repo, remove)

    refused = run_workflow(repo, tmp_path)
    approved = run_workflow(repo, tmp_path, labels=("bug", approval_asked_for(refused)))

    assert (refused.failed, refused.steps[LOCK_CHECK], refused.steps[REPLAY]) == (True, 0, 2)
    assert "in the baseline and no longer among the cases: csv-dedupe/keeps-last" in refused.summary
    assert (approved.failed, approved.steps[REPLAY]) == (False, 0)
    assert "A maintainer approved exactly this inventory" in approved.summary


def test_a_reviewed_case_altered_without_a_new_review_fails(benchmark: Callable, tmp_path: Path) -> None:
    repo = benchmark()

    def alter(repo: Path) -> None:
        solution = repo / "cases" / TASK / "keeps-last" / "solve.sh"
        solution.write_text(solution.read_text() + "# and one more line\n")
        lock(repo)  # the lock is honest about it: the case's review no longer counts

    pull_request(repo, alter)

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[LOCK_CHECK], run.steps[REPLAY]) == (True, 0, 2)
    assert run.outcomes()["keeps-last"] == "stale"


def test_a_lock_file_that_does_not_list_the_cases_stops_the_job_before_any_replay(
    benchmark: Callable, tmp_path: Path
) -> None:
    repo = benchmark()
    cases = repo / "cases" / TASK
    pull_request(repo, lambda repo: shutil.copytree(cases / "keeps-last", cases / "keeps-last-again"))

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[LOCK_CHECK]) == (True, 2)
    assert REPLAY not in run.steps


@pytest.mark.parametrize("name", ["ini-merge", "-n", "-e", "tâche"])
def test_a_new_task_with_no_case_fails(benchmark: Callable, tmp_path: Path, name: str) -> None:
    """Whatever it is called. Seen in review: a task folder named -n was swallowed by `echo` and needed no case."""
    repo = benchmark()
    new_task = demo.EXAMPLES / "tasks" / "ini-merge"
    pull_request(repo, lambda repo: shutil.copytree(new_task, repo / "tasks" / name))

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[REPLAY]) == (True, 2)
    assert (run.temp / "required-tasks").read_text() == f"{name}\n"
    assert f"task {name} has no enforced" in "".join(run.record("head")["policy_problems"])
    assert set(run.outcomes().values()) == {"correct_accept", "correct_reject"}  # the cases themselves are fine


def test_a_task_that_is_renamed_is_a_new_task_and_needs_a_case(benchmark: Callable, tmp_path: Path) -> None:
    """Seen in review: git reports a moved folder as a rename, and nothing was 'added'."""
    uncovered = demo.EXAMPLES / "tasks" / "ini-merge"
    repo = benchmark(prepare=lambda repo: shutil.copytree(uncovered, repo / "tasks" / "old-name"))
    pull_request(repo, lambda repo: shutil.move(repo / "tasks" / "old-name", repo / "tasks" / "new-name"))

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[REPLAY]) == (True, 2)
    assert (run.temp / "required-tasks").read_text() == "new-name\n"


def test_the_replay_is_not_skipped_when_the_job_before_it_fails() -> None:
    """Seen in review: a skipped job satisfies a required check, and a pull request can make the first job
    fail (a file name too long to check out). Not executed here: this is an Actions expression."""
    condition = WORKFLOW["jobs"]["replay"]["if"]

    assert "!cancelled()" in condition and "needs.changes.result != 'success'" in condition
    assert "needs.changes.outputs.relevant == 'true'" in condition


def test_installing_gradelock_reads_no_configuration_from_the_pull_request(tmp_path: Path, wheel: Path) -> None:
    """Seen in review: uv read a `uv.toml` from the checkout, and one that names its own package index and
    build tools replaces Gradelock itself. The step is run here as written, beside a `uv.toml` that uv
    cannot even parse: it must never be opened."""
    checkout, runner = tmp_path / "checkout", tmp_path / "runner"
    checkout.mkdir()
    runner.mkdir()
    (checkout / "uv.toml").write_text("this is [not toml\n")
    (checkout / "pyproject.toml").write_text('[tool.uv]\nno-index = true\nfind-links = ["planted"]\n')
    install = next(step for step in WORKFLOW["jobs"]["replay"]["steps"] if step.get("name") == "Install Gradelock")
    env = {
        **{key: value for key, value in os.environ.items() if not key.startswith(("UV_", "VIRTUAL_ENV"))},
        **{key: str(value) for key, value in WORKFLOW["env"].items() if "${{" not in str(value)},
        "GRADELOCK": str(wheel),
        "RUNNER_TEMP": str(runner),
        "GITHUB_PATH": str(runner / "path"),
    }

    done = subprocess.run([*BASH, install["run"]], cwd=checkout, env=env, capture_output=True, text=True)

    assert done.returncode == 0, done.stderr
    assert WORKFLOW["env"]["UV_NO_CONFIG"] == "1"  # for the `uvx` Gradelock starts Harbor with, too
    assert all("--no-config" in line for line in install["run"].splitlines() if line.strip().startswith("uv "))
    installed = subprocess.run(
        [str(runner / "gradelock-venv" / "bin" / "gradelock"), "--version"], capture_output=True, text=True
    )
    assert installed.stdout.startswith("gradelock ")


def test_a_known_defect_that_was_recorded_as_fixed_and_returns_fails(benchmark: Callable, tmp_path: Path) -> None:
    def defect_found_and_fixed(repo: Path) -> None:
        path = case_file(repo, "keeps-last")
        path.write_text(
            path.read_text().replace("\n[task]\n", '\n[known_defect]\nurl = "https://example.test/1"\n\n[task]\n')
        )
        fixed = ["cases", "resolve", str(repo / "cases"), f"{TASK}/keeps-last", "--by", "A. Maintainer"]
        assert main([*fixed, "--manual", "--reason", "The grader checks which row is kept again."]) == 0

    repo = benchmark(prepare=defect_found_and_fixed)
    pull_request(repo, lambda repo: grade_with(repo, "weak"))

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[REPLAY]) == (True, 1)
    (row,) = (row for row in run.record("head")["results"] if row["case_id"] == f"{TASK}/keeps-last")
    assert (row["status"], row["outcome"]) == ("FAIL", "false_accept") and "it is back" in row["reason"]


def test_an_approval_is_of_one_inventory_and_a_later_change_voids_it(benchmark: Callable, tmp_path: Path) -> None:
    """A change to a case needs a person. Their approval names the lock file they read, and no other."""
    repo = benchmark()
    pull_request(repo, lambda repo: reword(repo, "case-sensitive"))

    refused = run_workflow(repo, tmp_path)
    label = approval_asked_for(refused)
    approved = run_workflow(repo, tmp_path, labels=(label,))
    pull_request(repo, lambda repo: reword(repo, "keeps-last"))  # the author pushes again after the approval
    later = run_workflow(repo, tmp_path, labels=(label,))

    assert (refused.failed, refused.steps[REPLAY]) == (True, 2) and "changed since the baseline" in refused.summary
    assert (approved.failed, approved.steps[REPLAY]) == (False, 0)
    assert (later.failed, later.steps[REPLAY]) == (True, 2)
    assert approval_asked_for(later) != label
    assert len(label) <= 50  # GitHub's limit on a label's length is not confirmed here; 50 is the one often given


def test_an_interrupted_replay_is_never_a_pass_and_leaves_no_record(benchmark: Callable, tmp_path: Path) -> None:
    repo = benchmark()
    pull_request(repo, lambda repo: grade_with(repo, "reworded"))

    run = run_workflow(repo, tmp_path, HARBOR_INTERRUPTS="1")

    assert (run.failed, run.steps[REPLAY]) == (True, 2)
    assert not list((run.temp / "gradelock").glob("*/*/results.json"))
    assert run.steps[COMPARE] != 0 and "pass" not in run.summary


def test_a_grader_that_gives_no_evidence_is_neither_passed_nor_called_a_regression(
    benchmark: Callable, tmp_path: Path
) -> None:
    """The comparison has too little to go on: reward 0 from a grader that ran no test is not a rejection."""
    repo = benchmark()
    pull_request(repo, lambda repo: grade_with(repo, "broken"))

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[REPLAY], run.steps[COMPARE]) == (True, 2, 2)
    counts = run.comparison()["summary"]
    assert (counts["inconclusive"], counts["regressions"], counts["stable_correct"]) == (4, 0, 0)


@pytest.mark.parametrize(
    ("grader", "evidence"), [("merged", "required_test_missing"), ("unrelated", "unrelated_failure")]
)
def test_a_rejection_that_is_not_through_the_test_a_case_names_fails(
    benchmark: Callable, tmp_path: Path, grader: str, evidence: str
) -> None:
    """The reward is still 0 for the wrong solution. What is gone is the evidence that it is 0 for the right reason."""
    repo = benchmark()
    pull_request(repo, lambda repo: grade_with(repo, grader))

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[REPLAY], run.steps[COMPARE]) == (True, 2, 2)
    (row,) = (row for row in run.record("head")["results"] if row["case_id"] == f"{TASK}/keeps-last")
    assert (row["outcome"], row["target_evidence"]) == ("inconclusive", evidence)


def test_run_settings_changed_together_with_their_own_record_answer_to_the_base_lock(
    benchmark: Callable, tmp_path: Path
) -> None:
    """A case's [context] is not signed. The change that raises a limit could also rewrite the record of it."""
    repo = benchmark()

    def raise_the_limit(repo: Path) -> None:
        task_toml = repo / "tasks" / TASK / "task.toml"
        task_toml.write_text(task_toml.read_text().replace("memory_mb = 256", "memory_mb = 4096"))
        acknowledged = ["cases", "revalidate", str(repo / "cases"), "--taskset", str(repo), "--by", "A. Contributor"]
        assert main(acknowledged) == 0
        lock(repo)

    pull_request(repo, raise_the_limit)

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[LOCK_CHECK], run.steps[REPLAY]) == (True, 0, 2)
    assert "run settings on record (its [context]) changed since the baseline" in run.summary


def test_a_lock_file_from_0_1_0_is_written_again_once_and_that_needs_no_approval(
    benchmark: Callable, tmp_path: Path
) -> None:
    """A lock written before 0.2.0 holds no run settings. The check asks for a new one; the old one is still
    a baseline, and what it does not hold is not called changed."""
    repo = benchmark()
    lock_file = repo / "cases" / "gradelock.lock.json"
    old = json.loads(lock_file.read_text())
    lock_file.write_text(
        json.dumps({**old, "cases": {name: without_context(entry) for name, entry in old["cases"].items()}})
    )
    git(repo, "commit", "--quiet", "--all", "--message", "The lock as 0.1.0 wrote it")

    pull_request(repo, lambda repo: grade_with(repo, "reworded"))
    left_as_it_was = run_workflow(repo, tmp_path)
    pull_request(repo, lock)
    written_again = run_workflow(repo, tmp_path)

    assert (left_as_it_was.failed, left_as_it_was.steps[LOCK_CHECK]) == (True, 2)
    assert (written_again.failed, written_again.steps[LOCK_CHECK], written_again.steps[REPLAY]) == (False, 0, 0)


def test_cases_nobody_reviewed_do_not_pass_where_the_workflow_requires_a_review(
    benchmark: Callable, tmp_path: Path
) -> None:
    """With the workflow's own setting. The example cases are synthetic: enforced, and never counted as reviewed."""
    repo = benchmark()
    pull_request(repo, lambda repo: grade_with(repo, "reworded"))

    run = run_workflow(repo, tmp_path, REVIEW_RULE=WORKFLOW["env"]["REVIEW_RULE"])

    assert (run.failed, run.steps[REPLAY]) == (True, 2)
    assert set(run.outcomes().values()) == {"correct_accept", "correct_reject"}


def test_a_pull_request_that_touches_no_task_and_no_case_skips_the_replay(benchmark: Callable, tmp_path: Path) -> None:
    repo = benchmark()
    pull_request(repo, lambda repo: (repo / "README.md").write_text("A better benchmark.\n"))

    run = run_workflow(repo, tmp_path)

    assert (run.relevant, run.steps, run.failed) == (False, {}, False)


def test_a_task_folder_named_across_two_lines_cannot_pass_for_two_tasks_that_have_cases(
    benchmark: Callable, tmp_path: Path
) -> None:
    """Seen in review: the names are written one to a line, so a folder called `csv-dedupe<line break>csv-dedupe`
    read as a task that already has cases, and the new task needed none."""
    repo = benchmark()
    new_task = demo.EXAMPLES / "tasks" / "ini-merge"
    pull_request(repo, lambda repo: shutil.copytree(new_task, repo / "tasks" / "csv-dedupe\ncsv-dedupe"))

    run = run_workflow(repo, tmp_path)

    assert run.failed and run.steps[NEW_TASKS] != 0 and REPLAY not in run.steps


def test_a_folder_that_takes_the_place_of_a_file_is_a_new_task(benchmark: Callable, tmp_path: Path) -> None:
    """Seen in review: the base branch had something of that name, which was all that was asked."""
    repo = benchmark(prepare=lambda repo: (repo / "tasks" / "later").write_text("soon\n"))

    def replace(repo: Path) -> None:
        (repo / "tasks" / "later").unlink()
        shutil.copytree(demo.EXAMPLES / "tasks" / "ini-merge", repo / "tasks" / "later")

    pull_request(repo, replace)

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[REPLAY]) == (True, 2)
    assert (run.temp / "required-tasks").read_text() == "later\n"


def test_a_file_added_beside_the_task_folders_is_not_a_task(benchmark: Callable, tmp_path: Path) -> None:
    repo = benchmark()
    pull_request(repo, lambda repo: (repo / "tasks" / "README.md").write_text("The tasks.\n"))

    run = run_workflow(repo, tmp_path)

    assert (run.relevant, run.failed) == (True, False)
    assert (run.temp / "required-tasks").read_text() == ""


def test_the_pull_request_does_not_choose_the_version_of_uv() -> None:
    """Seen in review, and not executed here: with no version given, the action that installs uv looks for
    one in the checkout's own `uv.toml` and `pyproject.toml` (its README, read on 26 Dec 2026)."""
    steps = WORKFLOW["jobs"]["replay"]["steps"]
    (setup,) = [step for step in steps if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")]

    assert re.fullmatch(r"\d+\.\d+\.\d+", setup["with"]["version"])


def test_a_task_brought_in_as_a_link_is_a_new_task(benchmark: Callable, tmp_path: Path) -> None:
    """Seen in review: git lists a link as one name under tasks/, which had just been ruled 'a file, not a task'."""
    repo = benchmark()

    def link(repo: Path) -> None:
        shutil.copytree(demo.EXAMPLES / "tasks" / "ini-merge", repo / "drafts" / "ini-merge")
        (repo / "tasks" / "linked").symlink_to("../drafts/ini-merge")

    pull_request(repo, link)

    run = run_workflow(repo, tmp_path)

    assert (run.failed, run.steps[REPLAY]) == (True, 2)
    assert (run.temp / "required-tasks").read_text() == "linked\n"


def test_the_action_that_installs_uv_keeps_its_cache_outside_the_checkout() -> None:
    """Not executed here. A cache folder named by the pull request's own files would be read by every later uv."""
    steps = WORKFLOW["jobs"]["replay"]["steps"]
    (setup,) = [step for step in steps if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")]

    assert setup["with"]["enable-cache"] is False
    assert setup["with"]["cache-local-path"].startswith("${{ runner.temp }}/")
