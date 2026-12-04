"""Synthetic issue #32 fixtures. IDs, clocks and SHAs were authored for software verification."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from automation.local_control import Ledger, LedgerError
from automation.local_control.gateway import FakeTransport, Gateway, ReadResponse, compare_canary
from automation.local_control.shadow import Shadow, ingest


OLD = 'a' * 40
NEW = 'b' * 40


class ShadowIntegrationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'canary.sqlite'
        self.ledger = Ledger(self.path)
        self.ledger.init()
        self.now = 100
        self.reopen()
        self.shadow.init(lease_seconds=10, max_attempts=2)
        self.gateway = Gateway(FakeTransport())
        self.tokens = {}
        self.enqueue('root')

    def reopen(self):
        self.ledger = Ledger(self.path)
        self.shadow = Shadow(self.ledger, clock=lambda: self.now)

    def enqueue(self, task_id, dependencies=(), priority=0):
        self.ledger.enqueue(
            task_id, 'Synthetic issue #32 canary task', operation_key=f'enqueue-{task_id}',
            actor='fixture-coordinator', dependencies=dependencies, priority=priority,
        )

    def claim(self, task_id, version):
        result = self.shadow.claim_next(
            operation_key=f'claim-{task_id}-{version}', owner='fixture-developer',
        )
        self.assertEqual((result['task_id'], result['event_version']), (task_id, version))
        self.tokens[task_id, 'developer'] = result['lease_token']

    def claim_review(self, task_id, version):
        self.tokens[task_id, 'reviewer'] = self.shadow.claim_review(
            task_id, owner='fixture-reviewer', expected_version=version,
        )

    def envelope(self, task_id, version, kind, role, head=OLD, **overrides):
        return {
            'schema_version': 1, 'task_id': task_id, 'expected_version': version,
            'event_type': kind, 'actor': f'fixture-{role}', 'head_sha': head,
            'operation_key': f'event-{task_id}-{version}',
            'observed_at': f'2000-01-01T00:00:{version:02d}Z',
        } | overrides

    def apply(self, envelope, role):
        evidence = None
        if envelope['event_type'] == 'head_submitted':
            evidence = {'head_sha': envelope['head_sha'], 'passed': True, 'fixture': 'issue-32-dag'}
        return self.shadow.ingest(
            envelope, trusted_actor=f'fixture-{role}', trusted_role=role,
            lease_token=self.tokens.get((envelope['task_id'], role)), test_evidence=evidence,
        )

    def recover(self, task_id, version, completion, *, owner='fixture-developer'):
        return self.shadow.recover(
            task_id, coordinator='fixture-coordinator', owner=owner,
            expected_version=version, operation_key=f'recover-{task_id}-{version}',
            completion=completion,
        )

    def finish(self, task_id, version, head):
        for offset, kind, role in (
            (0, 'head_submitted', 'developer'),
            (1, 'head_approved', 'reviewer'),
            (2, 'canary_completed', 'coordinator'),
        ):
            if role == 'reviewer':
                self.claim_review(task_id, version + offset)
            event = self.envelope(task_id, version + offset, kind, role, head)
            self.assertEqual(self.apply(event, role), version + offset + 1)
        task = self.ledger.get(task_id)
        self.assertEqual((task.status, task.approved_sha), ('DONE', head))

    def test_offline_dag_and_revision_with_reopened_ledger(self):
        with patch('socket.socket', side_effect=AssertionError('unexpected network')):
            self.enqueue('left', ('root',))
            self.enqueue('right', ('root',), priority=1)
            self.enqueue('join', ('left', 'right'), priority=2)
            self.enqueue('end', ('join',), priority=3)
            self.claim('root', 1)
            self.assertIsNone(self.shadow.claim_next(
                operation_key='while-root-runs', owner='fixture-developer',
            ))
            submitted = self.envelope('root', 1, 'head_submitted', 'developer')
            self.now += 5
            deadline = self.shadow.heartbeat(
                'root', owner='fixture-developer', token=self.tokens['root', 'developer'],
            )
            self.reopen()
            status = json.loads(self.shadow.status_json('root', gateway=self.gateway))
            self.assertEqual(status['worker_lease']['deadline'], deadline)
            self.assertNotIn('token', status['worker_lease'])
            with self.assertRaisesRegex(LedgerError, 'has not expired'):
                self.recover('root', 1, 'confirmed_no_external_effects')
            self.now = deadline
            with self.assertRaisesRegex(LedgerError, 'expired'):
                self.apply(submitted, 'developer')
            with self.assertRaisesRegex(LedgerError, 'require a worker lease'):
                ingest(self.ledger, submitted, trusted_actor='fixture-developer',
                       trusted_role='developer')
            token = self.recover('root', 1, 'confirmed_no_external_effects')
            with self.assertRaisesRegex(LedgerError, 'stale task version'):
                self.apply(submitted, 'developer')
            submitted = self.envelope('root', 2, 'head_submitted', 'developer')
            with self.assertRaisesRegex(LedgerError, 'stale or expired'):
                self.apply(submitted, 'developer')
            self.tokens['root', 'developer'] = token
            self.assertEqual(self.apply(submitted, 'developer'), 3)
            self.reopen()
            with self.assertRaisesRegex(LedgerError, 'duplicate shadow event'):
                self.apply(submitted, 'developer')
            self.assertEqual(len(self.ledger.outbox()), 1)
            self.claim_review('root', 3)
            self.apply(self.envelope('root', 3, 'revision_requested', 'reviewer'), 'reviewer')
            self.claim('root', 5)
            with self.assertRaisesRegex(LedgerError, 'new head'):
                self.apply(self.envelope('root', 5, 'head_submitted', 'developer'), 'developer')
            self.apply(self.envelope('root', 5, 'head_submitted', 'developer', NEW), 'developer')
            self.claim_review('root', 6)
            with self.assertRaisesRegex(LedgerError, 'stale head SHA'):
                self.apply(self.envelope('root', 6, 'head_approved', 'reviewer'), 'reviewer')
            self.apply(self.envelope('root', 6, 'head_approved', 'reviewer', NEW), 'reviewer')
            completed = self.envelope('root', 7, 'canary_completed', 'coordinator', NEW)
            self.apply(completed, 'coordinator')
            with self.assertRaisesRegex(LedgerError, 'duplicate shadow event'):
                self.apply(completed, 'coordinator')
            self.assertEqual(self.ledger.get('root').approved_sha, NEW)
            for task_id in ('right', 'left', 'join', 'end'):
                self.claim(task_id, 1)
                self.finish(task_id, 1, OLD)
            self.assertEqual(self.ledger.status()['by_state'], {'DONE': 5})
            self.assertEqual(len(self.ledger.outbox()), 6)
            snapshot = self.shadow.status_json('root', gateway=self.gateway)
            legacy = {'task_id': 'root', 'head_sha': NEW, 'status': 'DONE',
                      'review': 'head_approved', 'provenance': 'synthetic'}
            comparison = compare_canary(snapshot, legacy)
            self.assertTrue(comparison['status_matches'])
            self.assertTrue(comparison['review_matches'])
            self.assertIsNone(compare_canary(snapshot, legacy | {'head_sha': OLD})['review_matches'])
            self.assertEqual(json.loads(snapshot)['outbox_backlog'], 6)
            self.assertEqual(comparison['github']['request_count'], 0)
            self.assertEqual(self.gateway.transport.calls, [])

    def test_expired_review_with_unknown_completion_blocks_after_restart(self):
        self.claim('root', 1)
        self.apply(self.envelope('root', 1, 'head_submitted', 'developer'), 'developer')
        self.claim_review('root', 2)
        self.now += 10
        self.reopen()
        approval = self.envelope('root', 2, 'head_approved', 'reviewer')
        with self.assertRaisesRegex(LedgerError, 'expired'):
            self.apply(approval, 'reviewer')
        self.assertIsNone(self.recover('root', 2, 'unknown'))
        with self.assertRaisesRegex(LedgerError, 'stale recovery'):
            self.recover('root', 2, 'confirmed_no_external_effects')
        with self.assertRaisesRegex(LedgerError, 'stale task version'):
            self.apply(approval, 'reviewer')
        status = json.loads(self.shadow.status_json('root', gateway=self.gateway))
        self.assertEqual(status['task']['status'], 'BLOCKED')
        self.assertEqual(status['task']['blocked_reason'], 'unknown_completion')
        self.assertIsNone(status['worker_lease'])
        self.assertIsNone(status['latest_review'])
        self.assertEqual(status['outbox_backlog'], 1)

    def test_attempt_budget_survives_restart(self):
        self.claim('root', 1)
        self.now += 10
        self.assertIsNotNone(self.recover('root', 1, 'confirmed_no_external_effects'))
        self.reopen()
        self.now += 10
        self.assertIsNone(self.recover('root', 2, 'confirmed_no_external_effects'))
        self.assertEqual(self.ledger.get('root').blocked_reason, 'worker_attempt_budget_exhausted')
        self.assertEqual(self.ledger.outbox(), [])

    def test_expired_review_can_retry_only_with_new_lease(self):
        self.claim('root', 1)
        self.apply(self.envelope('root', 1, 'head_submitted', 'developer'), 'developer')
        self.claim_review('root', 2)
        self.now += 10
        self.reopen()
        token = self.recover('root', 2, 'confirmed_no_external_effects', owner='fixture-reviewer')
        approval = self.envelope('root', 3, 'head_approved', 'reviewer')
        with self.assertRaisesRegex(LedgerError, 'stale or expired'):
            self.apply(approval, 'reviewer')
        self.tokens['root', 'reviewer'] = token
        self.assertEqual(self.apply(approval, 'reviewer'), 4)
        self.assertEqual(self.ledger.get('root').approved_sha, OLD)
        self.assertEqual(len(self.ledger.outbox()), 1)

    def test_invalid_and_out_of_order_events_do_not_advance(self):
        self.claim('root', 1)
        submitted = self.envelope('root', 1, 'head_submitted', 'developer')
        with self.assertRaisesRegex(LedgerError, 'passing synthetic tests'):
            self.shadow.ingest(
                submitted, trusted_actor='fixture-developer', trusted_role='developer',
                lease_token=self.tokens['root', 'developer'],
                test_evidence={'head_sha': NEW, 'passed': True, 'fixture': 'issue-32-dag'},
            )
        for changes in (
            {'extra': 'untrusted report'},
            {'schema_version': True},
            {'schema_version': 2},
            {'event_type': []},
            {'actor': 'fixture-reviewer'},
            {'observed_at': '2000-02-30T00:00:01Z'},
            {'observed_at': '2000-01-01T01:00:01+01:00'},
            {'head_sha': 'bad'},
            {'head_sha': None},
            {'expected_version': True},
        ):
            with self.subTest(changes=changes), self.assertRaises(LedgerError):
                self.apply(submitted | changes, 'developer')
        with self.assertRaisesRegex(LedgerError, 'stale task version'):
            self.apply(submitted | {'expected_version': 2}, 'developer')
        self.assertEqual(self.ledger.get('root').version, 1)
        self.assertEqual(self.ledger.outbox(), [])
        self.apply(submitted, 'developer')
        self.claim_review('root', 2)
        approval = self.envelope('root', 2, 'head_approved', 'reviewer')
        with self.assertRaisesRegex(LedgerError, 'role mismatch'):
            ingest(self.ledger, approval, trusted_actor='fixture-reviewer', trusted_role='developer')
        with self.assertRaisesRegex(LedgerError, 'out-of-order observation time'):
            self.apply(approval | {'observed_at': '2000-01-01T00:00:00Z'}, 'reviewer')
        with self.assertRaisesRegex(LedgerError, 'stale task version'):
            self.apply(approval | {'expected_version': 1}, 'reviewer')
        self.assertEqual(self.ledger.get('root').version, 2)
        self.assertEqual(self.apply(approval, 'reviewer'), 3)

    def test_gateway_cache_and_measured_request_budget(self):
        transport = FakeTransport([
            ReadResponse(200, {'head_sha': OLD}, etag='"one"', rate_remaining=3),
            ReadResponse(304),
            ReadResponse(429, retry_after_seconds=5),
            ReadResponse(200, {'head_sha': NEW}, etag='"two"', rate_remaining=0,
                         rate_reset_at=120),
            ReadResponse(304),
        ])
        gateway = Gateway(transport, clock=lambda: self.now)
        self.assertEqual(gateway.reconcile('pr')['state'], 'refreshed')
        cached = gateway.reconcile('pr')
        self.assertEqual(cached['state'], 'revalidated')
        cached['observation']['head_sha'] = NEW
        self.assertEqual(gateway.reconcile('pr')['http_status'], 429)
        self.assertEqual(gateway.reconcile('pr'), {
            'state': 'deferred', 'observation': {'head_sha': OLD},
        })
        self.now += 5
        self.assertEqual(gateway.reconcile('pr')['observation']['head_sha'], NEW)
        self.assertEqual(gateway.reconcile('pr')['state'], 'deferred')
        self.now = 120
        self.assertEqual(gateway.reconcile('pr')['state'], 'revalidated')
        self.assertEqual(transport.calls, [
            ('pr', None), ('pr', '"one"'), ('pr', '"one"'), ('pr', '"one"'), ('pr', '"two"'),
        ])
        status = json.loads(self.shadow.status_json('root', gateway=gateway))
        self.assertEqual(status['github']['request_count'], 5)
        self.assertEqual(status['github']['transport'], 'fake')
