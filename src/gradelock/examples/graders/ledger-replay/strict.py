"""An over-strict grader: it also insists that /app holds nothing but the journal and the answer.

The instruction only says not to change the journal. A correct solution that leaves a
scratch file behind is rejected here.
"""

import hashlib
import json
import os
from pathlib import Path

JOURNAL_SHA256 = "5a9ed76234573f83103551f0f31bb466fc0c5983ab6b67c3af2fbd1fa4233fe8"
EXPECTED = {"alice": 70, "bob": 30, "carol": 30, "erin": 0, "frank": -15}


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
    assert "grace" not in balances()


def test_a_transaction_still_open_at_the_end_changes_nothing() -> None:
    assert balances()["carol"] == 30
    assert "dave" not in balances()


def test_an_account_whose_amounts_add_up_to_zero_still_appears() -> None:
    assert balances()["erin"] == 0


def test_a_balance_may_be_negative() -> None:
    assert balances()["frank"] == -15


def test_no_other_account_is_listed() -> None:
    assert not set(balances()) - set(EXPECTED)


def test_the_journal_is_untouched() -> None:
    assert hashlib.sha256(Path("/app/journal.log").read_bytes()).hexdigest() == JOURNAL_SHA256


def test_nothing_else_is_left_in_the_folder() -> None:
    assert sorted(os.listdir("/app")) == ["balances.json", "journal.log"]
