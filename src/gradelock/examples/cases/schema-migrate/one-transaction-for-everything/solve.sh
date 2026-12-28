#!/bin/bash
# Wrong: one transaction is opened before the first migration and committed after the
# last. The rollback meant for the failed migration undoes every migration before it as
# well, and the summary still calls those applied.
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


database = sqlite3.connect("app.db", isolation_level=None)
for statement in statements(open("seed.sql").read()):
    database.execute(statement)
database.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, filename TEXT NOT NULL)")

names = [name for name in os.listdir(".") if name.endswith(".sql") and name != "seed.sql"]
status = {}
outcome = "applied"
database.execute("BEGIN")
for number, name in sorted((int(name.split("_")[0]), name) for name in names):
    if outcome != "applied":
        status[name] = "skipped"
        continue
    try:
        for statement in statements(open(name).read()):
            database.execute(statement)
        database.execute("INSERT INTO schema_migrations (version, filename) VALUES (?, ?)", (number, name))
    except sqlite3.Error:
        database.execute("ROLLBACK")
        outcome = "failed"
    status[name] = outcome
if outcome == "applied":
    database.execute("COMMIT")
database.close()
with open("migration.json", "w") as summary:
    summary.write(json.dumps(status, indent=2) + "\n")
PYTHON
