# Issue #49 offline evidence job admission

This slice of 6A-1 checks a synthetic job manifest with
`automation.controller_v4.evidence_job.verify_job`. The admitted operation
identifier is `shadow_collect`, reserved for a future adapter to the
[issue #46 collector](issue-46-shadow-spool.md). Admission returns a decision
and a proposed replay state. Both admission and denial carry
`authorization: NONE` and `host_validation: not_run`.

## Manifest version 1

Submit at most 4,096 bytes of UTF-8 JSON with exactly the fields below.
Duplicate keys are rejected at every depth.

| Fields | Constraints |
| --- | --- |
| `schema_version`, `provenance`, `job_kind` | `1`, `synthetic`, `shadow_collect` |
| `repository`, `issue`, `pr` | Lowercase repository identifier, positive issue and PR numbers |
| `head_sha`, `base_sha` | Full lowercase hexadecimal Git SHAs, both 40 or both 64 characters |
| `owner_id`, `reviewer_id`, `authorization_ref` | Positive numeric identities and an opaque approval reference |
| `sources`, `protection_sha256` | Exactly eight export IDs keyed by the source IDs in the [#46 source contract](issue-46-shadow-contract.json), plus the pinned effective branch protection digest |
| `nonce`, `watermark`, `expires_at` | Opaque nonce, positive repository-wide sequence number, positive UTC Unix second |
| `max_cycles` | Integer 2 or 3 |
| `budget` | Required integers for wall seconds (1–60), CPU seconds (1–30), RSS bytes (1–134217728), output bytes (1–65536), and requests (0) |

Opaque identifiers contain 1–64 ASCII letters, digits, underscores or
hyphens and begin with a letter or digit. Positive integers are capped at
2^53 − 1. Budget ceilings are provisional fixture policy. The verifier
checks the requested values and the future collector must enforce actual
usage. The fixed operation list contains one identifier and no command
registry entry or filesystem path.

## Approval, replay and cancellation

`JobPins` is a separate trusted caller input. It carries the digest of the
**exact** approved bytes as well as current target, role, approval, rules
and export pins. Supply the source pairs in ascending key order. The
reviewer must differ from the owner and PR author. GitHub labels, issue
text and submitted manifests cannot supply the independent pins. SHA-256
binds bytes to the supplied pin. A future adapter must independently
authenticate the pin and its owner, establish its freshness, and verify
the actual source identities, Git revisions and effective branch rules.

The caller supplies current UTC seconds. A job expires at its stated
second. The caller also supplies the latest replay state for that
repository. Admission requires a strictly greater watermark and a nonce
absent from the state. Admission proposes storing the new watermark and
adding the nonce. Revoking through sequence N means externally raising the
same watermark to at least N, which invalidates every outstanding job
at or below N. Once a later sequence is admitted, earlier sequences are
superseded. Denials leave state untouched.

The test reconstructs a replay snapshot and resubmits the same bytes.
Durability and concurrency remain open. A future adapter must commit the
proposed state against the current state atomically before collection
and retain it across restarts. Missing or rolled-back state must halt
collection. An empty initial state requires independent confirmation.
The pure function cannot detect a structurally valid but stale snapshot.

## Verification and remaining acceptance

The [sealed job fixture](../tests/fixtures/evidence_job/job.json) is
hand-authored synthetic test data with example identities, artificial
hashes and an arbitrary clock. Its independent digest and other pins
are hard-coded in the test. Adversarial tests also simulate approval of
malformed bytes to exercise validation beyond the digest check. These
fixtures contain no historical statistics.

```sh
PYTHONPATH=src python3.12 -B -m unittest discover -s tests -p test_controller_v4_evidence_job.py
```

Open acceptance includes a published machine-readable schema, durable
replay storage and revocation input, independent authentication, a mock
worker and deterministic report through #46, runtime and private-artifact
checks, and the full operator and threat-model package with a separately
scoped report ingress. Exact-SHA hosted CI and independent review remain
pending. Stage B-1 requires separate authorization and remains
`not_run`.
