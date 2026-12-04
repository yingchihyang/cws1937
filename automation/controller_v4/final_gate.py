"""Reconcile a final refetch with the Controller ledger, entirely offline."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path

from automation.local_control.telemetry import _read_snapshot

from .final_recheck import TrustedRecheck, recheck
from .planner import _integer, _version_one
from .policy import _path, classify_path
from .review_evidence import (
    TrustedSupervisorState, _write_private_report, observation_sha256, preview_review,
)
from .roadmap import BoundRoadmap, RoadmapPins, approved_document
from .supervisor import _ledger


@dataclass(frozen=True)
class OwnerAllowlist:
    """Independent owner approval of the content at one exact head/base and path set."""

    target_sha256: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class TrustedGate:
    """Host assertions supplied outside the proposal and checked at evaluation time."""

    recheck: TrustedRecheck
    publisher_identity: int
    reviewer_permission_confirmed: bool
    reviewed_ledger_sha256: str
    supervisor: TrustedSupervisorState
    owner_roadmap_pins: RoadmapPins
    allowlist: OwnerAllowlist | None = None


def _allowlisted(allowlist, target_digest, changes):
    paths = {path for change in changes for path in (change["path"], change["previous_path"])
             if path is not None}
    return (
        type(allowlist) is OwnerAllowlist
        and allowlist.target_sha256 == target_digest
        and type(allowlist.paths) is tuple
        and 0 < len(allowlist.paths) <= 128
        and all(_path(path) and classify_path(path) == "eligible" for path in allowlist.paths)
        and len(allowlist.paths) == len(paths)
        and set(allowlist.paths) == paths
    )


def preview_gate(reviewed, current, binding, snapshot, observed_ledger, current_ledger,
                 *, trusted=None):
    """Return a pinned advisory next action with no authorization or state changes."""
    host = trusted if type(trusted) is TrustedGate else None
    final = recheck(reviewed, current, trusted=host.recheck if host else None)
    report = dict(final, decision="DENY", action="STOP", ledger_version=None,
                  compare_sha256=None, revision_key=None,
                  unmeasured_fields=["host_permissions", "host_side_effects",
                                     "observation_latency", "execution_cas"])

    def stop(reason):
        return dict(report, reason=reason, blockers=[reason])

    revise = final["reason"] == "changes_requested"
    if final["decision"] != "HUMAN_REQUIRED" and not revise:
        return stop(final["reason"])
    if (not _integer(host.publisher_identity, 1)
            or host.publisher_identity != host.recheck.current_collection.publisher):
        return stop("publisher_identity_unconfirmed")
    if host.reviewer_permission_confirmed is not True:
        return stop("reviewer_permission_unconfirmed")
    if (type(binding) is not BoundRoadmap or type(host.owner_roadmap_pins) is not RoadmapPins
            or binding.pins != host.owner_roadmap_pins):
        return stop("owner_roadmap_unattested")
    if (not _ledger(observed_ledger)
            or host.reviewed_ledger_sha256 != observation_sha256(observed_ledger)):
        return stop("reviewed_ledger_unattested")

    collection = current["collection"]
    handoff = preview_review(collection, binding, snapshot, observed_ledger, current_ledger,
                             trusted=host.recheck.current_collection, state=host.supervisor)
    if handoff["status"] != "PASS":
        return stop(handoff["reasons"][0])

    # The supervisor already checks these for revision. Apply them to approval too.
    issue = handoff["issue"]
    roadmap = approved_document(binding)
    approval = next(row for row in roadmap["issues"] if row["issue"] == issue)
    active = next(row for row in snapshot["issues"] if row["issue"] == issue)
    completed = {row["issue"] for row in snapshot["issues"] if row["state"] == "complete"}
    if not set(approval["depends_on"]) <= completed:
        return stop("dependency_pending")
    revisions = current_ledger["revisions"]
    attempts = active["attempts"]
    if revisions is None or attempts is None:
        return stop("revision_budget_unknown")
    if revisions >= approval["max_revisions"] or attempts >= approval["max_attempts"]:
        return stop("revision_budget_exhausted")

    target = handoff["target_sha256"]
    eligible = not revise and _allowlisted(host.allowlist, target, collection["pr"]["changed_files"])
    decision = "DENY" if revise else "HUMAN_REQUIRED"
    reason = final["reason"]
    if eligible:
        decision, reason = "ELIGIBLE_FOR_FUTURE_ALLOWLIST", "exact_scope_preapproved"
    supervisor = handoff["supervisor"]
    # Fingerprint the compare inputs for a future independent re-evaluation.
    compare = observation_sha256({
        "reviewed": final["reviewed"]["sha256"], "current": final["current"]["sha256"],
        "snapshot": host.supervisor.snapshot_sha256, "ledger": host.supervisor.ledger_sha256,
        "roadmap": host.owner_roadmap_pins.roadmap_sha256, "publisher": host.publisher_identity,
        "decision": decision, "action": supervisor["action"],
    })
    return dict(report, decision=decision, reason=reason, action=supervisor["action"],
                ledger_version=supervisor["ledger_version"], compare_sha256=compare,
                revision_key=handoff["revision_key"], blockers=["changes_requested"] if revise else [])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "final-gate: invalid arguments\n")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("fixture", type=Path, help="private version 1 input with two observations")
    parser.add_argument("--output", type=Path, help="atomically create a private report")
    args = parser.parse_args(argv)
    try:
        fixture = _read_snapshot(args.fixture, private=True)
        if not _version_one(fixture, "reviewed", "current"):
            raise ValueError
        report = preview_gate(fixture["reviewed"], fixture["current"], None, None, None, None)
        if report["reason"] == "invalid_recheck_input":
            raise ValueError
    except (OSError, ValueError, RecursionError):
        parser.exit(2, "final-gate: invalid or unreadable input\n")

    report["unknown_fields"] = [
        "current_pr_attestation", "ledger", "owner_approval", "publisher_permissions",
        "reviewer_identity",
    ]
    report["input_sha256"] = observation_sha256(fixture)
    data = json.dumps(report, sort_keys=True) + "\n"
    if args.output is None:
        print(data, end="")
    else:
        try:
            _write_private_report(args.output, data)
        except (OSError, ValueError):
            parser.exit(2, "final-gate: report output failed\n")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
