# Issue #42 offline final PR recheck

`automation.controller_v4.final_recheck.recheck` compares a reviewer readback
with a subsequent Publisher refetch. It returns `DENY` by default. A consistent
approval returns `HUMAN_REQUIRED`. Every result carries `authorization: NONE`,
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

## Verification and remaining acceptance

The tests use the fictional issue #40 fixture with synthetic approval,
refetch timestamps and protection fingerprints. These inputs are software
test assumptions. Run the slice with Python 3.12.

```sh
python3.12 -B -m unittest discover -s tests -p test_controller_v4_final_recheck.py
```

Open acceptance includes an authenticated collector and permission audit,
CI run and provider identity, an owner approval contract, advisory future
allowlist eligibility, supervisor and ledger pinning with budget checks,
persistent replay tracking, and the private-file CLI and redaction tests for
that CLI. The comparison only sees the supplied observations, so a change
followed by restoration between observations can escape detection. A real
execution boundary would need to re-fetch and evaluate again, require human
approval, and atomically compare the complete approved state before taking
any action. Hosted exact-SHA CI, independent review, two or three real shadow
cycles, instrumentation evidence, a rollback drill and deployment remain open.
