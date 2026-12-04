"""Authored fictional observations exercise offline review, never host authority."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from copy import deepcopy
from dataclasses import replace
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from automation.controller_v4.review_evidence import (
    TrustedCollection,
    inspect_collection,
    main,
    observation_sha256,
)


_FIXTURE = Path(__file__).parent / "fixtures/controller_v4/review_evidence.json"


def _trust(document, **changes):
    simulated = TrustedCollection(observation_sha256(document), 101, 103, 102, frozenset(), None)
    return replace(simulated, **changes)


class ReviewEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.document = json.loads(_FIXTURE.read_text())
        offline = ExitStack()
        self.addCleanup(offline.close)
        for forbidden in ("socket.socket", "subprocess.Popen", "sqlite3.connect", "os.system"):
            offline.enter_context(patch(forbidden, side_effect=AssertionError(forbidden)))

    def test_two_head_review_and_old_approval_invalidation(self):
        first = inspect_collection(self.document, trusted=_trust(self.document))
        self.assertEqual((first["status"], first["review_recommendation"]), ("PASS", "REQUEST_CHANGES"))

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
        host = _trust(revised, seen_review_ids=frozenset({self.document["review"]["id"]}),
                      previous_pr_observed_at=self.document["pr"]["observed_at"])
        approval = inspect_collection(revised, trusted=host)
        self.assertEqual((approval["status"], approval["policy"]["decision"]), ("PASS", "HUMAN_REQUIRED"))
        self.assertEqual(approval["authorization"], "NONE")
        self.assertEqual(approval["reasons"], ["human_merge_required"])
        self.assertEqual(approval, inspect_collection(revised, trusted=host))

        revised["target"]["head_sha"] = "d" * 40
        self.assertEqual(inspect_collection(revised, trusted=host)["reasons"], ["pr_target_mismatch"])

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


if __name__ == "__main__":
    unittest.main()
