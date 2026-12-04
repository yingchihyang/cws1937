# Issue #42 offline final PR recheck

`automation.controller_v4.final_recheck.recheck` compares a reviewer readback
with a subsequent Publisher refetch. It returns `DENY` by default. A consistent
approval returns `HUMAN_REQUIRED` at this comparison layer. Use
`automation.controller_v4.final_gate.preview_gate` for the ledger handoff. Every result carries `authorization: NONE`,
`host_validation: not_run`, and `execution_recheck_required: true`.

## Version 1 inputs

Each envelope has `schema_version: 1`, `source`, `pr_state`,
`protection_sha256`, and `collection`. The two source labels are
`reviewer_readback` and `publisher_refetch`, respectively. The PR state is
`open`, `draft`, `closed`, `merged`, or null for unknown. Only an open,
non-draft PR passes. The protection digest covers the complete applicable base
branch rules and rulesets in a stable canonical representation chosen by the
collector. Use null when the rule view is incomplete. The representation and
its authentication are host responsibilities. Both nested collections use the
[issue #40 contract](issue-40-review-evidence.md).

A trusted in-process caller supplies a `TrustedRecheck` carrying the canonical
digests of both envelopes, two `TrustedCollection` attestations, a trusted
UTC clock sample at evaluation, and confirmation of the Publisher identity's
relevant repository permissions. The host must obtain the views and permissions
independently of the request and verify effective access in the target
repository. It must reconcile duplicate, superseded and revoked reviews,
authenticate CI and establish exhaustive diff and protection coverage. A
collection digest binds content. Its authority comes from the authenticated
collector. The provisional role binding requires the developer to be the PR
author and all three role identities to be distinct.

The evaluator delegates review, CI and protected-path checks to v4-02 and
`policy.evaluate`. The final PR, review and CI views must each postdate the
reviewer cutoff and be at most 30 seconds old at evaluation. This provisional
limit applies alongside the nested collection's freshness checks. The gate
compares target, head/base, PR identity, diff scope including both paths of
renames and copies, review identity and decision, branch rules and CI. A
changed CI observation set or completion time requires a fresh baseline.
The report includes head/base, cutoff, provenance and content hashes from
both validated envelopes. It omits actor IDs, paths and source error text.

## Offline policy and ledger handoff

The host supplies a `TrustedGate` independently of the observation envelopes.
It binds the authenticated Publisher identity, reviewer permission confirmation,
owner-approved roadmap pins, the reviewed ledger digest, and the fresh
Supervisor target, snapshot and ledger digests. The target digest binds the
repository, issue, PR, branch, head and base. The owner roadmap binds the
approved issue body, prerequisites and budgets. The approved issue must be
the single active issue and the PR must be the single active PR. Review and
refetch must agree on the ledger contents and version. Both counters must
be known and below their owner-approved caps.

The host must authenticate the collector, reviewer and Publisher accounts,
verify their effective permissions and verify source coverage and current
state before constructing these objects. The data classes carry assertions
and hashes. They perform no authentication. In particular, a file with
`verified: true`, review prose, an input-derived hash, or an input assertion
about GitHub App access supplies no trusted authority. The v4-02 normalized
check rows carry names, statuses and head SHAs. The host must independently
verify run and provider identities, and audit effective GitHub App
permissions. The offline result leaves those host checks unmeasured.

- An independently attested `REQUEST_CHANGES` yields `DENY` for publication
  and an advisory `REVISE` action. A reviewer `BLOCKED` decision or a
  failed gate yields `DENY` and `STOP`.
- An `APPROVE` that clears the gates yields `HUMAN_REQUIRED` and
  `HUMAN_MERGE_GATE`. The host may furnish a separate `OwnerAllowlist`
  only after the owner has reviewed the exact head/base content and
  approved the complete low-risk path set. Every path, including prior
  rename or copy paths and deleted paths, must qualify under the existing
  policy classifier. Path classification alone cannot establish that
  changes are low risk. The owner scope excludes behavioral, architectural,
  evidence and provenance, security, dependency, infrastructure and
  automation changes.
- A matching allowlist yields `ELIGIBLE_FOR_FUTURE_ALLOWLIST` with the
  same `HUMAN_MERGE_GATE` action and `authorization: NONE`.

The advisory result exposes the ledger version and a compare digest for
accepted handoffs. The host is responsible for supplying its prior PR
observation watermark and consumed review IDs, including consumed
approvals. Repeated evaluation of identical inputs is deterministic.
A future execution boundary needs durable replay tracking and a fresh,
authenticated re-evaluation at execution time. It must atomically compare
current target and ledger version, approval and permission state, scope,
review, checks, protection and budget preconditions against the approved
values, and reject on drift or prior consumption. It must require separate
human approval. The compare digest is a fingerprint for this contract.
The offline preview observes only the supplied samples, so a change
followed by restoration between observations can escape detection.

## Private dry run

```sh
python3.12 -B -m automation.controller_v4.final_gate private-fixture.json
python3.12 -B -m automation.controller_v4.final_gate private-fixture.json --output private-report.json
```

The version 1 input has exactly `schema_version`, `reviewed` and `current`.
Prepare only sanitized data and use a directory controlled by the operator.
Input is capped at 16 KiB and must be an owner-private regular file. The
reader rejects a symlink at the input filename and duplicate JSON keys.
The optional output atomically creates a mode-0600 file and refuses any
existing destination. The report includes canonical JSON hashes, reviewed
and current SHA pairs, cutoff and declared provenance, field comparisons,
blockers and unknowns. It omits free-form data such as paths and issue
bodies. The CLI has no host attestation channel, so valid invocations
report `DENY` and exit 1. Malformed input or an output error exits 2.
No network, credential lookup, subprocess, SSH, GitHub or database
operations are part of the CLI.

## Verification and shadow procedure

The tests use fictional v4-02 observations and simulated host assertions.
These inputs verify software behavior under stated assumptions.

```sh
python3.12 -B -m pytest -q
```

For a separately authorized shadow exercise, audit the reviewer and
Publisher accounts and effective GitHub App permissions first. Over two
or three real read-only cycles, authenticate sources, verify exact paired
SHAs, owner scope and ledger pins, and record redacted hash comparisons,
denial reasons, latency and any unmeasured fields. Exercise a stale head
or base, a replayed review and a ledger race. Abort an inconsistent cycle,
preserve the redacted report and discard its advisory decision. Drill
disabling the shadow invocation and returning to the existing manual flow.
Hosted exact-SHA CI, independent review, real host sampling, measurements
and the rollback drill are pending. The preview always reports
`host_validation: not_run`.
