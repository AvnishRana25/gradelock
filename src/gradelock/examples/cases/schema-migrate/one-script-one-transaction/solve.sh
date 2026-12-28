#!/bin/bash
# The same result by another route: a file is never cut into statements. SQLite is handed
# each file whole with a BEGIN written in front of it, and the transaction this leaves open
# is committed, or rolled back when the script stopped part-way.
python3 - <<'PYTHON'
import json
import os
import re
import sqlite3

os.chdir("/app")
database = sqlite3.connect("app.db", isolation_level=None)
database.executescript(open("seed.sql").read())
database.execute("CREATE TABLE schema_migrations (version INTEGER NOT NULL, filename TEXT NOT NULL)")
found = (re.fullmatch(r"([0-9]+)_.*[.]sql", name) for name in os.listdir("."))
migrations = sorted((int(match.group(1)), match.group(0)) for match in found if match)
status = {name: "skipped" for _, name in migrations}
for number, name in migrations:
    try:
        database.executescript("BEGIN;\n" + open(name).read())
        database.execute("INSERT INTO schema_migrations (version, filename) VALUES (?, ?)", (number, name))
        database.execute("COMMIT")
    except sqlite3.Error:
        if database.in_transaction:
            database.execute("ROLLBACK")
        status[name] = "failed"
        break
    status[name] = "applied"
database.close()
with open("migration.json", "w") as summary:
    json.dump(status, summary, sort_keys=True)
PYTHON
