# Issue #36 offline head verification

`automation.local_control.telemetry.verify_legacy_head` checks one sanitized
version 1 LF03A role-event stream. Its caller supplies the expected task alias,
branch alias, full head SHA, and provenance independently of the stream. See
the [LF03A event schema](issue-34-synthetic-telemetry.md#role-event-replay-and-version-2-report).
Use the same scoped alias for each exact branch name throughout collection.
The operator must establish the task alias's mapping to the GitHub Issue.
The LF03A stream has no independent Issue or PR number field.

The gate reuses LF03A normalization, role and source allowlists, and lifecycle
replay. A pass requires direct evidence for the issue, claim, bundle,
publication, CI, and approval. A revision requires a prior request for
changes, a different head, and another publication, CI result, and review.
Each formal review requires that the latest preceding CI observation for the
published head reports passed. The current head's latest CI observation must
also report passed. Exact duplicate records are idempotent and file order
does not determine replay order.

The returned version 1 dictionary has one of three verdicts.

| Verdict | Meaning |
| --- | --- |
| `PASS` | The supplied chain is consistent with the expected task alias, branch, head, and provenance and supports final approval. |
| `FAIL` | The stream contains contradictory evidence, such as a branch or SHA mismatch, stale review, failed CI, conflicting duplicate, or timestamp tie. |
| `UNKNOWN` | Required evidence is missing, pending, uncertain, or in an unsupported stream version. |

The result includes sorted reason codes and populates `verified_head_sha`
only on a pass. Malformed inputs to a supported schema raise `ValueError`.
The gate uses source observation times at UTC second precision and treats
ties between distinct records as ambiguous. The caller must attest to
source identity and clock comparability. Provenance is a declared input,
and the result always reports `host_validation: not_run`. The gate operates
in memory and makes no GitHub requests or state transitions.

## Verification and remaining acceptance

Run `python3.12 -m unittest discover -s tests -p test_head_verification.py`
from the repository root. The test suite authors fictional identifiers,
times, branches, SHAs, CI results, and decisions for software verification.
It includes a revision chain, reordered retry, delayed publication,
incomplete CI, stale evidence, and conflicting records.

## Operator evidence bridge

`python3.12 -m automation.local_control.head_evidence` consumes one to
three private cycle descriptors. Run it explicitly with `--cycle cycle.json
--check` to validate read access, schema and consistency without writing.
Repeat `--cycle` for two or three workflow cycles. Replace `--check` with
`--output report.json` for a mode-0600 atomic JSON report. Use an
operator-owned mode-0700 directory for collection and output. Inputs must
be regular files owned by the invoking user with no group or other
permissions. The CLI rejects final-component symlinks, duplicate JSON
keys and files over 16,384 bytes. Keep all source files stable during the
run. Exit codes are 0 for offline PASS, 1 for FAIL, 2 for invalid or
inaccessible input or output, and 3 for UNKNOWN.

Each cycle descriptor has `schema_version: 1`, a UTC-second `as_of`,
`max_age_seconds`, `expected`, and `sources`. Set `expected` independently
from the observation files using `repository` (lowercase owner/name),
`issue` and `pr` (positive integers), `task_id` (scoped alias), `branch`
(exact name, using letters, digits, dot, underscore, hyphen or slash),
`head_sha` (full SHA) and `provenance` (`synthetic` or
`operator_observed`). Select the exact published PR independently and
confirm that its head belongs to the intended branch and task. Set
`sources` to a map from the Controller, Publisher and Reviewer roles
(lowercase keys) to their sanitized file paths. Relative paths resolve
against the cycle descriptor. Omit a role or use null when unavailable.

Each role export includes `schema_version: 1`, an LF03A `source` for that
role, `provenance`, `repository`, `task_id`, UTC-second `start`, `end`
and `observed_at`, and an `events` array. Use each role's own authorized
read view from the [LF03A collection procedure](issue-34-synthetic-telemetry.md#manual-verification-on-pkrocky09a).
Each event carries its independently observed `issue` number. Publisher
publication and CI records and Reviewer decisions also carry their
observed `pr` number. Controller records may carry a PR number if known.
Use LF03A event fields and role allowlists, leaving out the per-event
`role` and `source` supplied by the adapter. Use exact branch names in the
bundle and publication records. Use null or omit unknown event fields.
Treat missing identity or partial records as unavailable evidence. The
adapter rejects unexpected fields. Exclude secrets, environment values,
raw logs, free text, URLs and bundle contents before creating any input.

Optional `requests` is an instrumented `{unit, count}` for the export's
collection interval, with unit `cycle` or `hour`. Optional `backlog` is
an actually measured outbox count for that role and collection scope at
`observed_at`. Omit either measurement or set it to null when unavailable.
Preserve an observed zero. The report keeps role measurements separate
and records canonical JSON SHA-256 digests of the sanitized exports,
collection intervals, observation and interval age, freshness measured
from the interval end, counts of complete input records
(including retries), missing fields and offline verdict reasons.

A descriptor may also include a `canary` file path. Its version 1
envelope has `repository`, `issue`, `pr`, `branch` and an LF03A
version 1 `snapshot` for the same task and cutoff. The bridge checks
the canary's approved phase, exact head and approval pin against the
expected target. An omitted canary remains unavailable in the report.

## Acceptance and stop conditions

The JSON contains one concise summary line per cycle and records the
exact expected SHA, confirmed SHA when consistent, diagnostics, freshness
and available measurements. A two- or three-cycle report remains pending
operator review. Repeated repository/Issue/PR/head tuples do not count as
separate cycles. Role selection is explicit and independently configured by
the operator. Role aliases and hashes provide scope and content identity.
The operator must establish source authenticity, clock comparability,
scope, and real access boundaries outside the bridge. All reports retain
`host_validation: not_run`.

1. Collect two or three separately pinned cycles. Include a revision when
   available. Record independently confirmed Issue and PR identities,
   exact old and new heads, CI and formal review pins, source access,
   cutoff and freshness threshold. Replay unchanged inputs to verify
   identical output. Record missing observations and missing instrumentation.
2. Stop collection for suspected secrets, crossed role permissions, or
   a production mutation. Pause on conflicting identities, unexpected
   pins, ambiguous clocks or stale evidence. Record the affected cycle
   and withhold the affected report. Roll back by ceasing collection and
   invocation. Follow existing incident handling and retention procedures.
3. Before proposing later cutover work, obtain operator-reviewed evidence
   of two or three real cycles, permissions verification, discrepancy
   resolution and a rollback drill. Hosted CI and an independent review
   pinned to the revised commit remain required.

The tests use authored synthetic evidence. Run
`python3.12 -m unittest discover -s tests -p 'test_head*.py'` to exercise
replay, identity binding, canary comparison, bounded private input,
access denial, redaction and offline execution. Host access, actual
request counts, actual backlog and real cycle acceptance remain unverified.
