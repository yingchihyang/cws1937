"""Offline task ledger for CWS1937 agent work."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import sqlite3


SCHEMA_VERSION = 1
_APPLICATION_ID = 0x4357534C
_SCHEMA = (
    """CREATE TABLE tasks (
        id TEXT PRIMARY KEY NOT NULL,
        scope TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN
            ('QUEUED', 'RUNNING', 'REVIEW', 'REVISION', 'APPROVED', 'BLOCKED', 'DONE')),
        version INTEGER NOT NULL CHECK (version >= 0),
        revisions INTEGER NOT NULL CHECK (revisions BETWEEN 0 AND max_revisions),
        max_revisions INTEGER NOT NULL CHECK (max_revisions >= 0),
        head_sha TEXT,
        approved_sha TEXT,
        blocked_reason TEXT,
        CHECK (status NOT IN ('APPROVED', 'DONE') OR
            (approved_sha IS NOT NULL AND head_sha IS NOT NULL AND approved_sha = head_sha))
    )""",
    """CREATE TABLE events (
        task_id TEXT NOT NULL REFERENCES tasks(id),
        version INTEGER NOT NULL,
        operation_key TEXT NOT NULL UNIQUE,
        timestamp TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        actor TEXT NOT NULL,
        type TEXT NOT NULL,
        payload TEXT NOT NULL,
        PRIMARY KEY (task_id, version)
    )""",
    """CREATE TRIGGER events_no_update BEFORE UPDATE ON events
        BEGIN SELECT RAISE(ABORT, 'events are append-only'); END""",
    """CREATE TRIGGER events_no_delete BEFORE DELETE ON events
        BEGIN SELECT RAISE(ABORT, 'events are append-only'); END""",
)


class LedgerError(ValueError):
    """The ledger refused an input or state change."""


@dataclass(frozen=True)
class Task:
    id: str
    scope: str
    status: str
    version: int
    revisions: int
    max_revisions: int
    head_sha: str | None = None
    approved_sha: str | None = None
    blocked_reason: str | None = None


_ALLOWED = {
    'QUEUED': {'RUNNING'},
    'RUNNING': {'REVIEW'},
    'REVIEW': {'REVISION', 'APPROVED'},
    'REVISION': {'RUNNING'},
    'APPROVED': {'DONE'},
}
_SHA = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')


def _next_task(task, target, head_sha):
    if target not in _ALLOWED.get(task.status, ()):
        raise LedgerError(f'illegal transition from {task.status} to {target}')
    if target == 'RUNNING':
        if head_sha is not None:
            raise LedgerError('RUNNING takes no head SHA')
    elif head_sha is None:
        raise LedgerError('a full head SHA is required')
    elif target == 'REVIEW':
        if head_sha == task.head_sha:
            raise LedgerError('a revision must submit a new head SHA')
    elif head_sha != task.head_sha:
        raise LedgerError('stale head SHA')

    revisions = task.revisions
    reason = None
    if target == 'REVISION':
        if revisions == task.max_revisions:
            target = 'BLOCKED'
            reason = 'revision_budget_exhausted'
        else:
            revisions += 1
    approved_sha = None
    if target == 'APPROVED':
        approved_sha = head_sha
    if target == 'DONE':
        if task.approved_sha != head_sha:
            raise LedgerError('head SHA lacks approval')
        approved_sha = task.approved_sha
    return replace(
        task, status=target, version=task.version + 1, revisions=revisions,
        head_sha=head_sha if target == 'REVIEW' else task.head_sha,
        approved_sha=approved_sha, blocked_reason=reason,
    )


def _validate_text(value, field, limit=128):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or not value.isprintable()):
        raise LedgerError(f'invalid {field}')


def _validate_integer(value, field):
    if type(value) is not int or not 0 <= value < 2**63:
        raise LedgerError(f'invalid {field}')


class Ledger:
    """Open a local ledger in a trusted, caller-controlled directory."""

    def __init__(self, path):
        self.path = Path(path).absolute()

    @contextmanager
    def _connection(self, *, write=False, initialize=False):
        if self.path.is_symlink() or (self.path.exists() and not self.path.is_file()):
            raise LedgerError('expected a regular database file')
        mode = 'rwc' if initialize else ('rw' if write else 'ro')
        db = sqlite3.connect(f'{self.path.as_uri()}?mode={mode}', uri=True, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys = ON')
            db.execute('PRAGMA recursive_triggers = ON')
            if initialize:
                db.execute('BEGIN')
                self._check_version(db, initialize=True)
                db.rollback()
                if db.execute('PRAGMA journal_mode = WAL').fetchone()[0] != 'wal':
                    raise LedgerError('WAL mode unavailable')
            elif db.execute('PRAGMA journal_mode').fetchone()[0] != 'wal':
                raise LedgerError('ledger requires WAL mode')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            self._check_version(db, initialize=initialize)
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _check_version(db, *, initialize):
        version = db.execute('PRAGMA user_version').fetchone()[0]
        application_id = db.execute('PRAGMA application_id').fetchone()[0]
        if application_id == _APPLICATION_ID and version == SCHEMA_VERSION:
            return
        if initialize and application_id == 0 and version == 0:
            if db.execute('SELECT 1 FROM sqlite_schema LIMIT 1').fetchone() is None:
                return
        raise LedgerError(f'unsupported ledger schema version {version}')

    def init(self):
        with self._connection(write=True, initialize=True) as db:
            if db.execute('PRAGMA user_version').fetchone()[0] == 0:
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute(f'PRAGMA application_id = {_APPLICATION_ID}')
                db.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')

    @staticmethod
    def _record(db, task, operation_key, actor, event_type, payload):
        db.execute(
            'INSERT INTO events(task_id, version, operation_key, actor, type, payload) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (task.id, task.version, operation_key, actor, event_type, json.dumps(payload)),
        )

    @staticmethod
    def _replay(db, task_id, operation_key, actor, event_type, payload):
        prior = db.execute('SELECT * FROM events WHERE operation_key = ?', (operation_key,)).fetchone()
        if prior is None:
            return None
        if (prior['task_id'], prior['actor'], prior['type'], prior['payload']) != (
            task_id, actor, event_type, json.dumps(payload),
        ):
            raise LedgerError('operation key already used for a different request')
        return prior['version']

    def enqueue(self, task_id, scope, *, operation_key, actor, max_revisions=3):
        """Record a task and return the committed event version."""
        _validate_text(task_id, 'task ID')
        _validate_text(scope, 'scope', limit=512)
        _validate_text(operation_key, 'operation key')
        _validate_text(actor, 'actor')
        _validate_integer(max_revisions, 'revision limit')
        payload = {'scope': scope, 'max_revisions': max_revisions}
        with self._connection(write=True) as db:
            replay = self._replay(db, task_id, operation_key, actor, 'ENQUEUED', payload)
            if replay is not None:
                return replay
            if db.execute('SELECT 1 FROM tasks WHERE id = ?', (task_id,)).fetchone():
                raise LedgerError('task already exists')
            task = Task(task_id, scope, 'QUEUED', 0, 0, max_revisions)
            db.execute(
                "INSERT INTO tasks(id, scope, status, version, revisions, max_revisions) "
                "VALUES (?, ?, 'QUEUED', 0, 0, ?)",
                (task_id, scope, max_revisions),
            )
            self._record(db, task, operation_key, actor, 'ENQUEUED', payload)
            return task.version

    @staticmethod
    def _get(db, task_id):
        row = db.execute('SELECT * FROM tasks WHERE id = ?', (task_id,)).fetchone()
        if row is None:
            raise LedgerError('unknown task')
        return Task(**dict(row))

    def get(self, task_id):
        _validate_text(task_id, 'task ID')
        with self._connection() as db:
            return self._get(db, task_id)

    def transition(self, task_id, target, *, expected_version, operation_key, actor, head_sha=None):
        """Apply one transition or recover its original version on an exact retry."""
        _validate_text(task_id, 'task ID')
        _validate_text(target, 'target state')
        _validate_text(operation_key, 'operation key')
        _validate_text(actor, 'actor')
        _validate_integer(expected_version, 'expected version')
        if head_sha is not None and (not isinstance(head_sha, str) or not _SHA.fullmatch(head_sha)):
            raise LedgerError('invalid head SHA')
        payload = {'target': target, 'expected_version': expected_version, 'head_sha': head_sha}
        with self._connection(write=True) as db:
            replay = self._replay(db, task_id, operation_key, actor, 'TRANSITIONED', payload)
            if replay is not None:
                return replay
            task = self._get(db, task_id)
            if task.version != expected_version:
                raise LedgerError('stale task version')
            updated = _next_task(task, target, head_sha)
            db.execute(
                'UPDATE tasks SET status = ?, version = ?, revisions = ?, head_sha = ?, '
                'approved_sha = ?, blocked_reason = ? WHERE id = ?',
                (updated.status, updated.version, updated.revisions, updated.head_sha,
                 updated.approved_sha, updated.blocked_reason, task_id),
            )
            self._record(db, updated, operation_key, actor, 'TRANSITIONED', payload)
            return updated.version
