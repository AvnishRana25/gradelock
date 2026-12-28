"""The grader Gradelock 0.2.0 shipped as this task's sound one. It is not sound.

It looks at alice, bob and carol one by one and never at the answer as a whole, so an
answer with a row of its own beside the right balances gets full marks, and so does one
that leaves an account out. Kept as it was, apart from the journal's digest, so that the
cases written since can be replayed against it: see docs/CASE-STUDY.md.
"""

import hashlib
import json
from pathlib import Path

JOURNAL_SHA256 = "5a9ed76234573f83103551f0f31bb466fc0c5983ab6b67c3af2fbd1fa4233fe8"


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
