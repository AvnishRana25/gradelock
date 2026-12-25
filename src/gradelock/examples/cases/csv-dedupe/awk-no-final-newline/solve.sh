#!/bin/bash
# The same result by another route: awk, and no newline after the last row.
awk -F, '
NR == 1 { print; next }
{
    address = tolower($2)
    gsub(/^ +| +$/, "", address)
    if (!(address in seen)) { seen[address] = 1; print }
}' /app/contacts.csv > /tmp/deduped.csv
printf '%s' "$(cat /tmp/deduped.csv)" > /app/deduped.csv
