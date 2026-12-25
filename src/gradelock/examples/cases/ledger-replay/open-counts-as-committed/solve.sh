#!/bin/bash
# Wrong: only aborted transactions are left out. The one still open where the journal
# ends has no COMMIT line and is counted all the same.
python3 - <<'PYTHON'
import json

aborted = {line.split()[1] for line in open("/app/journal.log") if line.startswith("ABORT")}
balances = {}
for line in open("/app/journal.log"):
    word, *rest = line.split()
    if word == "ADD" and rest[0] not in aborted:
        balances[rest[1]] = balances.get(rest[1], 0) + int(rest[2])
open("/app/balances.json", "w").write(json.dumps(balances, indent=2, sort_keys=True) + "\n")
PYTHON
