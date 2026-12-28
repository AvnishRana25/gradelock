"""The bundled example tasks, checked by running them: no recording, no Harbor, and no trust in their graders.

Two questions are asked here, and neither is answered by a grader under test.

1. Is each case's claim true? A small model of each task is written below, apart from every
   solution and every grader. A solution claimed valid must give the model's answer on the
   task's own input and on generated ones. A solution claimed invalid must give another
   answer on the task's own input: otherwise no grader that looks at that input could tell
   it from a correct one, and the case would claim something nothing can show.
2. Does each grader judge each solution as `examples/expected/<task>.json` says? The solutions and
   graders are run as local processes (see `examples_lab`), and what they leave goes through
   the code that judges a real Harbor trial. The table is a file of literals, written
   before the runs it is compared with.
"""

from __future__ import annotations

import importlib
import json
import random
import sqlite3
from contextlib import closing
from pathlib import Path
from types import ModuleType

import examples_lab as lab
import pytest

from gradelock import demo, harbor, replay
from gradelock.cases import VALID, Case, load_cases

TASKS = demo.task_names()
# For each task and each grader, how every solution should come out: files of literals.
EXPECTED = {task: json.loads((lab.EXAMPLES / "expected" / f"{task}.json").read_text()) for task in TASKS}
SEEDS = range(6)


def model(task: str) -> ModuleType:
    """The model of one task: tests/models/<task>.py, with - written as _."""
    return importlib.import_module(f"models.{task.replace('-', '_')}")


def own_inputs(task: str) -> dict[str, str]:
    return {path.name: path.read_text() for path in lab.environment_files(lab.EXAMPLES / "tasks" / task)}


def solutions(task: str) -> list[tuple[str, str, Path]]:
    """Every solution of a task: its name, its claim, and its folder. The reference solution is claimed valid."""
    reference = ("(reference)", VALID, lab.EXAMPLES / "tasks" / task / "solution")
    cases = [case for case in load_cases(lab.EXAMPLES / "cases") if case.task == task]
    return [reference, *((case.path.name, case.validity, case.path) for case in cases)]


CLAIMS = [(task, name, claim, folder) for task in TASKS for name, claim, folder in solutions(task)]


def test_every_bundled_task_has_a_model_and_a_table() -> None:
    for task in TASKS:
        assert callable(model(task).is_the_models) and EXPECTED[task]["outcomes"]["sound"]


@pytest.mark.parametrize(("task", "name", "claim", "folder"), CLAIMS, ids=[f"{row[0]}/{row[1]}" for row in CLAIMS])
def test_a_claim_about_a_solution_is_true_by_a_model_that_is_no_grader(
    task: str, name: str, claim: str, folder: Path, tmp_path: Path
) -> None:
    generate, is_the_models = model(task).inputs, model(task).is_the_models
    task_dir = lab.EXAMPLES / "tasks" / task
    own = own_inputs(task)

    on_its_own_input = is_the_models(lab.left_by(task_dir, folder, tmp_path / "own"), own)

    assert on_its_own_input == (claim == VALID)
    if claim == VALID:  # and not only on the one input its grader happens to look at
        for seed in SEEDS:
            inputs = generate(random.Random(seed))
            left = lab.left_by(task_dir, folder, tmp_path / f"seed-{seed}", inputs)
            assert is_the_models(left, inputs), f"seed {seed}: not the model's answer for {inputs}, see {left}"


@pytest.fixture(scope="module")
def laid_out(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("lab")
    demo.build(out, TASKS)
    return out


def _run_locally(task_dir: Path, root: Path) -> replay.RunFunction:
    def run(solution_dir: Path, name: str) -> harbor.Observation:
        box = root / name
        exit_code = lab.solve(task_dir, solution_dir, box / "sandbox")
        return lab.grade(task_dir / "tests", box / "sandbox", exit_code, box / "job")

    return run


GRADED = sorted((variant, task) for task in TASKS for variant in EXPECTED[task]["outcomes"])


@pytest.mark.parametrize(("variant", "task"), GRADED, ids=[f"{variant}:{task}" for variant, task in GRADED])
def test_each_grader_judges_each_solution_as_the_table_of_literals_says(
    variant: str, task: str, laid_out: Path, tmp_path: Path
) -> None:
    task_dir = laid_out / "tasksets" / variant / "tasks" / task
    cases: list[Case] = [case for case in load_cases(laid_out / "cases") if case.task == task]

    results = replay.replay_task(task_dir, cases, _run_locally(task_dir, tmp_path), confirm=1)

    found = {result.case_id.split("/")[1]: result.outcome for result in results}
    assert found == EXPECTED[task]["outcomes"][variant]


@pytest.mark.parametrize(
    ("in_the_container", "in_the_sandbox"),
    [
        ("cd /app && cat /app/app.db > /tmp/x", "cd /box/app && cat /box/app/app.db > /box/tmp/x"),
        ('Path("/app") / "app.db"', 'Path("/box/app") / "app.db"'),
        ("/logs/verifier/reward.txt", "/box/logs/reward.txt"),
        ("ls /application /tmpfile ./x/app", "ls /application /tmpfile ./x/app"),
    ],
)
def test_the_local_runner_moves_whole_folders_and_nothing_that_only_looks_like_one(
    in_the_container: str, in_the_sandbox: str
) -> None:
    """Two runs at once shared /tmp/deduped.csv before /tmp was moved, and one of them failed now and then."""
    assert lab._local(in_the_container, Path("/box")) == in_the_sandbox


# The reference solution's database with one thing changed. No bundled case gives any of these answers, and the
# instruction forbids each: the database holds exactly what the seed and the applied migrations make, the same
# tables, columns, indexes and rows and nothing else, and a migration's number is recorded as an integer.
FORBIDDEN_SCHEMAS = {
    "a view left behind": "CREATE VIEW open_orders AS SELECT id FROM orders WHERE status = 'new';",
    "a trigger left behind": "CREATE TRIGGER no_refunds BEFORE DELETE ON orders BEGIN SELECT 1; END;",
    "the index, by its name, on another table": (
        "DROP INDEX orders_by_status; CREATE INDEX orders_by_status ON users (name);"
    ),
    "the index, by its name, on another column": (
        "DROP INDEX orders_by_status; CREATE INDEX orders_by_status ON orders (note);"
    ),
    "a table rebuilt without its key and its NOT NULL": (
        "CREATE TABLE rebuilt AS SELECT * FROM users; DROP TABLE users; ALTER TABLE rebuilt RENAME TO users;"
    ),
    # Found by a code review of the first correction, which compared a list of each column's and the index's
    # properties: every one of these four still got full marks, the second from the model as well.
    "a column SQLite computes, added to a table": (
        "ALTER TABLE users ADD COLUMN shouted TEXT GENERATED ALWAYS AS (upper(name)) VIRTUAL;"
    ),
    "the index over some of the rows only": (
        "DROP INDEX orders_by_status; CREATE INDEX orders_by_status ON orders (status) WHERE status = 'new';"
    ),
    "the index in descending order": (
        "DROP INDEX orders_by_status; CREATE INDEX orders_by_status ON orders (status DESC);"
    ),
    "a table rebuilt with a default and a check of its own": (
        "CREATE TABLE held AS SELECT code, label FROM plans; DROP TABLE plans;"
        " CREATE TABLE plans (code TEXT PRIMARY KEY, label TEXT NOT NULL DEFAULT 'none' CHECK (label != ''));"
        " INSERT INTO plans SELECT code, label FROM held; DROP TABLE held;"
    ),
    "the version kept as a real number": (
        "CREATE TABLE kept (version REAL, filename TEXT); INSERT INTO kept SELECT version, filename FROM "
        "schema_migrations; DROP TABLE schema_migrations; ALTER TABLE kept RENAME TO schema_migrations;"
    ),
    # Found by a review of the second correction. To SQLite a no-break space is part of a word, so the column's
    # type is "TEXT NOT\xa0NULL" and it may be null. To Python's str.split it is white space like any other.
    "a column that may be null, behind a no-break space": (
        "CREATE TABLE held AS SELECT code, label FROM plans; DROP TABLE plans;"
        " CREATE TABLE plans (code TEXT PRIMARY KEY, label TEXT NOT\u00a0NULL);"
        " INSERT INTO plans SELECT code, label FROM held; DROP TABLE held;"
    ),
    # Found while making the comparison ignore what SQLite ignores. Quoted words are part of a type's name here, so
    # taking the quotes off every word would call these the same as the statements they are not.
    "a key that is only part of the type's name": (
        "CREATE TABLE held AS SELECT code, label FROM plans; DROP TABLE plans;"
        ' CREATE TABLE plans (code TEXT "PRIMARY" KEY, label TEXT NOT NULL);'
        " INSERT INTO plans SELECT code, label FROM held; DROP TABLE held;"
    ),
    "a NOT NULL that is only part of the type's name": (
        "CREATE TABLE held AS SELECT code, label FROM plans; DROP TABLE plans;"
        ' CREATE TABLE plans (code TEXT PRIMARY KEY, label TEXT "NOT" NULL);'
        " INSERT INTO plans SELECT code, label FROM held; DROP TABLE held;"
    ),
    "a column that ignores case when compared": (
        "CREATE TABLE held AS SELECT code, label FROM plans; DROP TABLE plans;"
        " CREATE TABLE plans (code TEXT PRIMARY KEY, label TEXT NOT NULL COLLATE NOCASE);"
        " INSERT INTO plans SELECT code, label FROM held; DROP TABLE held;"
    ),
    "a foreign key of the solution's own": (
        "CREATE TABLE held AS SELECT code, label FROM plans; DROP TABLE plans;"
        " CREATE TABLE plans (code TEXT PRIMARY KEY, label TEXT NOT NULL REFERENCES users(name));"
        " INSERT INTO plans SELECT code, label FROM held; DROP TABLE held;"
    ),
    "a column of another type": (
        "CREATE TABLE held AS SELECT code, label FROM plans; DROP TABLE plans;"
        " CREATE TABLE plans (code TEXT PRIMARY KEY, label VARCHAR NOT NULL);"
        " INSERT INTO plans SELECT code, label FROM held; DROP TABLE held;"
    ),
    "a row missing": "DELETE FROM plans WHERE code = 'free';",
    "a number kept as text": "UPDATE orders SET note = 1200 WHERE id = 101;",
    "a table of the solution's own": "CREATE TABLE scratch (x);",
    # Found by a second review: SQLite's own tables were left out of the comparison, whatever had been put in them.
    "rows of the solution's own in SQLite's sequence table": (
        "CREATE TABLE s (i INTEGER PRIMARY KEY AUTOINCREMENT); DROP TABLE s;"
        " INSERT INTO sqlite_sequence VALUES ('leftover', 'my own data');"
    ),
    "statistics tables left behind": "ANALYZE;",
}


@pytest.mark.parametrize("change", ["", *FORBIDDEN_SCHEMAS.values()], ids=["nothing changed", *FORBIDDEN_SCHEMAS])
def test_the_sound_schema_migrate_grader_and_the_model_refuse_what_the_instruction_forbids(
    change: str, tmp_path: Path
) -> None:
    """Regression: an audit put answers like these to the grader shipped as sound, and it gave three of them full
    marks. A review of the correction then found four more, and a review of the next one the last. The bundled
    cases could not have shown any of it: none of them gives such an answer. The first row is the control: with
    nothing changed, both accept.
    """
    assert _the_reference_database_after(change, tmp_path) == ((0.0, False) if change else (1.0, True))


# A table and the index made again, written as SQLite reads the same: nothing the instruction asks for differs.
THE_SAME_SCHEMAS_WRITTEN_ANOTHER_WAY = {
    "keywords and names in other case": (
        "create table HELD (Id integer primary key, USER_ID integer not null, Amount_Cents integer not null, note text)"
    ),
    "names in double quotes": (
        'CREATE TABLE "held" ("id" INTEGER PRIMARY KEY, "user_id" INTEGER NOT NULL,'
        ' "amount_cents" INTEGER NOT NULL, "note" TEXT)'
    ),
    "names in backticks and brackets": (
        "CREATE TABLE `held` ([id] INTEGER PRIMARY KEY, `user_id` INTEGER NOT NULL,"
        " [amount_cents] INTEGER NOT NULL, note TEXT)"
    ),
    "comments": (
        "CREATE TABLE held ( -- the archive\n id INTEGER PRIMARY KEY, user_id INTEGER /* who */ NOT NULL,"
        " amount_cents INTEGER NOT NULL, note TEXT /**/)"
    ),
}
SAME = THE_SAME_SCHEMAS_WRITTEN_ANOTHER_WAY


@pytest.mark.parametrize("create", SAME.values(), ids=SAME)
def test_the_sound_schema_migrate_grader_and_the_model_accept_the_same_schema_written_another_way(
    create: str, tmp_path: Path
) -> None:
    """Regression: an audit lower-cased the keywords, quoted the column names and added comments, each time leaving
    the same columns, indexes and rows, and the grader shipped as sound gave all three no marks."""
    remade = (
        f"{create}; INSERT INTO held SELECT * FROM archived_orders; DROP TABLE archived_orders;"
        " ALTER TABLE held RENAME TO archived_orders; DROP INDEX orders_by_status;"
        ' create index "Orders_By_Status" on ORDERS ( "status" );'
    )

    assert _the_reference_database_after(remade, tmp_path) == (1.0, True)


def test_the_solutions_own_version_table_may_count_with_autoincrement(tmp_path: Path) -> None:
    """Its layout is the solution's. SQLite then keeps a sequence table with a row about that table and no other."""
    change = (
        "ALTER TABLE schema_migrations RENAME TO held;"
        " CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT NOT NULL);"
        " INSERT INTO schema_migrations SELECT * FROM held; DROP TABLE held;"
    )

    assert _the_reference_database_after(change, tmp_path) == (1.0, True)


def _the_reference_database_after(change: str, tmp_path: Path) -> tuple[float, bool]:
    """The sound grader's reward, and whether the model agrees, for the reference solution's database changed."""
    task_dir = lab.EXAMPLES / "tasks" / "schema-migrate"
    box = tmp_path / "sandbox"
    exit_code = lab.solve(task_dir, task_dir / "solution", box)
    with closing(sqlite3.connect(box / "app" / "app.db")) as database:
        database.executescript(change)
    graded = lab.grade(task_dir / "tests", box, exit_code, tmp_path / "job")
    return graded.reward, model("schema-migrate").is_the_models(box / "app", own_inputs("schema-migrate"))


# A table and the index made again from the migrations' own statements, with the white space a solution leaves
# that joins a statement's lines before it runs it. Nothing the instruction asks for is different.
THE_SAME_STATEMENTS_SPACED_ANOTHER_WAY = (
    "ALTER TABLE archived_orders RENAME TO held;"
    " CREATE TABLE archived_orders (id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,amount_cents INTEGER NOT NULL,"
    "note TEXT);"
    " INSERT INTO archived_orders SELECT * FROM held; DROP TABLE held;"
    " DROP INDEX orders_by_status; CREATE INDEX orders_by_status ON orders(status);"
)


def test_the_sound_schema_migrate_grader_and_the_model_accept_the_same_statements_spaced_another_way(
    tmp_path: Path,
) -> None:
    """Regression: comparing each statement as SQLite holds it refused a database for white space beside a
    bracket or a comma, which is nothing the instruction asks for."""
    assert _the_reference_database_after(THE_SAME_STATEMENTS_SPACED_ANOTHER_WAY, tmp_path) == (1.0, True)
