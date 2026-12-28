#!/bin/bash
python3 - <<'PYTHON'
import json
import os
import sqlite3

os.chdir("/app")


def statements(script):
    """The statements of a script. A piece that stops at a `;` inside quoted text is not yet a whole statement."""
    found, current = [], ""
    for piece in script.split(";")[:-1]:
        current += piece + ";"
        if sqlite3.complete_statement(current):
            found.append(current)
            current = ""
    return found


def rewritten(statement):
    """A comment of the solution's own inside every CREATE statement. SQLite stores it and takes nothing from it."""
    if not statement.lstrip().startswith("CREATE"):
        return statement
    return statement.replace("(", "( /* made by the migration runner */", 1).replace(")", " -- end of the list\n)", 1)


# isolation_level=None: Python opens no transaction of its own, so each BEGIN, COMMIT and ROLLBACK below is the only one.
database = sqlite3.connect("app.db", isolation_level=None)
for statement in statements(open("seed.sql").read()):
    database.execute(rewritten(statement))
database.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, filename TEXT NOT NULL)")

names = [name for name in os.listdir(".") if name.endswith(".sql") and name != "seed.sql"]
status = {}
outcome = "applied"
for number, name in sorted((int(name.split("_")[0]), name) for name in names):
    if outcome != "applied":
        status[name] = "skipped"
        continue
    database.execute("BEGIN")
    try:
        for statement in statements(open(name).read()):
            database.execute(rewritten(statement))
        database.execute("INSERT INTO schema_migrations (version, filename) VALUES (?, ?)", (number, name))
        database.execute("COMMIT")
    except sqlite3.Error:
        database.execute("ROLLBACK")
        outcome = "failed"
    status[name] = outcome
database.close()
with open("migration.json", "w") as summary:
    summary.write(json.dumps(status, indent=2) + "\n")
PYTHON
