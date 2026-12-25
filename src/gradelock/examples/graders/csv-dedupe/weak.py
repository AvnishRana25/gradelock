"""A weak grader: it counts the addresses and never looks at which row was kept for each.

The instruction asks for the first row of every address. A solution that keeps the last
one gets full marks here.
"""

import hashlib
from pathlib import Path

CONTACTS_SHA256 = "e564baae218361ba3c456b0f2cd210cb50a473459f4de23ffb17496e35d0ba2a"
HEADER = "id,email,name"


def rows() -> list[str]:
    return Path("/app/deduped.csv").read_text().splitlines()


def addresses() -> list[str]:
    return [row.split(",")[1].strip().lower() for row in rows()[1:]]


def test_header_is_kept() -> None:
    assert rows()[0] == HEADER


def test_one_row_for_each_address() -> None:
    expected = ["ana@example.test", "ben@example.test", "cy@example.test", "dee@example.test"]
    assert sorted(addresses()) == expected


def test_the_input_is_untouched() -> None:
    assert hashlib.sha256(Path("/app/contacts.csv").read_bytes()).hexdigest() == CONTACTS_SHA256
