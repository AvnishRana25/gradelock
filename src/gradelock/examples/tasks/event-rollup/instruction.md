# Roll device events up into each device's final state

`/app/events.jsonl` holds the events that devices reported, one JSON object per line:

    {"id": "4be1", "device": "pump-1", "seq": 3, "kind": "set", "fields": {"mode": "auto", "limit": 80}}
    {"id": "09cf", "device": "pump-1", "seq": 4, "kind": "add", "field": "restarts", "amount": 1}
    {"id": "d270", "device": "pump-1", "seq": 6, "kind": "delete"}

The queue that carried them delivers an event at least once, and keeps no order:

- An event may have been delivered more than once. The file then holds the same line
  again. Lines with the same `id` are one event, and it counts once.
- `seq` is an event's place among the events of its own device. It is a whole number, and
  two different events of one device never have the same `seq`. Devices number their
  events separately, so different devices use the same numbers. A device's numbers may
  skip.
- The lines are in the order they arrived, which need not be the order of `seq`.

A device starts with no fields. Its events take effect in the order of their `seq`, lowest
first, wherever their lines are in the file. An event that arrives after one with a higher
`seq` is not dropped: it takes effect at its own place in that order.

- `set` gives each field in `fields` the value written there, a string or a whole number,
  and leaves the device's other fields as they are. `fields` is never empty.
- `add` adds `amount`, a whole number that may be negative, to the number in `field`. A
  field the device does not have counts as 0. `add` never names a field that holds a
  string.
- `delete` removes the device and every field it has. Events of that device with a higher
  `seq` build it again, starting from no fields.

Write `/app/state.json`: one JSON object that maps each device to an object of its fields
and their values, as they are once all its events have taken effect. A device whose last
event, by `seq`, is a `delete` does not appear. The object holds every other device with
exactly its fields, and nothing else.

A value keeps its type: a string stays that string, and a number is a JSON integer,
written `7` and not `7.0` or `"7"`.

Do not change `/app/events.jsonl`.
