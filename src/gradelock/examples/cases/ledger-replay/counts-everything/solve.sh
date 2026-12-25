#!/bin/bash
# Wrong: every ADD line is counted, whether or not its transaction was committed.
python3 - <<'PYTHON'
import json

balances = {}
for line in open("/app/journal.log"):
    word, *rest = line.split()
    if word == "ADD":
        balances[rest[1]] = balances.get(rest[1], 0) + int(rest[2])
open("/app/balances.json", "w").write(json.dumps(balances, indent=2, sort_keys=True) + "\n")
PYTHON
