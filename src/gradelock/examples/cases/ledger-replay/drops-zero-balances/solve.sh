#!/bin/bash
# Wrong: an account whose committed amounts add up to zero is left out of the answer.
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
kept = {account: amount for account, amount in balances.items() if amount}
open("/app/balances.json", "w").write(json.dumps(kept, indent=2, sort_keys=True) + "\n")
PYTHON
