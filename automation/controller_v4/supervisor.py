"""Derive a supervisor preview and model a ledger compare-before-claim."""

from hashlib import sha256

from .planner import (
    _approval, _decision, _has_fields, _index, _integer, _observation, _plan, _rows, _version_one,
)
from .policy import _review, _sha, review_reason
from .roadmap import approved_document


def _optional(value, validator):
    return value is None or validator(value)


def _ledger(row):
    return (
        _version_one(row, "version", "issue", "pr", "head_sha", "author", "revisions",
                     "last_success", "reviews")
        and _integer(row["version"])
        and all(_optional(row[key], lambda value: _integer(value, 1))
                for key in ("issue", "pr", "author"))
        and _optional(row["head_sha"], _sha)
        and _optional(row["revisions"], _integer)
        and _rows(row["reviews"]) and all(_review(review) for review in row["reviews"])
        and (row["last_success"] is None or (
            _has_fields(row["last_success"], "head_sha", "ci_run")
            and _sha(row["last_success"]["head_sha"])
            and _integer(row["last_success"]["ci_run"], 1)
        ))
        and (row["pr"] is not None or (
            row["head_sha"] is None and row["author"] is None and not row["reviews"]
        ))
        and (row["issue"] is not None or (row["pr"] is None and row["revisions"] is None))
    )


def _next(roadmap, snapshot, observed, current):
    if roadmap is None:
        return _decision("BLOCKED", "roadmap_unattested")
    decision = _plan(roadmap, snapshot)
    if decision["action"] in ("BLOCKED", "IDLE"):
        return decision
    if not _ledger(observed) or not _ledger(current):
        return _decision("BLOCKED", "ledger_unverified")
    if observed != current:
        return _decision("BLOCKED", "ledger_drift")
    issue, pr = current["issue"], current["pr"]
    active_issues = [row for row in snapshot["issues"] if row["state"] == "active"]
    if ([row["issue"] for row in active_issues] != ([] if issue is None else [issue])
            or snapshot["active_prs"] != ([] if pr is None else [pr])):
        return _decision("BLOCKED", "active_work_mismatch")
    if pr is None:
        return decision
    head = current["head_sha"]
    if head is None or current["author"] is None:
        return _decision("BLOCKED", "revision_identity_unknown", issue)
    reason = review_reason(current["reviews"], current["author"], head, "CHANGES_REQUESTED")
    if reason in ("review_missing", "review_verdict"):
        return decision
    if reason is not None:
        return _decision("BLOCKED", reason, issue)
    approval = next(row for row in roadmap["issues"] if row["issue"] == issue)
    completed = {row["issue"] for row in snapshot["issues"] if row["state"] == "complete"}
    if not set(approval["depends_on"]) <= completed:
        return _decision("BLOCKED", "dependency_pending", issue)
    attempts = active_issues[0]["attempts"]
    if attempts is None or current["revisions"] is None:
        return _decision("BLOCKED", "revision_budget_unknown", issue)
    if attempts >= approval["max_attempts"] or current["revisions"] >= approval["max_revisions"]:
        return _decision("BLOCKED", "revision_budget_exhausted", issue)
    body = active_issues[0]["body"]
    return _decision("REVISE", "changes_requested", issue, sha256(body.encode("utf-8")).hexdigest())


def _budget_row(document, target, validator):
    rows = _index(document.get("issues"), validator) if type(document) is dict else None
    return rows.get(target, {}) if rows else {}


def preview(binding, snapshot, observed, current):
    """Report supplied observations and return advisory action with claim preconditions."""
    roadmap = approved_document(binding)
    decision = _next(roadmap, snapshot, observed, current)
    ledger = current if _ledger(current) else {}
    issue = ledger.get("issue")
    target = issue if issue is not None else decision["issue"]
    approval = _budget_row(roadmap, target, _approval)
    observation = _budget_row(snapshot, target, _observation)
    head = ledger.get("head_sha")
    verdicts = sorted({row["verdict"] for row in ledger.get("reviews", [])
                       if row["head_sha"] == head})
    return {
        "schema_version": 1,
        "decision": decision,
        "active_issue": issue,
        "active_pr": ledger.get("pr"),
        "head_sha": head,
        "ledger_version": ledger.get("version"),
        "last_success": dict(ledger["last_success"]) if ledger.get("last_success") else None,
        "reported_head_review_verdicts": verdicts or None,
        "revision_count": ledger.get("revisions"),
        "blockage_reason": decision["reason"] if decision["action"] in ("BLOCKED", "WAIT") else None,
        "budgets": {"attempts_used": observation.get("attempts"),
                    "max_attempts": approval.get("max_attempts"),
                    "max_revisions": approval.get("max_revisions")},
    }
