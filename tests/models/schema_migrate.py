"""A model of the `schema-migrate` example task: what the answer is, worked out apart from every solution and grader.

`inputs` makes up an input from a seeded generator. `is_the_models` says whether what a solution left in the
folder standing in for /app is the model's answer for that input.

The model opens no transaction and undoes nothing. It runs each migration on a throwaway copy of the database,
held in memory, and keeps the copy only if every statement ran.
"""

from __future__ import annotations

import json
import random
import re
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


BLANK = "[\\x20\\x09\\x0a\\x0c\\x0d]"


def _contents(database: sqlite3.Connection) -> dict[tuple[str, str], object]:
    """Everything in the database but SQLite's own and the version table: tables, indexes, views, triggers.

    A table is its columns as they were defined, the statement SQLite holds for it, and its rows in no order.
    An index is the table it is on, its columns, and its statement, which is where SQLite keeps a `WHERE`.
    Two indexes of one name that differ in any of it are different things.
    """
    found: dict[tuple[str, str], object] = {}
    for kind, name, table, sql in database.execute("SELECT type, name, tbl_name, sql FROM sqlite_master").fetchall():
        if name.startswith("sqlite_") or table.lower() == VERSIONS:
            continue
        # What SQLite holds is the text the statement was run as. Where its white space falls means nothing.
        # Only what SQLite itself reads as white space: space, tab, line feed, form feed, carriage return.
        statement = re.sub(f"{BLANK}*([(),]){BLANK}*", r"\1", re.sub(f"{BLANK}+", " ", sql or "").strip())
        if kind == "index":
            found[kind, name] = (table, database.execute(f'PRAGMA index_xinfo("{name}")').fetchall(), statement)
            continue
        if kind != "table":
            found[kind, name] = None
            continue
        defined = database.execute(f'PRAGMA table_xinfo("{name}")').fetchall()
        picked = ", ".join(f'"{column[1]}"' for column in defined)
        rows = sorted(map(repr, database.execute(f'SELECT {picked} FROM "{name}"')))
        found[kind, name] = (defined, statement, rows)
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
                and _contents(left) == _contents(right)
            )
    except (OSError, ValueError, sqlite3.Error):
        return False
