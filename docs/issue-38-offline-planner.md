# Controller v4 offline issue selection

`automation.controller_v4.planner.plan(roadmap, snapshot)` evaluates two
decoded JSON objects in memory. It returns a versioned decision with an
action, a reason code, an issue number when applicable, and a body hash
when proposing an issue or reporting changed text. The planner makes no
claims, reads no files, and performs no network or ledger operations.

## Version 1 input contract

Both objects require integer `schema_version` equal to 1. Fields are exact.
Each array holds at most 128 entries. Integer IDs and budgets are bounded
by 2,147,483,647. Issue and PR IDs are positive and distinct within their
respective lists.

| Input | Required fields besides schema version |
| --- | --- |
| Roadmap | `approved_milestones` contains distinct lowercase milestone identifiers of up to 64 characters. `issues` contains approval rows. |
| Approval row | `issue`, `milestone`, `body_sha256`, `depends_on` (distinct issue IDs), `priority` (nonnegative), `max_attempts` (positive). |
| Snapshot | `fresh` is a boolean supplied by the collector. `active_prs` lists all in-flight PR IDs for this controller, including any outside the approval list. `issues` contains observation rows. |
| Observation row | `issue`, `milestone`, `body` (up to 65,536 characters), `state` (`ready`, `active`, `complete`, or `blocked`), `attempts` (nonnegative count already consumed, or null for unknown). |

Fingerprints are lowercase SHA-256 digests of the exact UTF-8 body,
including line endings. A stale snapshot blocks selection. A fresh snapshot
with any active PR or active issue yields `WAIT`. Otherwise the observed
issue IDs must match the approval list, and every milestone and fingerprint
must still match, including those of completed prerequisites. Unknown
prerequisites, cycles, and inconsistent completions block the entire plan.

Eligible issues have state `ready`, complete prerequisites, and remaining
attempts. Higher priority wins, then lower issue ID. When no issue qualifies,
the first blockage in that order is reported. An empty or entirely complete
roadmap yields `IDLE`. Repeating a proposal provides no reservation.

## Trust and follow-on gates

The caller must supply separately trusted, owner-approved roadmap data and
fresh observations scoped to this repository. A future loader must bind
the approvals to the committed roadmap and owner authorization. An issue
body is data for hashing. A collector must mark a dependency complete only
after verifying its acceptance and merge, and must account for active work
outside the approved issue list before attesting freshness.

A future Local-First adapter should build the planner snapshot from a
consistent read of ledger state plus reconciled read-only PR evidence. The
coordinator must recheck the inputs at claim time and claim transactionally
against the observed ledger version. The planner does not verify time,
source identity, or freshness itself. Independent review evidence must be
bound to the exact head, with any privileged publishing decision handled
separately after verifying current branch rules, checks, and changes.

Production config and committed roadmap loading, revision selection, the
merge policy engine, supervisor preview, and bounded JSON CLI are separate
acceptance items. Deployment requires separate authorization, real
`pkrocky09a` shadow verification, and a rollback drill. This slice is
opt-in through an in-process call and can be rolled back by ceasing those
calls.

## Verification

Run `python3.12 -m pytest -q tests/test_controller_v4_planner.py` from the
repository root. The test module authors fictional issue bodies, IDs,
milestones, and controller observations as synthetic software fixtures.
Their hashes are computed from those bodies. The fixtures carry no
historical measurements or live host observations.
