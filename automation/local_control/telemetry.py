"""Compare sanitized synthetic telemetry snapshots without opening a ledger."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import re

from . import _SHA


MAX_INPUT_BYTES = 16_384
_STATES = ('QUEUED', 'RUNNING', 'REVIEW', 'REVISION', 'APPROVED', 'BLOCKED', 'DONE')
_DECISIONS = ('REQUEST_CHANGES', 'APPROVE')
_FIELDS = {'schema_version', 'provenance', 'task_id', 'observed_at', 'head_sha', 'state', 'review'}


def _timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
        r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z', value,
    ):
        raise ValueError('invalid observation timestamp')
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ValueError('invalid observation timestamp') from None


def _sha(value):
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def _validate(snapshot):
    if not isinstance(snapshot, dict) or snapshot.keys() != _FIELDS:
        raise ValueError('invalid snapshot fields')
    version = snapshot['schema_version']
    if type(version) is not int or version != 1:
        raise ValueError('unsupported snapshot version')
    if snapshot['provenance'] != 'synthetic':
        raise ValueError('expected synthetic provenance')
    task_id = snapshot['task_id']
    if not isinstance(task_id, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', task_id):
        raise ValueError('invalid task identity')
    _timestamp(snapshot['observed_at'])
    head = snapshot['head_sha']
    if head is not None and not _sha(head):
        raise ValueError('invalid snapshot head')
    state = snapshot['state']
    if state is not None and state not in _STATES:
        raise ValueError('invalid snapshot state')
    review = snapshot['review']
    if review is None:
        return
    if not isinstance(review, dict) or review.keys() != {'decision', 'head_sha'}:
        raise ValueError('invalid review fields')
    if review['decision'] not in _DECISIONS or not _sha(review['head_sha']):
        raise ValueError('invalid review decision or pin')


def compare_snapshots(local, legacy=None):
    """Return deterministic diagnostics for one synthetic snapshot pair."""
    _validate(local)
    diagnostics = []
    same_task = same_head = state_matches = review_matches = None
    if legacy is None:
        diagnostics.append('missing_observation')
    else:
        _validate(legacy)
        same_task = local['task_id'] == legacy['task_id']
        if not same_task:
            diagnostics.append('task_mismatch')
        elif local['head_sha'] is None or legacy['head_sha'] is None:
            diagnostics.append('head_unavailable')
        else:
            same_head = local['head_sha'] == legacy['head_sha']
            if not same_head:
                diagnostics.append('head_mismatch')

    if same_head:
        if local['state'] is None or legacy['state'] is None:
            diagnostics.append('state_unavailable')
        else:
            state_matches = local['state'] == legacy['state']
            if not state_matches:
                diagnostics.append('phase_divergence')

        reviews = (local['review'], legacy['review'])
        if any(review is None for review in reviews):
            diagnostics.append('review_unavailable')
        if any(review is not None and review['head_sha'] != local['head_sha'] for review in reviews):
            diagnostics.append('stale_review_pin')
        if all(review is not None and review['head_sha'] == local['head_sha'] for review in reviews):
            review_matches = reviews[0]['decision'] == reviews[1]['decision']
            if not review_matches:
                diagnostics.append('review_divergence')

    return {
        'schema_version': 1,
        'provenance': 'synthetic',
        'local': local,
        'legacy': legacy,
        'same_task': same_task,
        'same_head': same_head,
        'state_matches': state_matches,
        'review_matches': review_matches,
        'diagnostics': diagnostics,
        'external_github_requests': 'unmeasured',
    }


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def _read_snapshot(path):
    with path.open('rb') as stream:
        data = stream.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError('snapshot exceeds size limit')
    snapshot = json.loads(data.decode('utf-8'), object_pairs_hook=_unique_object)
    if not isinstance(snapshot, dict):
        raise ValueError('expected JSON snapshot object')
    return snapshot


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local', type=Path, required=True)
    parser.add_argument('--legacy', type=Path)
    args = parser.parse_args(argv)
    try:
        local = _read_snapshot(args.local)
        legacy = _read_snapshot(args.legacy) if args.legacy is not None else None
        report = compare_snapshots(local, legacy)
    except (OSError, ValueError, RecursionError):
        parser.exit(2, 'telemetry: invalid or unreadable snapshot input\n')
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    main()
