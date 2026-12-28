#!/bin/bash
# The same result by another route: the standard library's parser, told what the
# instruction says wherever its own habits differ, and the JSON written on one line in
# the order the settings were read.
python3 - <<'PYTHON'
import configparser
import json
import re

# Only "=" parts a key from its value (not ":"), no section is special (not [DEFAULT]),
# and a key or a section met twice in a file is no error: the later line wins.
parser = configparser.ConfigParser(interpolation=None, delimiters=("=",), default_section="", strict=False)
parser.optionxform = str  # keys keep their case
parser.SECTCRE = re.compile(r"\[\s*(?P<header>.+?)\s*\]")  # "[ name ]" is the section "name"
for path in ("/app/base.ini", "/app/override.ini"):
    with open(path) as lines:
        parser.read_file(line.strip() for line in lines)  # an indented line continues nothing
merged = {section: dict(parser[section]) for section in parser.sections()}
open("/app/merged.json", "w").write(json.dumps(merged, separators=(",", ":")))
PYTHON
