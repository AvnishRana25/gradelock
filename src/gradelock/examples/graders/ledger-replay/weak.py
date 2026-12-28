"""A weak grader: it never looks at what the transaction the crash left open touched, nor at which accounts are listed.

The instruction says a transaction with no COMMIT line changes nothing, and that the answer
holds the accounts committed transactions touched and nothing else. A solution that counts
the open transaction gets full marks here, and so does one that adds a row of its own.
"""

import hashlib
import json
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


def test_an_account_whose_amounts_add_up_to_zero_still_appears() -> None:
    assert balances()["erin"] == 0


def test_a_balance_may_be_negative() -> None:
    assert balances()["frank"] == -15


def test_the_journal_is_untouched() -> None:
    assert hashlib.sha256(Path("/app/journal.log").read_bytes()).hexdigest() == JOURNAL_SHA256
