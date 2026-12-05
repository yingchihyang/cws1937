"""Synthetic software verification for the private offline evidence worker."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from automation.controller_v4.evidence_job import JobPins, ReplayState
from automation.controller_v4.evidence_worker import (
    FixtureApproval, FixtureSources, ReplayControl, SealedFixtures,
    initialize_fixture_store, run_fixture_job,
)
from test_controller_v4_evidence_job import FIXTURE, NOW
from test_controller_v4_shadow_compare import integrated_fixture


class EvidenceWorkerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("automation.controller_v4.shadow_spool._ROOT_UID",
                                Path("/").stat().st_uid))
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        cycle, handoff = integrated_fixture()
        target = cycle["review_collection"]["target"]
        self.job = json.loads(FIXTURE.read_bytes())
        self.job.update({key: target[key] for key in ("repository", "issue", "pr",
                                                      "head_sha", "base_sha")})
        self.job.update(reviewer_id=102, protection_sha256="1" * 64)
        self.job["budget"]["rss_bytes"] = 128 * 1024 * 1024
        self.bundle = json.dumps([cycle, None]).encode()
        self.handoffs = (handoff, None)
        self.floor = ReplayState(self.job["repository"], 0, frozenset())
        self.control = ReplayControl(self.floor)
        initialize_fixture_store(self.directory, self.floor.repository)
        self.state = self.directory / "replay.json"

    def seal(self, **overrides):
        job = self.job | overrides
        manifest = json.dumps(job).encode()
        digest = sha256(manifest).hexdigest()
        fields = ("repository", "issue", "pr", "head_sha", "base_sha", "owner_id",
                  "reviewer_id", "authorization_ref", "protection_sha256")
        pins = JobPins(digest, **{key: job[key] for key in fields}, author_id=101,
                       sources=tuple(sorted(job["sources"].items())))
        approval = FixtureApproval(pins, NOW - 1, NOW + 1)
        source = FixtureSources(pins.sources, sha256(self.bundle).hexdigest(), self.handoffs)
        trust = SealedFixtures(job["owner_id"], (approval,), ((digest, source),), self.control)
        return manifest, trust

    def execute(self, manifest, trust, *, bundle=None, path=None):
        return run_fixture_job(manifest, self.bundle if bundle is None else bundle,
                               trust=trust, path=self.directory if path is None else path, now=NOW)

    def test_collection_private_redacted_deterministic_and_replay_safe(self):
        manifest, trust = self.seal()
        with ExitStack() as stack:
            for name in ("socket.socket", "subprocess.Popen", "sqlite3.connect", "os.system"):
                stack.enter_context(patch(name, side_effect=AssertionError(name)))
            self.assertEqual(self.execute(manifest, trust).verdict, "COLLECTED_OFFLINE")
        report_path, = self.directory.glob("report-*.json")
        self.assertEqual(report_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        encoded = report_path.read_bytes()
        self.assertNotIn(b"fixture-private.txt", encoded)
        self.assertNotIn(b"fixture-worker", encoded)
        report = json.loads(encoded)
        checksum = report.pop("report_sha256")
        canonical = json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n"
        self.assertEqual(checksum, sha256(canonical.encode()).hexdigest())
        self.assertEqual(report["source_authentication"], "UNKNOWN")
        self.assertEqual(report["authorization"], "NONE")
        self.assertEqual(report["host_validation"], "not_run")
        first, missing = report["cycles"]
        self.assertEqual(first["ci_identity"]["run_id"], 123)
        self.assertEqual(first["ci_identity"]["checks"][0]["id"], 456)
        self.assertEqual(first["ledger"]["version"], 4)
        self.assertIsNotNone(first["owner_roadmap"])
        self.assertIsNotNone(first["branch_protection"])
        self.assertIsNone(missing["captured_utc"])
        self.assertEqual(self.execute(manifest, trust).reason, "replayed_or_revoked")
        second = Path(self.enterContext(TemporaryDirectory()))
        initialize_fixture_store(second, self.floor.repository)
        self.assertEqual(self.execute(manifest, trust, path=second).verdict, "COLLECTED_OFFLINE")
        self.assertEqual(encoded, (second / report_path.name).read_bytes())

    def test_missing_rollback_and_cancellation(self):
        manifest, trust = self.seal()
        initial = self.state.read_bytes()
        self.assertEqual(self.execute(manifest, trust).verdict, "COLLECTED_OFFLINE")
        self.state.write_bytes(initial)
        anchored = replace(trust, control=ReplayControl(
            ReplayState(self.floor.repository, 1, frozenset({"fixture-job-1"}))))
        self.assertEqual(self.execute(manifest, anchored).reason, "replay_state_unavailable")
        cancelled = replace(trust, control=ReplayControl(self.floor, cancelled_through=2))
        self.assertEqual(self.execute(manifest, cancelled).reason, "replayed_or_revoked")
        self.assertEqual(json.loads(self.state.read_bytes())["watermark"], 2)
        self.assertEqual(self.execute(manifest, trust).reason, "replayed_or_revoked")
        self.state.unlink()
        self.assertEqual(self.execute(manifest, trust).verdict, "DENY")
        self.assertFalse(self.state.exists())

    def test_concurrent_claim_and_private_report_collision(self):
        manifest, trust = self.seal()
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: self.execute(manifest, trust).verdict, range(2)))
        self.assertCountEqual(outcomes, ["COLLECTED_OFFLINE", "DENY"])
        manifest, trust = self.seal(nonce="fixture-job-2", watermark=2)
        name = "report-" + sha256(manifest).hexdigest() + ".json"
        (self.directory / name).symlink_to(self.state)
        self.assertEqual(self.execute(manifest, trust).verdict, "DENY")
        self.assertEqual(self.execute(manifest, trust).reason, "replayed_or_revoked")
        self.assertEqual(json.loads(self.state.read_bytes())["watermark"], 2)

    def test_trust_and_role_failures_do_not_claim_job(self):
        manifest, trust = self.seal()
        approval, = trust.approvals
        for untrusted in (
            replace(trust, approvals=()), replace(trust, owner_id=999),
            replace(trust, approvals=(replace(approval, expires_at=NOW),)),
            replace(trust, approvals=(replace(approval, revoked=True),)),
            replace(trust, catalog=()), approval.pins,
        ):
            with self.subTest(untrusted=type(untrusted)):
                self.assertEqual(self.execute(manifest, untrusted).verdict, "DENY")
        self.assertEqual(self.execute(manifest + b" ", trust).verdict, "DENY")
        self.assertEqual(self.execute(manifest, trust, bundle=self.bundle + b" ").verdict, "DENY")
        for overrides in ({"reviewer_id": 101}, {"output_path": "/tmp/external.json"},
                          {"job_kind": "shell"}, {"base_sha": "f" * 40}):
            self.assertEqual(self.execute(*self.seal(**overrides)).verdict, "DENY")
        self.assertEqual(json.loads(self.state.read_bytes())["watermark"], 0)

    def test_three_slots_and_failed_commit_do_not_collect_early(self):
        cycles = json.loads(self.bundle) + [None]
        self.bundle = json.dumps(cycles).encode()
        self.handoffs += (None,)
        manifest, trust = self.seal(max_cycles=3)
        worker = "automation.controller_v4.evidence_worker"
        with patch(worker + ".os.replace", side_effect=OSError("private detail")), patch(
            worker + "._OPERATIONS", {self.job["job_kind"]: Mock(
                side_effect=AssertionError("collection before commit"))},
        ):
            self.assertEqual(self.execute(manifest, trust).reason, "fixture_job_unavailable")
        self.assertEqual(json.loads(self.state.read_bytes())["watermark"], 0)
        self.assertEqual(self.execute(manifest, trust).verdict, "COLLECTED_OFFLINE")
        report_path, = self.directory.glob("report-*.json")
        self.assertEqual(len(json.loads(report_path.read_bytes())["cycles"]), 3)

    def test_budget_and_unsafe_store(self):
        manifest, trust = self.seal()
        with patch("automation.controller_v4.evidence_worker.monotonic", side_effect=[0, 61]):
            self.assertEqual(self.execute(manifest, trust).reason, "fixture_resource_budget")
        alias = self.directory / "alias"
        alias.symlink_to(self.directory, target_is_directory=True)
        self.assertEqual(self.execute(manifest, trust, path=alias).verdict, "DENY")
        self.state.chmod(0o644)
        self.assertEqual(self.execute(manifest, trust).verdict, "DENY")
        self.state.chmod(0o600)
        limited = self.seal(budget=self.job["budget"] | {"output_bytes": 1})
        self.assertEqual(self.execute(*limited).reason, "fixture_output_budget")
        self.assertEqual(self.execute(*limited).reason, "replayed_or_revoked")
        self.assertEqual(list(self.directory.glob("report-*.json")), [])
