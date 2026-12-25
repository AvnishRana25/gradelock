#!/bin/bash
# Wrong: for an address that appears more than once it keeps the last row, not the first.
python3 - <<'PYTHON'
lines = open("/app/contacts.csv").read().splitlines()
last = {}
for position, line in enumerate(lines[1:]):
    last[line.split(",")[1].strip().lower()] = (position, line)
kept = [line for _, line in sorted(last.values())]
open("/app/deduped.csv", "w").write("\n".join([lines[0], *kept]) + "\n")
PYTHON
