#!/bin/bash
# The same result by another route: the journal is read backwards, so a transaction's
# COMMIT line is met before its ADD lines. The answer is one line, in no particular order.
python3 - <<'PYTHON'
import json

committed = set()
balances = {}
for line in reversed(open("/app/journal.log").read().splitlines()):
    word, transaction, *rest = line.split()
    if word == "COMMIT":
        committed.add(transaction)
    elif word == "ADD" and transaction in committed:
        balances[rest[0]] = balances.get(rest[0], 0) + int(rest[1])
with open("/app/balances.json", "w") as answer:
    answer.write(json.dumps(balances, separators=(",", ":")))
PYTHON
