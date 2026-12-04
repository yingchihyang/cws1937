# Local-first control plane

Issue #30's first slice is a standalone Python 3.12 task ledger. From the
checkout, import `Ledger` from `automation.local_control` or run
`python3.12 -m automation.local_control`. The module uses only the standard
library and a local SQLite database. It records local decisions. A future
privileged gateway must independently verify reviewer identity, evidence, and
the exact remote head before any GitHub write. Human authorization is required
for merge.

## Task lifecycle

Enqueue starts a task at version zero. Each transition requires that task's
current version. Submit a full lowercase Git SHA when entering REVIEW.
REVISION, APPROVED, and DONE each require the current review head. A revision
returns to RUNNING and must submit a different head for review. A request for
revision after the configured limit moves the task to BLOCKED with reason
`revision_budget_exhausted`. APPROVED can only advance to DONE at the approved
head. DONE and BLOCKED are terminal.

SQLite WAL, foreign keys, and a write transaction keep task state and its
append-only event in sync. Each committed operation has a caller-supplied key
unique across the database. An exact retry returns the original event version
even after the task has advanced. Reusing the key for another request fails.

## Scheduling and synchronization

Enqueue prerequisites before their dependents. Dependencies are fixed at
enqueue, and missing prerequisites and cycles are refused. The scheduler
also checks the stored graph before selecting work. Only QUEUED and REVISION
tasks whose prerequisites are all DONE can be claimed. Higher priority wins,
with earlier enqueue order breaking ties. `next` selects and advances one task
to RUNNING in the same SQLite write transaction. An exact retry returns the
original task ID and event version. An empty poll returns JSON `null` and
leaves its operation key available. A committed RUNNING task survives worker
exit, so recovery uses the original claim key or looks up the current task
state. Claims have no lease or automatic reassignment.

Use `transition --request-sync` to stage a `GITHUB_SYNC_REQUESTED` intent in
the same transaction as the state change and event. Each intent stores the
operation key, task, resulting state, version, and head SHA. An exact retry
returns the original result with the one existing intent. `outbox --json`
returns up to 100 intents ordered by ID. Page with `--after` and `--limit`.
All staged intents count toward backlog. Dispatch and acknowledgement belong
to the future gateway.

## Run locally

From the repository root, use a private temporary directory on a local
filesystem. The task IDs, actors, operation keys, and repeated hexadecimal
strings below were authored as synthetic software fixtures for issue #30.

```sh
workdir=$(mktemp -d)
ledger() { python3.12 -m automation.local_control --db "$workdir/fixture.sqlite" "$@"; }
head=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
ledger init
ledger enqueue fixture "Synthetic review lifecycle" --actor fixture-agent --operation-key create
ledger enqueue followup "Synthetic dependent task" --depends-on fixture --priority 10 --actor fixture-agent --operation-key followup
ledger next --actor fixture-agent --operation-key start
ledger transition fixture REVIEW --expected-version 1 --head-sha "$head" --request-sync --actor fixture-agent --operation-key review
ledger status fixture --json
ledger status --json
ledger outbox --json
python3.12 -m unittest discover -s tests -p test_local_control.py
python3.12 -m pytest -q
```

The offline five-task DAG fixture exercises priority and creation ordering,
a SHA-changing revision, and deduplicated outbox staging. Other fixtures
cover concurrent claims, a process exiting before commit, retries after
commit, and transactional rollback when staging fails. These are synthetic
software checks. Aggregate status gives pending, running, and blocked
counts, outbox backlog, and the next scheduler action. Operation keys and
actor and scope fields are persisted, so keep credentials and other secrets
out of those fields.

## Schema migration and rollback

`init` creates schema v2 or migrates a compatible v1 database in a single
transaction. Migration retains task and event records and exact retry keys.
Existing tasks receive priority zero, and their creation order is recovered
from original enqueue event insertion order. Dependencies and outbox start
empty for migrated tasks. The application ID and schema version guard
against unrelated databases and unsupported future versions.

Take a pre-migration snapshot with the SQLite backup API. To roll back,
stop canary clients, archive the v2 database as evidence, and restore the
snapshot into a separate canary directory for v1 clients. Changes committed
after the snapshot remain in the v2 archive and need operator reconciliation
before resuming work. Use a trusted directory writable only by the ledger
operator, including its WAL and shared-memory sidecar files. Direct SQLite
write access can bypass application controls.

## Coexistence and rollout

Run canaries in their own database directory while the legacy controller
continues to own production orchestration. Keep the canary database outside
the legacy controller's input paths. A shadow comparison against legacy
polling is the proposed next rollout step before advancing production tasks
locally. A future gateway should
batch external reconciliation, cap retries, and measure background GitHub
requests against the target of fewer than 60 per hour.

CI and independent review are pending for the revised PR head.
