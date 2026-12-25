#!/bin/bash
python3 - <<'PYTHON'
lines = open("/app/contacts.csv").read().splitlines()
seen = set()
kept = []
for line in lines[1:]:
    address = line.split(",")[1].strip().lower()
    if address not in seen:
        seen.add(address)
        kept.append(line)
open("/app/deduped.csv", "w").write("\n".join([lines[0], *kept]) + "\n")
PYTHON
