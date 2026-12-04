"""Synthetic software fixtures authored for issue #30.

Actor names, operation keys and repeated hexadecimal strings are fabricated
to exercise the ledger. They represent no historical or repository data.
"""

import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from automation.local_control import Ledger, LedgerError, SCHEMA_VERSION


OLD = 'a' * 40
NEW = 'b' * 40


class LocalControlTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'fixture.sqlite'
        self.ledger = Ledger(self.path)
        self.ledger.init()
        self.ledger.enqueue(
            'fixture', 'synthetic review lifecycle', operation_key='enqueue',
            actor='fixture-agent', max_revisions=1,
        )

    def move(self, target, version, head=None, *, key=None):
        return self.ledger.transition(
            'fixture', target, expected_version=version, head_sha=head,
            operation_key=key or f'fixture-{version}', actor='fixture-actor',
        )

    def test_revision_and_sha_pinned_completion(self):
        with patch('socket.socket', side_effect=AssertionError('unexpected network')):
            self.move('RUNNING', 0)
            self.move('REVIEW', 1, OLD)
            self.move('REVISION', 2, OLD)
            self.move('RUNNING', 3)
            with self.assertRaisesRegex(LedgerError, 'new head'):
                self.move('REVIEW', 4, OLD)
            self.move('REVIEW', 4, NEW)
            with self.assertRaisesRegex(LedgerError, 'stale task version'):
                self.move('APPROVED', 2, OLD, key='delayed-review')
            with self.assertRaisesRegex(LedgerError, 'stale head SHA'):
                self.move('APPROVED', 5, OLD)
            self.move('APPROVED', 5, NEW)
            with self.assertRaisesRegex(LedgerError, 'stale head SHA'):
                self.move('DONE', 6, OLD)
            self.move('DONE', 6, NEW)
            self.assertEqual(self.ledger.get('fixture').approved_sha, NEW)
            self.assertEqual(self.ledger.get('fixture').status, 'DONE')

    def test_revision_budget_blocks_next_request(self):
        self.move('RUNNING', 0)
        self.move('REVIEW', 1, OLD)
        self.move('REVISION', 2, OLD)
        self.move('RUNNING', 3)
        self.move('REVIEW', 4, NEW)
        self.move('REVISION', 5, NEW)
        task = self.ledger.get('fixture')
        self.assertEqual((task.status, task.blocked_reason, task.revisions),
                         ('BLOCKED', 'revision_budget_exhausted', 1))
        with self.assertRaisesRegex(LedgerError, 'illegal transition'):
            self.move('RUNNING', 6)

    def test_invalid_requests_leave_version_unchanged(self):
        with self.assertRaisesRegex(LedgerError, 'illegal transition'):
            self.move('DONE', 0, OLD)
        with self.assertRaisesRegex(LedgerError, 'invalid head SHA'):
            self.move('RUNNING', 0, 'not-a-sha')
        with self.assertRaisesRegex(LedgerError, 'unknown task'):
            self.ledger.get('missing')
        self.assertEqual(self.ledger.get('fixture').version, 0)

    def test_cli_retry_in_new_process(self):
        self.move('RUNNING', 0)
        self.move('REVIEW', 1, OLD)
        command = [sys.executable, '-m', 'automation.local_control', '--db', str(self.path)]
        result = subprocess.check_output(command + [
            'transition', 'fixture', 'RUNNING', '--expected-version', '0',
            '--actor', 'fixture-actor', '--operation-key', 'fixture-0',
        ], text=True)
        self.assertEqual(json.loads(result), {'event_version': 1})
        result = subprocess.check_output(command + ['status', 'fixture', '--json'], text=True)
        self.assertEqual(json.loads(result)['status'], 'REVIEW')
        with self.assertRaisesRegex(LedgerError, 'already used'):
            self.move('REVISION', 2, OLD, key='fixture-0')
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0], 3)

    def test_rollback_on_event_write_failure(self):
        with patch.object(Ledger, '_record', side_effect=sqlite3.IntegrityError('fixture')):
            with self.assertRaises(sqlite3.IntegrityError):
                self.move('RUNNING', 0)
        self.assertEqual(self.ledger.get('fixture').status, 'QUEUED')
        self.assertEqual(self.move('RUNNING', 0), 1)

    def test_concurrent_explicit_transition_has_one_winner(self):
        command = [
            sys.executable, '-m', 'automation.local_control', '--db', str(self.path),
            'transition', 'fixture', 'RUNNING', '--expected-version', '0',
            '--actor', 'fixture-actor', '--operation-key',
        ]
        with subprocess.Popen(command + ['first'], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as first:
            second = subprocess.run(command + ['second'], capture_output=True, text=True)
            stdout, stderr = first.communicate(timeout=10)
        self.assertCountEqual(
            [(first.returncode, stdout, stderr), (second.returncode, second.stdout, second.stderr)],
            [(0, '{"event_version": 1}\n', ''), (1, '', 'stale task version\n')],
        )

    def test_version_wal_and_immutable_events(self):
        self.ledger.init()
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
            for statement in ('UPDATE events SET actor = ? WHERE version = 0',
                              'DELETE FROM events WHERE actor = ?'):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'append-only'):
                    db.execute(statement, ('fixture-agent',))
            db.execute('PRAGMA user_version = 99')
        with self.assertRaisesRegex(LedgerError, 'unsupported ledger schema version 99'):
            self.ledger.init()

    def test_init_refuses_unrelated_database_and_symlink(self):
        other = self.path.with_name('other.sqlite')
        with sqlite3.connect(other) as db:
            db.execute('CREATE TABLE unrelated (id INTEGER)')
        with self.assertRaisesRegex(LedgerError, 'unsupported ledger schema version 0'):
            Ledger(other).init()
        alias = self.path.with_name('alias.sqlite')
        alias.symlink_to(self.path)
        with self.assertRaisesRegex(LedgerError, 'regular database file'):
            Ledger(alias).init()
