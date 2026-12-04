"""Synthetic software verification for the final Controller v4 recheck."""

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import unittest

from automation.controller_v4.final_recheck import TrustedRecheck, recheck
from automation.controller_v4.review_evidence import TrustedCollection, observation_sha256


class FinalRecheckTests(unittest.TestCase):
    def setUp(self):
        fixture = Path(__file__).parent / "fixtures/controller_v4/review_evidence.json"
        collection = json.loads(fixture.read_text(encoding="utf-8"))
        collection["review"]["decision"] = "APPROVE"
        self.reviewed = {
            "schema_version": 1, "source": "reviewer_readback", "pr_state": "open",
            "protection_sha256": "1" * 64, "collection": collection,
        }
        self.current = deepcopy(self.reviewed)
        self.current["source"] = "publisher_refetch"
        self.latest = self.current["collection"]
        self.latest["as_of"] = "2026-01-01T00:00:57Z"
        for role, second in (("pr", 54), ("review", 55), ("ci", 56)):
            self.latest[role]["observed_at"] = f"2026-01-01T00:00:{second}Z"

    def trust(self):
        def collection_pin(view, watermark):
            return TrustedCollection(observation_sha256(view["collection"]), 101, 103, 102,
                                     frozenset(), watermark)
        return TrustedRecheck(
            observation_sha256(self.reviewed), observation_sha256(self.current),
            collection_pin(self.reviewed, None), collection_pin(self.current, "2026-01-01T00:00:45Z"),
            "2026-01-01T00:00:58Z", True,
        )

    def assert_denied(self, reason, **overrides):
        report = recheck(self.reviewed, self.current, trusted=replace(self.trust(), **overrides))
        self.assertEqual((report["decision"], report["reason"], report["authorization"]),
                         ("DENY", reason, "NONE"))

    def test_exact_refetch_requires_human_and_redacts(self):
        before = deepcopy((self.reviewed, self.current))
        report = recheck(self.reviewed, self.current, trusted=self.trust())
        self.assertEqual((report["decision"], report["authorization"], report["host_validation"]),
                         ("HUMAN_REQUIRED", "NONE", "not_run"))
        self.assertTrue(report["execution_recheck_required"])
        self.assertEqual(report["reviewed"]["head_sha"], report["current"]["head_sha"])
        self.assertEqual(report["reviewed"]["base_sha"], report["current"]["base_sha"])
        self.assertEqual(report, recheck(self.reviewed, self.current, trusted=self.trust()))
        self.assertEqual(before, (self.reviewed, self.current))
        for private in ("fixture-owner", "fixture/issue", "src/fixture.py", "9000000001"):
            self.assertNotIn(private, json.dumps(report))

    def test_missing_trust_and_modified_pins(self):
        report = recheck(self.reviewed, self.current)
        self.assertEqual(report["reason"], "recheck_unattested")
        self.assert_denied("recheck_pin_mismatch", current_sha256="0" * 64)
        self.assert_denied("current_collection_unattested", current_collection=None)

    def test_independently_consistent_head_and_base_drift(self):
        for field in ("head_sha", "base_sha"):
            with self.subTest(field=field):
                for source in (self.latest, *(self.latest[role] for role in ("pr", "review", "ci"))):
                    source["target"][field] = "c" * 40
                if field == "head_sha":
                    self.latest["ci"]["checks"][0][field] = "c" * 40
                self.assert_denied(f"{field}_drift")
                for source in (self.latest, *(self.latest[role] for role in ("pr", "review", "ci"))):
                    source["target"][field] = ("a" if field == "head_sha" else "b") * 40
                self.latest["ci"]["checks"][0]["head_sha"] = "a" * 40

    def test_final_ci_failure_pending_or_missing(self):
        check = self.latest["ci"]["checks"][0]
        for status in ("failure", "pending"):
            with self.subTest(status=status):
                check["status"] = status
                self.assert_denied("current_required_ci_unverified")
        self.latest["ci"]["checks"] = []
        self.assert_denied("current_required_ci_unverified")

    def test_scope_growth_and_protected_rename(self):
        change = {"kind": "delete", "path": "docs/fixture.md", "previous_path": None}
        for role in ("pr", "review"):
            self.latest[role]["changed_files"].append(change)
        self.assert_denied("diff_scope_drift")
        change.update(kind="rename", previous_path=".github/fixture")
        self.assert_denied("current_protected_path")

    def test_rules_and_concurrent_merge(self):
        self.current["protection_sha256"] = "2" * 64
        self.assert_denied("branch_protection_drift")
        self.current["protection_sha256"] = None
        self.assert_denied("branch_protection_unknown")
        self.current["pr_state"] = "merged"
        self.assert_denied("pr_not_open")

    def test_review_removed_changed_or_replayed(self):
        review = self.latest["review"]
        self.latest["review"] = None
        self.assert_denied("current_observation_missing")
        self.latest["review"] = review
        review["id"] += 1
        self.assert_denied("review_drift")
        self.assert_denied("current_review_id_replayed", current_collection=replace(
            self.trust().current_collection, seen_review_ids=frozenset({review["id"]})))

    def test_permissions_conflicting_roles_and_invalid_version(self):
        self.assert_denied("publisher_permission_unconfirmed", publisher_permission_confirmed=None)
        self.assert_denied("current_reviewer_not_independent", current_collection=replace(
            self.trust().current_collection, publisher=102))
        self.assert_denied("actor_identity_conflict", current_collection=replace(
            self.trust().current_collection, publisher=101), reviewed_collection=replace(
            self.trust().reviewed_collection, publisher=101))
        self.current["schema_version"] = 2
        self.assert_denied("invalid_recheck_input")

    def test_final_view_must_postdate_baseline_and_be_recent(self):
        self.assert_denied("final_read_stale", checked_at="2026-01-01T00:01:25Z")
        self.latest["review"]["observed_at"] = "2026-01-01T00:00:50Z"
        self.assert_denied("final_read_order")
