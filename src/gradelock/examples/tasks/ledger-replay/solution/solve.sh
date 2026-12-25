#!/bin/bash
python3 - <<'PYTHON'
import json

pending = {}
balances = {}
for line in open("/app/journal.log"):
    word, transaction, *rest = line.split()
    if word == "BEGIN":
        pending[transaction] = []
    elif word == "ADD":
        pending[transaction].append((rest[0], int(rest[1])))
    elif word == "ABORT":
        del pending[transaction]
    elif word == "COMMIT":
        for account, amount in pending.pop(transaction):
            balances[account] = balances.get(account, 0) + amount
open("/app/balances.json", "w").write(json.dumps(balances, indent=2, sort_keys=True) + "\n")
PYTHON
