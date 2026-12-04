"""Synthetic verification of issue #38 trust, policy, ledger and CLI contracts."""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest

from automation.controller_v4.__main__ import main
from automation.controller_v4.planner import plan
from automation.controller_v4.policy import classify_path, evaluate
from automation.controller_v4.roadmap import RoadmapPins, load_committed_roadmap
from automation.controller_v4.supervisor import preview
from automation.controller_v4.synthetic import fixture_roadmap


HEAD = "a" * 40
OTHER = "b" * 40
DOC = "docs/example.md"


def review(verdict="APPROVED"):
    return {"id": 5, "reviewer": 8, "head_sha": HEAD, "verdict": verdict, "verified": True}


@pytest.fixture
def policy():
    request = {"schema_version": 1, "operation": "merge", "pr": 39, "head_sha": HEAD, "paths": [DOC]}
    evidence = {
        "schema_version": 1, "pr": 39, "head_sha": HEAD, "paths": [DOC], "author": 7,
        "fresh": True, "protected": True, "scope": "routine", "required_checks": ["lint"],
        "checks": [{"name": name, "head_sha": HEAD, "status": "success"}
                   for name in ("Python tests", "lint")],
        "reviews": [review()],
    }
    return request, evidence


@pytest.fixture
def active():
    snapshot = {"schema_version": 1, "fresh": True, "active_prs": [39], "issues": [{
        "issue": 9001, "milestone": "fixture", "body": "Synthetic CLI issue\n",
        "state": "active", "attempts": 1,
    }]}
    ledger = {
        "schema_version": 1, "version": 4, "issue": 9001, "pr": 39, "head_sha": HEAD,
        "author": 7, "revisions": 0, "last_success": {"head_sha": OTHER, "ci_run": 10},
        "reviews": [review("CHANGES_REQUESTED")],
    }
    return snapshot, ledger


@pytest.mark.parametrize(("path", "classification"), [
    (DOC, "eligible"), ("tests/unit/test_example.py", "eligible"),
    ("tests/conftest.py", "human"), ("docs/MAS.md", "human"),
    ("docs/ROADMAP.md", "human"), ("docs/provenance.md", "human"),
    ("docs/architecture.md", "human"), ("docs/military.md", "human"),
    ("docs/economy.md", "human"), ("src/engine.py", "human"),
    ("LICENSE", "human"), ("pyproject.toml", "human"), ("uv.lock", "human"),
    ("docs/CODEOWNERS", "human"), ("ci/run.py", "human"),
    (".github/workflows/tests.yml", "denied"), ("docs/.env.local", "denied"),
    ("automation/controller_v4/planner.py", "denied"), ("scripts/run.sh", "denied"),
    ("systemd/worker.service", "denied"), ("publisher.py", "denied"),
    ("dockerfile.dev", "denied"), ("docs/private.pem", "denied"),
    ("docs/../README.md", "denied"), ("docs//x.md", "denied"),
    ("docs\\x.md", "denied"), ("/docs/x.md", "denied"),
])
def test_paths(path, classification):
    assert classify_path(path) == classification


def test_policy_preapproval_review_and_drift(policy):
    request, evidence = policy
    original = deepcopy(policy)
    assert evaluate(*policy)["decision"] == "HUMAN_REQUIRED"
    assert evaluate(*policy, preapproved_paths=("docs/other.md",))["decision"] == "HUMAN_REQUIRED"
    assert evaluate(*policy, preapproved_paths=(DOC,))["decision"] == "ALLOW"
    assert policy == original
    assert evaluate(request, evidence | {"head_sha": OTHER})["reason"] == "head_drift"
    assert evaluate(request, evidence | {"paths": [DOC, "src/engine.py"]})["reason"] == "scope_drift"
    evidence["reviews"] = [review("CHANGES_REQUESTED")]
    assert evaluate(*policy, preapproved_paths=(DOC,))["reason"] == "review_verdict"
    assert evaluate(request | {"operation": "review"}, evidence,
                    preapproved_paths=(DOC,))["decision"] == "ALLOW"
    assert evaluate(request | {"operation": "publish"}, evidence)["reason"] == "invalid_request"


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("fresh", False, "stale_or_mismatched_evidence"),
    ("pr", 40, "stale_or_mismatched_evidence"),
    ("protected", False, "branch_protection_missing"),
    ("reviews", [], "review_missing"),
    ("reviews", [review(), review()], "duplicate_review"),
    ("reviews", [review(), review() | {"id": 6}], "duplicate_review"),
    ("reviews", [review() | {"reviewer": 7}], "review_not_independent"),
    ("reviews", [review() | {"verified": False}], "review_not_independent"),
    ("reviews", [review() | {"head_sha": OTHER}], "stale_review"),
    ("reviews", [review(), review("CHANGES_REQUESTED") | {"id": 6, "reviewer": 9}], "review_verdict"),
    ("reviews", {}, "invalid_reviews"),
    ("checks", [], "required_ci_unverified"),
    ("checks", [{"name": "Python tests", "head_sha": HEAD, "status": "failure"}],
     "required_ci_unverified"),
    ("required_checks", ["lint", "lint"], "invalid_evidence"),
])
def test_policy_default_deny(policy, field, value, reason):
    request, evidence = policy
    result = evaluate(request, evidence | {field: value}, preapproved_paths=(DOC,))
    assert (result["decision"], result["reason"]) == ("DENY", reason)


def test_policy_ci_scope_and_protected_paths(policy):
    request, evidence = policy
    for changes in ({"head_sha": OTHER}, {"status": "pending"}, {"status": "failure"}):
        checks = [evidence["checks"][0] | changes, evidence["checks"][1]]
        assert evaluate(request, evidence | {"checks": checks})["reason"] == "required_ci_unverified"
    for path, decision in (("src/model.py", "HUMAN_REQUIRED"), (".github/test", "DENY")):
        assert evaluate(request | {"paths": [path]}, evidence | {"paths": [path]},
                        preapproved_paths=(path,))["decision"] == decision
    for scope in ("unknown", "human"):
        assert evaluate(request, evidence | {"scope": scope},
                        preapproved_paths=(DOC,))["decision"] == "HUMAN_REQUIRED"


def test_roadmap_requires_independent_pins(tmp_path, active):
    snapshot, _ = active
    binding = fixture_roadmap()
    document = json.loads(binding.roadmap_bytes)
    assert plan(document, snapshot)["reason"] == "roadmap_unattested"
    for bad in (replace(binding, plan_bytes=b"changed"),
                replace(binding, roadmap_bytes=b"{}"),
                replace(binding, pins=None)):
        assert plan(bad, snapshot)["reason"] == "roadmap_unattested"
    # Even freshly pinned bytes must cross-reference the same plan.
    data = json.dumps(document | {"plan_sha256": "0" * 64}).encode()
    pins = replace(binding.pins, roadmap_sha256=sha256(data).hexdigest())
    assert plan(replace(binding, roadmap_bytes=data, pins=pins), snapshot)["reason"] == "roadmap_unattested"
    for directory, name, data in (
        ("docs", "ROADMAP.md", binding.plan_bytes),
        ("automation", "roadmap.json", binding.roadmap_bytes),
    ):
        (tmp_path / directory).mkdir()
        (tmp_path / directory / name).write_bytes(data)
    assert load_committed_roadmap(tmp_path) is None
    assert load_committed_roadmap(tmp_path, binding.pins) == binding
    (tmp_path / "docs" / "ROADMAP.md").write_bytes(b"x" * 131_073)
    assert load_committed_roadmap(tmp_path, binding.pins) is None


def test_committed_roadmap_binds_to_plan_without_granting_approval():
    checkout = Path(__file__).resolve().parents[1]
    plan_bytes = (checkout / "docs/ROADMAP.md").read_bytes()
    roadmap_bytes = (checkout / "automation/roadmap.json").read_bytes()
    pins = RoadmapPins(sha256(plan_bytes).hexdigest(), sha256(roadmap_bytes).hexdigest())
    assert load_committed_roadmap(checkout) is None
    binding = load_committed_roadmap(checkout, pins)  # Test pins, not owner attestation.
    assert plan(binding, {"schema_version": 1, "fresh": True, "active_prs": [],
                          "issues": []})["action"] == "IDLE"


def test_revision_preview_and_race(active):
    snapshot, ledger = active
    original = deepcopy(active)
    binding = fixture_roadmap()
    result = preview(binding, snapshot, ledger, deepcopy(ledger))
    assert result == preview(binding, snapshot, ledger, ledger)
    assert result["decision"]["action"] == "REVISE"
    assert result["active_issue"] == 9001 and result["active_pr"] == 39
    assert result["ledger_version"] == 4 and result["head_sha"] == HEAD
    assert result["last_success"] == {"head_sha": OTHER, "ci_run": 10}
    assert result["reported_head_review_verdicts"] == ["CHANGES_REQUESTED"]
    assert result["budgets"] == {"attempts_used": 1, "max_attempts": 2, "max_revisions": 1}
    assert result["blockage_reason"] is None
    assert active == original
    for changes in ({"version": 5}, {"head_sha": OTHER}, {"revisions": 1}):
        newer = ledger | changes
        assert preview(binding, snapshot, ledger, newer)["blockage_reason"] == "ledger_drift"
    for changes, reason in [
        ({"revisions": None}, "revision_budget_unknown"),
        ({"revisions": 1}, "revision_budget_exhausted"),
        ({"head_sha": OTHER}, "stale_review"),
        ({"reviews": []}, "active_pr"),
        ({"reviews": [review("CHANGES_REQUESTED") | {"reviewer": 7}]}, "review_not_independent"),
        ({"pr": 40}, "active_work_mismatch"),
    ]:
        newer = ledger | changes
        assert preview(binding, snapshot, newer, newer)["blockage_reason"] == reason
    snapshot["issues"][0]["attempts"] = 2
    assert preview(binding, snapshot, ledger, ledger)["blockage_reason"] == "revision_budget_exhausted"
    snapshot["issues"][0]["body"] = "Changed fixture"
    assert preview(binding, snapshot, ledger, ledger)["blockage_reason"] == "changed_issue_body"


def test_new_issue_requires_current_ledger(active):
    snapshot, ledger = active
    snapshot["active_prs"] = []
    snapshot["issues"][0]["state"] = "ready"
    idle = ledger | {"issue": None, "pr": None, "head_sha": None, "author": None,
                     "revisions": None, "reviews": []}
    binding = fixture_roadmap()
    assert preview(binding, snapshot, idle, idle)["decision"]["action"] == "PROPOSE"
    assert preview(binding, snapshot, idle, None)["blockage_reason"] == "ledger_unverified"
    assert preview(binding, snapshot, idle, ledger)["blockage_reason"] == "ledger_drift"


def test_cli_no_network_or_mutation(tmp_path, active, policy, monkeypatch, capsys):
    import socket
    import sqlite3
    import subprocess
    from automation.local_control import telemetry

    def unexpected(*args, **kwargs):
        pytest.fail("unexpected side effect")

    real_open = os.open

    def read_only(path, flags, *args, **kwargs):
        assert not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(telemetry.os, "open", read_only)
    monkeypatch.setattr(socket, "socket", unexpected)
    monkeypatch.setattr(socket, "create_connection", unexpected)
    monkeypatch.setattr(sqlite3, "connect", unexpected)
    monkeypatch.setattr(subprocess, "Popen", unexpected)
    snapshot, ledger = active
    request, evidence = policy
    file = tmp_path / "input.json"
    payload = json.dumps({"schema_version": 1, "provenance": "synthetic", "snapshot": snapshot,
                          "observed_ledger": ledger, "current_ledger": ledger,
                          "policy_request": request, "policy_evidence": evidence})
    file.write_text(payload)
    file.chmod(0o600)
    main([str(file)])
    first = capsys.readouterr().out
    main([str(file)])
    assert capsys.readouterr().out == first
    report = json.loads(first)
    assert report["provenance"] == "synthetic"
    assert report["decision"]["action"] == "REVISE"
    assert report["policy"]["decision"] == "HUMAN_REQUIRED"
    assert "Synthetic CLI issue" not in first
    assert file.read_text() == payload and list(tmp_path.iterdir()) == [file]


@pytest.mark.parametrize("kind", ["bad_json", "duplicate_keys", "too_large", "deep", "public",
                                  "symlink", "fifo", "directory", "missing", "unknown_option"])
def test_cli_redacts_input_errors(tmp_path, capsys, kind):
    secret = tmp_path / "secret-path.json"
    data = {"bad_json": "secret text", "duplicate_keys": '{"x": 1, "x": 2}',
            "too_large": " " * 16_385, "deep": "[" * 2_000 + "]" * 2_000}.get(kind, "{}")
    if kind == "fifo":
        os.mkfifo(secret)
    elif kind == "directory":
        secret.mkdir()
    elif kind == "symlink":
        target = tmp_path / "target.json"
        target.write_text(data)
        target.chmod(0o600)
        secret.symlink_to(target)
    elif kind != "missing":
        secret.write_text(data)
        secret.chmod(0o644 if kind == "public" else 0o600)
    with pytest.raises(SystemExit) as exc:
        main(["--secret-option"] if kind == "unknown_option" else [str(secret)])
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out and "controller-v4:" in captured.err
    assert "secret" not in captured.err
