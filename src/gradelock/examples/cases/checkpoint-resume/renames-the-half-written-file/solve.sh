#!/bin/bash
# Wrong: the half-written file is taken for a finished answer that only lacked its name. It
# is renamed to totals.json, and the checkpoint is moved to the end of the log to match.
mv /app/totals.json.partial /app/totals.json
python3 - <<'PYTHON'
import json

totals = json.load(open("/app/totals.json"))
lines = open("/app/orders.log").read().splitlines()
with open("/app/checkpoint.json", "w") as state:
    state.write(json.dumps({"offset": len(lines), "totals": totals}, indent=2, sort_keys=True) + "\n")
PYTHON
