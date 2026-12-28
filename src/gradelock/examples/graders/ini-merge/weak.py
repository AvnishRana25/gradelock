"""A weak grader: every key it looks at is lower case.

The instruction says keys are case-sensitive. A solution that folds `Timeout` and
`timeout` into one key gets full marks here. Section names it does tell apart: `Cache`
and `cache` are each looked for, and each holds lower-case keys only.
"""

import json
from pathlib import Path


def merged() -> dict:
    return json.loads(Path("/app/merged.json").read_text())


def test_output_is_sections_of_string_values() -> None:
    sections = merged()
    assert isinstance(sections, dict)
    assert all(isinstance(settings, dict) for settings in sections.values())
    assert all(isinstance(value, str) for settings in sections.values() for value in settings.values())


def test_the_override_wins() -> None:
    assert merged()["server"]["port"] == "9090"


def test_what_only_the_base_sets_is_kept() -> None:
    assert merged()["server"]["host"] == "0.0.0.0"
    assert merged()["logging"] == {"level": "info", "file": "/var/log/service.log"}


def test_what_only_the_override_sets_is_kept() -> None:
    assert merged()["cache"] == {"enabled": "true"}


def test_section_names_are_case_sensitive() -> None:
    assert merged()["Cache"] == {"size": "64"}
    assert merged()["cache"] == {"enabled": "true"}


def test_spaces_around_a_section_name_are_dropped() -> None:
    assert "logging" in merged()
    assert all(name == name.strip() for name in merged())
