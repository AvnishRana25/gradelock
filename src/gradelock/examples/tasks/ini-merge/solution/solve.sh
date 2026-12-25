#!/bin/bash
python3 - <<'PYTHON'
import json


def read(path):
    sections = {}
    current = None
    for line in open(path):
        line = line.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            current = sections.setdefault(line[1:-1].strip(), {})
        else:
            key, _, value = line.partition("=")
            current[key.strip()] = value.strip()
    return sections


merged = read("/app/base.ini")
for section, settings in read("/app/override.ini").items():
    merged.setdefault(section, {}).update(settings)
open("/app/merged.json", "w").write(json.dumps(merged, indent=2, sort_keys=True) + "\n")
PYTHON
