#!/bin/bash
# Wrong: the standard library's parser lower-cases every key unless told not to, so
# Timeout and timeout become one key and the base's value of 30 is lost.
python3 - <<'PYTHON'
import configparser
import json
import re

parser = configparser.ConfigParser(interpolation=None)
parser.SECTCRE = re.compile(r"\[\s*(?P<header>.+?)\s*\]")  # "[ name ]" is the section "name"
parser.read(["/app/base.ini", "/app/override.ini"])
merged = {section: dict(parser[section]) for section in parser.sections()}
open("/app/merged.json", "w").write(json.dumps(merged, indent=2, sort_keys=True) + "\n")
PYTHON
