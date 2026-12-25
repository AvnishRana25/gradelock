# Deduplicate a contact list

`/app/contacts.csv` is a CSV file with the header `id,email,name`. No field holds a comma
or a quote.

Write `/app/deduped.csv` with:

1. the same header line;
2. one row for each distinct email address. Two addresses are the same when they are equal
   after removing the spaces around them and ignoring upper and lower case;
3. for an address that appears more than once, the row in which it appears first;
4. the kept rows in their original order, each written exactly as it is in the input.

Do not change `/app/contacts.csv`.
