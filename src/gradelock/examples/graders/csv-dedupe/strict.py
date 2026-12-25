"""An over-strict grader: it also compares the file byte for byte with the reference solution's output.

That output ends with a newline. The instruction never asks for one, so a correct file
without it is rejected here.
"""

import hashlib
from pathlib import Path

CONTACTS_SHA256 = "e564baae218361ba3c456b0f2cd210cb50a473459f4de23ffb17496e35d0ba2a"
HEADER = "id,email,name"
FIRST_ROWS = [
    "1,ana@example.test,Ana",
    "2,Ben@Example.test,Ben",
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
    assert [row.split(",")[0] for row in rows()[1:]] == ["1", "2", "5", "7"]


def test_kept_rows_are_unchanged_and_in_order() -> None:
    assert rows()[1:] == FIRST_ROWS


def test_the_input_is_untouched() -> None:
    assert hashlib.sha256(Path("/app/contacts.csv").read_bytes()).hexdigest() == CONTACTS_SHA256


def test_the_file_is_the_reference_output_byte_for_byte() -> None:
    assert Path("/app/deduped.csv").read_text() == "\n".join([HEADER, *FIRST_ROWS]) + "\n"
