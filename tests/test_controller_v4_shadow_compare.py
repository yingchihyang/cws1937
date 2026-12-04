"""Authored synthetic observations for issue #44 offline software verification."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from automation.controller_v4.shadow_compare import compare_cycles, main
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
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["authorization"], "NONE")
        self.assertEqual(set(report["host_validation_checks"].values()), {"not_run"})
        accepted, rejected = report["cycles"]
        self.assertEqual(accepted["legacy_head_evidence"]["verdict"], "PASS")
        self.assertEqual(accepted["review_evidence"]["status"], "UNKNOWN")
        self.assertIsNone(accepted["legacy_action"])
        self.assertEqual(accepted["v4_advisory_action"], "STOP")
        self.assertEqual(rejected["cross_source_drift"], ["review_verdict_mismatch"])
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
