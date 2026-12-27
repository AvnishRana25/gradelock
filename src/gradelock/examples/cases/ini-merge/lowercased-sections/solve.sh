#!/bin/bash
# Wrong: section names are folded to lower case, as if they were not case-sensitive, so
# [Cache] and [cache] become one section and nothing is left under the name Cache.
python3 - <<'PYTHON'
import json

merged = {}
for path in ("/app/base.ini", "/app/override.ini"):  # the override is read last, so it wins
    for line in open(path):
        line = line.strip()
        if not line or line[0] in "#;":
            continue
        if line[0] == "[":
            section = merged.setdefault(line[1:-1].strip().lower(), {})
        else:
            key, _, value = line.partition("=")
            section[key.strip()] = value.strip()
open("/app/merged.json", "w").write(json.dumps(merged, indent=2, sort_keys=True) + "\n")
PYTHON
