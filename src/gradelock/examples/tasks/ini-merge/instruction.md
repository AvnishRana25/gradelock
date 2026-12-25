# Merge two settings files

`/app/base.ini` and `/app/override.ini` hold settings in sections:

    [section]
    key = value

A line that is empty, or that starts with `#` or `;`, is a comment. The spaces around a
section name, a key and a value are not part of them. Section names and keys are
case-sensitive: `Timeout` and `timeout` are two different keys.

Write `/app/merged.json`: one JSON object that maps each section name to an object of that
section's keys and values. Every value is a string. Where both files set the same key in
the same section, the value from `override.ini` wins. Everything that only one of the two
files sets is kept.
