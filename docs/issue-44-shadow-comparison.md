# Issue #44 shadow comparison runbook

Stage A provides an opt-in, read-only comparator for one to three sanitized
samples. The authoritative v3.1 Controller, phase2e Reviewer, and Publisher
continue their existing workflows. Every result carries `authorization: NONE`
and `host_validation: not_run`. Review #6198115712 on PR #45 requested the
in-process handoff, action bridge, audit fields, adversarial coverage, and
readiness procedure described here.

## Prepare a sample

Use the [LF03B evidence contract](issue-36-head-verification.md#operator-evidence-bridge)
and the [v4-02 collection contract](issue-40-review-evidence.md#version-1-collection).
Select the target independently of the exports. Keep the clocks comparable
and record the collection cutoff and freshness bound. A version 1 cycle
document has exactly these fields.

| Field | Contents |
| --- | --- |
| `schema_version` | Integer 1 |
| `expected` | LF03B expected pins, including declared provenance |
| `exports` | LF03B role map with inline export objects. Omit an unavailable role or use null. |
| `review_collection` | Inline v4-02 collection with explicit nulls for unavailable PR, review or CI observations |

Run the JSON-only path with private files on an operator-controlled machine.

```sh
python3.12 -B -m automation.controller_v4.shadow_compare \
  --cycle first.json --cycle second.json --output comparison.json
```

Use `--check` in a private terminal to print instead. Inputs must be regular
files of at most 16 KiB, owned by the effective user and inaccessible to group
and other users. Use a mode-0700 directory and trusted parent paths. The CLI
rejects final-component symlinks and duplicate JSON keys, and atomically
creates its mode-0600 output. An existing destination is an error. CLI exit
codes are 3 for inconclusive, 1 for a conflict, and 2 for invalid input or
output failure. The CLI cannot supply a trusted handoff, so its actions stay
at `STOP` and observed v3.1 actions stay null.

## In-process operator integration

An independently trusted host collects the read views and calls
`compare_cycles(cycles, handoffs=(...))` with a `ShadowHandoff` or `None` per
cycle. The comparator performs no collection or execution. The host can
omit the whole tuple to disable attested evaluation. Treat
`TrustedCollection`, `TrustedGate`, the handoff, and all hash pins as caller
assertions. Authentication occurs at the read surfaces, before any pin is
constructed. Never deserialize trust objects from a submitted cycle, a raw
review body, or an actor's self-report.

1. Independently confirm the expected repository, Issue, PR, branch, full
   head and base, and LF03B task. Check source ownership, event provenance,
   freshness and completeness for each LF03B role. Pin
   `observation_sha256([expected, exports])`.
2. Collect the phase2e formal review through a read-only surface and normalize
   its effective verdict, numeric review and reviewer IDs, submission time,
   exact head/base and changes. Verify the review is current, independent,
   neither dismissed nor superseded, and unused in the relevant ledger. Pin
   the reviewed collection and its full `reviewer_readback` envelope using the
   v4-03 contract.
3. Independently pin the owner-approved roadmap and collect the active issue
   snapshot and both ledger reads. Pin the observed ledger at review and the
   current ledger and snapshot at final evaluation. Check active PR, head,
   attempt/revision counts and completed dependencies.
4. Obtain a later `publisher_refetch` read view with checked time and current
   PR state, protection digest, CI and review. Use a sanitized readback from
   the operator-approved surface. The actual privileged Publisher remains
   outside the harness. For each view, supply a CI observation digest, run ID
   and a tuple of `(check_name, numeric_check_id)` pairs sorted by name.
   Independently verify completion, required check identities, run identity
   and the full SHA pair. When unavailable, leave the CI identity pin null.
5. Where a trusted v3.1 decision record exists, use the action bridge below.
   Collect it separately from LF03B consistency evidence and the v4 decision.

Verify effective permissions before asserting them. Keep publisher credentials
with `cwspublisher` and away from `cwsagent` and the comparator. Confirm
`cwsreviewer` can read only and cannot authorize itself. Confirm
`cwspublisher` alone has privileged write capability and never consumes or
executes shadow output. Audit actual account identities, service execution
users, token scopes and read-view access from authorized surfaces. Keep the
permissions evidence privately and record the collection time and method.

### v3.1 action bridge

The optional version 1 `legacy_action` object accepts exactly
`schema_version`, `source` (`v3.1_controller_action`), its independently
verified positive numeric `controller_id`, `target_sha256` for the whole
v4 target, `lf03b_sha256`, matching `provenance`, UTC `observed_at`, and
`action`. Supply the independently established controller ID and digest
separately as `legacy_controller_id` and `legacy_action_sha256`. The action
must have been observed by the cutoff and within its freshness window.

Normalize to `REVISE` for a Controller revision decision, `HUMAN_MERGE_GATE`
for an explicit handoff to human merge review, `WAIT` for a recorded
deferral, or `STOP` for a recorded halt. Leave the observation null if the
record has no unambiguous equivalent. LF03B PASS establishes pinned head
evidence under its own rules. It supplies neither a Controller decision
nor a formal review ID to compare against v4. With a matching caller-supplied
LF03B digest, an `UNKNOWN` verdict with exactly `approval_unavailable` permits
the `REVISE` advisory after the final gate and CI identity checks. LF03B
`FAIL`, other `UNKNOWN` results, and cross-source identity conflicts leave
the advisory at `STOP` and the comparison `INCONCLUSIVE`. LF03B reason codes
are included in `data_gaps` with the `lf03b_` prefix.

## Read and retain the report

Report schema 2 records the SHA pair and attestation of the base separately,
source hashes and ages, both CI identity views, the formal review pin,
owner roadmap hashes, ledger version, budgets, dependencies, caller-reported
permissions, and the final gate result. Review and CI ages are computed from
the declared cutoffs. Fields with unavailable evidence are null and appear
in the gap list. Synthetic assertions remain synthetic. `COMPARED` means
all samples contain matching comparable actions. `UNKNOWN` covers an
incomplete comparison, and `BLOCKED` identifies conflicts or a final gate
denial. `REVISE` remains advisory even when the final gate denies merge.
Repeats are checked within the submitted series and against host-supplied
review history. The harness keeps no replay state.

Export only fields admitted by the contracts. Exclude credentials,
credential-bearing URLs, private filesystem paths, raw issue and review
bodies, and environment data from exports. Where the planner needs issue
text for its existing hash check, keep it in the private in-process snapshot.
Reports retain numeric IDs, hashes, and timestamps. Keep sanitized inputs,
private snapshots and reports accessible only to the authorized operator.
Use up to seven days of retention, subject to a shorter owner policy. Withhold
affected reports if a secret, crossed permissions or unexpected state change
is suspected, and follow the existing incident procedure.

## Stage B readiness for pkrocky09a

Stage B requires exact-SHA green CI, independent formal review, human merge,
separate owner authorization and a secure channel. Complete checks against
actual authorized observations. All start at `not_run`.

| Check | Evidence to retain |
| --- | --- |
| Source authentication | Role-specific source receipts and freshness bounds |
| Role permissions | Effective account, scopes, read-view and isolated-write audit |
| Owner roadmap attestation | Independently verified owner roadmap and plan digests |
| CI run identity | Exact-pair run and check IDs for each reviewed and refetched view |
| Ledger and dependencies | Pinned ledger version, counters, dependency state, active PR and head |
| Fresh final refetch | Protection, diff, review, and CI readbacks after the reviewed cutoff |
| Live cycle comparison | Two or three distinct exact-pair samples with both observed actions and dispositions |
| Secure storage and retention | Directory/file modes, access review and recorded retention |
| Disable and rollback drill | Stop the comparator and confirm the authoritative workflows are unaffected |

Collect two or three distinct cycles with this same procedure. For each,
record source timestamps, decisions, reason codes, drift and gaps, and any
measured collection latency or errors. Re-run the sanitized inputs and pins
to check determinism. A cycle passes the action comparison only with a
verified matching action and no unexpected drift or unresolved evidence
gap. Treat missing data as inconclusive. Stop immediately for crossed
permissions, stale or conflicting pins, unexpected workflow changes or any
production mutation. Disable by ceasing comparator invocations and dropping
the in-process handoff. Verify that v3.1, phase2e and Publisher still follow
their existing paths. Retain the redacted drill result for owner sign-off.
Stage C requires separate authorization and an Issue/PR. The offline tests
provide software verification only.

```sh
PYTHONPATH=src python3.12 -B -m unittest discover -s tests -p test_controller_v4_shadow_compare.py
```
