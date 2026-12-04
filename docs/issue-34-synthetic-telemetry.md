# Issue #34 read-only shadow telemetry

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

## Role event replay and version 2 report

```sh
python3.12 -m automation.local_control.telemetry \
  --local canary.json --events observations.json --as-of 2026-12-04T22:00:00Z \
  --output report.json
```

Omit `--output` for stdout. File output uses a private temporary file and an
atomic replacement in the destination directory. Omit `--as-of` to calculate
ages relative to the newest input observation. Supply an explicit UTC report
time to measure freshness at collection. Observations later than that time
are invalid.

A version 2 local snapshot has the version 1 fields plus `last_progress`
(UTC seconds or null), `sync_backlog` (nonnegative integer or null), and
`requests` (counter or null). Its provenance is `synthetic` or
`operator_observed`. Project an authorized `Shadow.status_json` export using
`task.id`, `task.head_sha`, `task.status`, `latest_review`, and
`outbox_backlog`. Map review event types as in version 1, use the capture
time for `observed_at`, and supply last progress only when a read-only
transition record establishes it. The Gateway snapshot counter is cumulative.
Supply its delta only for a fully instrumented cycle or hour without a
counter reset. The CLI consumes files and does not open the ledger.

The version 1 legacy event envelope has exactly `schema_version`, `task_id`,
`provenance`, `events`, and `requests`. Use the same task alias on both
inputs. Use `synthetic` for fixtures and `operator_observed` for sanitized
operator observations. A counter has exactly `unit` (`cycle` or `hour`) and
a nonnegative integer `count`. Use null when the count for the interval
was unavailable or partial. An empty event list represents missing
observations. The limit is 256 events and 16 KiB per input file.

Each event has exactly the common fields `id`, `role`, `kind`,
`observed_at`, `source`, `confidence`, and the fields listed in its row.
Use stable observation aliases for `id` and preserve them when retrying.
Use `controller_log` or `controller_status` for Controller records, with the
equivalent `reviewer_` or `publisher_` prefix for the other roles.
`confidence` is `direct` when the selected record directly supports the
event or `uncertain` when its interpretation is unclear. Omit an event when
no record supports it. Use source observation times in UTC seconds. Task,
event, worker and branch aliases follow the task ID character rules above.
Use a consistent branch alias and the full exact Git commit SHA.

| Role | Kind | Additional fields | Direct evidence |
| --- | --- | --- | --- |
| `controller` | `issue` | None | Issue was observed |
| `controller` | `claimed` | `worker` | Controller recorded the claim |
| `controller` | `bundle` | `worker`, `branch`, `head_sha` | Developer committed and prepared the bundle |
| `publisher` | `pr_updated` | `branch`, `head_sha`, `bundle_status` | Publisher observed the PR at the bundle SHA. Use `published` |
| `publisher` | `ci` | `head_sha`, `ci_status` | Publisher observed CI for that SHA. Use `pending`, `passed`, `failed`, or null |
| `reviewer` | `review` | `head_sha`, `decision` | Independent review record carries the exact SHA and either `REQUEST_CHANGES` or `APPROVE` |

A revision uses a second Controller bundle and Publisher update at a new
SHA. Replay deduplicates identical records by ID and sorts by source
observation time. Unresolved order at second precision, conflicting copies,
and overlapping candidate bundles suppress equivalence. Missing predecessor
and uncertain evidence suppress inferred status. A review or CI observation
for an earlier head cannot advance the current head. Malformed inputs to a
supported version fail with a generic error. An unsupported integer legacy
version produces a `version_mismatch` diagnostic with no comparison.

### Report summary

A complete matching revision cycle has two publications, two pinned reviews,
one revision, zero pending bundles, and an `APPROVED` phase at the second
published SHA. `state_matches` and `review_matches` are true when the
corresponding canary evidence agrees. Check `diagnostics` for gaps even when
those fields agree. A delayed publication can leave the old observed SHA in
the report while suppressing phase and review equivalence.

The version 2 JSON object includes the common task alias and `as_of`.
Each supported side has a reproducible SHA-256 `snapshot_id`, provenance,
UTC observation time, age in seconds, head, state, review and last recorded
progress time. The legacy identity uses the deduplicated set of event
digests. The legacy section also reports source categories, confidence,
current-head CI, bundle status and counts for accepted phase transitions, publications,
reviews and revisions. Legacy `pending` and `sync_backlog` count prepared
bundles awaiting publication within the supplied task stream. The local
backlog reflects the canary export's scope, which can include its entire
outbox.

Comparison fields are booleans or null. Phase and review equality require
matching task, provenance and exact published head. Review equality also
requires both exact review pins. Null denotes unavailable evidence.
`analysis_github_requests` counts calls made by the offline analyzer.
`local_github_requests` and `external_github_requests` report only supplied
counters, each labeled with its provenance, or `unmeasured`. Worker and
branch aliases, event IDs, raw source text and private paths are omitted
from event reports.

## Manual verification on pkrocky09a

This runbook is for a future authorized operator. Local tests use authored
synthetic data. Host source availability, clocks, permissions, canary
behavior and traffic measurements remain unverified.

1. Select two or three completed cycles on one opt-in task, including a
   revision if available. Use a private collection directory with mode
   0700 owned by the operator and a standalone checkout with Python 3.12.
   Record the cutoff time, expected collection cadence and task alias.
2. Have `cwsagent` supply issue, claim and bundle metadata from its existing
   read access. Have `cwsreviewer` supply review decisions, timestamps and
   pins from its own view. Have `cwspublisher` supply observed PR head,
   publication and CI status from its view. Use existing read views or
   authorized read-only exports. Mark records missing when current
   permissions do not allow access. Pass only allowlisted fields to the
   operator. Exclude raw logs, environment variables, credential material,
   command lines, remote URLs, free text and bundle contents. Replace worker
   and branch labels with scoped aliases before export.
3. Independently transcribe the existing read-only canary snapshot for the
   same task and cutoff. Capture the exact published and canary SHAs, each
   review pin, and CI SHA/status. Verify that request changes remains tied
   to the old head and approval uses the revision head. Record request
   deltas only when the corresponding source was already instrumented and
   covers the full interval.
4. Run the event command with an explicit cutoff and private output path.
   Compare phase, heads, pins, CI, counts, backlog and ages against the
   sanitized source extracts. Replay the same files at the same cutoff
   and verify identical output. Recheck a pending publication in the next
   collection interval. Record unmet checks as unknown or divergent alongside
   the snapshot IDs. Record unavailable traffic instrumentation as
   `unmeasured`.
5. Stop immediately for a suspected secret, a permission crossing, or
   production mutation attributable to collection. Pause the comparison for
   missing or ambiguous required evidence after one more collection interval,
   any unexplained head or pin mismatch, or input age greater than twice the
   declared cadence. These are provisional thresholds. Roll back by ceasing
   manual collection and invocation and withholding affected reports. Use
   existing incident handling if needed. Retain sanitized inputs and reports
   privately for up to seven days, subject to a shorter owner-defined
   retention period. Share only the sanitized verification summary.
6. If two or three cycles pass and the owner approves further work, propose
   LF03B in a separate issue. Include discrepancies, any instrumented
   request usage, an opt-in scope, and rollback criteria for separate approval.
   Issue polling remains the authoritative production workflow during LF03A.
   Telemetry output carries no authority to assign work, approve a change,
   dispatch an outbox item, or merge.

The offline reference replay is exercised by `tests/test_telemetry.py`.
Hosted CI and independent review of the revised head are subsequent gates.
