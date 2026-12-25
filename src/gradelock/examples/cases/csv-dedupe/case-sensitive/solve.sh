#!/bin/bash
# Wrong: addresses are compared exactly as written, so Ben@Example.test and
# ben@example.test both stay, and so do the two spellings of the others.
awk -F, 'NR == 1 { print; next } !seen[$2]++' /app/contacts.csv > /app/deduped.csv
