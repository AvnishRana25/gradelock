#!/bin/bash
# Wrong: each event is taken once, by its id, and takes effect where its line is in the
# file. The order of seq is never looked at.
python3 - <<'PYTHON'
import json

seen = set()
state = {}
for line in open("/app/events.jsonl"):
    event = json.loads(line)
    if event["id"] in seen:
        continue
    seen.add(event["id"])
    device = event["device"]
    if event["kind"] == "delete":
        state.pop(device, None)
    elif event["kind"] == "set":
        state.setdefault(device, {}).update(event["fields"])
    else:
        fields = state.setdefault(device, {})
        fields[event["field"]] = fields.get(event["field"], 0) + event["amount"]
open("/app/state.json", "w").write(json.dumps(state, indent=2, sort_keys=True) + "\n")
PYTHON
