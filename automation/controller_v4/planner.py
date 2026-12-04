"""Pure, offline new-issue selection for Controller v4."""

from collections import deque
from hashlib import sha256
import re

from .roadmap import approved_document


_MAX_ROWS = 128
_MAX_BODY_CHARS = 65_536


def _version_one(document, *fields):
    return (
        _has_fields(document, "schema_version", *fields)
        and type(document["schema_version"]) is int
        and document["schema_version"] == 1
    )


def _has_fields(record, *fields):
    return type(record) is dict and record.keys() == set(fields)


def _rows(value):
    return type(value) is list and len(value) <= _MAX_ROWS


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= 2**31 - 1


def _unique(values, valid):
    return _rows(values) and all(valid(value) for value in values) and len(
        set(values)
    ) == len(values)


def _milestone(value):
    return type(value) is str and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value)


def _digest(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value)


def _approval(row):
    return (
        _has_fields(row, "issue", "milestone", "body_sha256", "depends_on",
                    "priority", "max_attempts", "max_revisions")
        and _integer(row["issue"], 1)
        and _milestone(row["milestone"])
        and _digest(row["body_sha256"])
        and _unique(row["depends_on"], lambda issue: _integer(issue, 1))
        and _integer(row["priority"])
        and _integer(row["max_attempts"], 1)
        and _integer(row["max_revisions"])
    )


def _observation(row):
    return (
        _has_fields(row, "issue", "milestone", "body", "state", "attempts")
        and _integer(row["issue"], 1)
        and _milestone(row["milestone"])
        and type(row["body"]) is str
        and len(row["body"]) <= _MAX_BODY_CHARS
        and row["state"] in ("ready", "active", "complete", "blocked")
        and (row["attempts"] is None or _integer(row["attempts"]))
    )


def _index(rows, valid):
    if not _rows(rows) or not all(valid(row) for row in rows):
        return None
    indexed = {row["issue"]: row for row in rows}
    return indexed if len(indexed) == len(rows) else None


def _acyclic(approvals):
    remaining = {issue: len(row["depends_on"]) for issue, row in approvals.items()}
    dependents = {issue: [] for issue in approvals}
    for issue, row in approvals.items():
        for prerequisite in row["depends_on"]:
            dependents[prerequisite].append(issue)
    ready = deque(issue for issue, count in remaining.items() if count == 0)
    visited = 0
    while ready:
        visited += 1
        for dependent in dependents[ready.popleft()]:
            remaining[dependent] -= 1
            if remaining[dependent] == 0:
                ready.append(dependent)
    return visited == len(approvals)


def _decision(action, reason, issue=None, body_sha256=None):
    return {
        "schema_version": 1,
        "action": action,
        "reason": reason,
        "issue": issue,
        "body_sha256": body_sha256,
    }


def plan(binding, snapshot):
    """Propose at most one issue from trusted approval and observation inputs.

    This decision has no side effects and does not reserve or claim work.
    """
    roadmap = approved_document(binding)
    if roadmap is None:
        return _decision("BLOCKED", "roadmap_unattested")
    return _plan(roadmap, snapshot)


def _plan(roadmap, snapshot):
    if not _version_one(roadmap, "approved_milestones", "issues"):
        return _decision("BLOCKED", "invalid_roadmap")
    approvals = _index(roadmap["issues"], _approval)
    milestones = roadmap["approved_milestones"]
    if approvals is None or not _unique(milestones, _milestone):
        return _decision("BLOCKED", "invalid_roadmap")
    for issue, row in sorted(approvals.items()):
        if row["milestone"] not in milestones:
            return _decision("BLOCKED", "unknown_milestone", issue)
        if any(dependency not in approvals for dependency in row["depends_on"]):
            return _decision("BLOCKED", "unknown_prerequisite", issue)
    if not _acyclic(approvals):
        return _decision("BLOCKED", "dependency_cycle")

    if not _version_one(snapshot, "fresh", "active_prs", "issues"):
        return _decision("BLOCKED", "invalid_snapshot")
    observed = _index(snapshot["issues"], _observation)
    if (
        observed is None
        or type(snapshot["fresh"]) is not bool
        or not _unique(snapshot["active_prs"], lambda pr: _integer(pr, 1))
    ):
        return _decision("BLOCKED", "invalid_snapshot")
    if not snapshot["fresh"]:
        return _decision("BLOCKED", "stale_snapshot")
    unexpected = observed.keys() - approvals.keys()
    if unexpected:
        return _decision("BLOCKED", "unapproved_issue", min(unexpected))
    missing = approvals.keys() - observed.keys()
    if missing:
        return _decision("BLOCKED", "missing_issue", min(missing))

    for issue, approval in sorted(approvals.items()):
        if observed[issue]["milestone"] != approval["milestone"]:
            return _decision("BLOCKED", "changed_milestone", issue)
        try:
            body_hash = sha256(observed[issue]["body"].encode("utf-8")).hexdigest()
        except UnicodeEncodeError:
            return _decision("BLOCKED", "invalid_snapshot", issue)
        if body_hash != approval["body_sha256"]:
            return _decision("BLOCKED", "changed_issue_body", issue, body_hash)
        if observed[issue]["state"] == "complete" and any(
            observed[dependency]["state"] != "complete"
            for dependency in approval["depends_on"]
        ):
            return _decision("BLOCKED", "inconsistent_completion", issue)

    if snapshot["active_prs"]:
        return _decision("WAIT", "active_pr")
    for issue, row in sorted(observed.items()):
        if row["state"] == "active":
            return _decision("WAIT", "active_issue", issue)

    first_blockage = None
    for issue in sorted(approvals, key=lambda issue: (-approvals[issue]["priority"], issue)):
        approval = approvals[issue]
        observation = observed[issue]
        if observation["state"] == "complete":
            continue
        if observation["state"] == "blocked":
            reason = "issue_blocked"
        elif any(observed[dep]["state"] != "complete" for dep in approval["depends_on"]):
            reason = "dependency_pending"
        elif observation["attempts"] is None:
            reason = "unknown_attempt_budget"
        elif observation["attempts"] >= approval["max_attempts"]:
            reason = "attempt_budget_exhausted"
        else:
            return _decision("PROPOSE", "ready", issue, approval["body_sha256"])
        if first_blockage is None:
            first_blockage = _decision("BLOCKED", reason, issue)
    return first_blockage or _decision("IDLE", "no_work")
