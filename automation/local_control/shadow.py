"""Opt-in event ingestion for an isolated local-first canary ledger."""

from datetime import datetime
import re

from . import LedgerError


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


def ingest(ledger, envelope, *, trusted_actor, trusted_role):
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

    return ledger._transition(
        envelope['task_id'], target, expected_version=envelope['expected_version'],
        operation_key=envelope['operation_key'], actor=trusted_actor,
        head_sha=envelope['head_sha'], request_sync=event_type == 'head_submitted',
        shadow_event={'schema_version': version, 'event_type': event_type,
                      'observed_at': observed_at},
    )
