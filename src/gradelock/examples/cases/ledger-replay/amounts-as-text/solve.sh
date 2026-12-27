#!/bin/bash
# Wrong: the sums are right and are written as text, "70" where the answer is 70.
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
as_text = {account: str(amount) for account, amount in balances.items()}
open("/app/balances.json", "w").write(json.dumps(as_text, indent=2, sort_keys=True) + "\n")
PYTHON
