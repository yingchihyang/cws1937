"""Authored synthetic issue metadata for software verification of issue #38."""

from copy import deepcopy
from hashlib import sha256
import json

import pytest

from automation.controller_v4.planner import plan as trusted_plan
from automation.controller_v4.roadmap import BoundRoadmap, RoadmapPins


def bind(roadmap):
    plan_bytes = b"Synthetic roadmap fixture\n"
    plan_hash = sha256(plan_bytes).hexdigest()
    data = json.dumps(roadmap | {"plan_sha256": plan_hash}).encode("utf-8")
    return BoundRoadmap(plan_bytes, data, RoadmapPins(plan_hash, sha256(data).hexdigest()))


def plan(roadmap, snapshot):
    return trusted_plan(bind(roadmap), snapshot)


@pytest.fixture
def inputs():
    roadmap = {"schema_version": 1, "approved_milestones": ["fixture"], "issues": []}
    snapshot = {"schema_version": 1, "fresh": True, "active_prs": [], "issues": []}
    for issue, priority, prerequisites in [(9001, 1, []), (9002, 8, [9001]), (9003, 1, [])]:
        body = f"Synthetic planner test issue {issue}\n"
        roadmap["issues"].append({
            "issue": issue, "milestone": "fixture",
            "body_sha256": sha256(body.encode("utf-8")).hexdigest(),
            "priority": priority, "depends_on": prerequisites, "max_attempts": 2, "max_revisions": 1,
        })
        snapshot["issues"].append({
            "issue": issue, "milestone": "fixture", "body": body,
            "state": "ready", "attempts": 0,
        })
    return roadmap, snapshot


def test_stable_priority_and_no_input_mutation(inputs):
    roadmap, snapshot = inputs
    original = deepcopy(inputs)
    expected = {
        "schema_version": 1, "action": "PROPOSE", "reason": "ready",
        "issue": 9001, "body_sha256": roadmap["issues"][0]["body_sha256"],
    }
    assert plan(*inputs) == plan(*inputs) == expected
    assert inputs == original
    roadmap["issues"].reverse()
    snapshot["issues"].reverse()
    assert plan(*inputs) == expected
    snapshot["issues"][-1]["state"] = "complete"
    assert plan(*inputs)["issue"] == 9002


@pytest.mark.parametrize(("field", "value", "action", "reason"), [
    ("fresh", False, "BLOCKED", "stale_snapshot"),
    ("fresh", 1, "BLOCKED", "invalid_snapshot"),
    ("active_prs", [123], "WAIT", "active_pr"),
    ("active_prs", [123, 123], "BLOCKED", "invalid_snapshot"),
    ("schema_version", 2, "BLOCKED", "invalid_snapshot"),
    ("issues", [], "BLOCKED", "missing_issue"),
])
def test_snapshot_guards(inputs, field, value, action, reason):
    inputs[1][field] = value
    result = plan(*inputs)
    assert (result["action"], result["reason"]) == (action, reason)


@pytest.mark.parametrize(("field", "value", "action", "reason"), [
    ("body", "Edited synthetic issue", "BLOCKED", "changed_issue_body"),
    ("body", "\ud800", "BLOCKED", "invalid_snapshot"),
    ("body", "x" * 65_537, "BLOCKED", "invalid_snapshot"),
    ("milestone", "unapproved", "BLOCKED", "changed_milestone"),
    ("state", "active", "WAIT", "active_issue"),
    ("state", "complete", "BLOCKED", "inconsistent_completion"),
    ("issue", 9001, "BLOCKED", "invalid_snapshot"),
    ("issue", 9999, "BLOCKED", "unapproved_issue"),
    ("attempts", True, "BLOCKED", "invalid_snapshot"),
])
def test_observation_guards(inputs, field, value, action, reason):
    inputs[1]["issues"][1][field] = value
    result = plan(*inputs)
    assert (result["action"], result["reason"]) == (action, reason)
    assert "Edited synthetic issue" not in repr(result)


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("depends_on", [9002], "dependency_cycle"),
    ("depends_on", [9001, 9001], "invalid_roadmap"),
    ("depends_on", [9999], "unknown_prerequisite"),
    ("issue", 9001, "invalid_roadmap"),
    ("milestone", "unapproved", "unknown_milestone"),
    ("max_attempts", 0, "invalid_roadmap"),
    ("body_sha256", "invalid", "invalid_roadmap"),
])
def test_approval_guards(inputs, field, value, reason):
    inputs[0]["issues"][1][field] = value
    result = plan(*inputs)
    assert (result["action"], result["reason"]) == ("BLOCKED", reason)


def test_cycle_in_unneeded_branch_blocks_otherwise_ready_issue(inputs):
    inputs[0]["issues"][0]["depends_on"] = [9002]
    assert plan(*inputs)["reason"] == "dependency_cycle"


@pytest.mark.parametrize(("attempts", "reason"), [
    (None, "unknown_attempt_budget"),
    (2, "attempt_budget_exhausted"),
    (1, "ready"),
])
def test_budget_for_last_candidate(inputs, attempts, reason):
    issues = inputs[1]["issues"]
    issues[0]["state"] = issues[1]["state"] = "complete"
    issues[2]["attempts"] = attempts
    result = plan(*inputs)
    assert result["reason"] == reason
    assert result["issue"] == 9003


def test_pending_dependency_and_idle(inputs):
    issues = inputs[1]["issues"]
    issues[0]["state"] = issues[2]["state"] = "blocked"
    assert plan(*inputs)["reason"] == "dependency_pending"
    for issue in issues:
        issue["state"] = "complete"
    assert plan(*inputs)["action"] == "IDLE"
    assert plan(*inputs)["reason"] == "no_work"


def test_rejects_unsupported_and_oversized_roadmaps(inputs):
    roadmap, snapshot = inputs
    assert plan(dict(roadmap, schema_version=True), snapshot)["reason"] == "invalid_roadmap"
    assert plan(dict(roadmap, issues=roadmap["issues"] * 43), snapshot)["reason"] == "invalid_roadmap"
