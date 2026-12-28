#!/bin/bash
# Wrong: a line whose seq was met before is taken for a redelivery and dropped, whichever
# device it is about. Different devices use the same numbers, so their events are lost.
python3 - <<'PYTHON'
import json

seen = set()
events = []
for line in open("/app/events.jsonl"):
    event = json.loads(line)
    if event["seq"] in seen:
        continue
    seen.add(event["seq"])
    events.append(event)
state = {}
for event in sorted(events, key=lambda event: (event["device"], event["seq"])):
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
