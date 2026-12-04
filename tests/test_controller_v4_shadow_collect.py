"""Stage B-0 fixture collection exercises assertions without authenticating them."""

from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from automation.controller_v4.shadow_collect import FixtureReader, collect_cycles
from automation.controller_v4.review_evidence import observation_sha256
from test_controller_v4_shadow_compare import integrated_fixture


class ShadowCollectionTests(unittest.TestCase):
    def setUp(self):
        first, first_host = integrated_fixture()
        second, second_host = integrated_fixture(pr_offset=1)
        self.reader = FixtureReader((first, second), (first_host, second_host))

    def test_matched_simulation_is_deterministic_private_and_offline(self):
        before = deepcopy(self.reader)
        with ExitStack() as stack:
            for name in ("socket.socket", "subprocess.Popen", "sqlite3.connect", "os.open",
                         "builtins.open", "io.open", "os.link", "os.system"):
                stack.enter_context(patch(name, side_effect=AssertionError(name)))
            report = collect_cycles(2, self.reader, assertions=self.reader)
            self.assertEqual(report, collect_cycles(2, self.reader, assertions=self.reader))
        self.assertEqual(self.reader, before)
        self.assertEqual(report["status"], "COMPARED")
        self.assertEqual(report["authorization"], "NONE")
        self.assertEqual(report["host_validation"], "not_run")
        for cycle in report["cycles"]:
            self.assertEqual(cycle["comparison"], "MATCH")
            audit = cycle["audit"]
            self.assertEqual(audit["source_authentication"], "UNKNOWN")
            self.assertEqual(audit["sources"]["ci"]["records"], 1)
            self.assertEqual(audit["sources"]["current_readback"]["seen_review_count"], 0)
            self.assertEqual(cycle["current_ci"]["run_id"], 123)
            self.assertEqual(cycle["ledger"]["version"], 4)
            self.assertIsNotNone(cycle["owner_roadmap"])
        serialized = json.dumps(report)
        self.assertNotIn("fixture-private.txt", serialized)
        self.assertNotIn("fixture-worker", serialized)

    def test_documents_cannot_supply_assertions(self):
        report = collect_cycles(2, self.reader)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertEqual([row["v4_advisory_action"] for row in report["cycles"]], ["STOP"] * 2)
        self.reader.cycles[0]["handoff"] = {"source_authentication": "TRUSTED"}
        with self.assertRaises(ValueError):
            collect_cycles(2, self.reader)

    def test_missing_slots_and_unavailable_assertions(self):
        reader = FixtureReader((*self.reader.cycles, None), self.reader.handoffs)
        report = collect_cycles(3, reader, assertions=reader)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertEqual([row["v4_advisory_action"] for row in report["cycles"]], ["STOP"] * 3)
        self.assertIsNone(report["cycles"][2]["audit"])
        with patch.object(FixtureReader, "read_handoff", side_effect=OSError("private detail")):
            report = collect_cycles(2, self.reader, assertions=self.reader)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertNotIn("private detail", json.dumps(report))
        report = collect_cycles(2, FixtureReader((None, None)))
        self.assertEqual(report["status"], "UNKNOWN")

    def test_three_cycle_simulation_detects_cross_cycle_and_action_drift(self):
        third, handoff = integrated_fixture(later=True)
        reader = FixtureReader((*self.reader.cycles, third), (*self.reader.handoffs, handoff))
        report = collect_cycles(3, reader, assertions=reader)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["series_conflicts"], ["cross_cycle_sha_drift"])
        self.assertEqual([row["v4_advisory_action"] for row in report["cycles"]], ["STOP"] * 3)

        first, second = self.reader.handoffs
        action = second.legacy_action | {"action": "WAIT"}
        reader = replace(self.reader, handoffs=(first, replace(
            second, legacy_action=action, legacy_action_sha256=observation_sha256(action))))
        report = collect_cycles(2, reader, assertions=reader)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertIn("controller_action_mismatch", report["cycles"][1]["cross_source_drift"])

    def test_permission_uncertainty_staleness_and_replay_stop_the_series(self):
        first, second = self.reader.handoffs
        for changes, reason in (
            ({"owner_roadmap_pins": None}, "owner_roadmap_unattested"),
            ({"reviewer_permission_confirmed": False}, "reviewer_permission_unconfirmed"),
        ):
            with self.subTest(reason=reason):
                reader = replace(self.reader, handoffs=(
                    first, replace(second, gate=replace(second.gate, **changes))))
                report = collect_cycles(2, reader, assertions=reader)
                self.assertEqual(report["status"], "BLOCKED")
                self.assertEqual(report["cycles"][1]["v4_reason"], reason)
                self.assertEqual([row["v4_advisory_action"] for row in report["cycles"]], ["STOP"] * 2)

        stale = deepcopy(self.reader.cycles[1])
        stale["review_collection"]["max_age_seconds"] = 1
        report = collect_cycles(2, FixtureReader((self.reader.cycles[0], stale)))
        self.assertEqual(report["status"], "BLOCKED")
        self.assertIn("review_stale", report["cycles"][1]["review_evidence"]["reasons"])

        first_cycle = self.reader.cycles[0]
        report = collect_cycles(2, FixtureReader((first_cycle, first_cycle)))
        self.assertEqual(report["status"], "BLOCKED")
        self.assertIn("repeated_review_id", report["series_conflicts"])
        self.assertIn("cross_cycle_cutoff_replayed", report["series_conflicts"])

    def test_readiness_contract_covers_report_checks(self):
        path = Path(__file__).parents[1] / "docs" / "issue-46-shadow-contract.json"
        contract = json.loads(path.read_text(encoding="utf-8"))
        checks = collect_cycles(2, self.reader)["host_validation_checks"]
        self.assertEqual(checks, dict.fromkeys(contract["readiness"], "not_run"))
