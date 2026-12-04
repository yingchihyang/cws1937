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
The ledger identifies its schema with SQLite application ID and user version.
Init creates v1 from an empty database and rejects unsupported versions.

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
ledger transition fixture RUNNING --expected-version 0 --actor fixture-agent --operation-key start
ledger transition fixture REVIEW --expected-version 1 --head-sha "$head" --actor fixture-agent --operation-key review
ledger status fixture --json
python3.12 -m unittest discover -s tests -p test_local_control.py
```

The test suite exercises a full local revision loop, stale approval and
completion attempts, operation retry across processes, and rollback on a
failed event write. Status shows the current task snapshot. Operation keys and
actor and scope fields are persisted, so supply short identifiers and keep
credentials and other secrets out of those fields.

## Coexistence and rollout

Run canaries in their own database directory while the legacy controller
continues to own production orchestration. The next local milestones are
dependency storage and deterministic DAG selection with an atomic claim,
followed by a transactional outbox with operation-key deduplication and
queue-level status. Then run a shadow comparison against legacy polling before
moving any production task advancement locally. A future gateway should
batch external reconciliation, cap retries, and measure background GitHub
requests against the target of fewer than 60 per hour.

Use a trusted directory writable only by the local ledger operator. SQLite
needs access to its WAL and shared-memory sidecar files. A process with direct
write access to the database can bypass application controls. For rollback,
stop the canary clients and retain the database as local evidence. Use the
SQLite backup API for live snapshots, or close all clients before archiving.
Keep this ledger out of the legacy controller's input paths.

Five-task DAG acceptance, outbox staging and inspection, aggregate status and
next-action reporting, forced-crash recovery, CI, and independent exact-head
review remain open. Outbox dispatch belongs to the future gateway.
