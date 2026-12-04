# Local-first shadow integration

Issue #32 adds a canary coordinator to the Ledger v2 foundation from issue #30
and PR #31. The canary runs on an isolated local database. A head submission
stages a transactional outbox intent. `DONE` records synthetic completion and
grants no publishing authority.

## Local workflow

Initialize a dedicated database with `Ledger.init()`, then enable leases with
`Shadow(ledger).init(lease_seconds=60, max_attempts=3)`. The policy is stored in
the database. Reopen with `Shadow(Ledger(path))` after restart. Enqueue through
the ledger and claim eligible development work with `Shadow.claim_next`. The
claim and its lease commit together. Once the developer submits a tested head,
a reviewer uses `Shadow.claim_review` with that task version. A revision
request returns the task to the dependency scheduler and retains the revision
budget. The next submission requires a different head.

Pass `Shadow.ingest` a decoded Python dictionary with exactly these fields.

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

The trusted host supplies the worker's lease token separately. For head
submission it also supplies synthetic test evidence with `head_sha`,
`passed=True`, and a `fixture` identifier. This records the fixture and SHA in
the event ledger. Authentication of actual test runners remains open.
Observation timestamps may tie and must be nondecreasing per task. Task
versions determine order within a second. Lease timing uses the host clock
independently of envelope timestamps.

## Recovery

Workers call `heartbeat` before their deadline. Heartbeat and completion
require the current task version, owner, token, and a live lease. Completion,
lease consumption, and any outbox intent share one transaction. Duplicate
events are refused after restart. An exact retry of a development claim
returns its original task and version with no token. If the claim result was
lost, the coordinator can inspect status and wait for expiry.

Only the trusted coordinator calls `recover`. It checks the current version
and expiry in the same transaction that records the assessment. Use
`confirmed_no_external_effects` only when the coordinator has established that
retry is safe. Recovery then bumps the version and issues a new token for
the same development or review phase. An expired worker cannot complete
under its original version or token. Unknown completion or a missing lease
blocks the task with `unknown_completion`. Exhausting the per-phase attempt
limit blocks it with `worker_attempt_budget_exhausted`. The ledger records
the coordinator, assessment, and worker identities. Keep external outbox
dispatch disabled. Blocked work requires human investigation.

## Gateway and canary status

`Gateway.reconcile` accepts a read-only transport and caches observations in
process memory by resource. It passes the cached ETag on the next request.
A 304 revalidates the cached observation. Responses can provide retry-after
seconds, remaining quota, and an absolute quota reset time. The gateway
defers requests during backoff or known quota exhaustion and labels any
cached observation it returns while deferred or after an error. When
exhaustion has no reset time, the process continues to defer. Counters
measure transport calls, including conditional calls. Cache and counters
start fresh in a new process. A real network transport is deferred.

`Shadow.status_json(task_id, gateway=gateway)` reads task state, head, blocking
reason, worker lease metadata, latest recorded review with its head, total
queued outbox intents, and gateway counters. Status omits lease tokens and
makes zero transport calls. `compare_canary` takes this snapshot and a synthetic
legacy observation already normalized to task ID, head, status, and review.
It reports head equality and compares status and review only on a matching
head. Comparison does not consult the live Controller or change either
workflow.

## Trust, rollout, and rollback

Use a private local directory outside production input paths. The trusted
host authenticates actor, role, lease ownership, and recovery evidence.
Envelope text and model-authored reports cannot establish identity or
authorize a transition. Direct SQLite writers and in-process code calling
internal ledger methods are inside the trust boundary. Keep production
tasks and publisher credentials outside the canary database and clients.

Controller v3.1 and the Phase 2E/3C reviewer path continue to own the live
workflow. Before considering cutover, normalize read-only observations from
those paths, compare them against head-pinned canary snapshots, and measure
request traffic through a separately authorized read-only transport. Roll
back by stopping the canary caller and archiving its database using SQLite
backup. Lease initialization only adds canary tables to the isolated Ledger
v2 database.

## Verification and provenance

Review 6196749103 requested lease fencing, fail-closed recovery, a read-only
Gateway, and a machine-readable comparison. The review was pinned to
`c9cc37e1802a87f39e90d8b716f539f8da5eeef6`.

Run `python3.12 -m unittest discover -s tests -p test_shadow_integration.py`
from the repository root. Authored IDs, actor names, timestamps, heads,
responses, and legacy observations are synthetic software-verification
fixtures. The five-task DAG includes a revision with a changed head,
recovery after restart, stale event refusal, and zero transport calls. The
separate cache and backoff test makes five fake requests. Neither measures
live traffic or historical outcomes. The future target of fewer than 60
GitHub requests per hour remains unmeasured. CI and independent review are
pending for the eventual revision SHA.
