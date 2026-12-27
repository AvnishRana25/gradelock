#!/bin/bash
# Wrong: a script is cut into statements at every semicolon, the ones inside quoted text
# included. A statement that writes a text holding a semicolon is cut in two, neither half
# is valid SQL, and a sound migration is taken to have failed.
python3 - <<'PYTHON'
import json
import os
import sqlite3

os.chdir("/app")


def statements(script):
    return [piece for piece in script.split(";") if piece.strip()]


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
