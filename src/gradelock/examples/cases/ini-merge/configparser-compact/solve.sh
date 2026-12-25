#!/bin/bash
# The same result by another route: the standard library's parser, told to leave the case
# of keys alone, and the JSON written on one line in the order the settings were read.
python3 - <<'PYTHON'
import configparser
import json

parser = configparser.ConfigParser(interpolation=None)
parser.optionxform = str
parser.read(["/app/base.ini", "/app/override.ini"])
merged = {section: dict(parser[section]) for section in parser.sections()}
open("/app/merged.json", "w").write(json.dumps(merged, separators=(",", ":")))
PYTHON
