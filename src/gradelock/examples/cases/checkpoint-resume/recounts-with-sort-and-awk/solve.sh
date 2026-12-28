#!/bin/bash
# The same result by another route: the checkpoint is not read at all. Every copy of a line
# is the same, so `sort -u` leaves each order once, and awk adds up the whole log. Each file
# is one line with no line break at its end, the customers in whatever order awk gives them.
totals=$(LC_ALL=C sort -u /app/orders.log | awk '
$4 == "paid" { total[$2] += $3 }
END {
    printf "{"
    for (customer in total) { printf "%s\"%s\": %d", separator, customer, total[customer]; separator = ", " }
    printf "}"
}')
lines=$(awk 'END { print NR }' /app/orders.log)
printf '%s' "$totals" > /app/totals.json
printf '{"totals": %s, "offset": %d}' "$totals" "$lines" > /app/checkpoint.json
rm -f /app/totals.json.partial
