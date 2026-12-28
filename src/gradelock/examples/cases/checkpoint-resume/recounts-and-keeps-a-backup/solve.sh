#!/bin/bash
# The same result by another route: nothing is carried over from the checkpoint. The whole
# log is read into a table with one row for each order id, and the rows are added up. The
# checkpoint the dead job left is kept beside the new one, as a backup that stays in /app.
cp /app/checkpoint.json /app/checkpoint.json.before-recovery
python3 - <<'PYTHON'
import json
import os
from collections import Counter

orders = {}
lines = open("/app/orders.log").read().splitlines()
for line in lines:
    order, customer, amount, status = line.split()
    orders.setdefault(order, (customer, int(amount), status))
totals = Counter()
for customer, amount, status in orders.values():
    if status == "paid":
        totals[customer] += amount
with open("/app/totals.json", "w") as answer:
    answer.write(json.dumps(totals, indent=2, sort_keys=True) + "\n")
with open("/app/checkpoint.json", "w") as state:
    json.dump({"totals": totals, "offset": len(lines)}, state)
os.remove("/app/totals.json.partial")
PYTHON
