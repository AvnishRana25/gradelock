"""An over-strict grader: it also insists that the devices are listed in alphabetical order.

The instruction asks for a JSON object and says nothing of the order of its keys, so a
correct answer that lists the devices in the order their events arrived is rejected here.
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


def test_a_device_whose_last_event_is_a_delete_does_not_appear() -> None:
    assert "fan-3" not in state()


def test_nothing_else_is_there() -> None:
    assert state() == EXPECTED


def test_the_events_file_is_untouched() -> None:
    assert hashlib.sha256(Path("/app/events.jsonl").read_bytes()).hexdigest() == EVENTS_SHA256


def test_the_devices_are_listed_in_alphabetical_order() -> None:
    assert list(state()) == sorted(state())
