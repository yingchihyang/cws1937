# Golden ledger v3 fixtures

The JSON files were generated with the pre-PR kernel from commit
`7d784b6d21e59f947b0354198410acf0dc0d2777` under Python 3.12.16.
Keep the exports and checkpoint anchors as generated.

The inputs come from the synthetic `provenance_config` and `assumed_input`
helpers in `tests/test_cross_domain_tick.py`. The two-location scenario uses
one demand rate, one production rate and an edge closure on tick 2. Capture
the initial checkpoint at tick 0 and the midpoint at tick 1 after the first
advance. From both the original run and a run restored from the midpoint,
dispatch one supply unit from origin to front and advance once. Export each
with run and scenario IDs of `synthetic` and caller inputs `z-extra` followed
by `a-extra`, using the helper's `synthetic-` prefix. The v3 writer preserves
that order, appends the two rates and leaves the closure provenance in the
checkpoint schedule.

All records are assumed, with unknown confidence. The fixture verifies
software replay and carries no historical validation.
