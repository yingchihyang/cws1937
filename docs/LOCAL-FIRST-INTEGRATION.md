# Local-first shadow integration

The issue #32 canary ingests local lifecycle events through
`automation.local_control.shadow.ingest` on an isolated Ledger v2 database.
Use `Ledger.claim_next` to claim queued or revision work. Each ingestion
checks the current task version and applies the existing SHA-bound state
machine. Submitting a head stages one transactional outbox intent. A local
`DONE` records synthetic completion and grants no publishing authority.

## Event contract

Pass a mapping decoded as a Python `dict` with exactly these fields.

| Field | Contract |
|---|---|
| `schema_version` | Integer `1` |
| `task_id` | Existing ledger task ID |
| `operation_key` | Unique ledger-wide key |
| `actor` | Matches the identity the trusted caller supplies independently |
| `event_type` | One of the events below |
| `head_sha` | Full lowercase 40- or 64-digit Git SHA |
| `observed_at` | UTC timestamp of the form `YYYY-MM-DDTHH:MM:SSZ` |
| `expected_version` | Exact current task version |

| Event | Required trusted role | Target state |
|---|---|---|
| `head_submitted` | `developer` | `REVIEW` |
| `revision_requested` | `reviewer` | `REVISION` or `BLOCKED` at the revision limit |
| `head_approved` | `reviewer` | `APPROVED` |
| `canary_completed` | `coordinator` | `DONE` |

Observation times may tie and must be nondecreasing per task across accepted
shadow events. Task versions determine order within a second. Wall-clock
freshness, lease expiry and test-result authentication are future policies.
Duplicate shadow events are refused even after reopening the database.
Existing Ledger APIs retain their exact-retry behavior. After an uncertain
ingestion result, a caller can inspect local state. Automated recovery and
worker reassignment are outside this slice.

## Trust and rollback

Keep the canary database and SQLite sidecars in a private local directory
outside production input paths. The caller must establish the actor and role
through a trusted path. An envelope, model report, or reviewer-authored JSON
alone cannot establish identity or authorize an action. Direct SQLite writers
and callers of the underlying Ledger API belong inside that trust boundary.
Keep outbox dispatch disabled and publisher credentials out of canary clients.

Controller v3.1 and the existing Phase 2E/3C reviewer path continue to own the
live workflow. A later rollout can add a read-only Gateway and compare
head-pinned legacy observations against isolated canary state before considering
any production cutover. Roll back by stopping the canary caller and archiving
its database using SQLite backup. Ledger v2 requires no schema migration for
this slice. Keep production tasks and credentials outside the canary.

## Verification and remaining acceptance

Run `python3.12 -m unittest discover -s tests -p test_shadow_integration.py`
from the repository root. The fixture uses authored task IDs, actor names,
timestamps and repeated hexadecimal strings. It exercises a five-task DAG,
revision with a changed head, ledger reopening, invalid-event refusal and
transactional outbox staging with socket creation disabled. The fixture is
synthetic software verification and contains no historical measurements.

Issue #32 still requires worker leases, heartbeats, timeout and attempt policy,
fail-closed recovery for unknown completion, a read-only Gateway and fake
request counters, a JSON operational dashboard, and a machine-readable
comparison against the legacy controller. The GitHub traffic target of fewer
than 60 requests per hour remains unmeasured. CI and independent review must
run against the eventual exact change SHA.
