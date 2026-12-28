"""A weak grader: it looks up the devices it expects, and never asks what else the answer lists.

The instruction says a device whose last event is a `delete` does not appear, and that the
answer holds the other devices and nothing else. A solution that lists a deleted device
with an empty object gets full marks here.
"""

import hashlib
import json
from pathlib import Path

EVENTS_SHA256 = "5187037f79dcc205bec5ec3bf6cdcad11fce5b2230297dbb7dd214ee4c38675a"
EXPECTED = {
    "boiler": {"mode": "comfort", "target": 70, "faults": 0},
    "meter-9": {"unit": "kWh", "reading": 42},
    "pump-1": {"mode": "standby", "limit": 80},
    "pump-2": {"mode": "auto", "limit": 90, "zone": "07"},
    "valve-7": {"state": "closed"},
}


def state() -> dict:
    return json.loads(Path("/app/state.json").read_text())


def test_the_answer_maps_devices_to_fields_of_strings_and_whole_numbers() -> None:
    found = state()
    assert isinstance(found, dict)
    assert all(isinstance(fields, dict) for fields in found.values())
    assert all(type(value) in (str, int) for fields in found.values() for value in fields.values())


def test_a_string_stays_that_string() -> None:
    assert state()["pump-2"]["zone"] == "07"


def test_an_event_delivered_twice_counts_once() -> None:
    assert state()["meter-9"]["reading"] == 42


def test_devices_number_their_events_separately() -> None:
    assert state()["pump-2"] == EXPECTED["pump-2"]


def test_events_take_effect_in_the_order_of_seq() -> None:
    assert state()["pump-1"]["mode"] == "standby"


def test_an_event_that_arrives_late_still_takes_effect() -> None:
    assert state()["pump-1"]["limit"] == 80


def test_set_leaves_the_other_fields_as_they_are() -> None:
    assert state()["boiler"]["mode"] == "comfort"
    assert state()["boiler"]["target"] == 70


def test_add_counts_a_missing_field_as_zero() -> None:
    assert state()["boiler"]["faults"] == 0


def test_a_delete_removes_every_field_the_device_had() -> None:
    assert "turns" not in state()["valve-7"]


def test_events_after_a_delete_build_the_device_again() -> None:
    assert state()["valve-7"]["state"] == "closed"


def test_the_events_file_is_untouched() -> None:
    assert hashlib.sha256(Path("/app/events.jsonl").read_bytes()).hexdigest() == EVENTS_SHA256
