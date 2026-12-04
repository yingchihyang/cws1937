"""Authored synthetic observations for issue #44 offline software verification."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from automation.controller_v4.final_gate import TrustedGate
from automation.controller_v4.final_recheck import TrustedRecheck
from automation.controller_v4.review_evidence import (
    TrustedCollection, TrustedSupervisorState, observation_sha256,
)
from automation.controller_v4.shadow_compare import ShadowHandoff, compare_cycles, main
from automation.controller_v4.synthetic import fixture_roadmap
from test_head_evidence import AT, PINS, exports


def synthetic_cycle(issue_offset=0):
    """Reuse the fictional LF03B revision chain and author a matching v4 read view."""
    pins = PINS | {"issue": PINS["issue"] + issue_offset, "pr": PINS["pr"] + issue_offset}
    records = exports()
    for export in records.values():
        for event in export["events"]:
            event["issue"] = pins["issue"]
            if "pr" in event:
                event["pr"] = pins["pr"]

    target = {key: pins[key] for key in ("repository", "issue", "pr", "branch", "head_sha")}
    target["base_sha"] = "c" * 40
    source = {"schema_version": 1, "target": target, "observed_at": AT}
    changes = [{"kind": "modify", "path": "docs/fixture-private.txt", "previous_path": None}]
    collection = {
        "schema_version": 1, "provenance": "synthetic", "target": target,
        "as_of": AT, "max_age_seconds": 30,
        "pr": source | {
            "source": "pr_metadata", "author": 101, "pair_since": "2000-01-01T00:00:07Z",
            "changed_files": changes, "protected": True, "required_checks": ["Python tests"],
        },
        "review": source | {
            "source": "independent_review", "id": 9000000001 + issue_offset,
            "reviewer": 102, "decision": "APPROVE", "submitted_at": "2000-01-01T00:00:09Z",
            "changed_files": changes,
        },
        "ci": source | {
            "source": "ci_checks", "completed_at": "2000-01-01T00:00:08Z",
            "checks": [{"name": "Python tests", "head_sha": pins["head_sha"], "status": "success"}],
        },
    }
    return {"schema_version": 1, "expected": pins, "exports": records,
            "review_collection": collection}


def shift(timestamp, seconds):
    return (datetime.fromisoformat(timestamp) + timedelta(seconds=seconds)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def retarget(collection, field, value):
    for record in (collection, *(collection[role] for role in ("pr", "review", "ci"))):
        record["target"][field] = value
    if field == "head_sha":
        collection["ci"]["checks"][0][field] = value


def integrated_fixture(*, later=False, pr_offset=0):
    cycle = synthetic_cycle(8965)
    collection = cycle["review_collection"]
    if pr_offset:
        cycle["expected"]["pr"] += pr_offset
        for export in cycle["exports"].values():
            for event in export["events"]:
                if "pr" in event:
                    event["pr"] += pr_offset
        retarget(collection, "pr", cycle["expected"]["pr"])
        collection["review"]["id"] += pr_offset
    if later:
        head = cycle["expected"]["head_sha"]
        for export in cycle["exports"].values():
            for event in export["events"]:
                if event.get("head_sha") == head:
                    event["head_sha"] = "d" * 40
        cycle["expected"]["head_sha"] = "d" * 40
        retarget(collection, "head_sha", "d" * 40)
        retarget(collection, "base_sha", "e" * 40)
        collection["review"]["id"] += 1
        collection["as_of"] = shift(AT, 10)
        for role in ("pr", "review", "ci"):
            collection[role]["observed_at"] = collection["as_of"]
    reviewed = {"schema_version": 1, "source": "reviewer_readback", "pr_state": "open",
                "protection_sha256": "1" * 64, "collection": collection}
    current = deepcopy(reviewed) | {"source": "publisher_refetch"}
    latest = current["collection"]
    latest["as_of"] = shift(collection["as_of"], 5)
    for role in ("pr", "review", "ci"):
        latest[role]["observed_at"] = latest["as_of"]

    target = collection["target"]
    revision = json.loads((Path(__file__).parent / "fixtures/controller_v4/revision.json")
                          .read_text(encoding="utf-8"))
    snapshot = dict(revision["snapshot"], active_prs=[target["pr"]])
    ledger = dict(revision["current_ledger"], pr=target["pr"], author=101, reviews=[],
                  head_sha=target["head_sha"], version=5 if later else 4)
    binding = fixture_roadmap()
    lf03b = observation_sha256([cycle["expected"], cycle["exports"]])
    action = {
        "schema_version": 1, "source": "v3.1_controller_action", "controller_id": 104,
        "action": "HUMAN_MERGE_GATE", "observed_at": collection["as_of"],
        "provenance": "synthetic", "target_sha256": observation_sha256(target),
        "lf03b_sha256": lf03b,
    }
    host = ShadowHandoff(reviewed, current, binding, snapshot, ledger, deepcopy(ledger),
                         None, lf03b, legacy_action=action,
                         legacy_action_sha256=observation_sha256(action), legacy_controller_id=104)
    return cycle, attest(host)


def attest(host):
    old, new = (view["collection"] for view in (host.reviewed, host.current))

    def collection_pin(value):
        return TrustedCollection(observation_sha256(value), 101, 103, 102, frozenset(), None)

    def ci_pin(value):
        if value["ci"] is not None:
            return observation_sha256(value["ci"]), 123, (("Python tests", 456),)
        return None

    recheck = TrustedRecheck(observation_sha256(host.reviewed), observation_sha256(host.current),
                             collection_pin(old), collection_pin(new), new["as_of"], True)
    state = TrustedSupervisorState(observation_sha256(new["target"]),
                                   observation_sha256(host.snapshot),
                                   observation_sha256(host.current_ledger))
    gate = TrustedGate(recheck, 103, True, observation_sha256(host.observed_ledger),
                       state, host.binding.pins)
    return replace(host, gate=gate, reviewed_ci=ci_pin(old), current_ci=ci_pin(new))


def attest_revision(cycle, host):
    for view in (host.reviewed, host.current):
        view["collection"]["review"]["decision"] = "REQUEST_CHANGES"
    digest = observation_sha256([cycle["expected"], cycle["exports"]])
    action = host.legacy_action | {"lf03b_sha256": digest, "action": "REVISE"}
    return attest(replace(host, lf03b_sha256=digest, legacy_action=action,
                          legacy_action_sha256=observation_sha256(action)))


class ShadowComparisonTests(unittest.TestCase):
    def test_normal_and_adversarial_cycles_are_deterministic_and_redacted(self):
        normal, adversarial = synthetic_cycle(), synthetic_cycle(1)
        adversarial["review_collection"]["review"]["decision"] = "REQUEST_CHANGES"
        inputs = [normal, adversarial]
        before = deepcopy(inputs)
        with ExitStack() as stack:
            for target in ("socket.socket", "subprocess.Popen", "sqlite3.connect", "os.open"):
                stack.enter_context(patch(target, side_effect=AssertionError(target)))
            report = compare_cycles(inputs)
            self.assertEqual(report, compare_cycles(inputs))
        self.assertEqual(inputs, before)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertEqual(report["authorization"], "NONE")
        self.assertEqual(set(report["host_validation_checks"].values()), {"not_run"})
        accepted, rejected = report["cycles"]
        self.assertEqual(accepted["legacy_head_evidence"]["verdict"], "PASS")
        self.assertEqual(accepted["review_evidence"]["status"], "UNKNOWN")
        self.assertIsNone(accepted["legacy_action"])
        self.assertEqual(accepted["v4_advisory_action"], "STOP")
        self.assertEqual(rejected["cross_source_drift"], [])
        self.assertEqual(rejected["comparison"], "INCONCLUSIVE")
        self.assertNotIn("docs/fixture-private.txt", json.dumps(report))
        self.assertNotIn("fixture-worker", json.dumps(report))

    def test_wrong_head_missing_source_and_duplicate_samples(self):
        cycle = synthetic_cycle()
        cycle["expected"]["head_sha"] = "a" * 40
        self.assertEqual(compare_cycles([cycle])["cycles"][0]["cross_source_drift"],
                         ["head_sha_mismatch"])
        cycle = synthetic_cycle()
        cycle["review_collection"]["ci"] = None
        cycle["exports"].pop("publisher")
        report = compare_cycles([cycle])
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertIn("source_missing", report["cycles"][0]["legacy_head_evidence"]["reasons"])
        self.assertEqual(report["cycles"][0]["review_evidence"]["reasons"], ["observation_missing"])
        repeated = compare_cycles([cycle, cycle])
        self.assertEqual(repeated["status"], "BLOCKED")
        self.assertEqual(repeated["series_conflicts"], ["duplicate_cycle", "repeated_review_id"])

    def test_attested_series_reports_pins_and_compares_actions(self):
        first, first_host = integrated_fixture()
        second, second_host = integrated_fixture(later=True)
        inputs = [first, second]
        hosts = (first_host, second_host)
        before = deepcopy((inputs, hosts))
        with ExitStack() as stack:
            for forbidden in ("socket.socket", "subprocess.Popen", "sqlite3.connect",
                              "builtins.open", "io.open", "os.open", "os.link", "os.replace"):
                stack.enter_context(patch(forbidden, side_effect=AssertionError(forbidden)))
            result = compare_cycles(inputs, handoffs=hosts)
            self.assertEqual(result, compare_cycles(inputs, handoffs=hosts))
        self.assertEqual((inputs, hosts), before)
        self.assertEqual(result["status"], "COMPARED")
        self.assertEqual(result["authorization"], "NONE")
        self.assertEqual(set(result["host_validation_checks"].values()), {"not_run"})
        for cycle, version in zip(result["cycles"], (4, 5)):
            self.assertEqual(cycle["comparison"], "MATCH")
            self.assertEqual(cycle["ledger"]["version"], version)
            self.assertEqual(cycle["attempts"], 1)
            self.assertEqual(cycle["dependencies"], [])
            self.assertEqual(cycle["current_ci"]["run_id"], 123)
            self.assertEqual(cycle["current_ci"]["checks"][0]["id"], 456)
            self.assertEqual(cycle["verified_base_sha"], cycle["target"]["base_sha"])
            self.assertEqual(cycle["data_gaps"], [])
        for private in ("Synthetic CLI issue", "fixture-private.txt", "fixture-worker"):
            self.assertNotIn(private, json.dumps(result))

        action = second_host.legacy_action | {"action": "WAIT"}
        second_host = replace(second_host, legacy_action=action,
                              legacy_action_sha256=observation_sha256(action))
        drift = compare_cycles(inputs, handoffs=(first_host, second_host))
        self.assertEqual(drift["status"], "BLOCKED")
        self.assertEqual(drift["cycles"][1]["cross_source_drift"], ["controller_action_mismatch"])

    def test_revision_requires_a_separate_observed_controller_decision(self):
        cycle, host = integrated_fixture()
        cycle["exports"]["reviewer"]["events"][-1]["decision"] = "REQUEST_CHANGES"
        host = attest_revision(cycle, host)
        result = compare_cycles([cycle], handoffs=(host,))
        self.assertEqual(result["status"], "COMPARED")
        self.assertEqual(result["authorization"], "NONE")
        report = result["cycles"][0]
        self.assertEqual(report["legacy_head_evidence"]["verdict"], "UNKNOWN")
        self.assertEqual(report["legacy_head_evidence"]["reasons"], ["approval_unavailable"])
        self.assertEqual(report["lf03b_authority"], "CALLER_ATTESTED")
        self.assertEqual(report["comparison"], "MATCH")
        self.assertEqual(report["v4_advisory_action"], "REVISE")
        self.assertEqual(report["final_gate"]["decision"], "DENY")
        self.assertEqual(report["final_gate"]["authorization"], "NONE")
        for changed in (
            replace(host, legacy_action_sha256="0" * 64),
            replace(host, legacy_action=None),
        ):
            report = compare_cycles([cycle], handoffs=(changed,))["cycles"][0]
            self.assertEqual(report["comparison"], "INCONCLUSIVE")
            self.assertIsNone(report["legacy_action"])
            self.assertIn("legacy_action_unattested", report["data_gaps"])

        unpinned = replace(host, lf03b_sha256="0" * 64)
        report = compare_cycles([cycle], handoffs=(unpinned,))["cycles"][0]
        self.assertEqual(report["v4_reason"], "lf03b_pin_mismatch")
        self.assertEqual(report["v4_advisory_action"], "STOP")
        self.assertEqual(report["comparison"], "INCONCLUSIVE")

    def test_approval_only_gap_cannot_reach_human_merge_gate(self):
        cycle, host = integrated_fixture()
        cycle["exports"]["reviewer"]["events"][-1]["decision"] = "REQUEST_CHANGES"
        digest = observation_sha256([cycle["expected"], cycle["exports"]])
        action = host.legacy_action | {"lf03b_sha256": digest}
        host = replace(host, lf03b_sha256=digest, legacy_action=action,
                       legacy_action_sha256=observation_sha256(action))
        result = compare_cycles([cycle], handoffs=(host,))
        report = result["cycles"][0]
        self.assertEqual(report["legacy_head_evidence"]["reasons"], ["approval_unavailable"])
        self.assertEqual(report["legacy_action"], "HUMAN_MERGE_GATE")
        self.assertEqual(report["final_gate"]["action"], "HUMAN_MERGE_GATE")
        self.assertEqual(report["v4_reason"], "legacy_approval_unavailable")
        self.assertEqual(report["v4_advisory_action"], "STOP")
        self.assertEqual(report["comparison"], "INCONCLUSIVE")
        self.assertEqual(result["authorization"], "NONE")

    def test_revision_stops_on_lf03b_integrity_conflicts_and_unrelated_gaps(self):
        for reason, verdict in (
            ("identity_mismatch", "FAIL"),
            ("source_stale", "UNKNOWN"),
            ("source_missing", "UNKNOWN"),
            ("branch_mismatch", "FAIL"),
            ("stale_review_pin", "FAIL"),
        ):
            with self.subTest(reason=reason):
                cycle, host = integrated_fixture()
                records = cycle["exports"]
                latest_review = records["reviewer"]["events"][-1]
                latest_review["decision"] = "REQUEST_CHANGES"
                if reason == "identity_mismatch":
                    records["reviewer"]["task_id"] = "other-task"
                elif reason == "source_stale":
                    age = cycle["review_collection"]["max_age_seconds"] + 1
                    for export in records.values():
                        for field in ("start", "end", "observed_at"):
                            export[field] = shift(export[field], -age)
                        for event in export["events"]:
                            event["observed_at"] = shift(event["observed_at"], -age)
                elif reason == "source_missing":
                    del records["reviewer"]
                elif reason == "branch_mismatch":
                    records["publisher"]["events"][0]["branch"] = "agent/other"
                else:
                    latest_review["head_sha"] = "f" * 40
                host = attest_revision(cycle, host)
                result = compare_cycles([cycle], handoffs=(host,))
                report = result["cycles"][0]
                self.assertEqual(report["legacy_head_evidence"]["verdict"], verdict)
                self.assertIn(reason, report["legacy_head_evidence"]["reasons"])
                self.assertIn("lf03b_" + reason, report["data_gaps"])
                self.assertEqual(report["v4_reason"], "legacy_head_evidence_" + verdict.lower())
                self.assertEqual(report["v4_advisory_action"], "STOP")
                self.assertEqual(report["comparison"], "INCONCLUSIVE")
                self.assertIsNone(report["final_gate"])
                self.assertIsNone(report["legacy_action"])
                self.assertEqual(result["authorization"], "NONE")

    def test_attested_series_stops_on_final_refetch_conflicts(self):
        first, first_host = integrated_fixture()
        for case in ("head", "base", "rules", "diff", "failed", "pending", "missing_ci",
                     "stale", "revoked", "superseded", "replayed", "race", "ci_identity"):
            with self.subTest(case=case):
                second, host = integrated_fixture(later=True)
                final = host.current["collection"]
                if case in ("head", "base"):
                    retarget(final, case + "_sha", "f" * 40)
                elif case == "rules":
                    host.current["protection_sha256"] = "2" * 64
                elif case == "diff":
                    change = {"kind": "add", "path": "docs/changed.md", "previous_path": None}
                    for role in ("pr", "review"):
                        final[role]["changed_files"] = [*final[role]["changed_files"], change]
                elif case in ("failed", "pending"):
                    final["ci"]["checks"][0]["status"] = {"failed": "failure",
                                                          "pending": "pending"}[case]
                elif case == "missing_ci":
                    final["ci"] = None
                elif case == "stale":
                    final["max_age_seconds"] = 1
                elif case == "revoked":
                    final["review"] = None
                elif case == "superseded":
                    final["review"]["id"] += 1
                elif case == "race":
                    host.current["pr_state"] = "merged"
                if case != "race":
                    host = attest(host)
                if case == "replayed":
                    pins = host.gate.recheck
                    current = replace(pins.current_collection,
                                      seen_review_ids=frozenset({final["review"]["id"]}))
                    host = replace(host, gate=replace(
                        host.gate, recheck=replace(pins, current_collection=current)))
                elif case == "ci_identity":
                    digest, _, checks = host.current_ci
                    host = replace(host, current_ci=(digest, 124, checks))
                reason = {
                    "head": "head_sha_drift", "base": "base_sha_drift",
                    "rules": "branch_protection_drift", "diff": "diff_scope_drift",
                    "failed": "current_required_ci_unverified",
                    "pending": "current_required_ci_unverified",
                    "missing_ci": "current_observation_missing", "stale": "current_review_stale",
                    "revoked": "current_observation_missing", "superseded": "review_drift",
                    "replayed": "current_review_id_replayed", "race": "recheck_pin_mismatch",
                    "ci_identity": "ci_identity_drift",
                }[case]
                result = compare_cycles([first, second], handoffs=(first_host, host))
                self.assertEqual(result["status"], "BLOCKED")
                self.assertEqual(result["cycles"][0]["comparison"], "MATCH")
                self.assertEqual(result["cycles"][1]["v4_advisory_action"], "STOP")
                self.assertEqual(result["cycles"][1]["v4_reason"], reason)

    def test_authentication_state_and_disable(self):
        cycle, host = integrated_fixture()
        for reason, changes in (
            ("owner_roadmap_unattested", {"owner_roadmap_pins": None}),
            ("publisher_identity_unconfirmed", {"publisher_identity": 102}),
            ("reviewer_permission_unconfirmed", {"reviewer_permission_confirmed": False}),
        ):
            with self.subTest(reason=reason):
                changed = replace(host, gate=replace(host.gate, **changes))
                self.assertEqual(compare_cycles([cycle], handoffs=(changed,))["cycles"][0]
                                 ["v4_reason"], reason)
        pins = host.gate.recheck
        forged = replace(pins.current_collection, reviewer=103)
        changed = replace(host, gate=replace(host.gate, recheck=replace(
            pins, current_collection=forged)))
        self.assertEqual(compare_cycles([cycle], handoffs=(changed,))["cycles"][0]["v4_reason"],
                         "current_reviewer_not_independent")
        changed = attest(replace(host, current_ledger=host.current_ledger | {"version": 6}))
        self.assertEqual(compare_cycles([cycle], handoffs=(changed,))["cycles"][0]["v4_reason"],
                         "ledger_drift")
        changed = deepcopy(host)
        changed.snapshot["issues"][0]["attempts"] = 2
        self.assertEqual(compare_cycles([cycle], handoffs=(attest(changed),))["cycles"][0]
                         ["v4_reason"], "revision_budget_exhausted")
        changed = replace(host, lf03b_sha256="0" * 64)
        self.assertEqual(compare_cycles([cycle], handoffs=(changed,))["cycles"][0]["v4_reason"],
                         "lf03b_pin_mismatch")
        changed = replace(host, legacy_controller_id=999)
        unknown = compare_cycles([cycle], handoffs=(changed,))["cycles"][0]
        self.assertIsNone(unknown["legacy_action"])
        self.assertEqual(unknown["comparison"], "INCONCLUSIVE")
        disabled = compare_cycles([cycle])["cycles"][0]
        self.assertEqual(disabled["comparison"], "INCONCLUSIVE")
        self.assertEqual(disabled["v4_advisory_action"], "STOP")
        self.assertIsNone(disabled["legacy_action"])

    def test_cli_private_create_only_and_check(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "cycle.json"
            fixture.write_text(json.dumps(synthetic_cycle()), encoding="utf-8")
            fixture.chmod(0o600)
            report = Path(directory) / "report.json"
            check = StringIO()
            args = ["--cycle", str(fixture)]
            with redirect_stdout(check), patch("os.link", side_effect=AssertionError("write")):
                self.assertEqual(main([*args, "--check"]), 3)
            self.assertFalse(report.exists())
            self.assertEqual(main([*args, "--output", str(report)]), 3)
            self.assertEqual(report.stat().st_mode & 0o777, 0o600)
            self.assertEqual(report.read_text(encoding="utf-8"), check.getvalue())
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as failure:
                main([*args, "--output", str(report)])
            self.assertEqual(failure.exception.code, 2)
            self.assertEqual(report.read_text(encoding="utf-8"), check.getvalue())

            symlink = fixture.with_name("symlink.json")
            symlink.symlink_to(fixture)
            self.assert_invalid(symlink)
            fixture.chmod(0o644)
            self.assert_invalid(fixture)
            fixture.chmod(0o600)
            fixture.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
            self.assert_invalid(fixture)
            fixture.write_bytes(b" " * 16385)
            self.assert_invalid(fixture)

    def assert_invalid(self, fixture):
        stderr = StringIO()
        with redirect_stderr(stderr), self.assertRaises(SystemExit) as failure:
            main(["--cycle", str(fixture), "--check"])
        self.assertEqual(failure.exception.code, 2)
        self.assertEqual(stderr.getvalue(), "shadow-compare: invalid or unreadable input\n")
