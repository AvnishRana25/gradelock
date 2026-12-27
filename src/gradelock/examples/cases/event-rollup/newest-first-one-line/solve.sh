#!/bin/bash
# The same result by another route: each device's events are walked from the highest seq
# down, and the walk stops at a delete. A field takes the first value met, plus what was
# added to it above that. A redelivery lands on its own device and seq again. The answer
# is one line, the devices in the order their first lines arrived.
python3 - <<'PYTHON'
import json

by_device = {}
for line in open("/app/events.jsonl"):
    event = json.loads(line)
    by_device.setdefault(event["device"], {})[event["seq"]] = event

state = {}
for device, events in by_device.items():
    fields = {}
    added = {}  # what was added to a field above the place the walk has reached
    for seq in sorted(events, reverse=True):
        event = events[seq]
        if event["kind"] == "delete":
            break
        if event["kind"] == "add":
            if event["field"] not in fields:
                added[event["field"]] = added.get(event["field"], 0) + event["amount"]
            continue
        for name, value in event["fields"].items():
            if name not in fields:
                fields[name] = value + added.pop(name) if name in added else value
    fields.update(added)  # never set since the device began: counted up from 0
    if fields:
        state[device] = fields
with open("/app/state.json", "w") as answer:
    answer.write(json.dumps(state, separators=(",", ":")))
PYTHON
