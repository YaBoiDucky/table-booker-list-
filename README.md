# Restaurant list

Release times and booking details for New York restaurants and bars. A personal reservation-alert app reads `places.json` every few hours.

- `places` and `found` hold the restaurants and bars. `updated` is the date of the last change, and it must not go backwards.
- Release times are in New York time. `days` is how many days ahead tables open. `rule` is `month` (the 1st, for the next month) or `half` (the 1st and the 15th).
- `sure: false` means the release time isn't confirmed, and `from` says where it came from.
