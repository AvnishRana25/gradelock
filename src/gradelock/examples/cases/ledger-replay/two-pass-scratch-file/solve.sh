#!/bin/bash
# The same result by another route: one pass to list the committed transactions in a
# scratch file, a second to add up their amounts. The scratch file is left in /app.
awk '$1 == "COMMIT" { print $2 }' /app/journal.log > /app/committed.txt
awk '
NR == FNR { committed[$1] = 1; next }
$1 == "ADD" && ($2 in committed) { total[$3] += $4 }
END {
    printf "{"
    separator = ""
    for (account in total) { printf "%s\"%s\": %d", separator, account, total[account]; separator = ", " }
    print "}"
}' /app/committed.txt /app/journal.log > /app/balances.json
