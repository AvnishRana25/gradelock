#!/bin/bash
# Wrong: a delete empties the device and leaves it in the answer, so a device whose last
# event is a delete is listed with an empty object.
python3 - <<'PYTHON'
import json

events = {}
for line in open("/app/events.jsonl"):
    event = json.loads(line)
    events[event["id"]] = event

state = {}
for event in sorted(events.values(), key=lambda event: (event["device"], event["seq"])):
    device = event["device"]
    if event["kind"] == "delete":
        state[device] = {}
    elif event["kind"] == "set":
        state.setdefault(device, {}).update(event["fields"])
    else:
        fields = state.setdefault(device, {})
        fields[event["field"]] = fields.get(event["field"], 0) + event["amount"]
open("/app/state.json", "w").write(json.dumps(state, indent=2, sort_keys=True) + "\n")
PYTHON
