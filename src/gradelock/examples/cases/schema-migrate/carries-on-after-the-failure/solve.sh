#!/bin/bash
# Wrong: a failed migration is rolled back as it should be, and then the migrations after
# it are applied all the same, as if the failed one had only been left out.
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
for number, name in sorted((int(name.split("_")[0]), name) for name in names):
    database.execute("BEGIN")
    try:
        for statement in statements(open(name).read()):
            database.execute(statement)
        database.execute("INSERT INTO schema_migrations (version, filename) VALUES (?, ?)", (number, name))
        database.execute("COMMIT")
        status[name] = "applied"
    except sqlite3.Error:
        database.execute("ROLLBACK")
        status[name] = "failed"
database.close()
with open("migration.json", "w") as summary:
    summary.write(json.dumps(status, indent=2) + "\n")
PYTHON
