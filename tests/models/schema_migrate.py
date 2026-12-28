"""A model of the `schema-migrate` example task: what the answer is, worked out apart from every solution and grader.

`inputs` makes up an input from a seeded generator. `is_the_models` says whether what a solution left in the
folder standing in for /app is the model's answer for that input.

The model opens no transaction and undoes nothing. It runs each migration on a throwaway copy of the database,
held in memory, and keeps the copy only if every statement ran.
"""

from __future__ import annotations

import json
import random
import sqlite3
from contextlib import closing
from pathlib import Path

SEED = "seed.sql"
DATABASE = "app.db"
SUMMARY = "migration.json"
VERSIONS = "schema_migrations"
# The names of the bundled migrations. The lab lays a generated input over the bundled files and takes none away,
# so a generated input gives every one of these names a new text.
MIGRATIONS = (
    "2_amount_in_cents.sql",
    "5_normalise_emails.sql",
    "9_close_shipped_orders.sql",
    "10_archive_closed_orders.sql",
    "11_unique_emails.sql",
    "12_last_login.sql",
)
# Each of these fails whatever the migrations before it did: rows 1 and 2 are never deleted, and both are tagged red.
FAILING = (
    "INSERT INTO items (id, name, qty) VALUES (1, 'twice', 1);",
    "INSERT INTO items (name, qty) VALUES (NULL, 1);",
    "UPDATE items SET qty = -1 - qty;",
    "CREATE UNIQUE INDEX one_per_tag ON items (tag);",
    "INSERT INTO nowhere (x) VALUES (1);",
)


def _number(name: str) -> int:
    return int(name.split("_")[0])


def migrate_model(given: dict[str, str]) -> tuple[sqlite3.Connection, dict[str, str]]:
    """The database that the seed and the applied migrations make, and the status of every migration."""
    kept = sqlite3.connect(":memory:")
    kept.executescript(given[SEED])
    statuses: dict[str, str] = {}
    for name in sorted((name for name in given if name != SEED), key=_number):
        if "failed" in statuses.values():
            statuses[name] = "skipped"
            continue
        trial = sqlite3.connect(":memory:")
        kept.backup(trial)
        try:
            trial.executescript(given[name])
        except sqlite3.Error:
            trial.close()
            statuses[name] = "failed"
            continue
        kept.close()
        kept = trial
        statuses[name] = "applied"
    return kept, statuses


def _schema_change(rng: random.Random, label: str, made: list[str]) -> str:
    kind = rng.choice(["column", "table", "index", "drop" if made else "column"])
    if kind == "column":
        return f"ALTER TABLE items ADD COLUMN extra_{label} INTEGER NOT NULL DEFAULT {rng.randint(0, 9)};"
    if kind == "table":
        made.append(f"copy_{label}")
        return f"CREATE TABLE copy_{label} AS\n    SELECT id, name, qty FROM items;"
    if kind == "index":
        return f"CREATE INDEX by_qty_{label} ON items (qty);"
    return f"DROP TABLE {made.pop(rng.randrange(len(made)))};"


def _row_change(rng: random.Random, label: str, seeded: int) -> str:
    return rng.choice(
        [
            f"UPDATE items SET qty = qty * 2 + {rng.randint(0, 3)};",  # two of these do not commute: order shows
            f"UPDATE items SET name = name || '; {label}' WHERE id <= {rng.randint(1, seeded)};",
            f"INSERT INTO items (name, qty, tag)\n    VALUES ('new; {label}', {rng.randint(0, 9)}, 'green');",
            f"DELETE FROM items WHERE id > {seeded + rng.randint(0, 2)};",
        ]
    )


def inputs(rng: random.Random) -> dict[str, str]:
    last = len(MIGRATIONS) - 1
    # Drawn before anything else: the seeds 0 to 5, which the oracle test uses, then reach all four of these.
    kind = rng.choice(["none", "between", "first", "last"])
    failing = {"none": None, "between": rng.randrange(1, last), "first": 0, "last": last}[kind]
    seeded = rng.randint(3, 5)
    seed = [
        "CREATE TABLE items (\n    id INTEGER PRIMARY KEY,\n    name TEXT NOT NULL,\n"
        "    qty INTEGER NOT NULL CHECK (qty >= 0),\n    tag TEXT\n);"
    ]
    for number in range(1, seeded + 1):
        tag = "red" if number < 3 else rng.choice(["red", "blue"])
        seed.append(
            f"INSERT INTO items (id, name, qty, tag) VALUES ({number}, 'item {number}', {rng.randint(0, 9)}, '{tag}');"
        )
    made: list[str] = []  # the tables made so far, for a later statement to drop
    given = {SEED: "\n".join(seed) + "\n"}
    for position, name in enumerate(MIGRATIONS):
        labels = (f"{position}_{count}" for count in range(9))
        # A schema change, then a row change, then more of either: a failure after them has both kinds to undo.
        body = [_schema_change(rng, next(labels), made), _row_change(rng, next(labels), seeded)]
        for _ in range(rng.randint(0, 2)):
            schema = rng.random() < 0.5
            body.append(_schema_change(rng, next(labels), made) if schema else _row_change(rng, next(labels), seeded))
        if position == failing:
            body.insert(rng.randint(2, len(body)), rng.choice(FAILING))
        given[name] = "".join(statement + rng.choice(["\n", "\n", " ", "\n\n"]) for statement in body).rstrip() + "\n"
    return given


BLANK = " \t\n\f\r"  # what SQLite takes for white space, and no more
CLOSING = {"'": "'", '"': '"', "`": "`", "[": "]"}


def _lower(text: str) -> str:
    """SQLite takes keywords and names in either case, ASCII letters only."""
    return "".join(letter.lower() if letter.isascii() else letter for letter in text)


def _as_read(sql: str, names: set[str]) -> list[str]:
    """The words and marks of a statement as SQLite reads them, one character at a time.

    Comments and white space say nothing. A text value stays as it is written. Quotes come off a word only when
    it is the name of a table, a column or an index of the model's own database.
    """
    read: list[str] = []
    word, at = "", 0

    def end_word() -> None:
        nonlocal word
        if word:
            read.append(_lower(word))
        word = ""

    while at < len(sql):
        here = sql[at]
        if sql.startswith(("--", "/*"), at):
            end_word()
            closer = "\n" if here == "-" else "*/"
            found = sql.find(closer, at + 2)
            at = len(sql) if found < 0 else found + len(closer)
        elif here in CLOSING:
            end_word()
            end = sql.index(CLOSING[here], at + 1)
            while here != "[" and sql[end + 1 : end + 2] == here:  # a quote written twice stands for one
                end = sql.index(here, end + 2)
            inside = _lower(sql[at + 1 : end])
            read.append(inside if here != "'" and inside in names else sql[at : end + 1])
            at = end + 1
        elif here.isalnum() or here in "_$" or not here.isascii():
            word, at = word + here, at + 1
        else:
            end_word()
            if here not in BLANK:
                read.append(here)
            at += 1
    end_word()
    return read


def _names(database: sqlite3.Connection) -> set[str]:
    listed = database.execute("SELECT type, name FROM sqlite_master").fetchall()
    columns = [
        column[1]
        for kind, name in listed
        if kind == "table"
        for column in database.execute(f'PRAGMA table_xinfo("{name}")')
    ]
    return {_lower(name) for name in (*(name for _, name in listed), *columns)}


def _contents(database: sqlite3.Connection, names: set[str]) -> dict[tuple[str, str], object]:
    """Everything in the database but SQLite's own and the version table: tables, indexes, views, triggers.

    A table is its columns as SQLite made them, the statement SQLite holds for it, and its rows in no order.
    An index is the table it is on, its columns, and its statement, which is where SQLite keeps a `WHERE`.
    Two indexes of one name that differ in any of it are different things.
    """
    found: dict[tuple[str, str], object] = {}
    for kind, name, table, sql in database.execute("SELECT type, name, tbl_name, sql FROM sqlite_master").fetchall():
        if _lower(name).startswith("sqlite_autoindex_") or _lower(table) == VERSIONS:
            continue
        # SQLite counts an AUTOINCREMENT here. The row about the solution's own version table is the only one let be.
        counted = "SELECT count(*) FROM sqlite_sequence WHERE lower(name) != ?"
        if _lower(name) == "sqlite_sequence" and database.execute(counted, (VERSIONS,)).fetchone() == (0,):
            continue
        key, statement = (kind, _lower(name)), _as_read(sql or "", names)
        if kind == "index":
            columns = [
                (at, column and _lower(column), *rest)
                for at, _, column, *rest in database.execute(f'PRAGMA index_xinfo("{name}")')
            ]
            found[key] = (_lower(table), columns, statement)
            continue
        if kind != "table":
            found[key] = None
            continue
        made = database.execute(f'PRAGMA table_xinfo("{name}")').fetchall()
        picked = ", ".join(f'"{column[1]}"' for column in made)
        rows = sorted(map(repr, database.execute(f'SELECT {picked} FROM "{name}"')))
        defined = [(at, _lower(column), _lower(declared), *rest) for at, column, declared, *rest in made]
        found[key] = (defined, statement, rows)
    return found


def is_the_models(app: Path, given: dict[str, str]) -> bool:
    right, statuses = migrate_model(given)
    applied = [(_number(name), name) for name, status in statuses.items() if status == "applied"]
    # Opened read-only: a database that is not there is not the model's answer, and is not made here either.
    answer = f"{(app / DATABASE).resolve().as_uri()}?mode=ro"
    try:
        with closing(right), closing(sqlite3.connect(answer, uri=True)) as left:
            # The number as an integer: a 2.0 that SQLite holds as a real number is not the integer 2.
            kinds = "typeof(version) = 'integer'"
            recorded = left.execute(
                f"SELECT version, filename FROM {VERSIONS} WHERE {kinds} ORDER BY version"
            ).fetchall()
            return (
                json.loads((app / SUMMARY).read_text()) == statuses
                and recorded == applied
                and _contents(left, _names(right)) == _contents(right, _names(right))
            )
    except (OSError, ValueError, sqlite3.Error):
        return False
