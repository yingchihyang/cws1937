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

from automation.local_control import Ledger, LedgerError, SCHEMA_VERSION, _APPLICATION_ID, _SCHEMA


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

    def test_concurrent_scheduler_claim_has_one_winner_and_replays_after_restart(self):
        command = [
            sys.executable, '-m', 'automation.local_control', '--db', str(self.path),
            'next', '--actor', 'fixture-actor', '--operation-key',
        ]
        with subprocess.Popen(command + ['first'], stdout=subprocess.PIPE, text=True) as first:
            other = subprocess.check_output(command + ['second'], text=True, timeout=10)
            initial, _ = first.communicate(timeout=10)
            self.assertEqual(first.returncode, 0)
        claim = {'task_id': 'fixture', 'event_version': 1}
        self.assertCountEqual([json.loads(initial), json.loads(other)], [claim, None])
        winner = 'first' if json.loads(initial) else 'second'
        self.move('REVIEW', 1, OLD)
        self.assertEqual(json.loads(subprocess.check_output(command + [winner], text=True)), claim)
        with self.assertRaisesRegex(LedgerError, 'already used'):
            self.ledger.claim_next(actor='different-actor', operation_key=winner)

    def test_interrupted_claim_leaves_task_available(self):
        script = """
import os
import sys
from automation.local_control import Ledger

class InterruptedLedger(Ledger):
    @staticmethod
    def _record(*args):
        Ledger._record(*args)
        os._exit(73)

InterruptedLedger(sys.argv[1]).claim_next(actor='fixture', operation_key='interrupted')
"""
        child = subprocess.run([sys.executable, '-c', script, str(self.path)], timeout=10)
        self.assertEqual(child.returncode, 73)
        reopened = Ledger(self.path)
        self.assertEqual(reopened.get('fixture').status, 'QUEUED')
        self.assertEqual(
            reopened.claim_next(actor='fixture', operation_key='interrupted'),
            {'task_id': 'fixture', 'event_version': 1},
        )

    def test_cli_dependencies_summary_and_outbox(self):
        command = [sys.executable, '-m', 'automation.local_control', '--db', str(self.path)]

        def run(*args):
            return json.loads(subprocess.check_output(command + list(args), text=True, timeout=10))

        run('enqueue', 'child', 'synthetic', '--depends-on', 'fixture', '--priority', '5',
            '--actor', 'fixture', '--operation-key', 'child')
        self.assertEqual(run('status', '--json')['pending'], 2)
        self.assertEqual(run('next', '--actor', 'fixture', '--operation-key', 'start')['task_id'],
                         'fixture')
        run('transition', 'fixture', 'REVIEW', '--expected-version', '1', '--head-sha', OLD,
            '--request-sync', '--actor', 'fixture', '--operation-key', 'review')
        self.assertEqual(run('outbox', '--json', '--limit', '1')[0]['payload']['head_sha'], OLD)

    def test_dependency_refusals(self):
        def enqueue(dependencies):
            return self.ledger.enqueue('child', 'synthetic', dependencies=dependencies,
                                       actor='fixture', operation_key='child')

        with self.assertRaisesRegex(LedgerError, 'missing prerequisite'):
            enqueue(['missing'])
        with self.assertRaisesRegex(LedgerError, 'dependency cycle'):
            enqueue(['child'])
        with self.assertRaisesRegex(LedgerError, 'invalid dependencies'):
            enqueue('["fixture"')
        enqueue(['fixture'])
        with self.assertRaisesRegex(LedgerError, 'unfinished prerequisites'):
            self.ledger.transition('child', 'RUNNING', expected_version=0,
                                   actor='fixture', operation_key='bypass')
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO dependencies VALUES ('fixture', 'child')")
        with self.assertRaisesRegex(LedgerError, 'dependency cycle'):
            self.ledger.claim_next(actor='fixture', operation_key='cycle')
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE dependencies SET prerequisite_id = 'missing' WHERE task_id = 'fixture'")
        with self.assertRaisesRegex(LedgerError, 'missing prerequisite'):
            self.ledger.status()
        self.assertEqual(self.ledger.get('fixture').version, 0)

    def test_five_task_dag_and_revision_offline(self):
        with patch('socket.socket', side_effect=AssertionError('unexpected network')):
            for task, prerequisites, priority in (
                ('beta', ['fixture'], 1), ('alpha', ['fixture'], 1),
                ('gamma', ['beta'], 2), ('final', ['alpha', 'gamma'], 3),
            ):
                self.ledger.enqueue(task, 'synthetic', dependencies=prerequisites,
                                    priority=priority, actor='fixture', operation_key=f'add-{task}')
            self.assertEqual(self.ledger.status()['pending'], 5)
            for task in ('fixture', 'beta', 'gamma', 'alpha', 'final'):
                self.assertEqual(self.ledger.status()['next_action'], {'action': 'claim', 'task_id': task})
                version = self.ledger.claim_next(actor='fixture', operation_key=f'claim-{task}')
                self.assertEqual(version, {'task_id': task, 'event_version': 1})
                self.assertEqual(self.ledger.status()['running'], 1)

                def move(target, version, head, *, sync=False):
                    return self.ledger.transition(
                        task, target, expected_version=version, head_sha=head, request_sync=sync,
                        actor='fixture', operation_key=f'{task}-{version}',
                    )

                version = move('REVIEW', 1, OLD)
                head = OLD
                if task == 'fixture':
                    self.assertEqual(self.ledger.status()['next_action']['reason'],
                                     'unfinished_prerequisites')
                    self.assertIsNone(self.ledger.claim_next(actor='fixture', operation_key='empty'))
                    move('REVISION', version, OLD)
                    self.assertEqual(
                        self.ledger.claim_next(actor='fixture', operation_key='empty'),
                        {'task_id': task, 'event_version': 4},
                    )
                    head = NEW
                    version = move('REVIEW', 4, head)
                    with self.assertRaisesRegex(LedgerError, 'stale head SHA'):
                        move('APPROVED', version, OLD, sync=True)
                version = move('APPROVED', version, head)
                move('DONE', version, head, sync=True)
                move('DONE', version, head, sync=True)
            status = self.ledger.status()
            self.assertEqual((status['pending'], status['running'], status['blocked']), (0, 0, 0))
            self.assertEqual(status['by_state'], {'DONE': 5})
            self.assertEqual(status['outbox_backlog'], 5)
            page = self.ledger.outbox(limit=2)
            self.assertEqual([intent['payload']['task_id'] for intent in page], ['fixture', 'beta'])
            self.assertEqual(page[0]['payload']['head_sha'], NEW)
            self.assertEqual(page[0]['type'], 'GITHUB_SYNC_REQUESTED')
            self.assertEqual(len(self.ledger.outbox(after=page[-1]['id'])), 3)

    def test_outbox_failure_rolls_back_transition_and_event(self):
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER reject_intent BEFORE INSERT ON outbox
                          BEGIN SELECT RAISE(ABORT, 'fixture failure'); END""")
        request = dict(expected_version=0, operation_key='start', actor='fixture', request_sync=True)
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'fixture failure'):
            self.ledger.transition('fixture', 'RUNNING', **request)
        self.assertEqual(self.ledger.get('fixture').status, 'QUEUED')
        self.assertEqual(self.ledger.outbox(), [])
        with sqlite3.connect(self.path) as db:
            db.execute('DROP TRIGGER reject_intent')
        self.assertEqual(self.ledger.transition('fixture', 'RUNNING', **request), 1)
        self.assertEqual(Ledger(self.path).transition('fixture', 'RUNNING', **request), 1)
        with self.assertRaisesRegex(LedgerError, 'already used'):
            self.ledger.transition('fixture', 'RUNNING', **(request | {'request_sync': False}))
        self.assertEqual(len(self.ledger.outbox()), 1)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE outbox SET payload = '{'")
        with self.assertRaisesRegex(LedgerError, 'invalid outbox payload JSON'):
            self.ledger.outbox()

    def test_migrate_v1_preserves_event_order_and_retry(self):
        path = self.path.with_name('v1.sqlite')
        with sqlite3.connect(path) as db:
            db.execute('PRAGMA journal_mode = WAL')
            db.execute(f'PRAGMA application_id = {_APPLICATION_ID}')
            db.execute('PRAGMA user_version = 1')
            for statement in _SCHEMA:
                db.execute(statement)
            for task_id in ('z-first', 'a-second'):
                db.execute(
                    "INSERT INTO tasks VALUES (?, 'fixture', 'QUEUED', 0, 0, 3, NULL, NULL, NULL)",
                    (task_id,),
                )
                db.execute(
                    "INSERT INTO events(task_id, version, operation_key, actor, type, payload) "
                    "VALUES (?, 0, ?, 'fixture', 'ENQUEUED', ?)",
                    (task_id, task_id, json.dumps({'scope': 'fixture', 'max_revisions': 3})),
                )
            previous = db.execute('SELECT * FROM events ORDER BY rowid').fetchall()
        ledger = Ledger(path)
        with self.assertRaisesRegex(LedgerError, 'unsupported ledger schema version 1'):
            ledger.status()
        ledger.init()
        ledger.init()
        self.assertEqual(ledger.enqueue('z-first', 'fixture', actor='fixture', operation_key='z-first'), 0)
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute('SELECT * FROM events ORDER BY rowid').fetchall(), previous)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.assertEqual(ledger.claim_next(actor='fixture', operation_key='claim')['task_id'], 'z-first')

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
