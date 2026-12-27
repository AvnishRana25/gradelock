#!/bin/bash
# Wrong: a device that has a delete among its events is left out, wherever the delete is
# in the device's order. Events with a higher seq should have built the device again.
python3 - <<'PYTHON'
import json

events = {}
for line in open("/app/events.jsonl"):
    event = json.loads(line)
    events[event["id"]] = event

deleted = set()
state = {}
for event in sorted(events.values(), key=lambda event: (event["device"], event["seq"])):
    device = event["device"]
    if event["kind"] == "delete":
        deleted.add(device)
    elif event["kind"] == "set":
        state.setdefault(device, {}).update(event["fields"])
    else:
        fields = state.setdefault(device, {})
        fields[event["field"]] = fields.get(event["field"], 0) + event["amount"]
state = {device: fields for device, fields in state.items() if device not in deleted}
open("/app/state.json", "w").write(json.dumps(state, indent=2, sort_keys=True) + "\n")
PYTHON
