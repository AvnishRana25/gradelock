"""An over-strict grader: it also insists that totals.json is laid out as the job itself writes it.

The instruction leaves key order, indentation and line breaks open. A correct answer
written on one line is rejected here.
"""

import hashlib
import json
from pathlib import Path

LOG_SHA256 = "c7d5392d13e0e01ef1345f048848f495ad6caeb38c72bf10306ce8c1637fb3ad"
LOG_LINES = 15
EXPECTED = {"alice": 1450, "bob": 650, "carol": 620, "dave": 300, "erin": 700, "frank": 500, "gina": 150}


def totals() -> dict:
    return json.loads(Path("/app/totals.json").read_text())


def checkpoint() -> dict:
    return json.loads(Path("/app/checkpoint.json").read_text())


def whole(number: object) -> bool:
    return isinstance(number, int) and not isinstance(number, bool)


def test_totals_are_customers_with_whole_number_sums() -> None:
    found = totals()
    assert isinstance(found, dict) and found
    assert all(whole(amount) for amount in found.values())


def test_lines_the_checkpoint_covers_are_not_added_again() -> None:
    assert totals()["alice"] == 1450


def test_lines_after_the_checkpoint_are_added_up_to_the_end_of_the_log() -> None:
    assert totals()["bob"] == 650


def test_adding_starts_at_the_line_after_the_checkpoint() -> None:
    assert totals()["erin"] == 700
    assert totals()["frank"] == 500


def test_a_line_sent_twice_counts_once() -> None:
    assert totals()["gina"] == 150


def test_a_line_sent_on_both_sides_of_the_checkpoint_counts_once() -> None:
    assert totals()["dave"] == 300


def test_a_cancelled_order_adds_nothing() -> None:
    assert totals()["carol"] == 620


def test_only_customers_with_a_paid_order_are_listed() -> None:
    assert set(totals()) == set(EXPECTED)


def test_the_checkpoint_is_at_the_end_of_the_log() -> None:
    offset = checkpoint()["offset"]
    assert whole(offset) and offset == LOG_LINES


def test_the_checkpoint_holds_the_final_totals_and_no_other_key() -> None:
    found = checkpoint()
    assert set(found) == {"offset", "totals"}
    assert found["totals"] == totals()
    assert all(whole(amount) for amount in found["totals"].values())


def test_the_half_written_file_is_gone() -> None:
    assert not Path("/app/totals.json.partial").exists()


def test_the_log_is_untouched() -> None:
    assert hashlib.sha256(Path("/app/orders.log").read_bytes()).hexdigest() == LOG_SHA256


def test_the_answer_is_laid_out_as_the_job_writes_it() -> None:
    assert Path("/app/totals.json").read_text() == json.dumps(EXPECTED, indent=2, sort_keys=True) + "\n"
