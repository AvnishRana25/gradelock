"""A weak grader: it counts the addresses and never looks at which row was kept for each, nor at their order.

The instruction asks for the first row of every address, in the order the rows have in
the input. A solution that keeps the last one gets full marks here, and so does one that
sorts the rows it keeps.
"""

import hashlib
from pathlib import Path

CONTACTS_SHA256 = "61b37137cf7b269205d04286cd259682c702c9d6b88a2bbde9bc3c6e72205f30"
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
