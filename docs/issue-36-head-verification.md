# Issue #36 offline head verification

`automation.local_control.telemetry.verify_legacy_head` checks one sanitized
version 1 LF03A role-event stream. Its caller supplies the expected task alias,
branch alias, full head SHA, and provenance independently of the stream. See
the [LF03A event schema](issue-34-synthetic-telemetry.md#role-event-replay-and-version-2-report).
Use the same scoped alias for each exact branch name throughout collection.
The operator must establish the task alias's mapping to the GitHub Issue.
The LF03A stream has no independent Issue or PR number field.

The gate reuses LF03A normalization, role and source allowlists, and lifecycle
replay. A pass requires direct evidence for the issue, claim, bundle,
publication, CI, and approval. A revision requires a prior request for
changes, a different head, and another publication, CI result, and review.
Each formal review requires that the latest preceding CI observation for the
published head reports passed. The current head's latest CI observation must
also report passed. Exact duplicate records are idempotent and file order
does not determine replay order.

The returned version 1 dictionary has one of three verdicts.

| Verdict | Meaning |
| --- | --- |
| `PASS` | The supplied chain is consistent with the expected task alias, branch, head, and provenance and supports final approval. |
| `FAIL` | The stream contains contradictory evidence, such as a branch or SHA mismatch, stale review, failed CI, conflicting duplicate, or timestamp tie. |
| `UNKNOWN` | Required evidence is missing, pending, uncertain, or in an unsupported stream version. |

The result includes sorted reason codes and populates `verified_head_sha`
only on a pass. Malformed inputs to a supported schema raise `ValueError`.
The gate uses source observation times at UTC second precision and treats
ties between distinct records as ambiguous. The caller must attest to
source identity and clock comparability. Provenance is a declared input,
and the result always reports `host_validation: not_run`. The gate operates
in memory and makes no GitHub requests or state transitions.

## Verification and remaining acceptance

Run `python3.12 -m unittest discover -s tests -p test_head_verification.py`
from the repository root. The test suite authors fictional identifiers,
times, branches, SHAs, CI results, and decisions for software verification.
It includes a revision chain, reordered retry, delayed publication,
incomplete CI, stale evidence, and conflicting records.

Issue #36 still needs role-separated host export adapters, explicit
Issue/PR identity binding, optional canary comparison, a verifier CLI with
bounded private I/O and access-denial and redaction tests, and an evidence
manifest with collection intervals, freshness, source hashes and measurements.
Real backlog and GitHub request traffic remain unmeasured by this slice.
Two to three operator-authorized host cycles, the corresponding acceptance
report, hosted CI and independent SHA-pinned review are pending. Use the
existing [manual collection and stop procedure](issue-34-synthetic-telemetry.md#manual-verification-on-pkrocky09a)
as the starting point for that work.
