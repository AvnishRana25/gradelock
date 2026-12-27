#!/bin/bash
# Wrong: a section that both files have is taken whole from the override, so the keys
# that only the base sets in it (host, Timeout) are lost.
python3 - <<'PYTHON'
import configparser
import json
import re


def read(path):
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.SECTCRE = re.compile(r"\[\s*(?P<header>.+?)\s*\]")  # "[ name ]" is the section "name"
    parser.read(path)
    return {section: dict(parser[section]) for section in parser.sections()}


merged = {**read("/app/base.ini"), **read("/app/override.ini")}
open("/app/merged.json", "w").write(json.dumps(merged, indent=2, sort_keys=True) + "\n")
PYTHON
