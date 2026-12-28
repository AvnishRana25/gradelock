# Rebuild balances from a journal

A service wrote every change to `/app/journal.log` before it crashed. Each line is one of:

    BEGIN <transaction>
    ADD <transaction> <account> <amount>
    COMMIT <transaction>
    ABORT <transaction>

Amounts are whole numbers and may be negative. Lines of different transactions are mixed
together.

Write `/app/balances.json`: a JSON object that maps each account to the sum of the amounts
that committed transactions added to it. A transaction counts only if the journal holds its
`COMMIT` line. One that was aborted, or that was still open where the journal ends, changes
nothing, and an account touched only by such transactions does not appear.

Each balance is a JSON integer, written as a number with no decimal point: `70`, not `70.0`
and not `"70"`. An account whose committed amounts add up to zero still appears, with the
balance 0. The object holds those accounts and nothing else.

Do not change `/app/journal.log`.
