#!/bin/bash
# Wrong: the version column is declared REAL, so SQLite keeps each migration's number as a
# real number: 2.0, where the instruction asks for the integer 2.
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


# isolation_level=None: Python opens no transaction of its own, so each BEGIN, COMMIT and ROLLBACK below is the only one.
database = sqlite3.connect("app.db", isolation_level=None)
for statement in statements(open("seed.sql").read()):
    database.execute(statement)
database.execute("CREATE TABLE schema_migrations (version REAL PRIMARY KEY, filename TEXT NOT NULL)")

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
            database.execute(statement)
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
