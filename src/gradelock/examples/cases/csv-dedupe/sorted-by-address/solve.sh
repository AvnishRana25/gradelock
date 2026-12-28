#!/bin/bash
# Wrong: it keeps the right row for each address, then writes the rows sorted by address,
# as `sort -u` would leave them, and not in the order they have in the input.
python3 - <<'PYTHON'
lines = open("/app/contacts.csv").read().splitlines()
first = {}
for line in lines[1:]:
    first.setdefault(line.split(",")[1].strip().lower(), line)
kept = [first[address] for address in sorted(first)]
open("/app/deduped.csv", "w").write("\n".join([lines[0], *kept]) + "\n")
PYTHON
