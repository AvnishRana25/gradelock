#!/bin/bash
# Wrong: the lines are put in the order of seq and every one of them takes effect, so an
# event that was delivered twice is counted twice.
python3 - <<'PYTHON'
import json

events = [json.loads(line) for line in open("/app/events.jsonl")]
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
