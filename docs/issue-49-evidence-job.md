# Issue #49 offline evidence worker

The offline slice implements structural job verification and a fixture-only
worker for the [issue #46 collector](issue-46-shadow-spool.md). The machine
contract is [evidence-job-v1.schema.json](../schemas/evidence-job-v1.schema.json).
All reports carry `authorization: NONE`, `host_validation: not_run` and
`source_authentication: UNKNOWN`.

## Manifest and trust

The verifier accepts up to 4,096 bytes of UTF-8 JSON with exactly the schema
fields. It rejects duplicate keys, requires integer JSON tokens for integer
fields, and compares SHA-256 over the exact bytes. Positive integers are
capped at 2^53 − 1. Expiration uses UTC Unix seconds and is exclusive.
Opaque IDs use up to 64 ASCII letters, digits, underscores or hyphens and
begin with a letter or digit. The registry holds only `shadow_collect`.
The harness chooses the absolute scratch directory separately.

`verify_job` matches structural `JobPins` and proposes a replay transition.
Its result has no execution authority. The mock worker asks an independent
fixture trust provider for an owner record, source catalog and replay
control. The provisioned owner ID, approval scope, exact digest, exclusive
approval interval and revocation status must agree. The reviewer must
differ from the owner and PR author. GitHub labels and issue bodies are
untrusted input. The fake catalog binds eight source IDs to exact bundle
bytes. Optional #46 handoffs are provisioned in process by the independent
test harness. The fixture reader checks the job target and reported roles
and binds the handoff's protection pin before collection. These assertions
exercise the control flow and establish no real-world source identity.

## Claim, cancellation and restart

The harness explicitly provisions a scratch store for one repository.
Workers lock the private directory inode, reread state under the lock and
reconcile against an independently provisioned floor that includes retained
nonces. An owner cancellation through sequence N advances the stored
watermark to at least N during reconciliation, suppressing all jobs at or
below N. The claim advances the watermark and adds the nonce in the same
state update. A greater admitted watermark supersedes earlier jobs.
Concurrent workers either acquire the lock and see the latest state or
deny on contention. A caller can retry contention before a claim commits.

State updates use a flushed private file, same-directory atomic replacement,
and directory fsync before collection. A crash or error after the claim
can lose the report and leaves the claim consumed. Any retry of the work
requires a new approval, nonce and greater watermark. Cancellation applies
to future claims. A claim committed before cancellation may finish its
bounded collection. Missing state, a malformed state file, or state below
the independent floor halts collection. A snapshot of the entire store
can only be identified as stale if the separate floor reflects newer
commits. A real external checkpoint service and its crash reconciliation
remain a Stage B-1 design dependency. The fixture adapter supplies the floor
explicitly in tests.

## Reports and budgets

The scratch store uses an owner-only 0700 directory and 0600 files. The
worker reuses #46's symlink-resistant directory opening and exclusive
artifact creation. The report filename derives from the manifest digest
and cannot overwrite an existing artifact. It includes the target, source
IDs and digests, captured UTC cutoffs, observed review fields, CI run/check
IDs when supplied by the handoff, branch-protection evidence and its pin,
ledger and owner-roadmap evidence, per-cycle reasons, and the v3.1/v4
action comparison. Evidence gaps use nulls, `UNKNOWN` and
`INCONCLUSIVE` as applicable. The report omits raw inputs and changed
paths. Its checksum covers the sorted compact JSON with a trailing newline
before insertion of the checksum field.

The worker accepts two or three sealed slots and up to 256 KiB of fixture
JSON. It checks wall and CPU time and Linux process peak RSS at execution
boundaries and caps serialized report bytes. Request budget is zero. The
report stores budget limits instead of volatile resource measurements, so
the same fixtures produce identical bytes. Peak RSS includes the process's
prior work. These are offline checks with no preemption of an executing call
or blocked filesystem. Host enforcement would require an external time
limit and process isolation with memory and CPU ceilings.

## Threat model and future operation

The fixture harness and its owner and source catalog are trusted for this
exercise. A submitter can supply forged, stale or oversized bytes, try to
swap the target or source, replay an approval, race a second worker or
inject a path or command. Separate pins, strict parsing, the fixed registry,
the durable claim and private scratch rules constrain those inputs. The
model assumes a local filesystem with flock, atomic replacement and fsync,
and an uncompromised scratch owner. A malicious process running as that
owner could alter files or replay an entire old snapshot. Independent
freshness and replay state, along with OS isolation, are required before
host evidence can be trusted.

A separately approved Stage B-1 preflight must inventory actual accounts,
permissions, timers and evidence paths. Checked-in design names the
`cwsagent` Developer, `cwsreviewer` Reviewer and `cwspublisher` privileged
Publisher. The actual host identities and configuration remain unknown.
A future `cwsauditor` should have read-only access to sanitized snapshots,
no sudo, no checkout execution, no direct production database access, and
a dedicated private output directory. Owner authentication, source
authentication, clock and floor freshness must come from outside the
worker. Start with one supervised bounded audit after preflight. Disable
future admissions by revoking worker access and suspending scheduling
through the separately approved operator channel, retaining audit records
under the approved retention policy.

Report publication requires a dedicated, auditable ingress that accepts
only bounded redacted result envelopes and independently checks the
envelope identity and digest. It requires a credential scoped to that
ingress and independent of the Publisher. A provider and credential scope
remain open. The offline worker has no publishing integration, shell,
network reads, host probes, service modifications or repository writes.

## Verification

The sealed manifest and #46 fixture inputs are authored synthetic test
data. They exercise software behavior and provide no historical validation.

```sh
PYTHONPATH=src python3.12 -B -m unittest discover -s tests -p 'test_controller_v4_evidence*.py'
```

Exact-head hosted CI and independent review remain pending. Stage B-1
requires separate authorization and remains `not_run`.
