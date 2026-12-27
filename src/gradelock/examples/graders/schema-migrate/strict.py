"""An over-strict grader: it also insists that schema_migrations has its two columns in the order version, filename.

The instruction names the two columns and what each holds. It does not say which comes
first. A correct solution that creates the table as (filename, version) is rejected here.
"""

import json
import sqlite3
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


def rows(query: str, *values: str) -> list[tuple]:
    # The path is joined from two parts because examples_lab swaps every "/app" in this file for a sandbox folder,
    # and the path written out holds it twice. Opened read-only: a missing database is an error, never a new one.
    with closing(sqlite3.connect(f"{(APP / 'app.db').as_uri()}?mode=ro", uri=True)) as database:
        return database.execute(query, values).fetchall()


def columns(table: str) -> list[tuple]:
    """Each column as the seed or a migration made it: its name, its type, NOT NULL or not, its place in the key."""
    return [(name, kind, required, key) for _, name, kind, required, _, key in rows(f"PRAGMA table_info({table})")]


def index(name: str) -> tuple:
    """The table an index is on, and its columns in order. Empty when there is no index of that name."""
    tables = [table for (table,) in rows("SELECT tbl_name FROM sqlite_master WHERE type = 'index' AND name = ?", name)]
    return (*tables, [column for _, _, column in rows(f"PRAGMA index_info({name})")])


def names(kind: str) -> set[str]:
    """The tables, or the indexes. SQLite's own are left out, and schema_migrations, whose layout is the solution's."""
    listed = "SELECT name FROM sqlite_master WHERE type = ? AND lower(tbl_name) != 'schema_migrations'"
    return {name for (name,) in rows(f"{listed} AND name NOT GLOB 'sqlite_*'", kind)}


def test_the_database_is_built_from_the_seed() -> None:
    assert columns("plans") == [("code", "TEXT", 0, 1), ("label", "TEXT", 1, 0)]
    assert rows("SELECT code, label FROM plans ORDER BY code") == [("free", "Free"), ("team", "Team")]


def test_every_statement_of_an_applied_migration_took_effect() -> None:
    assert columns("orders") == [
        ("id", "INTEGER", 0, 1),
        ("user_id", "INTEGER", 1, 0),
        ("amount_cents", "INTEGER", 1, 0),
        ("status", "TEXT", 1, 0),
        ("note", "TEXT", 0, 0),
    ]
    orders = rows("SELECT id, user_id, amount_cents, status, note FROM orders ORDER BY id")
    assert orders == [(101, 1, 1200, "new", None), (104, 1, 500, "new", None)]
    emails = rows("SELECT id, email FROM users WHERE id IN (2, 3) ORDER BY id")
    assert emails == [(2, "bo@example.test"), (3, "cy@example.test")]
    assert index("orders_by_status") == ("orders", ["status"])
    assert columns("archived_orders") == [
        ("id", "INTEGER", 0, 1),
        ("user_id", "INTEGER", 1, 0),
        ("amount_cents", "INTEGER", 1, 0),
        ("note", "TEXT", 0, 0),
    ]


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
    assert columns("users") == [("id", "INTEGER", 0, 1), ("name", "TEXT", 1, 0), ("email", "TEXT", 0, 0)]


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
