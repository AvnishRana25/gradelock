# Installing Gradelock

Gradelock is not on PyPI. [Version 0.3.0](https://github.com/AvnishRana25/gradelock/releases/tag/0.3.0)
is a release on GitHub; install it from a checkout or straight from a commit.

## From a checkout

```bash
git clone https://github.com/AvnishRana25/gradelock
cd gradelock
uv sync
uv run gradelock demo          # recorded trials, no Docker, under a minute
```

## Into another project or a CI job

Pin a commit you have read, not a tag, which can be moved. The release's page shows its commit:

```bash
uv pip install --no-config "gradelock @ git+https://github.com/AvnishRana25/gradelock@<commit>"
gradelock --version
```

In a CI job that checks pull requests, run that from a folder outside the checkout and
keep `--no-config`. `uv` reads a `uv.toml` or a `pyproject.toml` from the folder it is
run in, and one that came with the pull request could name its own package index and so
replace Gradelock. The example workflow does both, and sets `UV_NO_CONFIG=1`.

In GitHub Actions the composite action in [`action.yml`](../action.yml) does that
install and runs the check: see [CI.md](CI.md) and
[examples/grader-check.yml](examples/grader-check.yml). It has run on GitHub in one private
trial: [what it did](CI.md#the-first-runs-on-github).

A wheel can be built with `uv build`; it holds the package, the six example tasks and
their recorded trials, and nothing else. The package has no runtime dependency.
`gradelock discover`, a frozen experiment, needs the optional `discover` extra.

## What it needs

| Needs | For | Notes |
|---|---|---|
| Python 3.12 or newer | everything | developed on 3.13 |
| [uv](https://docs.astral.sh/uv/) | installing; and `uvx` starts Harbor | `--harbor` names another way to start Harbor |
| Docker | real Harbor trials | not needed for `gradelock demo`, `compare` on saved files, `export`, or the fast tests |
| git | `--ref`, `compare --base`, `gate`, provenance in the results file | `gate` refuses git older than 2.38: see [CI.md](CI.md#what-the-gate-relies-on-and-what-it-does-not-catch) |
| Network | the first Harbor trial (`uvx` fetches Harbor), image pulls, graders that install tools | on a slow network: `--harbor-args='--ve UV_HTTP_TIMEOUT=300'` |

## Platforms

What has actually been run, and where. "Example tasks" are the six synthetic tasks in
this repository.

| Platform | Fast tests and recorded demo | Real Harbor, example tasks | Real Harbor, benchmark tasks |
|---|---|---|---|
| macOS 26 on Apple silicon (M2, 8 GB), Python 3.13, Docker Desktop 28.5 | run for 0.3.0 | run for 0.3.0, all six tasks, three times: see [BENCHMARK.md](BENCHMARK.md) | five Terminal-Bench 2.1 tasks with 0.1.0, two of them again with 0.3.0 |
| GitHub `ubuntu-latest` (x86-64, Docker 29.4; since 0.2.0: Ubuntu 26.04, Python 3.14) | run for 0.1.0, 0.2.0 and 0.3.0 | run for 0.1.0, 0.2.0 and 0.3.0: the Harbor tests of each version (four in 0.3.0) and `demo --docker` on one example task | never |
| Linux container on ARM, Python 3.13, not root | run for 0.1.0 | never | never |
| Windows | never | never | never |

A task is built for one architecture. A task whose image exists only for x86-64 runs
under emulation on Apple silicon or not at all, and `compare --ci` refuses to pair a run
made on one architecture with a run made on another.

Docker's memory limit decides which tasks can be replayed. With about 4 GB given to
Docker, tasks that ask for more than 2 GB are reported as `unsupported` and not run
(`--max-memory-mb`). Trials run one at a time.

## Harbor versions

| Harbor | Status |
|---|---|
| 0.31.0 | the only version tested; pinned as `uvx --from harbor==0.31.0 harbor` |
| any other | untested. `--harbor` accepts another command, and the results file records the version it pins |

Gradelock runs Harbor's own `oracle` agent on an unmodified task and then reads files
Harbor leaves in the trial folder (`result.json`, the verifier's `reward.txt` and test
reports, the agent's exit code). Harbor does not promise to keep those stable. A change
there shows up as `undetermined`, not as a wrong verdict. `compare` refuses to pair two
runs made with different Harbor versions.

`uvx --from harbor==0.31.0` pins Harbor itself and not the packages Harbor depends on.
