"""Offline v4-03 checks using synthetic observations and simulated host assertions."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from automation.controller_v4.final_gate import OwnerAllowlist, TrustedGate, main, preview_gate
from automation.controller_v4.final_recheck import TrustedRecheck
from automation.controller_v4.review_evidence import (
    TrustedCollection, TrustedSupervisorState, observation_sha256,
)
from automation.controller_v4.synthetic import fixture_roadmap


_FIXTURES = Path(__file__).parent / "fixtures/controller_v4"


def _shift(timestamp, seconds):
    return (datetime.fromisoformat(timestamp) + timedelta(seconds=seconds)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


class FinalGateTests(unittest.TestCase):
    def setUp(self):
        collection = json.loads((_FIXTURES / "review_evidence.json").read_text())
        collection["review"]["decision"] = "APPROVE"
        self.reviewed = {
            "schema_version": 1, "source": "reviewer_readback", "pr_state": "open",
            "protection_sha256": "1" * 64, "collection": collection,
        }
        self.current = deepcopy(self.reviewed)
        self.current["source"] = "publisher_refetch"
        latest = self.current["collection"]
        latest["as_of"] = "2026-01-01T00:00:57Z"
        for role, second in (("pr", 54), ("review", 55), ("ci", 56)):
            latest[role]["observed_at"] = f"2026-01-01T00:00:{second}Z"
        self.binding = fixture_roadmap()
        revision = json.loads((_FIXTURES / "revision.json").read_text())
        self.snapshot = dict(revision["snapshot"], active_prs=[9002])
        self.ledger = dict(revision["current_ledger"], pr=9002, author=101, reviews=[])
        offline = ExitStack()
        self.addCleanup(offline.close)
        for forbidden in ("socket.socket", "subprocess.Popen", "sqlite3.connect", "os.system"):
            offline.enter_context(patch(forbidden, side_effect=AssertionError(forbidden)))

    def trusted(self, ledger=None, **overrides):
        if ledger is None:
            ledger = self.ledger
        reviewed, current = self.reviewed["collection"], self.current["collection"]

        def pin(collection):
            return TrustedCollection(observation_sha256(collection), 101, 103, 102,
                                     frozenset(), None)

        refetch = TrustedRecheck(
            observation_sha256(self.reviewed), observation_sha256(self.current),
            pin(reviewed), pin(current), _shift(current["as_of"], 1), True,
        )
        state = TrustedSupervisorState(observation_sha256(current["target"]),
                                       observation_sha256(self.snapshot),
                                       observation_sha256(ledger))
        host = TrustedGate(refetch, 103, True, observation_sha256(self.ledger), state,
                           self.binding.pins)
        return replace(host, **overrides)

    def evaluate(self, trusted, current_ledger=None):
        return preview_gate(self.reviewed, self.current, self.binding, self.snapshot,
                            self.ledger, self.ledger if current_ledger is None else current_ledger,
                            trusted=trusted)

    def denied(self, reason, trusted, current_ledger=None):
        result = self.evaluate(trusted, current_ledger)
        self.assertEqual((result["reason"], result["decision"], result["action"],
                          result["authorization"]), (reason, "DENY", "STOP", "NONE"))
        self.assertIsNone(result["compare_sha256"])

    def test_owner_allowlist_exact_content_and_both_change_paths(self):
        for view in (self.reviewed, self.current):
            for role in ("pr", "review"):
                view["collection"][role]["changed_files"] = [
                    {"kind": "rename", "path": "docs/new.md", "previous_path": "docs/old.md"},
                    {"kind": "delete", "path": "tests/test_removed.py", "previous_path": None},
                ]
        host = self.trusted()
        paths = ("docs/new.md", "docs/old.md", "tests/test_removed.py")
        allowlist = OwnerAllowlist(host.supervisor.target_sha256, paths)
        before = deepcopy((self.reviewed, self.current, self.snapshot, self.ledger))
        result = self.evaluate(replace(host, allowlist=allowlist))
        self.assertEqual((result["decision"], result["action"], result["authorization"]),
                         ("ELIGIBLE_FOR_FUTURE_ALLOWLIST", "HUMAN_MERGE_GATE", "NONE"))
        self.assertEqual(result["ledger_version"], self.ledger["version"])
        self.assertEqual(result, self.evaluate(replace(host, allowlist=allowlist)))
        self.assertEqual(before, (self.reviewed, self.current, self.snapshot, self.ledger))
        for scope in (None, replace(allowlist, paths=paths[:2]),
                      replace(allowlist, target_sha256="0" * 64)):
            self.assertEqual(self.evaluate(replace(host, allowlist=scope))["decision"],
                             "HUMAN_REQUIRED")

    def test_host_authority_and_evidence_cannot_be_asserted_by_input(self):
        host = self.trusted()
        self.denied("recheck_unattested", {"verified": True})
        self.denied("current_collection_unattested", replace(
            host, recheck=replace(host.recheck, current_collection={"verified": True})))
        self.denied("publisher_identity_unconfirmed", replace(host, publisher_identity=101))
        self.denied("publisher_permission_unconfirmed", replace(
            host, recheck=replace(host.recheck, publisher_permission_confirmed=None)))
        self.denied("reviewer_permission_unconfirmed", replace(host, reviewer_permission_confirmed=None))
        self.denied("owner_roadmap_unattested", replace(host, owner_roadmap_pins=None))
        self.denied("supervisor_unattested", replace(host, supervisor={"verified": True}))
        self.current["collection"]["ci"]["completed_at"] = "2026-01-01T00:00:22Z"
        self.denied("recheck_pin_mismatch", host)

    def test_active_work_ledger_races_and_budgets(self):
        host = self.trusted()
        self.denied("reviewed_ledger_unattested", replace(host, reviewed_ledger_sha256=None))
        for changes in ({"version": 5}, {"pr": 9003}):
            latest = dict(self.ledger, **changes)
            self.denied("supervisor_pin_mismatch", host, latest)
            self.denied("ledger_drift", self.trusted(latest), latest)
        self.snapshot["active_prs"].append(9003)
        self.denied("active_work_mismatch", self.trusted())
        self.snapshot["active_prs"].pop()
        self.snapshot["issues"][0]["body"] = ""
        self.denied("changed_issue_body", self.trusted())
        self.snapshot["issues"][0]["body"] = "Synthetic CLI issue\n"
        self.snapshot["issues"][0]["attempts"] = 2
        self.denied("revision_budget_exhausted", self.trusted())
        self.snapshot["issues"][0]["attempts"] = 1
        self.ledger["revisions"] = 1
        self.denied("revision_budget_exhausted", self.trusted())
        self.ledger["revisions"] = None
        self.denied("revision_budget_unknown", self.trusted())

    def test_two_heads_and_approval_reuse(self):
        roadmap = json.loads(self.binding.roadmap_bytes)
        roadmap["issues"][0]["max_revisions"] = 2
        encoded = json.dumps(roadmap).encode()
        self.binding = replace(self.binding, roadmap_bytes=encoded, pins=replace(
            self.binding.pins, roadmap_sha256=sha256(encoded).hexdigest()))
        for view in (self.reviewed, self.current):
            view["collection"]["review"]["decision"] = "REQUEST_CHANGES"
        revision = self.evaluate(self.trusted())
        self.assertEqual((revision["action"], revision["decision"]), ("REVISE", "DENY"))
        self.assertIsNotNone(revision["revision_key"])
        for view in (self.reviewed, self.current):
            collection = view["collection"]
            collection["as_of"] = _shift(collection["as_of"], 60)
            collection["target"]["head_sha"] = "c" * 40
            for role in ("pr", "review", "ci"):
                collection[role]["target"] = collection["target"].copy()
                collection[role]["observed_at"] = _shift(collection[role]["observed_at"], 60)
            for role, field in (("pr", "pair_since"), ("review", "submitted_at"),
                                ("ci", "completed_at")):
                collection[role][field] = _shift(collection[role][field], 60)
            collection["ci"]["checks"][0]["head_sha"] = "c" * 40
            collection["review"].update(id=9000000002, decision="APPROVE")
        self.denied("ledger_target_mismatch", self.trusted())
        self.ledger.update(head_sha="c" * 40, version=5, revisions=1)
        host = self.trusted()
        result = self.evaluate(host)
        self.assertEqual((result["action"], result["ledger_version"]), ("HUMAN_MERGE_GATE", 5))
        replay = replace(host.recheck.current_collection, seen_review_ids=frozenset({9000000002}))
        self.denied("current_review_id_replayed", replace(
            host, recheck=replace(host.recheck, current_collection=replay)))
        approved = {"id": 9000000002, "reviewer": 102, "head_sha": "c" * 40,
                    "verified": True, "verdict": "APPROVED"}
        self.ledger["reviews"] = [approved, approved]
        self.denied("duplicate_review", self.trusted())
        self.ledger["reviews"] = []
        for field in ("head_sha", "base_sha"):
            target = dict(self.current["collection"]["target"], **{field: "d" * 40})
            self.denied("current_target_mismatch", replace(
                host, supervisor=replace(host.supervisor, target_sha256=observation_sha256(target))))
        for view in (self.reviewed, self.current):
            view["collection"]["review"]["decision"] = "BLOCKED"
        self.denied("reviewed_reviewer_blocked", self.trusted())

    def cli(self, *args, exit_code=None):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            if exit_code is None:
                self.assertEqual(main([str(arg) for arg in args]), 1)
            else:
                with self.assertRaises(SystemExit) as caught:
                    main([str(arg) for arg in args])
                self.assertEqual(caught.exception.code, exit_code)
        return stdout.getvalue(), stderr.getvalue()

    def test_cli_private_redacted_and_create_only(self):
        fixture = {"schema_version": 1, "reviewed": self.reviewed, "current": self.current}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sanitized.json"
            path.touch(mode=0o600)
            path.write_text(json.dumps(fixture))
            stdout, stderr = self.cli(path)
            report = json.loads(stdout)
            self.assertEqual(self.cli(path), (stdout, stderr))
            self.assertEqual((report["decision"], report["host_validation"]), ("DENY", "not_run"))
            self.assertEqual(report["input_sha256"], observation_sha256(fixture))
            self.assertEqual(report["reviewed"]["head_sha"], "a" * 40)
            self.assertTrue(report["comparison"]["base_sha"])
            for private in ("fixture-owner", "fixture/issue", "src/fixture.py", "9000000001"):
                self.assertNotIn(private, stdout)
            output = path.with_name("report.json")
            self.cli(path, "--output", output)
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
            self.assertEqual(output.read_text(), stdout)
            self.cli(path, "--output", output, exit_code=2)
            self.assertEqual(output.read_text(), stdout)
            symlink = path.with_name("link")
            symlink.symlink_to(output)
            self.cli(path, "--output", symlink, exit_code=2)
            self.cli(symlink, exit_code=2)
            fifo = path.with_name("fifo")
            os.mkfifo(fifo, 0o600)
            self.cli(fifo, exit_code=2)
            path.chmod(0o644)
            self.cli(path, exit_code=2)
            path.chmod(0o600)
            for malformed in ('{"secret-value": 1, "secret-value": 2}', " " * 16385,
                              json.dumps(dict(fixture, verified=True))):
                path.write_text(malformed)
                out, err = self.cli(path, exit_code=2)
                self.assertEqual(out, "")
                self.assertNotIn("secret-value", err)
