"""Compare sanitized LF03B and v4 review observations and optionally evaluate an attested v4 handoff."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path

from automation.local_control.head_evidence import verify_cycle
from automation.local_control.telemetry import _read_snapshot, _timestamp

from .final_gate import TrustedGate, preview_gate
from .final_recheck import TrustedRecheck
from .planner import _integer, _version_one, plan
from .roadmap import BoundRoadmap, approved_document
from .supervisor import _ledger
from .review_evidence import (
    TrustedSupervisorState, _write_private_report, inspect_collection, observation_sha256,
)


_HOST_CHECKS = (
    "source_authentication", "role_permissions", "owner_roadmap_attestation",
    "ci_run_identity", "ledger_and_dependencies", "fresh_final_refetch",
    "live_cycle_comparison", "secure_storage_retention", "disable_rollback_drill",
)


@dataclass(frozen=True)
class ShadowHandoff:
    """In-process read views. Authentication and collection belong to the host."""

    reviewed: dict
    current: dict
    binding: BoundRoadmap
    snapshot: dict
    observed_ledger: dict
    current_ledger: dict
    gate: TrustedGate
    lf03b_sha256: str
    # (CI observation digest, run ID, sorted ((check name, check ID), ...)).
    reviewed_ci: tuple | None = None
    current_ci: tuple | None = None
    # Independently authenticated, locally normalized v3.1 decision observation.
    legacy_action: dict | None = None
    legacy_action_sha256: str | None = None
    legacy_controller_id: int | None = None


def _ci_identity(pin, collection):
    ci = collection["ci"]
    if (ci is None or type(pin) is not tuple or len(pin) != 3):
        return None
    digest, run_id, checks = pin
    expected = sorted(check["name"] for check in ci["checks"])
    if (not _integer(run_id, 1) or type(checks) is not tuple
            or len(checks) != len(expected) or not checks
            or digest != observation_sha256(ci)):
        return None
    ids = []
    for row, name in zip(checks, expected):
        if type(row) is not tuple or len(row) != 2 or row[0] != name or not _integer(row[1], 1):
            return None
        ids.append(row[1])
    if len(set(ids)) != len(ids) or len(set(expected)) != len(expected):
        return None
    return {"run_id": run_id, "checks": [{"name": name, "id": check_id}
                                        for name, check_id in checks]}


def _legacy_observation(host, cycle):
    row = host.legacy_action
    collection = cycle["review_collection"]
    if not _version_one(row, "source", "controller_id", "target_sha256", "lf03b_sha256",
                        "provenance", "observed_at", "action"):
        return None
    if (row["source"] != "v3.1_controller_action"
            or not _integer(row["controller_id"], 1)
            or row["controller_id"] != host.legacy_controller_id
            or row["action"] not in ("STOP", "WAIT", "REVISE", "HUMAN_MERGE_GATE")
            or row["target_sha256"] != observation_sha256(collection["target"])
            or row["lf03b_sha256"] != host.lf03b_sha256
            or row["provenance"] != collection["provenance"]):
        return None
    try:
        age = (_timestamp(collection["as_of"]) - _timestamp(row["observed_at"])).total_seconds()
    except ValueError:
        return None
    digest = observation_sha256(row)
    if not 0 <= age <= collection["max_age_seconds"] or digest != host.legacy_action_sha256:
        return None
    return {"action": row["action"], "sha256": digest, "age_seconds": int(age)}


def _local_state(host, target, report):
    gate = host.gate
    state = gate.supervisor
    ledger = host.current_ledger
    if (type(state) is TrustedSupervisorState
            and state.target_sha256 == observation_sha256(target)
            and _ledger(ledger) and state.ledger_sha256 == observation_sha256(ledger)
            and (ledger["issue"], ledger["pr"], ledger["head_sha"]) ==
            (target["issue"], target["pr"], target["head_sha"])):
        report["ledger"] = {"version": ledger["version"], "revisions": ledger["revisions"],
                            "sha256": state.ledger_sha256}
    roadmap = approved_document(host.binding)
    if roadmap is None or host.binding.pins != gate.owner_roadmap_pins:
        return
    report["owner_roadmap"] = {"plan_sha256": host.binding.pins.plan_sha256,
                               "roadmap_sha256": host.binding.pins.roadmap_sha256}
    if type(state) is not TrustedSupervisorState or (
        state.target_sha256 != observation_sha256(target)
        or state.snapshot_sha256 != observation_sha256(host.snapshot)
    ):
        return
    decision = plan(host.binding, host.snapshot)
    report["planner"] = {key: decision[key] for key in ("action", "reason")}
    if decision["action"] == "BLOCKED":
        return
    observed = {row["issue"]: row for row in host.snapshot["issues"]}
    approval = next((row for row in roadmap["issues"] if row["issue"] == target["issue"]), None)
    if approval is not None:
        report["attempts"] = observed[target["issue"]]["attempts"]
        report["limits"] = {key: approval[key] for key in ("max_attempts", "max_revisions")}
        report["dependencies"] = [{"issue": issue, "state": observed[issue]["state"]}
                                  for issue in sorted(approval["depends_on"])]


_DRIFT = {
    "head_sha_drift": "head_changed", "base_sha_drift": "base_changed",
    "branch_protection_drift": "branch_rules_changed", "diff_scope_drift": "diff_scope_changed",
    "review_drift": "review_changed", "ci_drift": "ci_changed",
    "ledger_drift": "ledger_changed", "recheck_pin_mismatch": "refetch_pin_changed",
    "ci_identity_drift": "ci_identity_changed", "lf03b_pin_mismatch": "lf03b_pin_changed",
    "reviewed_collection_mismatch": "reviewed_collection_changed",
}


def _evaluate_handoff(host, cycle, report, *, revision_only):
    if type(host) is not ShadowHandoff:
        return "handoff_unattested"
    collection, target = cycle["review_collection"], cycle["review_collection"]["target"]
    digest = observation_sha256([cycle["expected"], cycle["exports"]])
    if host.lf03b_sha256 != digest:
        return "lf03b_pin_mismatch"
    report["lf03b_authority"] = "CALLER_ATTESTED"
    action = _legacy_observation(host, cycle)
    report["legacy_observation"] = action
    report["legacy_action"] = action["action"] if action else None
    if (type(host.gate) is not TrustedGate or type(host.gate.recheck) is not TrustedRecheck):
        return "gate_unattested"
    if type(host.reviewed) is not dict or host.reviewed.get("collection") != collection:
        return "reviewed_collection_mismatch"
    pins = host.gate.recheck
    review = inspect_collection(collection, trusted=pins.reviewed_collection)
    report["review_evidence"] = review
    if review["collection_authority"] == "CALLER_ATTESTED":
        report["independent_review_sha256"] = review["observation_sha256"]["review"]
        report["verified_base_sha"] = target["base_sha"]
        report["reviewed_ci"] = _ci_identity(host.reviewed_ci, collection)
    _local_state(host, target, report)
    final = preview_gate(host.reviewed, host.current, host.binding, host.snapshot,
                         host.observed_ledger, host.current_ledger, trusted=host.gate)
    report["final_gate"] = final
    current = final["current"]
    if current and current["sha256"] == pins.current_sha256:
        final_collection = host.current["collection"]
        inspected = inspect_collection(final_collection, trusted=pins.current_collection)
        report["final_review_evidence"] = inspected
        if inspected["collection_authority"] == "CALLER_ATTESTED":
            report["current_ci"] = _ci_identity(host.current_ci, final_collection)
    report["role_permissions"] = {
        "reviewer_read_only": True if host.gate.reviewer_permission_confirmed is True else None,
        "publisher_write": True if pins.publisher_permission_confirmed is True else None,
        "confidence": "CALLER_ASSERTED",
    }
    if final["compare_sha256"] is None:
        return final["reason"]
    if revision_only and final["action"] != "REVISE":
        return "legacy_approval_unavailable"
    if report["reviewed_ci"] is None or report["current_ci"] is None:
        return "ci_identity_unattested"
    if report["reviewed_ci"] != report["current_ci"]:
        return "ci_identity_drift"
    report["v4_advisory_action"] = final["action"]
    return final["reason"]


def _compare_cycle(cycle, host):
    if not _version_one(cycle, "expected", "exports", "review_collection"):
        raise ValueError("invalid shadow cycle")
    pins, collection = cycle["expected"], cycle["review_collection"]
    review = inspect_collection(collection)
    legacy = verify_cycle(pins, cycle["exports"], as_of=collection["as_of"],
                          max_age=collection["max_age_seconds"])
    target = collection["target"]
    drift = [f"{key}_mismatch" for key in ("repository", "issue", "pr", "branch", "head_sha")
             if pins[key] != target[key]]
    if pins["provenance"] != collection["provenance"]:
        drift.append("provenance_mismatch")

    observed_review = collection["review"]
    report = {
        "input_sha256": observation_sha256(cycle),
        "target": dict(target),
        "legacy_head_evidence": legacy,
        "review_evidence": review,
        "reported_review": None if observed_review is None else {
            key: observed_review[key] for key in ("id", "reviewer", "decision", "submitted_at")
        },
        "cross_source_drift": sorted(drift),
        "lf03b_authority": "UNATTESTED",
        "legacy_action": None,
        "v4_advisory_action": "STOP",
        "comparison": "INCONCLUSIVE",
    }
    audit_fields = (
        "verified_base_sha", "independent_review_sha256", "reviewed_ci", "current_ci",
        "legacy_observation", "role_permissions", "owner_roadmap", "ledger", "attempts",
        "limits", "dependencies", "planner", "final_gate", "final_review_evidence",
    )
    report.update(dict.fromkeys(audit_fields))
    approval_only = (legacy["verdict"], legacy["reasons"]) == ("UNKNOWN", ["approval_unavailable"])
    if drift:
        reason = "cross_source_evidence_mismatch"
    elif legacy["verdict"] != "PASS" and (
        not approval_only or type(host) is not ShadowHandoff
    ):
        reason = "legacy_head_evidence_" + legacy["verdict"].lower()
    elif type(host) is not ShadowHandoff:
        reason = review["reasons"][0]
    else:
        reason = _evaluate_handoff(host, cycle, report, revision_only=approval_only)
    report["v4_reason"] = reason
    if reason in _DRIFT:
        report["cross_source_drift"].append(_DRIFT[reason])
    if report["v4_advisory_action"] != "STOP" and report["legacy_action"] is not None:
        if report["legacy_action"] == report["v4_advisory_action"]:
            report["comparison"] = "MATCH"
        else:
            report["comparison"] = "ACTION_DRIFT"
            report["cross_source_drift"].append("controller_action_mismatch")
    gaps = {key for key in audit_fields if report[key] is None}
    gaps.update("lf03b_" + reason for reason in legacy["reasons"])
    gaps.update(report["review_evidence"]["unknown_fields"])
    if report["legacy_observation"] is None:
        gaps.add("legacy_action_unattested")
    if report["lf03b_authority"] == "UNATTESTED":
        gaps.add("lf03b_source_authentication")
    if report["role_permissions"] and None in report["role_permissions"].values():
        gaps.add("role_permissions")
    if report["ledger"] and report["ledger"]["revisions"] is None:
        gaps.add("revision_count")
    report["data_gaps"] = sorted(gaps)
    return report


def compare_cycles(cycles, *, handoffs=None):
    """Report one to three samples. Handoffs are supplied outside the input JSON."""
    if type(cycles) is not list or not 1 <= len(cycles) <= 3:
        raise ValueError("invalid cycle count")
    if handoffs is None:
        handoffs = (None,) * len(cycles)
    if type(handoffs) is not tuple or len(handoffs) != len(cycles):
        raise ValueError("invalid handoff count")
    reports = [_compare_cycle(cycle, host) for cycle, host in zip(cycles, handoffs)]
    scopes, reviews, conflicts = set(), set(), set()
    for report in reports:
        scope = (report["legacy_head_evidence"]["scope_sha256"], report["target"]["base_sha"])
        if scope in scopes:
            conflicts.add("duplicate_cycle")
        scopes.add(scope)
        review = report["reported_review"]
        if review is not None:
            target = report["target"]
            key = (target["repository"], target["pr"], review["id"])
            if key in reviews:
                conflicts.add("repeated_review_id")
            reviews.add(key)
    if conflicts:
        for report in reports:
            report.update(v4_advisory_action="STOP", v4_reason="series_conflict",
                          comparison="INCONCLUSIVE")
    blocked = conflicts or any(
        report["cross_source_drift"] or report["legacy_head_evidence"]["verdict"] == "FAIL"
        or report["review_evidence"]["status"] == "BLOCKED"
        or (report["v4_advisory_action"] == "STOP" and report["final_gate"] is not None
            and report["v4_reason"] not in ("ci_identity_unattested", "legacy_approval_unavailable"))
        for report in reports
    )
    status = "BLOCKED" if blocked else (
        "COMPARED" if all(report["comparison"] == "MATCH" for report in reports) else "UNKNOWN"
    )
    return {
        "schema_version": 2,
        "status": status,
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
