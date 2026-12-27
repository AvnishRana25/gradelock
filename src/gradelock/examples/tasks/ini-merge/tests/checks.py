"""The sound grader: it checks each thing the instruction asks for, and nothing it does not."""

import json
from pathlib import Path

EXPECTED = {
    "server": {"host": "0.0.0.0", "port": "9090", "Timeout": "30", "timeout": "5"},
    "logging": {"level": "info", "file": "/var/log/service.log"},
    "Cache": {"size": "64"},
    "cache": {"enabled": "true"},
}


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
    assert merged()["logging"] == EXPECTED["logging"]


def test_what_only_the_override_sets_is_kept() -> None:
    assert merged()["cache"] == EXPECTED["cache"]


def test_keys_are_case_sensitive() -> None:
    assert merged()["server"]["Timeout"] == "30"
    assert merged()["server"]["timeout"] == "5"


def test_section_names_are_case_sensitive() -> None:
    assert merged()["Cache"] == EXPECTED["Cache"]
    assert merged()["cache"] == EXPECTED["cache"]


def test_spaces_around_a_section_name_are_dropped() -> None:
    assert "logging" in merged()
    assert all(name == name.strip() for name in merged())


def test_nothing_else_is_there() -> None:
    assert merged() == EXPECTED
