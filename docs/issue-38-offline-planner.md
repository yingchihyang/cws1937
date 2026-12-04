# Controller v4 offline planner, policy and supervisor

This slice implements the offline contracts in issue #38 and PR #39 review
6197582434. All outputs are advisory. A coordinator would need separate
authorization and an atomic claim before executing any proposed work.

## Roadmap and planner

`automation/roadmap.json` is a versioned approval registry bound to the exact
bytes of `docs/ROADMAP.md` by `plan_sha256`. The registry ships with zero
approvals because this change carries no owner attestation. The execution
roadmap is reference data. Issue bodies are used only for fingerprinting.

A future trusted host must independently authenticate the owner and verify an
approval scoped to this repository, the exact commit, and both SHA-256 digests.
It must verify that the checkout represents that commit and supply the approved
digests through trusted local configuration. Only then should it call
`load_committed_roadmap(checkout, pins)`. The loader checks both exact byte
digests and the registry's cross-reference. Pins and checkout verification are
the host's responsibility. Computing pins from a candidate checkout or accepting
pins from fixture or issue JSON would grant that input authority over itself.
This local Python interface assumes its caller is trusted. It does not verify
signatures or isolate untrusted Python code.

`plan(binding, snapshot)` returns one versioned candidate decision. The version
1 registry contains `approved_milestones` and `issues`. Each approval contains
`issue`, `milestone`, `body_sha256`, `depends_on`, `priority`, `max_attempts`
and `max_revisions`. IDs are positive and distinct within their lists. Budgets
and priorities are bounded integers, and `max_attempts` is positive. Arrays
in the engine hold at most 128 entries. A version 1 snapshot supplies `fresh`,
`active_prs` and `issues`. Observations contain `issue`, `milestone`, `body`,
`state` and `attempts`. States are `ready`, `active`, `complete` or `blocked`.
Null attempts represent an unknown count. Body hashes cover UTF-8 bytes
including line endings.

The planner blocks on unknown milestones, prerequisite IDs, cycles, changed
bodies, stale observations and inconsistent completion. Eligible issues have
completed prerequisites and a known remaining attempt budget. Priority
descending and issue ID ascending determine order. Active issues or PRs prevent
a new proposal. The collector must account for active work outside the approval
registry and only mark prerequisites complete after verifying acceptance and
merge.

## Supervisor and race contract

`preview(binding, snapshot, observed, current)` compares version 1 Local-First
ledger observations. Ledger fields are `version`, `issue`, `pr`, `head_sha`,
`author`, `revisions`, `last_success` and `reviews`. The version is a monotonic
counter. The author and reviewer fields use numeric actor IDs. Unknown scalar
values are null except for the required ledger version. A known last success
includes a `head_sha` and `ci_run` from the same successful run. Reported review
verdicts are head-filtered observations. The revision decision separately checks
review identity, review uniqueness and head pin.

A revision proposal requires one active issue and one matching PR, a verified
independent change request for the current head, completed prerequisites and
remaining attempt and revision budgets. Every future claim must re-read the
Local-First ledger and the active PR evidence, compare version and head,
recompute the decision, and atomically reserve the work and count the attempt.
A successful claim must advance the ledger version and consume the applicable
budget so competing or retried claims with the old version fail. Head changes
invalidate outstanding decisions and require fresh evidence. The preview
models these preconditions without reserving anything. It reports null for
unavailable budget or success data and has no uptime, token or cost estimates.

## Hypothetical review and merge policy

`evaluate(request, evidence, preapproved_paths=())` returns versioned
`ALLOW`, `DENY` or `HUMAN_REQUIRED` decisions. The version 1 request contains
`operation` (`review` to evaluate recorded review evidence, or `merge`),
`pr`, `head_sha` and a nonempty exact `paths` set. Current version 1 evidence
supplies `pr`, `head_sha`, `paths`, `author`, `fresh`, `protected`, `scope`,
`required_checks`, `checks` and `reviews`. `scope` is `routine`, `human` or
`unknown`, based on a trusted content review. Checks have `name`, `head_sha`
and `status` (`success`, `failure` or `pending`). Review records have `id`,
`reviewer`, `head_sha`, `verdict` (`APPROVED`, `COMMENTED` or
`CHANGES_REQUESTED`) and `verified`.

A future isolated Reviewer adapter must collect current base protection,
required CI, an exhaustive change set including both sides of renames or
copies, and reviewer identity and independence from authenticated sources for
the pinned repository and PR. The pure engine takes these assertions as input.
A JSON assertion of verified identity carries no authority by itself. The policy
denies stale heads, scope drift, absent branch protection, duplicate or author
reviews, and missing, stale or unsuccessful required CI. It also requires
`Python tests` for the head. A merge decision requires approval without a
change request. Protected paths are denied. Core code, architecture, provenance,
semantic changes, military and economy models and dependency manifests require a
human. Only routine documents and tests on the host's exact preapproved path list
can receive `ALLOW`. Unknown content classification requires a human even on
an allowlisted path.

The existing Controller v3.1, Reviewer and Publisher remain authoritative.
A future gated Publisher would need fresh independently verified head, file
scope, branch rules, checks and review evidence before acting. Human merge
remains mandatory for this implementation and all behavioral changes.

## Dry run and verification

The CLI reads one explicitly supplied private regular JSON file up to 16 KiB
and prints a versioned JSON preview with a rationale. Input must be owned by
the effective user with no group or other permissions. Symlinks and special
files are rejected. The version 1 fixture envelope has `provenance` set to
`synthetic` and carries `snapshot`, `observed_ledger`, `current_ledger`,
`policy_request` and `policy_evidence`. The CLI uses fixed fictional approvals
for issue 9001 and accepts no host roadmap pins or policy preapproval. The
committed example demonstrates a synthetic revision with missing policy
evidence. It does not exercise owner authorization.

```sh
fixture=$(mktemp)
install -m 600 tests/fixtures/controller_v4/revision.json "$fixture"
python3.12 -B -m automation.controller_v4 "$fixture"
rm "$fixture"
python3.12 -m pytest -q
```

Tests cover schema and approval trust, policy paths and evidence, revision and
retry limits, ledger and head drift, CLI input bounds, redaction and offline
determinism. These are synthetic software checks. Real `pkrocky09a` shadow
verification, a rollback drill, production deployment and the later Reviewer
and Publisher adapters remain separate gates. The offline preview can be
disabled by ceasing calls to it. Host deployment requires separate owner
authorization and rollback verification.
