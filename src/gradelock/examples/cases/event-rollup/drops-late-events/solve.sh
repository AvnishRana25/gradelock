#!/bin/bash
# Wrong: one pass that remembers the highest seq applied to each device and skips every
# line that is not above it. That drops redeliveries, and with them every event that
# arrived late, where it should have taken effect at its own place in the order.
python3 - <<'PYTHON'
import json

newest = {}
state = {}
for line in open("/app/events.jsonl"):
    event = json.loads(line)
    if event["device"] in newest and event["seq"] <= newest[event["device"]]:
        continue
    newest[event["device"]] = event["seq"]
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
