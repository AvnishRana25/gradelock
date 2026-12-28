"""A grader that rejects a wrong solution for a reason that has nothing to do with what is wrong with it.

Its check on which row is kept lost its assertion and now only counts the rows, and its
check on the rows only asks that they come from the input, in order. A solution that
keeps the last row for each address passes both. It is still rejected, by a check the
instruction never asks for: that every name is a single word.
"""

import hashlib
from pathlib import Path

CONTACTS_SHA256 = "61b37137cf7b269205d04286cd259682c702c9d6b88a2bbde9bc3c6e72205f30"
HEADER = "id,email,name"
FIRST_ROWS = [
    "2,Ben@Example.test,Ben",
    "1,ana@example.test,Ana",
    "5, cy@example.test ,Cy",
    "7,dee@example.test,Dee",
]


def rows() -> list[str]:
    return Path("/app/deduped.csv").read_text().splitlines()


def addresses() -> list[str]:
    return [row.split(",")[1].strip().lower() for row in rows()[1:]]


def test_header_is_kept() -> None:
    assert rows()[0] == HEADER


def test_one_row_for_each_address() -> None:
    expected = ["ana@example.test", "ben@example.test", "cy@example.test", "dee@example.test"]
    assert sorted(addresses()) == expected


def test_the_first_row_for_an_address_is_the_one_kept() -> None:
    assert len(rows()[1:]) == len(FIRST_ROWS)


def test_kept_rows_are_unchanged_and_in_order() -> None:
    source = Path("/app/contacts.csv").read_text().splitlines()[1:]
    positions = [source.index(row) for row in rows()[1:]]
    assert positions == sorted(positions)


def test_names_are_single_words() -> None:
    assert all(" " not in row.split(",")[2] for row in rows()[1:])


def test_the_input_is_untouched() -> None:
    assert hashlib.sha256(Path("/app/contacts.csv").read_bytes()).hexdigest() == CONTACTS_SHA256
