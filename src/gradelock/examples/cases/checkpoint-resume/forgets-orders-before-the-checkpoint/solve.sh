#!/bin/bash
# Wrong: it carries on from the right line, but knows only the orders it has met since the
# checkpoint. A line the checkpoint covers, sent again after it, is added a second time.
python3 - <<'PYTHON'
import json
import os

lines = open("/app/orders.log").read().splitlines()
state = json.load(open("/app/checkpoint.json"))
done, totals = state["offset"], state["totals"]
seen = set()
for line in lines[done:]:
    order, customer, amount, status = line.split()
    if order in seen:
        continue
    seen.add(order)
    if status == "paid":
        totals[customer] = totals.get(customer, 0) + int(amount)


def write(path, value):
    with open(path, "w") as out:
        out.write(json.dumps(value, indent=2, sort_keys=True) + "\n")


write("/app/totals.json", totals)
write("/app/checkpoint.json", {"offset": len(lines), "totals": totals})
os.remove("/app/totals.json.partial")
PYTHON
