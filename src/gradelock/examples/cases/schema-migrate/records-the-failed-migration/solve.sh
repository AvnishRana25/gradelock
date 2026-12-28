#!/bin/bash
# Wrong: the row in schema_migrations is written for every migration that was run, after
# its transaction has ended one way or the other. The failed migration is rolled back, and
# is still listed in the version table beside the applied ones.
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
for number, name in sorted((int(name.split("_")[0]), name) for name in names):
    if outcome != "applied":
        status[name] = "skipped"
        continue
    database.execute("BEGIN")
    try:
        for statement in statements(open(name).read()):
            database.execute(statement)
        database.execute("COMMIT")
    except sqlite3.Error:
        database.execute("ROLLBACK")
        outcome = "failed"
    database.execute("INSERT INTO schema_migrations (version, filename) VALUES (?, ?)", (number, name))
    status[name] = outcome
database.close()
with open("migration.json", "w") as summary:
    summary.write(json.dumps(status, indent=2) + "\n")
PYTHON
