"""Offline task ledger for CWS1937 agent work."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import re
import sqlite3


SCHEMA_VERSION = 2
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
_V2_MIGRATION = (
    'ALTER TABLE tasks ADD COLUMN priority INTEGER NOT NULL DEFAULT 0',
    """CREATE TABLE task_creation (
        ordinal INTEGER PRIMARY KEY,
        task_id TEXT NOT NULL UNIQUE REFERENCES tasks(id)
    )""",
    'INSERT INTO task_creation SELECT rowid, task_id FROM events WHERE version = 0',
    """CREATE TABLE dependencies (
        task_id TEXT NOT NULL REFERENCES tasks(id),
        prerequisite_id TEXT NOT NULL REFERENCES tasks(id),
        CHECK (task_id <> prerequisite_id),
        PRIMARY KEY (task_id, prerequisite_id)
    )""",
    """CREATE TABLE outbox (
        id INTEGER PRIMARY KEY,
        operation_key TEXT NOT NULL UNIQUE REFERENCES events(operation_key),
        type TEXT NOT NULL CHECK (type = 'GITHUB_SYNC_REQUESTED'),
        payload TEXT NOT NULL
    )""",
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
    priority: int = 0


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
        if initialize and application_id == _APPLICATION_ID and version == 1:
            return
        if initialize and application_id == 0 and version == 0:
            if db.execute('SELECT 1 FROM sqlite_schema LIMIT 1').fetchone() is None:
                return
        raise LedgerError(f'unsupported ledger schema version {version}')

    def init(self):
        with self._connection(write=True, initialize=True) as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 0:
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute(f'PRAGMA application_id = {_APPLICATION_ID}')
            if version < SCHEMA_VERSION:
                for statement in _V2_MIGRATION:
                    db.execute(statement)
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

    def enqueue(self, task_id, scope, *, operation_key, actor, max_revisions=3,
                dependencies=(), priority=0):
        """Record a task and return the committed event version."""
        _validate_text(task_id, 'task ID')
        _validate_text(scope, 'scope', limit=512)
        _validate_text(operation_key, 'operation key')
        _validate_text(actor, 'actor')
        _validate_integer(max_revisions, 'revision limit')
        _validate_integer(priority, 'priority')
        if not isinstance(dependencies, (list, tuple)):
            raise LedgerError('invalid dependencies')
        for prerequisite in dependencies:
            _validate_text(prerequisite, 'prerequisite ID')
        if len(set(dependencies)) != len(dependencies):
            raise LedgerError('duplicate prerequisite')
        if task_id in dependencies:
            raise LedgerError('dependency cycle')
        dependencies = sorted(dependencies)
        payload = {'scope': scope, 'max_revisions': max_revisions}
        # Preserve exact retries of v1 enqueue requests.
        if dependencies or priority:
            payload.update(dependencies=dependencies, priority=priority)
        with self._connection(write=True) as db:
            replay = self._replay(db, task_id, operation_key, actor, 'ENQUEUED', payload)
            if replay is not None:
                return replay
            if db.execute('SELECT 1 FROM tasks WHERE id = ?', (task_id,)).fetchone():
                raise LedgerError('task already exists')
            for prerequisite in dependencies:
                if not db.execute('SELECT 1 FROM tasks WHERE id = ?', (prerequisite,)).fetchone():
                    raise LedgerError(f'missing prerequisite: {prerequisite}')
            task = Task(task_id, scope, 'QUEUED', 0, 0, max_revisions, priority=priority)
            db.execute(
                "INSERT INTO tasks(id, scope, status, version, revisions, max_revisions, priority) "
                "VALUES (?, ?, 'QUEUED', 0, 0, ?, ?)",
                (task_id, scope, max_revisions, priority),
            )
            db.executemany('INSERT INTO dependencies VALUES (?, ?)',
                           ((task_id, prerequisite) for prerequisite in dependencies))
            self._record(db, task, operation_key, actor, 'ENQUEUED', payload)
            db.execute('INSERT INTO task_creation(task_id) VALUES (?)', (task_id,))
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

    @staticmethod
    def _waiting(db, task_id):
        return db.execute(
            """SELECT d.prerequisite_id FROM dependencies d
               LEFT JOIN tasks p ON p.id = d.prerequisite_id
               WHERE d.task_id = ? AND (p.status IS NULL OR p.status <> 'DONE')
               ORDER BY d.prerequisite_id""", (task_id,),
        ).fetchall()

    @staticmethod
    def _candidate(db):
        graph = TopologicalSorter()
        for row in db.execute(
            """SELECT t.id, d.prerequisite_id, p.id AS existing
               FROM tasks t LEFT JOIN dependencies d ON d.task_id = t.id
               LEFT JOIN tasks p ON p.id = d.prerequisite_id"""
        ):
            if row['prerequisite_id'] is None:
                graph.add(row['id'])
            elif row['existing'] is None:
                raise LedgerError(f"missing prerequisite: {row['prerequisite_id']}")
            else:
                graph.add(row['id'], row['existing'])
        try:
            graph.prepare()
        except CycleError as exc:
            raise LedgerError('dependency cycle') from exc
        return db.execute(
            """SELECT t.* FROM tasks t JOIN task_creation c ON c.task_id = t.id
               WHERE t.status IN ('QUEUED', 'REVISION') AND NOT EXISTS (
                   SELECT 1 FROM dependencies d LEFT JOIN tasks p ON p.id = d.prerequisite_id
                   WHERE d.task_id = t.id AND (p.status IS NULL OR p.status <> 'DONE')
               )
               ORDER BY t.priority DESC, c.ordinal LIMIT 1"""
        ).fetchone()

    @classmethod
    def _commit_transition(cls, db, updated, operation_key, actor, event_type, payload):
        db.execute(
            'UPDATE tasks SET status = ?, version = ?, revisions = ?, head_sha = ?, '
            'approved_sha = ?, blocked_reason = ? WHERE id = ?',
            (updated.status, updated.version, updated.revisions, updated.head_sha,
             updated.approved_sha, updated.blocked_reason, updated.id),
        )
        cls._record(db, updated, operation_key, actor, event_type, payload)

    def claim_next(self, *, operation_key, actor):
        """Claim at most one ready task, or recover the original claim on retry."""
        return self._claim_next(operation_key=operation_key, actor=actor)

    def _claim_next(self, *, operation_key, actor, _on_claim=None):
        _validate_text(operation_key, 'operation key')
        _validate_text(actor, 'actor')
        with self._connection(write=True) as db:
            if _on_claim is None and self._leased_canary(db):
                raise LedgerError('canary claims require a worker lease')
            prior = db.execute(
                'SELECT task_id, version, actor, type FROM events WHERE operation_key = ?',
                (operation_key,),
            ).fetchone()
            if prior is not None:
                if prior['actor'] != actor or prior['type'] != 'CLAIMED':
                    raise LedgerError('operation key already used for a different request')
                return {'task_id': prior['task_id'], 'event_version': prior['version']}
            row = self._candidate(db)
            if row is None:
                return None
            updated = _next_task(Task(**dict(row)), 'RUNNING', None)
            self._commit_transition(db, updated, operation_key, actor, 'CLAIMED',
                                    {'target': 'RUNNING'})
            if _on_claim is not None:
                _on_claim(db, updated)
            return {'task_id': updated.id, 'event_version': updated.version}

    def transition(self, task_id, target, *, expected_version, operation_key, actor,
                   head_sha=None, request_sync=False):
        """Apply one transition or recover its original version on an exact retry."""
        return self._transition(
            task_id, target, expected_version=expected_version, operation_key=operation_key,
            actor=actor, head_sha=head_sha, request_sync=request_sync,
        )

    def _transition(self, task_id, target, *, expected_version, operation_key, actor,
                    head_sha, request_sync, shadow_event=None, _guard=None):
        _validate_text(task_id, 'task ID')
        _validate_text(target, 'target state')
        _validate_text(operation_key, 'operation key')
        _validate_text(actor, 'actor')
        _validate_integer(expected_version, 'expected version')
        if type(request_sync) is not bool:
            raise LedgerError('invalid sync request')
        if head_sha is not None and (not isinstance(head_sha, str) or not _SHA.fullmatch(head_sha)):
            raise LedgerError('invalid head SHA')
        payload = {'target': target, 'expected_version': expected_version, 'head_sha': head_sha}
        if request_sync:
            payload['request_sync'] = True
        event_type = 'TRANSITIONED'
        if shadow_event is not None:
            event_type = 'SHADOW_TRANSITIONED'
            payload.update(shadow_event)
        with self._connection(write=True) as db:
            replay = self._replay(db, task_id, operation_key, actor, event_type, payload)
            if replay is not None:
                if shadow_event is not None:
                    raise LedgerError('duplicate shadow event')
                return replay
            task = self._get(db, task_id)
            if task.version != expected_version:
                raise LedgerError('stale task version')
            if (_guard is None and (task.status in ('RUNNING', 'REVIEW') or target == 'RUNNING')
                    and self._leased_canary(db)):
                raise LedgerError('canary transitions require a worker lease')
            if shadow_event is not None:
                previous = db.execute(
                    "SELECT payload FROM events WHERE task_id = ? AND type = 'SHADOW_TRANSITIONED' "
                    'ORDER BY version DESC LIMIT 1', (task_id,),
                ).fetchone()
                if (previous is not None
                        and payload['observed_at'] < json.loads(previous['payload'])['observed_at']):
                    raise LedgerError('out-of-order observation time')
            updated = _next_task(task, target, head_sha)
            if _guard is not None:
                _guard(db, task)
            if target == 'RUNNING' and self._waiting(db, task_id):
                raise LedgerError('task has unfinished prerequisites')
            self._commit_transition(db, updated, operation_key, actor, event_type, payload)
            if request_sync:
                intent = {'task_id': task_id, 'event_version': updated.version,
                          'status': updated.status, 'head_sha': updated.head_sha}
                db.execute(
                    "INSERT INTO outbox(operation_key, type, payload) "
                    "VALUES (?, 'GITHUB_SYNC_REQUESTED', ?)",
                    (operation_key, json.dumps(intent)),
                )
            return updated.version

    @staticmethod
    def _leased_canary(db):
        return db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'shadow_leases'"
        ).fetchone() is not None

    def status(self):
        """Summarize the queue and next action from a single read snapshot."""
        with self._connection() as db:
            counts = dict(db.execute('SELECT status, count(*) FROM tasks GROUP BY status'))
            candidate = self._candidate(db)
            pending = sum(counts.get(state, 0) for state in ('QUEUED', 'REVISION'))
            if candidate is not None:
                next_action = {'action': 'claim', 'task_id': candidate['id']}
            elif pending:
                next_action = {'action': 'wait', 'reason': 'unfinished_prerequisites'}
            else:
                next_action = {'action': 'wait', 'reason': 'no_queued_or_revision_tasks'}
            return {
                'pending': pending, 'running': counts.get('RUNNING', 0),
                'blocked': counts.get('BLOCKED', 0), 'by_state': counts,
                'outbox_backlog': db.execute('SELECT count(*) FROM outbox').fetchone()[0],
                'next_action': next_action,
            }

    def outbox(self, *, after=0, limit=100):
        """Read a bounded page of staged intents in insertion order."""
        _validate_integer(after, 'outbox cursor')
        _validate_integer(limit, 'outbox limit')
        if not 1 <= limit <= 100:
            raise LedgerError('outbox limit must be between 1 and 100')
        with self._connection() as db:
            rows = db.execute('SELECT * FROM outbox WHERE id > ? ORDER BY id LIMIT ?',
                              (after, limit))
            try:
                return [dict(row) | {'payload': json.loads(row['payload'])} for row in rows]
            except json.JSONDecodeError as exc:
                raise LedgerError('invalid outbox payload JSON') from exc
