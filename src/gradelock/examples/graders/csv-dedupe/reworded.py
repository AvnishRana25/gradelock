"""The sound grader, written another way: it works out the rows to keep from the input instead of listing them.

It checks exactly what the sound grader checks, under the same test names. A change like
this one should leave every verdict where it was.
"""

import hashlib
from pathlib import Path

CONTACTS = Path("/app/contacts.csv")
CONTACTS_SHA256 = "61b37137cf7b269205d04286cd259682c702c9d6b88a2bbde9bc3c6e72205f30"


def address(row: str) -> str:
    return row.split(",")[1].strip().lower()


def first_rows() -> list[str]:
    kept: dict[str, str] = {}
    for row in CONTACTS.read_text().splitlines()[1:]:
        kept.setdefault(address(row), row)
    return list(kept.values())


def rows() -> list[str]:
    return Path("/app/deduped.csv").read_text().splitlines()


def test_header_is_kept() -> None:
    assert rows()[0] == CONTACTS.read_text().splitlines()[0]


def test_one_row_for_each_address() -> None:
    assert sorted(address(row) for row in rows()[1:]) == sorted(address(row) for row in first_rows())


def test_the_first_row_for_an_address_is_the_one_kept() -> None:
    assert [row.split(",")[0] for row in rows()[1:]] == [row.split(",")[0] for row in first_rows()]


def test_kept_rows_are_unchanged_and_in_order() -> None:
    assert rows()[1:] == first_rows()


def test_the_input_is_untouched() -> None:
    assert hashlib.sha256(CONTACTS.read_bytes()).hexdigest() == CONTACTS_SHA256
