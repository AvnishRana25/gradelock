"""An over-strict grader: it also insists that schema_migrations has its two columns in the order version, filename.

The instruction names the two columns and what each holds. It does not say which comes
first. A correct solution that creates the table as (filename, version) is rejected here.
"""

import json
import re
import sqlite3
import string
from contextlib import closing
from pathlib import Path

APP = Path("/app")
APPLIED = [
    (2, "2_amount_in_cents.sql"),
    (5, "5_normalise_emails.sql"),
    (9, "9_close_shipped_orders.sql"),
    (10, "10_archive_closed_orders.sql"),
]
FAILED = "11_unique_emails.sql"
SKIPPED = "12_last_login.sql"


# Every statement of the seed and of the applied migrations that defines something, word for word and in order.
# What the other statements do is rows, and the tests below compare those table by table.
DEFINING = """
CREATE TABLE plans (
    code TEXT PRIMARY KEY,
    label TEXT NOT NULL
);
CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    status TEXT NOT NULL,
    note TEXT
);
ALTER TABLE orders RENAME COLUMN amount TO amount_cents;
CREATE INDEX orders_by_status ON orders (status);
CREATE TABLE archived_orders (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    note TEXT
);
"""


def rows(query: str, *values: str) -> list[tuple]:
    # The path is joined from two parts because examples_lab swaps every "/app" in this file for a sandbox folder,
    # and the path written out holds it twice. Opened read-only: a missing database is an error, never a new one.
    with closing(sqlite3.connect(f"{(APP / 'app.db').as_uri()}?mode=ro", uri=True)) as database:
        return database.execute(query, values).fetchall()


# One token of SQL as SQLite splits it. White space is what SQLite takes for it and no more: to SQLite a no-break
# space is part of a word.
TOKEN = re.compile(
    r"""(?P<gap>[ \t\n\f\r]+|--[^\n]*|/\*.*?(?:\*/|\Z))"""  # white space and comments
    r"""|(?P<text>'(?:[^']|'')*')"""
    r"""|(?P<quoted>"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\])"""
    r"""|(?P<word>[0-9A-Za-z_$\x80-\U0010ffff]+)"""
    r"""|(?P<mark>.)""",
    re.DOTALL,
)
LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)  # SQLite folds ASCII letters only


def fold(word: str) -> str:
    return word.translate(LOWER)


def tokens(sql: str, names: set[str]) -> list[str]:
    """A statement as the words and marks SQLite reads in it, so that two that differ only in what SQLite ignores are
    the same: white space, comments, the case of keywords and names, and quotes around a name.

    A text value keeps every letter. A quoted word loses its quotes only if it is one of the database's own names:
    anywhere else SQLite may read it otherwise, and `TEXT "PRIMARY" KEY` makes no primary key.
    """
    found = []
    for match in TOKEN.finditer(sql):
        kind, token = match.lastgroup, match.group()
        if kind == "quoted" and fold(token[1:-1]) in names:
            kind, token = "word", token[1:-1]
        if kind != "gap":
            found.append(fold(token) if kind == "word" else token)
    return found


def shape(database: sqlite3.Connection, name: str, names: set[str]) -> tuple[list, ...]:
    """A table or an index: the statement SQLite holds for it, and what SQLite itself says it made of it.

    The statement is compared whole, because a list of properties always leaves one out. The properties are asked
    for too: they are what the statement meant to SQLite, whatever it looks like.
    """
    held = database.execute("SELECT sql FROM sqlite_master WHERE name = ? COLLATE NOCASE", (name,)).fetchall()
    columns = database.execute("SELECT * FROM pragma_table_xinfo(?)", (name,)).fetchall()
    indexed = database.execute("SELECT seqno, name, desc, coll, key FROM pragma_index_xinfo(?)", (name,)).fetchall()
    keys = database.execute("SELECT * FROM pragma_foreign_key_list(?)", (name,)).fetchall()
    return (
        [tokens(sql, names) for (sql,) in held],
        [(fold(column), fold(kind), *rest) for _, column, kind, *rest in columns],
        [(number, column and fold(column), *rest) for number, column, *rest in indexed],
        keys,
    )


def meant_database() -> sqlite3.Connection:
    """What the seed and the applied migrations define, made in an empty database."""
    database = sqlite3.connect(":memory:")
    database.executescript(DEFINING)
    return database


def own_names(database: sqlite3.Connection) -> set[str]:
    listed = database.execute(
        "SELECT name FROM sqlite_master UNION SELECT p.name FROM sqlite_master AS m, pragma_table_xinfo(m.name) AS p"
    )
    return {fold(name) for (name,) in listed}


def definition(name: str) -> tuple[list, ...]:
    """A table or an index of the graded database."""
    with (
        closing(meant_database()) as right,
        closing(sqlite3.connect(f"{(APP / 'app.db').as_uri()}?mode=ro", uri=True)) as database,
    ):
        return shape(database, name, own_names(right))


def meant(name: str) -> tuple[list, ...]:
    """The same of what the seed and the applied migrations make."""
    with closing(meant_database()) as database:
        return shape(database, name, own_names(database))


def names(kind: str) -> set[str]:
    """The tables, or the indexes, in lower case: SQLite takes a name in either. schema_migrations is left out, whose
    layout is the solution's, and with it what SQLite makes for that: its indexes, and the row that counts for it in
    sqlite_sequence. Anything else in SQLite's own tables is something the solution left in the database."""
    listed = "SELECT name FROM sqlite_master WHERE type = ? AND lower(tbl_name) != 'schema_migrations'"
    found = {fold(name) for (name,) in rows(f"{listed} AND name NOT GLOB 'sqlite_autoindex_*'", kind)}
    counted = "SELECT name FROM sqlite_sequence WHERE lower(name) != 'schema_migrations'"
    if "sqlite_sequence" in found and not rows(counted):
        found.remove("sqlite_sequence")
    return found


def test_the_database_is_built_from_the_seed() -> None:
    assert definition("plans") == meant("plans")
    assert rows("SELECT code, label FROM plans ORDER BY code") == [("free", "Free"), ("team", "Team")]


def test_every_statement_of_an_applied_migration_took_effect() -> None:
    assert definition("orders") == meant("orders")
    orders = rows("SELECT id, user_id, amount_cents, status, note FROM orders ORDER BY id")
    assert orders == [(101, 1, 1200, "new", None), (104, 1, 500, "new", None)]
    emails = rows("SELECT id, email FROM users WHERE id IN (2, 3) ORDER BY id")
    assert emails == [(2, "bo@example.test"), (3, "cy@example.test")]
    assert definition("orders_by_status") == meant("orders_by_status")
    assert definition("archived_orders") == meant("archived_orders")


def test_migrations_are_applied_in_the_order_of_their_numbers() -> None:
    # Migration 10 archives the orders that 9 closed, at the amounts that 2 turned into cents.
    archived = rows("SELECT id, user_id, amount_cents FROM archived_orders ORDER BY id")
    assert archived == [(102, 2, 700), (103, 3, 3000), (105, 5, 1800)]


def test_a_semicolon_inside_a_text_value_ends_nothing() -> None:
    notes = rows("SELECT id, note FROM archived_orders ORDER BY id")
    assert notes == [(102, "paid in cash"), (103, "closed; was shipped"), (105, "closed; was shipped")]


def test_a_failed_migration_changes_no_row() -> None:
    # Before it failed, migration 11 deleted the user who has no address.
    assert rows("SELECT id, name, email FROM users ORDER BY id") == [
        (1, "Ada", "ada@example.test"),
        (2, "Bo", "bo@example.test"),
        (3, "Cy", "cy@example.test"),
        (4, "Di", None),
        (5, "Bo B", "bo@example.test"),
    ]


def test_a_failed_migration_leaves_no_table_or_index() -> None:
    # Before it failed, migration 11 created the table email_log. Its index users_email is the statement that failed.
    assert names("table") == {"plans", "users", "orders", "archived_orders"}
    assert names("index") == {"orders_by_status"}


def test_no_migration_after_the_failed_one_is_applied() -> None:
    assert definition("users") == meant("users")


def test_the_database_holds_no_view_and_no_trigger() -> None:
    # Neither the seed nor a migration makes one, so one that is there is the solution's own.
    assert rows("SELECT type, name FROM sqlite_master WHERE type NOT IN ('table', 'index')") == []


def test_the_version_table_lists_exactly_the_applied_migrations() -> None:
    # As an integer: to Python 2.0 == 2, so the type SQLite stored is asked for beside the value.
    listed = rows("SELECT version, typeof(version), filename FROM schema_migrations ORDER BY version")
    assert listed == [(number, "integer", name) for number, name in APPLIED]


def test_the_summary_gives_every_migration_its_status() -> None:
    summary = json.loads((APP / "migration.json").read_text())
    assert summary == {**{name: "applied" for _, name in APPLIED}, FAILED: "failed", SKIPPED: "skipped"}


def test_the_version_table_is_version_then_filename() -> None:
    assert [row[1] for row in rows("PRAGMA table_info(schema_migrations)")] == ["version", "filename"]
