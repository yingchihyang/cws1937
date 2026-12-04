# Issue #44 offline shadow comparison

The Stage A comparison reads one to three sanitized cycle documents. It runs
the LF03B head verifier and the v4-02 review evidence inspector for each
cycle at the same declared cutoff and freshness limit. It compares repository,
Issue, PR, branch, head and provenance, and flags a conflicting v4 review
verdict when LF03B verifies approval for the same scope. LF03B supplies no
base pin or formal review ID to cross-check. Duplicate LF03B scopes and
repeated v4 review IDs within a repository and PR are flagged within the
invocation.

## Prepare and compare sanitized observations

Use the [LF03B source contract](issue-36-head-verification.md#operator-evidence-bridge)
and the [v4-02 collection contract](issue-40-review-evidence.md#version-1-collection).
Select the expected target independently from both exports. Each version 1
cycle has exactly these fields.

| Field | Contents |
| --- | --- |
| `schema_version` | Integer 1 |
| `expected` | LF03B expected pins, including declared provenance |
| `exports` | LF03B map from role names to the inline export objects. Omit an unavailable role or use null. |
| `review_collection` | Inline v4-02 collection with explicit nulls for unavailable PR, review or CI observations |

Keep the inputs in an operator-owned mode-0700 directory with trusted parent
paths. The CLI accepts regular files up to 16 KiB, owned by the effective
user and inaccessible to group and other users. It rejects final-component
input symlinks and duplicate JSON keys. Record only the fields admitted
by the two contracts. Exclude credentials, environment data, URLs, private
paths and raw body text before exporting. Use sanitized repository-relative
change paths where v4-02 requires them. The report retains the supplied
numeric review and reviewer IDs, which also belong in private storage.

```sh
python3.12 -B -m automation.controller_v4.shadow_compare \
  --cycle first.json --cycle second.json --check
python3.12 -B -m automation.controller_v4.shadow_compare \
  --cycle first.json --cycle second.json --output comparison.json
```

Use a private terminal for `--check`, which prints the JSON without writing
a file. Output mode publishes a complete mode-0600 file and refuses any
existing destination. Expect exit 3 for inconclusive evidence, 1 for a
detected conflict, and 2 for invalid inputs or an output error. A clean
LF03B result can coexist with an unattested v4 result. Every report has
`authorization: NONE`, every advisory action is `STOP`, and the
v3.1 observed action remains null because LF03B approval is evidence of a
review outcome. Source hashes bind the supplied content. The report gives
declared source ages, validated SHA pins and reason codes. Re-run with
identical sanitized files to check determinism.

The CLI is opt-in. Disable it by ceasing invocation. Keep sanitized inputs
and reports privately for up to seven days, subject to a shorter owner
retention policy. Stop on a suspected secret, crossed permissions, unexpected
pins, stale or conflicting evidence, or signs of a production mutation.
Withhold affected reports and use the existing incident procedure.

## Test evidence and remaining acceptance

```sh
PYTHONPATH=src python3.12 -B -m unittest discover -s tests -p test_controller_v4_shadow_compare.py
```

The test fixture constructs two fictional cycles from the authored LF03B
revision chain and fictional v4 observations. It exercises a consistent head
and approval, followed by a contradictory review verdict on a distinct PR.
The fixture IDs, SHA values and timestamps are synthetic software evidence.

Stage A still needs the trusted planner, supervisor and final-gate handoff,
independent base and CI run/check identities, the observed v3.1 action,
owner and ledger evidence, and coverage of final refetch races and review
revocation. The current report detects repeats within its input only.
Source and role authentication, clock comparability and effective permissions
require an authorized collector. The comparison has no trust channel.
Hosted exact-SHA CI, independent formal review and human merge are pending.

Stage B requires separate owner approval and a secure channel after Stage A.
Before real collection, audit the role-specific read views and permissions
on `pkrocky09a`. Keep Publisher credentials with `cwspublisher`, keep
`cwsreviewer` read-only, and prevent shadow output from being used by the
Publisher. The v3.1 workflow remains authoritative. Collect two or three
distinct SHA-pinned observations, independently verify sources, resolve
discrepancies, and document a disable drill before seeking owner sign-off.
All report checklist items are `not_run`. Stage C requires its own decision.
