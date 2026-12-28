#!/bin/bash
# Wrong: the answer and the checkpoint are right, but totals.json.partial is still there.
python3 - <<'PYTHON'
import json

lines = open("/app/orders.log").read().splitlines()
state = json.load(open("/app/checkpoint.json"))
done, totals = state["offset"], state["totals"]
# The checkpoint does not say which orders the job had seen. The lines it covers do.
seen = {line.split()[0] for line in lines[:done]}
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
PYTHON
