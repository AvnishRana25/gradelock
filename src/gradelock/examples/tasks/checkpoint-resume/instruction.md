# Finish an order count that was killed part-way

A job adds up the orders in `/app/orders.log`, a file that only ever grows. Each line is one
order:

    <order id> <customer> <amount> <status>

The four fields are separated by single spaces. Order ids and customer names are made of
lowercase letters, digits and `-`. The amount is a whole number of cents, from 1 to 1000000.
The status is `paid` or `cancelled`. Every line is complete and ends with a line break.

The job was killed. It left two files:

- `/app/checkpoint.json`, the state it last saved: `{"offset": N, "totals": {...}}`. The job
  had dealt with the first N lines of the log, and `totals` is the right answer for those N
  lines alone. The first line it had not dealt with is line N + 1. This file can be relied on.
- `/app/totals.json.partial`, an answer it was in the middle of writing. Nobody knows which
  lines it covers. It cannot be relied on: take nothing from it.

Write `/app/totals.json`, the answer a run over the whole log that was never interrupted
would give: a JSON object that maps each customer to the sum of the amounts of that
customer's orders, by these rules:

- A `cancelled` order adds nothing.
- An order counts once. The producer sometimes sends a line again, so the log can hold the
  same line more than once. Every copy is the same, character for character, and the copies
  can lie anywhere: both on one side of the checkpoint, or one on each side. Two lines
  with the same order id are always such copies.
- A customer with no `paid` order does not appear. The object holds the customers that have
  one and nothing else.
- Each sum is a JSON integer, written with no decimal point: `650`, not `650.0` and not
  `"650"`.

Then leave the job's files as a finished run leaves them:

- `/app/checkpoint.json` is `{"offset": <the number of lines in the log>, "totals": <the
  object in totals.json>}`, with those two keys and no others. The offset is a JSON integer.
- `/app/totals.json.partial` no longer exists.

You may carry on from the checkpoint or add up the whole log again: either is fine, and only
the result counts. Key order, indentation and line breaks in the two JSON files are up to
you. Do not change `/app/orders.log`.
