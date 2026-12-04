# Issue #40 offline review evidence

Controller v4-02's read-only adapter checks one review against the current PR,
exhaustive diff scope, and CI for one exact head and base. It calls the existing
policy with unknown content classification and no path preapproval. A passing
approval yields `HUMAN_REQUIRED`. A passing change request is a recommendation
for inspection. Every report has `authorization: NONE` and
`host_validation: not_run`. The current Controller v3.1, Phase 2E reviewer and
publisher workflow remain authoritative.

## Version 1 collection

The collection has exactly `schema_version`, `provenance`, `target`,
`as_of`, `max_age_seconds`, `pr`, `review`, and `ci`. Provenance is
`synthetic` or `operator_observed`. The target specifies `repository` as
lowercase owner/name, positive `issue` and `pr` numbers, exact `branch`,
and 40-digit lowercase `head_sha` and `base_sha`. Determine the target
independently and repeat the observed target in each source export. An
unavailable export is null. Use UTC timestamps at second precision and set
the freshness threshold to an integer from 1 through 86,400 seconds.

Each source export has exactly `schema_version: 1`, `source`, `target`,
`observed_at`, and the fields listed below. The source labels identify the
type of observation.

| Export | Source label | Additional fields |
| --- | --- | --- |
| `pr` | `pr_metadata` | `author` (numeric account ID), `pair_since` (when the current head/base pair became valid), `changed_files`, `protected` (boolean), `required_checks` (unique check names) |
| `review` | `independent_review` | `id` (numeric review ID), `reviewer` (numeric account ID), `decision` (`APPROVE`, `REQUEST_CHANGES`, or `BLOCKED`), `submitted_at`, `changed_files` |
| `ci` | `ci_checks` | `completed_at` (when the complete required-check set first became available for the supplied run observations), `checks` (records with `name`, `head_sha`, and `status` of `success`, `failure`, or `pending`) |

The CI completion must precede the review, and both PR and CI read views
must be current as of observations taken at or after review submission.
Freshness uses the PR observation time, review submission time, and CI
completion time. The underlying events and read views must precede or equal
the cutoff. Use null for the export when an essential timestamp or any
required record field is unavailable. The adapter rejects partial records,
unknown fields, and inconsistent paths. Policy requires branch protection and
successful required CI, including `Python tests` for the supplied head.
Review IDs support positive signed 64-bit values to accommodate GitHub IDs
above the planner's integer range. The existing policy authority checks
continue to apply.

Each changed-file row contains `kind`, `path`, and `previous_path`.
Use `add`, `modify`, or `delete` with a null previous path. Use
`rename` or `copy` with both distinct paths. PR and review records must
agree on the complete change list, including previous paths. Policy receives
the union of old and new paths. Lists and paths use the existing Controller
policy bounds and safe path syntax. A change set whose expanded path union
exceeds the policy bound is blocked.

## Trust boundary and CLI

`inspect_collection(document, trusted=...)` accepts a
`TrustedCollection` only through the Python call. The future caller must
control the interpreter and code it runs. It must separately authenticate
the source views and actor identities, establish clock comparability,
reconcile conflicting or superseded reviews and CI runs, establish that the
PR observation is the latest and its change list exhaustive, check the exact
target and cutoff, and then pin the canonical collection digest. The caller
supplies actor IDs, the review IDs already observed for this repository and
PR, and the previous trusted PR observation timestamp. An empty set and null
watermark are appropriate only for a verified first observation. Check history
against the latest trusted state before constructing a new assertion. This
slice stores no replay ledger. It rejects IDs found in caller-supplied
history and timestamps at or before the supplied watermark.

The source labels and SHA-256 digests identify content. Authentication depends
on how the trusted caller obtained and verified that content. Computing a
digest of arbitrary or model-authored JSON cannot establish source
authenticity. The CLI has no trust input. Matching file contents can therefore
show `UNKNOWN` with `collection_unattested`, while conflicts can show
`BLOCKED`. Only the in-process interface can return `PASS`. Output includes
head and base pins, cutoff, canonical collection and observation hashes,
observation ages, and reason codes. Unavailable observations and evaluations
use null. The command writes the report to stdout and creates no files.

The fixture was authored for software verification. Its repository, IDs,
SHA values, dates, and decisions are fictional.

```sh
workdir=$(mktemp -d)
install -m 600 tests/fixtures/controller_v4/review_evidence.json "$workdir/collection.json"
python3.12 -B -m automation.controller_v4.review_evidence "$workdir/collection.json"
python3.12 -B -m unittest discover -s tests -p test_controller_v4_review_evidence.py
```

The example exits 3 (`UNKNOWN`). The exit codes are 0 for `PASS`, 1 for
`BLOCKED`, and 2 for invalid or unreadable input. The reader accepts a regular
file of at most 16 KiB, owned by the invoking effective user and inaccessible to
group and others. It rejects duplicate JSON keys and final-component symlinks.
Store input in a private directory. Exclude credentials, environment values,
raw logs, free text, URLs, and bundle contents. Reports omit account IDs,
repository and branch names, paths, and raw input errors.

## Opt-in verification and remaining acceptance

An authorized operator can prepare two or three independently pinned cycles,
including a revision if available, following the [LF03B collection procedure](issue-36-head-verification.md#operator-evidence-bridge).
Use the Phase 2E review ID, exact head pin, verdict and submission time from an
authenticated read view. Cross-check repository, Issue, PR, branch, head,
cutoff, and CI with the matching LF03B cycle. Independently collect base, the
complete old and new diff paths, current required checks and actor account IDs.
LF03B event files lack some of these fields and require separate collection.
Run the CLI against each sanitized collection and compare pins, hashes, ages
and reason codes. Retain the sanitized inputs and outputs privately for up to
seven days, subject to the owner's shorter retention policy. Record
instrumentation as unmeasured when absent. Stop on secret exposure,
permission crossing, stale or conflicting evidence, or production mutation.
Roll back by stopping offline collection and withholding affected reports.

This scope leaves trusted host collection and attestation, authenticated
multi-cycle evidence, persistent replay tracking, supervisor revision and queue
preview, and the rollback drill open. Hosted CI and independent review of the
implementation SHA are also pending. Before v4-03, the Publisher Policy Gate
needs independently authenticated fresh evidence and a final exact-head,
base, CI and scope check at the privilege boundary, with separate approval for
integration. Human approval and human merge are required for behavioral
changes. These software tests provide no host validation or traffic measures.
