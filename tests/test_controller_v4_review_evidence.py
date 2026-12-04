"""Authored fictional observations exercise offline review, never host authority."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from automation.controller_v4.review_evidence import (
    TrustedCollection,
    TrustedSupervisorState,
    inspect_collection,
    main,
    observation_sha256,
    preview_review,
)
from automation.controller_v4.synthetic import fixture_roadmap


_FIXTURE = Path(__file__).parent / "fixtures/controller_v4/review_evidence.json"


def _trust(document, **changes):
    simulated = TrustedCollection(observation_sha256(document), 101, 103, 102, frozenset(), None)
    return replace(simulated, **changes)


class ReviewEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.document = json.loads(_FIXTURE.read_text())
        self.binding = fixture_roadmap()
        revision = json.loads(_FIXTURE.with_name("revision.json").read_text())
        self.snapshot = revision["snapshot"]
        self.snapshot["active_prs"] = [9002]
        self.ledger = dict(revision["current_ledger"], pr=9002, author=101, reviews=[])
        offline = ExitStack()
        self.addCleanup(offline.close)
        for forbidden in ("socket.socket", "subprocess.Popen", "sqlite3.connect", "os.system"):
            offline.enter_context(patch(forbidden, side_effect=AssertionError(forbidden)))

    def revised_collection(self):
        revised = deepcopy(self.document)
        revised["target"]["head_sha"] = "c" * 40
        revised["as_of"] = "2026-01-01T00:01:50Z"
        for role in ("pr", "review", "ci"):
            revised[role]["target"] = revised["target"].copy()
            revised[role]["observed_at"] = revised[role]["observed_at"].replace("00:00:", "00:01:")
        revised["pr"]["pair_since"] = "2026-01-01T00:01:01Z"
        revised["ci"]["completed_at"] = "2026-01-01T00:01:20Z"
        revised["ci"]["checks"][0]["head_sha"] = revised["target"]["head_sha"]
        revised["review"].update(id=9000000002, decision="APPROVE", submitted_at="2026-01-01T00:01:30Z")
        return revised

    def state(self, document, snapshot, current):
        return TrustedSupervisorState(observation_sha256(document["target"]),
                                      observation_sha256(snapshot), observation_sha256(current))

    def test_two_head_review_and_old_approval_invalidation(self):
        document, snapshot, ledger = self.document, self.snapshot, self.ledger
        state = self.state(document, snapshot, ledger)
        first = preview_review(document, self.binding, snapshot, ledger, ledger,
                               trusted=_trust(document), state=state)
        self.assertEqual((first["status"], first["supervisor"]["action"]), ("PASS", "REVISE"))
        self.assertEqual(first["supervisor"]["ledger_version"], ledger["version"])
        self.assertEqual(first["supervisor_authority"], "CALLER_ATTESTED")
        self.assertIsNotNone(first["revision_key"])
        self.assertEqual(first, preview_review(document, self.binding, snapshot, ledger, ledger,
                                               trusted=_trust(document), state=state))
        consumed = _trust(document, seen_review_ids=frozenset({document["review"]["id"]}))
        duplicate = preview_review(document, self.binding, snapshot, ledger, ledger,
                                   trusted=consumed, state=state)
        self.assertEqual(duplicate["reasons"], ["review_id_replayed"])
        self.assertIsNone(duplicate["revision_key"])

        revised = self.revised_collection()
        current = dict(ledger, head_sha=revised["target"]["head_sha"], version=5, revisions=1)
        state = self.state(revised, snapshot, current)
        host = _trust(revised, seen_review_ids=frozenset({self.document["review"]["id"]}),
                      previous_pr_observed_at=self.document["pr"]["observed_at"])
        approval = preview_review(revised, self.binding, snapshot, current, current,
                                  trusted=host, state=state)
        self.assertEqual((approval["status"], approval["policy"]["decision"]), ("PASS", "HUMAN_REQUIRED"))
        self.assertEqual(approval["supervisor"]["action"], "HUMAN_MERGE_GATE")
        self.assertIsNone(approval["revision_key"])
        self.assertEqual(approval["authorization"], "NONE")
        self.assertEqual(approval["reasons"], ["human_merge_required"])
        old = preview_review(document, self.binding, snapshot, current, current,
                             trusted=_trust(document), state=state)
        self.assertEqual(old["reasons"], ["current_target_mismatch"])
        replay = preview_review(document, self.binding, snapshot, current, current,
                                trusted=replace(host, collection_sha256=observation_sha256(document)),
                                state=state)
        self.assertEqual(replay["reasons"], ["review_id_replayed"])

        latest_target = dict(revised["target"], head_sha="d" * 40)
        latest = dict(current, head_sha=latest_target["head_sha"], version=6)
        stale = preview_review(revised, self.binding, snapshot, latest, latest,
                               trusted=host, state=self.state({"target": latest_target}, snapshot, latest))
        self.assertEqual(stale["reasons"], ["current_target_mismatch"])
        self.assertIsNone(stale["supervisor"])

        revised["target"]["head_sha"] = "d" * 40
        self.assertEqual(inspect_collection(revised, trusted=host)["reasons"], ["pr_target_mismatch"])

    def test_supervisor_state_drift_budgets_and_conflicts(self):
        document, ledger, snapshot = self.document, self.ledger, self.snapshot
        body_changed = deepcopy(snapshot)
        body_changed["issues"][0]["body"] = "private changed body"
        used_attempts = deepcopy(snapshot)
        used_attempts["issues"][0]["attempts"] = 2
        cases = [
            (snapshot, dict(ledger, version=3), ledger, "ledger_drift"),
            (snapshot, dict(ledger, head_sha="d" * 40), dict(ledger, head_sha="d" * 40),
             "ledger_target_mismatch"),
            (body_changed, ledger, ledger, "changed_issue_body"),
            (dict(snapshot, issues=[]), ledger, ledger, "missing_issue"),
            (dict(snapshot, fresh=False), ledger, ledger, "stale_snapshot"),
            (None, ledger, ledger, "supervisor_state_unavailable"),
            (used_attempts, ledger, ledger, "revision_budget_exhausted"),
            (snapshot, dict(ledger, revisions=1), dict(ledger, revisions=1),
             "revision_budget_exhausted"),
            (dict(snapshot, active_prs=[9002, 9003]), ledger, ledger, "active_work_mismatch"),
        ]
        conflicting = dict(ledger, reviews=[{
            "id": document["review"]["id"], "reviewer": 102, "head_sha": ledger["head_sha"],
            "verdict": "APPROVED", "verified": True,
        }])
        cases.append((snapshot, conflicting, conflicting, "ledger_review_conflict"))
        duplicated = dict(ledger, reviews=conflicting["reviews"] * 2)
        cases.append((snapshot, duplicated, duplicated, "duplicate_review"))
        for observed_snapshot, observed, current, reason in cases:
            with self.subTest(reason=reason):
                result = preview_review(document, self.binding, observed_snapshot, observed, current,
                                        trusted=_trust(document),
                                        state=self.state(document, observed_snapshot, current))
                self.assertEqual(result["reasons"], [reason])
                self.assertIsNone(result["supervisor"])
                self.assertIsNone(result["revision_key"])
                self.assertNotIn("private changed body", json.dumps(result))

        state = self.state(document, snapshot, ledger)
        result = preview_review(document, self.binding, body_changed, ledger, ledger,
                                trusted=_trust(document), state=state)
        self.assertEqual(result["reasons"], ["supervisor_pin_mismatch"])
        result = preview_review(document, self.binding, snapshot, ledger, ledger,
                                trusted=_trust(document), state={"verified": True})
        self.assertEqual(result["reasons"], ["supervisor_unattested"])
        result = preview_review(document, self.binding, snapshot, ledger, ledger,
                                trusted={"verified": True}, state=state)
        self.assertEqual(result["reasons"], ["collection_unattested"])

    def test_unavailable_or_pending_dependency(self):
        roadmap = json.loads(self.binding.roadmap_bytes)
        dependency_body = "Synthetic prerequisite"
        roadmap["issues"][0]["depends_on"] = [9000]
        roadmap["issues"].append(dict(roadmap["issues"][0], issue=9000, depends_on=[],
                                      body_sha256=sha256(dependency_body.encode()).hexdigest()))
        encoded = json.dumps(roadmap).encode()
        binding = replace(self.binding, roadmap_bytes=encoded,
                          pins=replace(self.binding.pins, roadmap_sha256=sha256(encoded).hexdigest()))
        snapshot, document, ledger = self.snapshot, self.document, self.ledger
        for reason in ("missing_issue", "dependency_pending"):
            result = preview_review(document, binding, snapshot, ledger, ledger,
                                    trusted=_trust(document), state=self.state(document, snapshot, ledger))
            self.assertEqual(result["reasons"], [reason])
            self.assertIsNone(result["supervisor"])
            snapshot = dict(snapshot, issues=snapshot["issues"] + [{
                "issue": 9000, "milestone": "fixture", "body": dependency_body,
                "state": "ready", "attempts": 0,
            }])

    def test_trust_and_replay(self):
        document = self.document
        cases = [
            (None, "collection_unattested"),
            ({"verified": True}, "collection_unattested"),
            (_trust(document, collection_sha256="0" * 64), "collection_unattested"),
            (_trust(document, developer=102), "reviewer_not_independent"),
            (_trust(document, publisher=102), "reviewer_not_independent"),
            (_trust(document, reviewer=104), "reviewer_not_independent"),
            (_trust(document, seen_review_ids=frozenset({document["review"]["id"]})),
             "review_id_replayed"),
            (_trust(document, previous_pr_observed_at="2026-01-01T00:00:46Z"),
             "pr_observation_reordered"),
        ]
        for trust, reason in cases:
            with self.subTest(reason=reason):
                result = inspect_collection(document, trusted=trust)
                self.assertEqual(result["reasons"], [reason])
                self.assertIsNone(result["review_recommendation"])
        document["review"]["reviewer"] = document["pr"]["author"]
        self.assertEqual(inspect_collection(document, trusted=_trust(document))["reasons"],
                         ["reviewer_is_author"])

    def test_pin_scope_chronology_and_ci(self):
        cases = [
            ("review", "target", self.document["target"] | {"base_sha": "f" * 40},
             "review_target_mismatch"),
            ("review", "target", self.document["target"] | {"issue": 9004}, "review_target_mismatch"),
            ("pr", "target", self.document["target"] | {"branch": "fixture/other"}, "pr_target_mismatch"),
            ("review", "changed_files", [{"kind": "modify", "path": "docs/fixture.md",
                                          "previous_path": None}], "diff_scope_mismatch"),
            ("ci", "checks", [{"name": "Python tests", "head_sha": "f" * 40, "status": "success"}],
             "ci_head_mismatch"),
            ("ci", "checks", [], "required_ci_unverified"),
            ("pr", "protected", False, "branch_protection_missing"),
            ("ci", "completed_at", "2026-01-01T00:00:41Z", "collection_time_order"),
            ("ci", "completed_at", "2025-12-31T23:59:49Z", "ci_stale"),
            ("ci", "observed_at", "2026-01-01T00:00:19Z", "ci_time_order"),
        ]
        for role, field, value, reason in cases:
            with self.subTest(reason=reason):
                candidate = deepcopy(self.document)
                candidate[role][field] = value
                result = inspect_collection(candidate, trusted=_trust(candidate))
                self.assertEqual(result["reasons"], [reason])
                self.assertEqual(result["status"], "BLOCKED")
        self.document["ci"] = None
        self.assertEqual(inspect_collection(self.document)["status"], "UNKNOWN")

    def test_rename_checks_both_paths_and_hides_them(self):
        changes = [{"kind": "rename", "path": "docs/fixture.md", "previous_path": ".github/old.md"}]
        for role in ("pr", "review"):
            self.document[role]["changed_files"] = changes
        result = inspect_collection(self.document, trusted=_trust(self.document))
        self.assertEqual(result["reasons"], ["protected_path"])
        self.assertNotIn(".github", json.dumps(result))
        self.document["review"]["changed_files"] = [changes[0] | {"previous_path": "docs/old.md"}]
        self.assertEqual(inspect_collection(self.document)["reasons"], ["diff_scope_mismatch"])

    def test_cli_private_input_redaction_and_injection(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fixture-secret-marker"
            path.write_text(json.dumps(self.document))
            path.chmod(0o600)
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(main([str(path)]), 3)
            report = json.loads(stdout.getvalue())
            self.assertEqual(report["reasons"], ["collection_unattested"])
            self.assertEqual(report["host_validation"], "not_run")
            for value in ("fixture-secret-marker", "src/fixture.py", "fixture-owner", "fixture/issue"):
                self.assertNotIn(value, stdout.getvalue())

            def invalid(candidate):
                stderr = io.StringIO()
                with redirect_stderr(stderr), self.assertRaises(SystemExit) as failure:
                    main([str(candidate)])
                self.assertEqual(failure.exception.code, 2)
                self.assertEqual(stderr.getvalue(), "review-evidence: invalid or unreadable collection\n")

            path.chmod(0o644)
            invalid(path)
            path.chmod(0o600)
            link = Path(directory) / "link"
            link.symlink_to(path)
            invalid(link)
            fifo = Path(directory) / "fifo"
            os.mkfifo(fifo)
            invalid(fifo)
            path.write_text(" " * 16385)
            invalid(path)
            path.write_text('{"schema_version":1,"schema_version":1}')
            invalid(path)
            for field, value in (("verified", True), ("operation", "merge"),
                                 ("source", "fixture-secret-marker")):
                candidate = deepcopy(self.document)
                candidate["review"][field] = value
                path.write_text(json.dumps(candidate))
                invalid(path)

    def test_cli_series_and_atomic_create_only_output(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            first, second, output = (root / name for name in ("first", "second", "report"))
            for path, document in ((first, self.document), (second, self.revised_collection())):
                path.write_text(json.dumps(document))
                path.chmod(0o600)
            args = [str(first), str(second), "--output", str(output)]
            with redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(main(args), 3)
            self.assertEqual(stdout.getvalue(), "")
            data = output.read_text()
            report = json.loads(data)
            self.assertEqual(report["reasons"], ["series_unattested"])
            self.assertEqual([cycle["pr"] for cycle in report["cycles"]], [9002, 9002])
            self.assertEqual(report["cycles"][0]["unknown_fields"], ["policy", "recommendation"])
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("fixture-owner", data)

            for destination in (output, first, root / "missing-dir" / "secret-path"):
                with redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as failure:
                    main([str(first), "--output", str(destination)])
                self.assertEqual(failure.exception.code, 2)
                self.assertEqual(stderr.getvalue(), "review-evidence: report output failed\n")
            self.assertEqual(output.read_text(), data)
            self.assertEqual(json.loads(first.read_text()), self.document)
            self.assertEqual(set(root.iterdir()), {first, second, output})

            with redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(main([str(first), str(second), str(first)]), 1)
            self.assertEqual(json.loads(stdout.getvalue())["reasons"], [
                "pr_observation_reordered", "review_id_replayed", "series_cutoff_reordered",
                "series_head_rollback",
            ])


if __name__ == "__main__":
    unittest.main()
