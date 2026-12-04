"""Compare two attested PR observations at the offline human merge boundary."""

from dataclasses import dataclass
import re

from automation.local_control.telemetry import _timestamp

from .planner import _version_one
from .review_evidence import TrustedCollection, inspect_collection, observation_sha256


# Freshness bound for the final source read views, independent of input settings.
_MAX_FINAL_AGE_SECONDS = 30


@dataclass(frozen=True)
class TrustedRecheck:
    """Host assertions after independently authenticating both complete views."""

    reviewed_sha256: str
    current_sha256: str
    reviewed_collection: TrustedCollection
    current_collection: TrustedCollection
    checked_at: str
    publisher_permission_confirmed: bool


def _inspect(view, trusted):
    if not _version_one(view, "source", "pr_state", "protection_sha256", "collection"):
        raise ValueError("invalid recheck envelope")
    protection = view["protection_sha256"]
    if (view["pr_state"] not in ("open", "draft", "closed", "merged", None)
            or (protection is not None and
                (type(protection) is not str or re.fullmatch(r"[a-f0-9]{64}", protection) is None))):
        raise ValueError("invalid recheck observation")
    return inspect_collection(view["collection"], trusted=trusted)


def _source_drift(reviewed, current):
    for field in ("repository", "issue", "pr", "branch", "head_sha", "base_sha"):
        if reviewed["target"][field] != current["target"][field]:
            return f"{field}_drift"

    old_pr, new_pr = reviewed["pr"], current["pr"]
    if old_pr["author"] != new_pr["author"] or old_pr["pair_since"] != new_pr["pair_since"]:
        return "pr_identity_drift"
    if (old_pr["protected"] != new_pr["protected"]
            or set(old_pr["required_checks"]) != set(new_pr["required_checks"])):
        return "branch_protection_drift"
    if sorted(old_pr["changed_files"], key=lambda row: row["path"]) != sorted(
        new_pr["changed_files"], key=lambda row: row["path"]
    ):
        return "diff_scope_drift"
    old_review, new_review = reviewed["review"], current["review"]
    if any(old_review[key] != new_review[key]
           for key in ("id", "reviewer", "decision", "submitted_at")):
        return "review_drift"
    old_ci, new_ci = reviewed["ci"], current["ci"]
    if old_ci["completed_at"] != new_ci["completed_at"] or sorted(
        old_ci["checks"], key=lambda row: row["name"]
    ) != sorted(new_ci["checks"], key=lambda row: row["name"]):
        return "ci_drift"
    return None


def recheck(reviewed, current, *, trusted=None):
    """Return a redacted advisory decision, conditional on trusted host assertions."""
    attested = type(trusted) is TrustedRecheck
    report = {"schema_version": 1, "decision": "DENY", "authorization": "NONE",
              "host_validation": "not_run", "execution_recheck_required": True,
              "reviewed": None, "current": None, "comparison": None}

    def result(reason, decision="DENY"):
        return dict(report, decision=decision, reason=reason)

    try:
        baseline = _inspect(reviewed, trusted.reviewed_collection if attested else None)
        final = _inspect(current, trusted.current_collection if attested else None)
        checked_at = _timestamp(trusted.checked_at) if attested else None
    except (ValueError, RecursionError):
        return result("invalid_recheck_input")
    for label, view, inspected in (("reviewed", reviewed, baseline), ("current", current, final)):
        report[label] = {key: inspected[key]
                         for key in ("head_sha", "base_sha", "as_of", "provenance")}
        report[label]["sha256"] = observation_sha256(view)
    report["comparison"] = {
        key: baseline[key] == final[key]
        for key in ("target_sha256", "head_sha", "base_sha", "provenance")
    }
    for field in ("pr_state", "protection_sha256"):
        old_value, new_value = reviewed[field], current[field]
        report["comparison"][field] = (
            None if old_value is None or new_value is None else old_value == new_value
        )
    if not attested:
        return result("recheck_unattested")
    if (trusted.reviewed_sha256 != report["reviewed"]["sha256"]
            or trusted.current_sha256 != report["current"]["sha256"]):
        return result("recheck_pin_mismatch")
    if reviewed["source"] != "reviewer_readback" or current["source"] != "publisher_refetch":
        return result("recheck_source_mismatch")

    for label, inspected in (("reviewed", baseline), ("current", final)):
        if inspected["status"] != "PASS":
            return result(f"{label}_{inspected['reasons'][0]}")
    if trusted.publisher_permission_confirmed is not True:
        return result("publisher_permission_unconfirmed")

    old, new = reviewed["collection"], current["collection"]
    old_roles, new_roles = trusted.reviewed_collection, trusted.current_collection
    if ((old_roles.developer, old_roles.reviewer, old_roles.publisher)
            != (new_roles.developer, new_roles.reviewer, new_roles.publisher)
            or old_roles.developer != old["pr"]["author"]
            or new_roles.publisher == new["pr"]["author"]):
        return result("actor_identity_conflict")
    if old["provenance"] != new["provenance"]:
        return result("provenance_mismatch")
    if reviewed["pr_state"] != "open" or current["pr_state"] != "open":
        return result("pr_not_open")
    if reviewed["protection_sha256"] is None or current["protection_sha256"] is None:
        return result("branch_protection_unknown")
    if reviewed["protection_sha256"] != current["protection_sha256"]:
        return result("branch_protection_drift")

    baseline_cutoff, final_cutoff = _timestamp(old["as_of"]), _timestamp(new["as_of"])
    if any(not baseline_cutoff < _timestamp(new[role]["observed_at"]) <= final_cutoff <= checked_at
           for role in ("pr", "review", "ci")):
        return result("final_read_order")
    if any((checked_at - _timestamp(new[role]["observed_at"])).total_seconds()
           > _MAX_FINAL_AGE_SECONDS for role in ("pr", "review", "ci")):
        return result("final_read_stale")

    drift = _source_drift(old, new)
    if drift is not None:
        return result(drift)
    if baseline["review_recommendation"] == "REQUEST_CHANGES":
        return result("changes_requested")
    return result("human_merge_required", decision="HUMAN_REQUIRED")
