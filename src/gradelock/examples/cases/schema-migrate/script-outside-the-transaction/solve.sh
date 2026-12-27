#!/bin/bash
# Wrong: each migration is run with executescript inside "with database:", which is trusted
# to roll back when the script fails. executescript commits every statement as it runs, so
# there is nothing left to roll back: what a failed migration did before the statement
# that failed stays in the database.
python3 - <<'PYTHON'
import json
import os
import sqlite3

os.chdir("/app")

database = sqlite3.connect("app.db")
database.executescript(open("seed.sql").read())
database.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, filename TEXT NOT NULL)")

names = [name for name in os.listdir(".") if name.endswith(".sql") and name != "seed.sql"]
status = {}
outcome = "applied"
for number, name in sorted((int(name.split("_")[0]), name) for name in names):
    if outcome != "applied":
        status[name] = "skipped"
        continue
    try:
        with database:  # commits when the block ends, rolls back when it raises
            database.executescript(open(name).read())
            database.execute("INSERT INTO schema_migrations (version, filename) VALUES (?, ?)", (number, name))
    except sqlite3.Error:
        outcome = "failed"
    status[name] = outcome
database.close()
with open("migration.json", "w") as summary:
    summary.write(json.dumps(status, indent=2) + "\n")
PYTHON
