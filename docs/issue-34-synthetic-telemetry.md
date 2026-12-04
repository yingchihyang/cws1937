# Issue #34 synthetic snapshot comparison

From the repository root, run:

```sh
python3.12 -m automation.local_control.telemetry --local local.json --legacy legacy.json
python3.12 -m unittest discover -s tests -p test_telemetry.py
```

The command writes a schema-versioned JSON report to stdout. Omit `--legacy`
when the legacy observation is absent. Each input must be a UTF-8 JSON object
of at most 16 KiB. Invalid input exits with status 2 and a generic message.
The comparison takes no database, clock, subprocess, or network dependency.

## Version 1 input

Both inputs have the same normalized fields. This example was authored for
software verification. Its task ID, time, SHA and review are synthetic.

```json
{
  "schema_version": 1,
  "provenance": "synthetic",
  "task_id": "fixture-34",
  "observed_at": "2000-01-01T00:00:05Z",
  "head_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "state": "APPROVED",
  "review": {
    "decision": "APPROVE",
    "head_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}
```

All fields are required. Task IDs have 1–128 ASCII letters, digits, dots,
underscores or hyphens. Timestamps are calendar-valid UTC seconds. Head SHAs
are full lowercase 40- or 64-digit hexadecimal strings. Use `null` for an
unknown head, state or review. States use the local task lifecycle vocabulary.
A supplied review requires a full pin and a decision of `REQUEST_CHANGES` or
`APPROVE`. An earlier head's review can be included as an observation.

To prepare a synthetic local input from `Shadow.status_json`, take the ID,
head and status from `task`, provide the fixture snapshot's observation time,
and use `latest_review.head_sha` as the review pin. Map `revision_requested`
to `REQUEST_CHANGES` and `head_approved` to `APPROVE`. Keep worker, lease and
free-text fields out of both inputs. The report includes both accepted input
objects, so use sanitized fixture identifiers and values.

## Reading the report

`same_task`, `same_head`, `state_matches` and `review_matches` use JSON `null`
when the corresponding comparison cannot be made. A head comparison requires
matching task IDs and known heads. Phase and review comparisons require an
exact head match. Review equality also requires both reviews to be pinned to
that head. `diagnostics` distinguishes missing or unavailable inputs from
task, head, phase and review differences. A head mismatch alone cannot
establish which side is stale. Timestamps are preserved as supplied.
`external_github_requests` is `unmeasured`.

## Remaining issue acceptance

This slice covers normalized synthetic snapshot comparison and a stdout CLI.
The replay checks snapshots across a revision and a changed head. It leaves
raw per-role adapters, event-stream reconciliation, CI and publication
observations, freshness and backlog metrics, measured traffic accounting,
atomic file output, and on-host collection and validation to later work.
Independent review and CI for the resulting revision remain separate gates.
