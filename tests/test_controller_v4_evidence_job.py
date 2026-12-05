"""Synthetic manifest and independent pins for offline policy verification."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import unittest

from automation.controller_v4.evidence_job import JobPins, ReplayState, verify_job


FIXTURE = Path(__file__).parent / "fixtures" / "evidence_job" / "job.json"
FIXTURE_DIGEST = "3545b652621625253827e6f299f9bef76af18307dcf1d9fbf43c0fede94ce68e"
NOW = 1799999999


class EvidenceJobTests(unittest.TestCase):
    def setUp(self):
        self.body = FIXTURE.read_bytes()
        self.pins = JobPins(
            manifest_sha256=FIXTURE_DIGEST,
            repository="example/offline-fixture",
            issue=101,
            pr=102,
            head_sha="a" * 40,
            base_sha="b" * 40,
            owner_id=201,
            reviewer_id=202,
            author_id=203,
            authorization_ref="fixture-authorization",
            protection_sha256="c" * 64,
            sources=(
                ("ci", "fixture-ci"),
                ("controller_action", "fixture-controller_action"),
                ("ledger_and_replay", "fixture-ledger_and_replay"),
                ("lf03b", "fixture-lf03b"),
                ("owner_roadmap", "fixture-owner_roadmap"),
                ("protection", "fixture-protection"),
                ("pull_request", "fixture-pull_request"),
                ("review", "fixture-review"),
            ),
        )
        self.state = ReplayState(self.pins.repository, 0, frozenset())

    def decide(self, **overrides):
        manifest = overrides.pop("manifest", self.body)
        return verify_job(manifest, **(
            dict(pins=self.pins, state=self.state, now=NOW) | overrides
        ))

    def reseal(self, body):
        # Simulated approval of malformed/conflicting bytes isolates policy checks.
        return self.decide(
            manifest=body, pins=replace(self.pins, manifest_sha256=sha256(body).hexdigest()),
        )

    def assert_denied(self, decision, reason):
        self.assertEqual((decision.verdict, decision.reason), ("DENY", reason))
        self.assertIsNone(decision.next_state)
        self.assertEqual(decision.authorization, "NONE")

    def test_sealed_fixture_admission_is_deterministic_and_offline(self):
        decision = self.decide()
        self.assertEqual(decision, self.decide())
        self.assertEqual(decision.verdict, "ADMIT_OFFLINE")
        self.assertEqual(decision.authorization, "NONE")
        self.assertEqual(decision.host_validation, "not_run")
        self.assertEqual(decision.next_state, ReplayState(
            self.pins.repository, 1, frozenset({"fixture-job-1"}),
        ))

    def test_exact_bytes_and_independent_approval_required(self):
        self.assert_denied(self.decide(manifest=self.body + b" "), "approval_digest_mismatch")
        self.assert_denied(self.decide(pins=None), "approval_digest_mismatch")

    def test_expiry_roles_and_pins(self):
        self.assert_denied(self.decide(now=NOW + 1), "expired_or_invalid_clock")
        self.assert_denied(self.decide(now=True), "expired_or_invalid_clock")
        self.assert_denied(self.decide(
            pins=replace(self.pins, author_id=202),
        ), "role_conflict")
        for field, value in (
            ("head_sha", "d" * 40), ("base_sha", "e" * 40), ("owner_id", 999),
            ("reviewer_id", 999), ("authorization_ref", "other-approval"),
            ("protection_sha256", "d" * 64), ("sources", ()),
        ):
            with self.subTest(field=field):
                self.assert_denied(self.decide(
                    pins=replace(self.pins, **{field: value}),
                ), "scope_mismatch")

    def test_caller_restores_replay_state_and_can_revoke_through_watermark(self):
        admitted = self.decide().next_state
        restored = ReplayState(admitted.repository, admitted.watermark, frozenset(admitted.nonces))
        for state in (restored, replace(self.state, watermark=1),
                      replace(self.state, nonces=restored.nonces)):
            self.assert_denied(self.decide(state=state), "replayed_or_revoked")
        self.assert_denied(self.decide(state=None), "replay_state_unavailable")
        self.assert_denied(self.decide(
            state=replace(self.state, repository="example/other"),
        ), "replay_state_unavailable")

    def test_malformed_envelopes(self):
        for body in (
            b"\xff", b"{", b'{"a":1,"a":2}', b"[" * 1500 + b"]" * 1500, b" " * 4097,
        ):
            with self.subTest(prefix=body[:20]):
                self.assert_denied(self.reseal(body), "invalid_manifest")

    def test_non_records_and_utf8_byte_boundary(self):
        self.assert_denied(self.decide(pins={}), "approval_digest_mismatch")
        self.assert_denied(self.decide(state={}), "replay_state_unavailable")
        padded = self.body.ljust(4096, b" ")
        self.assertEqual(self.reseal(padded).verdict, "ADMIT_OFFLINE")
        self.assert_denied(self.reseal(padded + b" "), "invalid_manifest")
        job = json.loads(self.body) | {"nonce": "fixturé"}
        self.assert_denied(self.reseal(json.dumps(job, ensure_ascii=False).encode()),
                           "invalid_manifest")

    def test_disallowed_operations_paths_provenance_and_budgets(self):
        job = json.loads(self.body)
        for override in (
            {"job_kind": "shell"},
            {"command": "ls"},
            {"sources": job["sources"] | {"ci": "../secret"}},
            {"sources": job["sources"] | {"ci": "fixture-unpinned"}},
            {"sources": {}},
            {"provenance": "authenticated"},
            {"max_cycles": 4},
            {"max_cycles": 1},
            {"schema_version": True},
            {"budget": {"wall_seconds": 2}},
            {"budget": job["budget"] | {"requests": 1}},
            {"budget": job["budget"] | {"output_bytes": 65537}},
            {"budget": job["budget"] | {"cpu_seconds": True}},
        ):
            with self.subTest(override=override):
                self.assert_denied(
                    self.reseal(json.dumps(job | override).encode()),
                    "scope_mismatch" if "fixture-unpinned" in override.get("sources", {}).values()
                    else "invalid_manifest",
                )
        self.assertEqual(self.reseal(json.dumps(job | {"max_cycles": 3}).encode()).verdict,
                         "ADMIT_OFFLINE")
