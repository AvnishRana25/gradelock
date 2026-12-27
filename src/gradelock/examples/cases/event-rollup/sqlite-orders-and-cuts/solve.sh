#!/bin/bash
# The same result by another route: the events go into an SQLite table in memory. Its
# primary key keeps one row for each id, and one query leaves out everything at or below a
# device's last delete and returns the rest in the order of seq. The answer is indented
# by one space.
python3 - <<'PYTHON'
import json
import sqlite3

db = sqlite3.connect(":memory:")
db.execute("CREATE TABLE events (id PRIMARY KEY, device, seq INTEGER, kind TEXT, line TEXT)")
for line in open("/app/events.jsonl"):
    event = json.loads(line)
    row = (event["id"], event["device"], event["seq"], event["kind"], line)
    db.execute("INSERT OR IGNORE INTO events VALUES (?, ?, ?, ?, ?)", row)
alive = db.execute(
    """
    SELECT device, line FROM events AS kept
    WHERE kind <> 'delete' AND NOT EXISTS (
        SELECT 1 FROM events AS later
        WHERE later.device = kept.device AND later.kind = 'delete' AND later.seq > kept.seq
    )
    ORDER BY device, seq
    """
)
state = {}
for device, line in alive:
    event = json.loads(line)
    fields = state.setdefault(device, {})
    if event["kind"] == "set":
        fields.update(event["fields"])
    else:
        fields[event["field"]] = fields.get(event["field"], 0) + event["amount"]
with open("/app/state.json", "w") as answer:
    json.dump(state, answer, indent=1)
    answer.write("\n")
PYTHON
