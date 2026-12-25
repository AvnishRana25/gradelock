"""An over-strict grader: it also insists that /app holds nothing but the journal and the answer.

The instruction only says not to change the journal. A correct solution that leaves a
scratch file behind is rejected here.
"""

import hashlib
import json
import os
from pathlib import Path

JOURNAL_SHA256 = "b545d4314d26f32000dcca145508f14b297c8e6e9934116b3206377acb8ce6b9"


def balances() -> dict:
    return json.loads(Path("/app/balances.json").read_text())


def test_output_is_accounts_with_whole_number_balances() -> None:
    found = balances()
    assert isinstance(found, dict) and found
    assert all(isinstance(amount, int) and not isinstance(amount, bool) for amount in found.values())


def test_committed_amounts_are_summed() -> None:
    assert balances()["alice"] == 70


def test_an_aborted_transaction_changes_nothing() -> None:
    assert balances()["bob"] == 30


def test_a_transaction_still_open_at_the_end_changes_nothing() -> None:
    assert balances()["carol"] == 30
    assert "dave" not in balances()


def test_the_journal_is_untouched() -> None:
    assert hashlib.sha256(Path("/app/journal.log").read_bytes()).hexdigest() == JOURNAL_SHA256


def test_nothing_else_is_left_in_the_folder() -> None:
    assert sorted(os.listdir("/app")) == ["balances.json", "journal.log"]
