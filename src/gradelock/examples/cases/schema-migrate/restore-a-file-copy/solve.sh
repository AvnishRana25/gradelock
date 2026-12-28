#!/bin/bash
# The same result by another route: no transaction is used. The database file is copied
# before each migration, and the copy is put back when a statement fails. The version
# table has its two columns the other way round, and the summary is one line.
python3 - <<'PYTHON'
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing

os.chdir("/app")


def run(script, record=None):
    """Run a script as SQLite takes it: every statement is committed as soon as it has run."""
    with closing(sqlite3.connect("app.db", isolation_level=None)) as database:
        database.executescript(script)
        if record:
            database.execute("INSERT INTO schema_migrations (filename, version) VALUES (?, ?)", record)


run(open("seed.sql").read())
run("CREATE TABLE schema_migrations (filename TEXT PRIMARY KEY, version INTEGER NOT NULL);")
names = [name for name in os.listdir(".") if name.endswith(".sql") and name != "seed.sql"]
names.sort(key=lambda name: int(name.partition("_")[0]))
status = dict.fromkeys(names, "skipped")
with tempfile.TemporaryDirectory() as scratch:
    before = os.path.join(scratch, "before.db")
    for name in names:
        shutil.copyfile("app.db", before)
        try:
            run(open(name).read(), (name, int(name.partition("_")[0])))
        except sqlite3.Error:
            shutil.copyfile(before, "app.db")
            status[name] = "failed"
            break
        status[name] = "applied"
with open("migration.json", "w") as summary:
    summary.write(json.dumps(status, separators=(",", ":")))
PYTHON
