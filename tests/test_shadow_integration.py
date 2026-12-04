"""Synthetic issue #32 fixtures. IDs, clocks and SHAs were authored for software verification."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from automation.local_control import Ledger, LedgerError
from automation.local_control.shadow import ingest


OLD = 'a' * 40
NEW = 'b' * 40


class ShadowIntegrationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'canary.sqlite'
        self.ledger = Ledger(self.path)
        self.ledger.init()
        self.enqueue('root')

    def enqueue(self, task_id, dependencies=(), priority=0):
        self.ledger.enqueue(
            task_id, 'Synthetic issue #32 canary task', operation_key=f'enqueue-{task_id}',
            actor='fixture-coordinator', dependencies=dependencies, priority=priority,
        )

    def claim(self, task_id, version):
        self.assertEqual(
            self.ledger.claim_next(
                operation_key=f'claim-{task_id}-{version}', actor='fixture-developer',
            ),
            {'task_id': task_id, 'event_version': version},
        )

    def envelope(self, task_id, version, kind, role, head=OLD, **overrides):
        return {
            'schema_version': 1, 'task_id': task_id, 'expected_version': version,
            'event_type': kind, 'actor': f'fixture-{role}', 'head_sha': head,
            'operation_key': f'event-{task_id}-{version}',
            'observed_at': f'2000-01-01T00:00:{version:02d}Z',
        } | overrides

    def apply(self, envelope, role):
        return ingest(self.ledger, envelope, trusted_actor=f'fixture-{role}', trusted_role=role)

    def finish(self, task_id, version, head):
        for offset, kind, role in (
            (0, 'head_submitted', 'developer'),
            (1, 'head_approved', 'reviewer'),
            (2, 'canary_completed', 'coordinator'),
        ):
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
            self.assertIsNone(self.ledger.claim_next(
                operation_key='while-root-runs', actor='fixture-developer',
            ))
            # Reopen between claim and completion to check durable state.
            self.ledger = Ledger(self.path)
            submitted = self.envelope('root', 1, 'head_submitted', 'developer')
            self.assertEqual(self.apply(submitted, 'developer'), 2)
            self.ledger = Ledger(self.path)
            with self.assertRaisesRegex(LedgerError, 'duplicate shadow event'):
                self.apply(submitted, 'developer')
            self.assertEqual(len(self.ledger.outbox()), 1)
            self.apply(self.envelope('root', 2, 'revision_requested', 'reviewer'), 'reviewer')
            self.claim('root', 4)
            with self.assertRaisesRegex(LedgerError, 'new head'):
                self.apply(self.envelope('root', 4, 'head_submitted', 'developer'), 'developer')
            self.apply(self.envelope('root', 4, 'head_submitted', 'developer', NEW), 'developer')
            with self.assertRaisesRegex(LedgerError, 'stale head SHA'):
                self.apply(self.envelope('root', 5, 'head_approved', 'reviewer'), 'reviewer')
            self.apply(self.envelope('root', 5, 'head_approved', 'reviewer', NEW), 'reviewer')
            completed = self.envelope('root', 6, 'canary_completed', 'coordinator', NEW)
            self.apply(completed, 'coordinator')
            with self.assertRaisesRegex(LedgerError, 'duplicate shadow event'):
                self.apply(completed, 'coordinator')
            self.assertEqual(self.ledger.get('root').approved_sha, NEW)
            for task_id in ('right', 'left', 'join', 'end'):
                self.claim(task_id, 1)
                self.finish(task_id, 1, OLD)
            self.assertEqual(self.ledger.status()['by_state'], {'DONE': 5})
            self.assertEqual(len(self.ledger.outbox()), 6)

    def test_invalid_and_out_of_order_events_do_not_advance(self):
        self.claim('root', 1)
        submitted = self.envelope('root', 1, 'head_submitted', 'developer')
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
        approval = self.envelope('root', 2, 'head_approved', 'reviewer')
        with self.assertRaisesRegex(LedgerError, 'role mismatch'):
            ingest(self.ledger, approval, trusted_actor='fixture-reviewer', trusted_role='developer')
        with self.assertRaisesRegex(LedgerError, 'out-of-order observation time'):
            self.apply(approval | {'observed_at': '2000-01-01T00:00:00Z'}, 'reviewer')
        with self.assertRaisesRegex(LedgerError, 'stale task version'):
            self.apply(approval | {'expected_version': 1}, 'reviewer')
        self.assertEqual(self.ledger.get('root').version, 2)
        self.assertEqual(self.apply(approval, 'reviewer'), 3)
