"""Compare sanitized LF03B and v4 review observations without host attestations."""

import argparse
import json
from pathlib import Path

from automation.local_control.head_evidence import verify_cycle
from automation.local_control.telemetry import _read_snapshot

from .planner import _version_one
from .review_evidence import (
    _write_private_report, inspect_collection, observation_sha256,
)


_HOST_CHECKS = (
    "source_authentication", "role_permissions", "owner_roadmap_attestation",
    "ci_run_identity", "live_cycle_comparison", "disable_rollback_drill",
)


def _compare_cycle(cycle):
    if not _version_one(cycle, "expected", "exports", "review_collection"):
        raise ValueError("invalid shadow cycle")
    pins, collection = cycle["expected"], cycle["review_collection"]
    review = inspect_collection(collection)
    legacy = verify_cycle(pins, cycle["exports"], as_of=collection["as_of"],
                          max_age=collection["max_age_seconds"])
    target = collection["target"]
    # LF03B has no independent base or CI run pin. Keep those gaps explicit.
    drift = [f"{key}_mismatch" for key in ("repository", "issue", "pr", "branch", "head_sha")
             if pins[key] != target[key]]
    if pins["provenance"] != collection["provenance"]:
        drift.append("provenance_mismatch")

    observed_review = collection["review"]
    if (not drift and legacy["verdict"] == "PASS" and observed_review is not None
            and observed_review["target"] == target and observed_review["decision"] != "APPROVE"):
        drift.append("review_verdict_mismatch")

    reason = review["reasons"][0]
    if legacy["verdict"] != "PASS":
        reason = "legacy_head_evidence_" + legacy["verdict"].lower()
    if drift:
        reason = "cross_source_evidence_mismatch"
    return {
        "input_sha256": observation_sha256(cycle),
        "legacy_head_evidence": legacy,
        "review_evidence": review,
        "reported_review": None if observed_review is None else {
            key: observed_review[key] for key in ("id", "reviewer", "decision", "submitted_at")
        },
        "cross_source_drift": sorted(drift),
        "legacy_action": None,
        "v4_advisory_action": "STOP",
        "v4_reason": reason,
        "data_gaps": sorted({
            "legacy_observed_action", "legacy_base_sha", "ci_run_identity",
            "source_authentication", "role_permissions", "owner_roadmap_attestation",
            "ledger_and_budgets", "final_refetch", *review["unknown_fields"],
        }),
    }


def compare_cycles(cycles):
    """Report one to three independent samples with no authority to transition state."""
    if type(cycles) is not list or not 1 <= len(cycles) <= 3:
        raise ValueError("invalid cycle count")
    reports = [_compare_cycle(cycle) for cycle in cycles]
    scopes, reviews, conflicts = set(), set(), set()
    for cycle, report in zip(cycles, reports):
        legacy_scope = report["legacy_head_evidence"]["scope_sha256"]
        if legacy_scope in scopes:
            conflicts.add("duplicate_cycle")
        scopes.add(legacy_scope)
        review = report["reported_review"]
        if review is not None:
            target = cycle["review_collection"]["target"]
            key = (target["repository"], target["pr"], review["id"])
            if key in reviews:
                conflicts.add("repeated_review_id")
            reviews.add(key)
    blocked = conflicts or any(
        report["cross_source_drift"] or report["legacy_head_evidence"]["verdict"] == "FAIL"
        or report["review_evidence"]["status"] == "BLOCKED" for report in reports
    )
    return {
        "schema_version": 1,
        "status": "BLOCKED" if blocked else "UNKNOWN",
        "authorization": "NONE",
        "host_validation": "not_run",
        "host_validation_checks": dict.fromkeys(_HOST_CHECKS, "not_run"),
        "series_conflicts": sorted(conflicts),
        "cycles": reports,
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "shadow-compare: invalid arguments\n")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--cycle", type=Path, action="append", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="print the report without writing a file")
    mode.add_argument("--output", type=Path, help="atomically create a private report")
    args = parser.parse_args(argv)
    if len(args.cycle) > 3:
        parser.error("invalid cycle count")
    try:
        report = compare_cycles([_read_snapshot(path, private=True) for path in args.cycle])
    except (OSError, ValueError, RecursionError):
        parser.exit(2, "shadow-compare: invalid or unreadable input\n")

    data = json.dumps(report, sort_keys=True) + "\n"
    if args.check:
        print(data, end="")
    else:
        try:
            _write_private_report(args.output, data)
        except (OSError, ValueError):
            parser.exit(2, "shadow-compare: report output failed\n")
    return 1 if report["status"] == "BLOCKED" else 3


if __name__ == "__main__":
    raise SystemExit(main())
