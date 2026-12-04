"""Opt-in event ingestion for an isolated local-first canary ledger."""

from dataclasses import asdict, replace
from datetime import datetime
import json
import re
import time
from uuid import uuid4

from . import LedgerError, _validate_integer, _validate_text


_FIELDS = frozenset({
    'schema_version', 'task_id', 'operation_key', 'actor', 'event_type',
    'head_sha', 'observed_at', 'expected_version',
})
_UTC_SECONDS = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z')
_TRANSITIONS = {
    'head_submitted': ('developer', 'REVIEW'),
    'revision_requested': ('reviewer', 'REVISION'),
    'head_approved': ('reviewer', 'APPROVED'),
    'canary_completed': ('coordinator', 'DONE'),
}


def ingest(ledger, envelope, *, trusted_actor, trusted_role, _guard=None, _test_evidence=None):
    """Apply a v1 envelope using identity and role supplied by the trusted caller."""
    if type(envelope) is not dict or envelope.keys() != _FIELDS:
        raise LedgerError('invalid shadow event fields')
    version = envelope['schema_version']
    if type(version) is not int or version != 1:
        raise LedgerError('unsupported shadow event schema version')
    event_type = envelope['event_type']
    if not isinstance(event_type, str) or event_type not in _TRANSITIONS:
        raise LedgerError('invalid shadow event type')
    role, target = _TRANSITIONS[event_type]
    if envelope['actor'] != trusted_actor or trusted_role != role:
        raise LedgerError('shadow event actor or role mismatch')
    observed_at = envelope['observed_at']
    if not isinstance(observed_at, str) or not _UTC_SECONDS.fullmatch(observed_at):
        raise LedgerError('invalid observation time')
    try:
        datetime.fromisoformat(observed_at[:-1])
    except ValueError as exc:
        raise LedgerError('invalid observation time') from exc

    event = {'schema_version': version, 'event_type': event_type, 'observed_at': observed_at}
    if _test_evidence is not None:
        event['test_evidence'] = _test_evidence
    return ledger._transition(
        envelope['task_id'], target, expected_version=envelope['expected_version'],
        operation_key=envelope['operation_key'], actor=trusted_actor,
        head_sha=envelope['head_sha'], request_sync=event_type == 'head_submitted',
        shadow_event=event,
        _guard=_guard,
    )


class Shadow:
    """Lease-backed coordinator for an isolated, initialized Ledger v2 database."""

    def __init__(self, ledger, *, clock=time.time):
        self.ledger = ledger
        self.clock = clock

    def init(self, *, lease_seconds=60, max_attempts=3):
        for value, name in ((lease_seconds, 'lease seconds'), (max_attempts, 'attempt limit')):
            _validate_integer(value, name)
            if value == 0:
                raise LedgerError(f'invalid {name}')
        with self.ledger._connection(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS shadow_policy (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                lease_seconds INTEGER NOT NULL, max_attempts INTEGER NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS shadow_leases (
                task_id TEXT PRIMARY KEY REFERENCES tasks(id),
                version INTEGER NOT NULL, owner TEXT NOT NULL, token TEXT NOT NULL,
                heartbeat_at REAL NOT NULL, deadline REAL NOT NULL, attempt INTEGER NOT NULL
            )""")
            db.execute('INSERT OR IGNORE INTO shadow_policy VALUES (1, ?, ?)',
                       (lease_seconds, max_attempts))
            if self._policy(db) != (lease_seconds, max_attempts):
                raise LedgerError('canary lease policy already configured')

    @staticmethod
    def _policy(db):
        return tuple(db.execute('SELECT lease_seconds, max_attempts FROM shadow_policy').fetchone())

    @staticmethod
    def _lease(db, task_id):
        return db.execute('SELECT * FROM shadow_leases WHERE task_id = ?', (task_id,)).fetchone()

    def _issue(self, db, task, owner, now, attempt=1):
        seconds, _ = self._policy(db)
        token = uuid4().hex
        db.execute('INSERT OR REPLACE INTO shadow_leases VALUES (?, ?, ?, ?, ?, ?, ?)',
                   (task.id, task.version, owner, token, now, now + seconds, attempt))
        return token

    def claim_next(self, *, operation_key, owner):
        token = None

        def claim(db, task):
            nonlocal token
            token = self._issue(db, task, owner, self.clock())

        result = self.ledger._claim_next(operation_key=operation_key, actor=owner, _on_claim=claim)
        return None if result is None else result | {'lease_token': token}

    def claim_review(self, task_id, *, owner, expected_version):
        _validate_text(task_id, 'task ID')
        _validate_text(owner, 'worker owner')
        _validate_integer(expected_version, 'expected version')
        with self.ledger._connection(write=True) as db:
            task = self.ledger._get(db, task_id)
            if task.status != 'REVIEW' or task.version != expected_version:
                raise LedgerError('stale review claim')
            if self._lease(db, task_id) is not None:
                raise LedgerError('review already leased')
            return self._issue(db, task, owner, self.clock())

    def _active(self, db, task, owner, token, now):
        lease = self._lease(db, task.id)
        if (lease is None or lease['version'] != task.version or lease['owner'] != owner
                or lease['token'] != token or not lease['heartbeat_at'] <= now < lease['deadline']):
            raise LedgerError('worker lease is missing, stale or expired')

    def heartbeat(self, task_id, *, owner, token):
        _validate_text(task_id, 'task ID')
        with self.ledger._connection(write=True) as db:
            task = self.ledger._get(db, task_id)
            now = self.clock()
            self._active(db, task, owner, token, now)
            seconds, _ = self._policy(db)
            db.execute('UPDATE shadow_leases SET heartbeat_at = ?, deadline = ? WHERE task_id = ?',
                       (now, now + seconds, task_id))
            return now + seconds

    def recover(self, task_id, *, coordinator, owner, expected_version, operation_key, completion):
        """Recover an expired phase after a trusted completion assessment."""
        _validate_text(task_id, 'task ID')
        _validate_text(owner, 'worker owner')
        _validate_text(coordinator, 'coordinator')
        _validate_text(operation_key, 'operation key')
        _validate_integer(expected_version, 'expected version')
        if completion not in ('unknown', 'confirmed_no_external_effects'):
            raise LedgerError('invalid recovery assessment')
        with self.ledger._connection(write=True) as db:
            task = self.ledger._get(db, task_id)
            if task.version != expected_version or task.status not in ('RUNNING', 'REVIEW'):
                raise LedgerError('stale recovery request')
            lease = self._lease(db, task_id)
            now = self.clock()
            if lease is not None and (lease['version'] != task.version or now < lease['deadline']):
                raise LedgerError('worker lease is stale or has not expired')
            _, max_attempts = self._policy(db)
            reason = None
            if lease is None or completion == 'unknown':
                reason = 'unknown_completion'
            elif lease['attempt'] >= max_attempts:
                reason = 'worker_attempt_budget_exhausted'
            updated = replace(task, version=task.version + 1,
                              status='BLOCKED' if reason else task.status, blocked_reason=reason)
            payload = {
                'completion': completion, 'previous_owner': lease['owner'] if lease else None,
                'previous_attempt': lease['attempt'] if lease else None,
                'next_owner': None if reason else owner, 'blocked_reason': reason,
            }
            if db.execute('SELECT 1 FROM events WHERE operation_key = ?', (operation_key,)).fetchone():
                raise LedgerError('recovery operation key already used')
            self.ledger._commit_transition(
                db, updated, operation_key, coordinator, 'SHADOW_RECOVERY', payload,
            )
            if reason:
                db.execute('DELETE FROM shadow_leases WHERE task_id = ?', (task_id,))
                return None
            return self._issue(db, updated, owner, now, lease['attempt'] + 1)

    def ingest(self, envelope, *, trusted_actor, trusted_role, lease_token=None, test_evidence=None):
        if type(envelope) is dict and envelope.get('event_type') == 'head_submitted':
            if (type(test_evidence) is not dict
                    or test_evidence.keys() != {'head_sha', 'passed', 'fixture'}
                    or test_evidence['passed'] is not True
                    or test_evidence['head_sha'] != envelope.get('head_sha')):
                raise LedgerError('head submission requires passing synthetic tests for that SHA')
            _validate_text(test_evidence['fixture'], 'synthetic test fixture')
        elif test_evidence is not None:
            raise LedgerError('test evidence is only accepted on head submission')

        def consume(db, task):
            self._active(db, task, trusted_actor, lease_token, self.clock())
            db.execute('DELETE FROM shadow_leases WHERE task_id = ?', (task.id,))

        return ingest(self.ledger, envelope, trusted_actor=trusted_actor, trusted_role=trusted_role,
                      _guard=consume if trusted_role in ('developer', 'reviewer') else None,
                      _test_evidence=test_evidence)

    def status_json(self, task_id, *, gateway):
        """Read a local task snapshot and gateway counters without making a request."""
        _validate_text(task_id, 'task ID')
        with self.ledger._connection() as db:
            task = self.ledger._get(db, task_id)
            lease = self._lease(db, task_id)
            latest_review = None
            for row in db.execute(
                "SELECT version, actor, payload FROM events WHERE task_id = ? "
                "AND type = 'SHADOW_TRANSITIONED' ORDER BY version DESC", (task_id,),
            ):
                payload = json.loads(row['payload'])
                if payload['event_type'] in ('head_approved', 'revision_requested'):
                    latest_review = {'event_version': row['version'], 'actor': row['actor'],
                                     'event_type': payload['event_type'], 'head_sha': payload['head_sha'],
                                     'observed_at': payload['observed_at']}
                    break
            worker = None
            if lease is not None:
                worker = {key: lease[key] for key in lease.keys() if key != 'token'}
                worker['expired'] = self.clock() >= lease['deadline']
            return json.dumps({
                'schema_version': 1, 'task': asdict(task), 'worker_lease': worker,
                'latest_review': latest_review,
                'outbox_backlog': db.execute('SELECT count(*) FROM outbox').fetchone()[0],
                'github': gateway.status(),
            }, sort_keys=True)
