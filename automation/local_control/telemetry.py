"""Compare sanitized local and legacy observations without opening a ledger."""

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from . import _SHA
from .telemetry_events import normalize_events, replay, validate_requests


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
        return datetime.fromisoformat(value)
    except ValueError:
        raise ValueError('invalid observation timestamp') from None


def _sha(value):
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', value) is not None


def _validate(snapshot):
    if not isinstance(snapshot, dict) or snapshot.keys() != _FIELDS:
        raise ValueError('invalid snapshot fields')
    version = snapshot['schema_version']
    if type(version) is not int or version != 1:
        raise ValueError('unsupported snapshot version')
    if snapshot['provenance'] != 'synthetic':
        raise ValueError('expected synthetic provenance')
    task_id = snapshot['task_id']
    if not _identifier(task_id):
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


_LOCAL_METRICS = {'last_progress', 'sync_backlog', 'requests'}


def _local_snapshot(local):
    if not isinstance(local, dict):
        raise ValueError('invalid local snapshot')
    if local.keys() == _FIELDS:
        _validate(local)
        return
    if local.keys() != _FIELDS | _LOCAL_METRICS:
        raise ValueError('invalid local fields')
    if type(local['schema_version']) is not int or local['schema_version'] != 2:
        raise ValueError('unsupported local version')
    if local['provenance'] not in ('synthetic', 'operator_observed'):
        raise ValueError('invalid local provenance')
    _validate({key: local[key] for key in _FIELDS} | {'schema_version': 1, 'provenance': 'synthetic'})
    progress = local['last_progress']
    if progress is not None and _timestamp(progress) > _timestamp(local['observed_at']):
        raise ValueError('invalid progress timestamp')
    backlog = local['sync_backlog']
    if backlog is not None and (type(backlog) is not int or not 0 <= backlog <= 2**53 - 1):
        raise ValueError('invalid local backlog')
    validate_requests(local['requests'])


def _identity(data):
    payload = json.dumps(data, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(payload).hexdigest()


def _measurement(record):
    counter = record.get('requests')
    return 'unmeasured' if counter is None else counter | {'provenance': record['provenance']}


def _age(observed_at, as_of):
    if observed_at is None:
        return None
    age = int((_timestamp(as_of) - _timestamp(observed_at)).total_seconds())
    if age < 0:
        raise ValueError('observation after report time')
    return age


def compare_legacy_events(local, legacy=None, *, as_of=None):
    """Report a deterministic, read-only comparison against sanitized role observations."""
    _local_snapshot(local)
    diagnostics = []
    observed = {}
    legacy_id = None
    compatible = False
    events = []
    if legacy is None:
        diagnostics.append('missing_observation')
    elif not isinstance(legacy, dict) or type(legacy.get('schema_version')) is not int:
        raise ValueError('invalid event stream version')
    elif legacy['schema_version'] != 1:
        diagnostics.append('version_mismatch')
    else:
        events = normalize_events(
            legacy, timestamp=_timestamp, identifier=_identifier, sha=_sha, decisions=_DECISIONS,
        )
        observed, diagnostics = replay(events)
        canonical = sorted({_identity(event) for event in events})
        legacy_id = _identity(legacy | {'events': canonical})
        compatible = True

    local_at = local['observed_at']
    # Include every validated observation in the as-of bound, even if replay was ambiguous.
    legacy_at = max((event['observed_at'] for event in events), default=None)
    as_of = as_of if as_of is not None else max(local_at, legacy_at or local_at)
    local_age, legacy_age = _age(local_at, as_of), _age(legacy_at, as_of)
    same_task = local['task_id'] == legacy['task_id'] if compatible else None
    if same_task is False:
        diagnostics.append('task_mismatch')
    same_provenance = local['provenance'] == legacy['provenance'] if compatible else None
    if same_provenance is False:
        diagnostics.append('provenance_deficiency')

    same_head = state_matches = review_matches = None
    if same_task and same_provenance:
        if local['head_sha'] is None or observed.get('head_sha') is None:
            diagnostics.append('head_unavailable')
        else:
            same_head = local['head_sha'] == observed['head_sha']
            if not same_head:
                diagnostics.append('head_mismatch')
    if same_head:
        # Keep the original comparator's exact-head and exact-pin semantics.
        comparison = compare_snapshots(
            {key: local[key] for key in _FIELDS} | {'schema_version': 1, 'provenance': 'synthetic'},
            {key: observed[key] for key in ('head_sha', 'state', 'review', 'observed_at')}
            | {'schema_version': 1, 'task_id': local['task_id'], 'provenance': 'synthetic'},
        )
        state_matches, review_matches = comparison['state_matches'], comparison['review_matches']
        diagnostics.extend(comparison['diagnostics'])
    if observed.get('ci_status') is None:
        diagnostics.append('ci_unavailable')

    return {
        'schema_version': 2,
        'task_id': local['task_id'],
        'as_of': as_of,
        'local': {
            'snapshot_id': _identity(local), 'provenance': local['provenance'], 'observed_at': local_at,
            'age_seconds': local_age, 'state': local['state'], 'head_sha': local['head_sha'],
            'review': local['review'], 'last_progress': local.get('last_progress'),
            'sync_backlog': local.get('sync_backlog'),
        },
        'legacy': {
            'snapshot_id': legacy_id, 'provenance': legacy['provenance'], 'observed_at': legacy_at,
            'age_seconds': legacy_age, 'state': observed.get('state'), 'head_sha': observed.get('head_sha'),
            'review': observed.get('review'), 'ci_status': observed.get('ci_status'),
            'bundle_status': observed.get('bundle_status'),
            'last_progress': observed.get('last_progress'), 'counts': observed.get('counts'),
            'sync_backlog': observed.get('sync_backlog'), 'sources': observed.get('sources'),
            'confidence': observed.get('confidence'),
        } if compatible else None,
        'same_task': same_task,
        'same_head': same_head,
        'state_matches': state_matches,
        'review_matches': review_matches,
        'diagnostics': sorted(set(diagnostics)),
        'analysis_github_requests': 0,
        'local_github_requests': _measurement(local),
        'external_github_requests': _measurement(legacy) if compatible else 'unmeasured',
    }


_HEAD_CONFLICTS = {
    'ambiguous_observation', 'branch_mismatch', 'head_mismatch', 'publication_pin_mismatch',
    'provenance_mismatch', 'review_ci_failed', 'reused_head', 'stale_ci_head',
    'stale_review_pin', 'task_mismatch', 'current_ci_failed',
}


def verify_legacy_head(legacy, *, task_id, branch, head_sha, provenance):
    """Check one sanitized LF03A stream against independently supplied pins."""
    if not _identifier(task_id) or not _identifier(branch) or not _sha(head_sha):
        raise ValueError('invalid expected identity or pin')
    if provenance not in ('synthetic', 'operator_observed'):
        raise ValueError('invalid expected provenance')

    reasons = set()
    observed = {}
    if legacy is None:
        reasons.add('missing_observation')
    elif not isinstance(legacy, dict) or type(legacy.get('schema_version')) is not int:
        raise ValueError('invalid event stream version')
    elif legacy['schema_version'] != 1:
        reasons.add('version_mismatch')
    else:
        events = normalize_events(
            legacy, timestamp=_timestamp, identifier=_identifier, sha=_sha, decisions=_DECISIONS,
        )
        if legacy['task_id'] != task_id:
            reasons.add('task_mismatch')
        if legacy['provenance'] != provenance:
            reasons.add('provenance_mismatch')
        if not reasons:
            observed, diagnostics = replay(events, expected_branch=branch)
            reasons.update(diagnostics)
            if observed.get('state') is not None and observed.get('head_sha') is not None:
                if observed['head_sha'] != head_sha:
                    reasons.add('head_mismatch')
            if observed.get('ci_status') == 'failed':
                reasons.add('current_ci_failed')
            elif observed.get('ci_status') != 'passed':
                reasons.add('current_ci_unavailable')
            if observed.get('review') != {'decision': 'APPROVE', 'head_sha': head_sha}:
                reasons.add('approval_unavailable')

    verdict = 'FAIL' if reasons & _HEAD_CONFLICTS else 'UNKNOWN' if reasons else 'PASS'
    return {
        'schema_version': 1,
        'provenance': provenance,
        'host_validation': 'not_run',
        'expected_head_sha': head_sha,
        'verified_head_sha': head_sha if verdict == 'PASS' else None,
        'verdict': verdict,
        'reasons': sorted(reasons),
    }


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def _read_snapshot(path, *, private=False, dir_fd=None):
    flags = os.O_RDONLY | os.O_NONBLOCK
    if private:
        flags |= os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, dir_fd=dir_fd), 'rb') as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError('expected regular input file')
        if private and (metadata.st_mode & 0o077 or metadata.st_uid != os.geteuid()):
            raise ValueError('expected private input file')
        data = stream.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError('snapshot exceeds size limit')
    snapshot = json.loads(data.decode('utf-8'), object_pairs_hook=_unique_object)
    if not isinstance(snapshot, dict):
        raise ValueError('expected JSON snapshot object')
    return snapshot


def _write_report(path, data):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', dir=path.parent, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local', type=Path, required=True)
    parser.add_argument('--legacy', type=Path)
    parser.add_argument('--events', type=Path, help='sanitized legacy role event stream')
    parser.add_argument('--as-of', help='UTC observation cutoff for an event report')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    if args.legacy is not None and (args.events is not None or args.as_of is not None):
        parser.exit(2, 'telemetry: snapshot and event options cannot be combined\n')
    try:
        local = _read_snapshot(args.local)
        legacy = _read_snapshot(args.legacy) if args.legacy is not None else None
        if args.events is not None or args.as_of is not None or local.get('schema_version') == 2:
            if legacy is not None:
                raise ValueError('unsupported snapshot pair')
            events = _read_snapshot(args.events) if args.events is not None else None
            report = compare_legacy_events(local, events, as_of=args.as_of)
        else:
            report = compare_snapshots(local, legacy)
        data = json.dumps(report, sort_keys=True) + '\n'
    except (OSError, ValueError, RecursionError):
        parser.exit(2, 'telemetry: invalid or unreadable snapshot input\n')
    if args.output is None:
        print(data, end='')
        return
    try:
        if any(args.output.resolve() == path.resolve() for path in (args.local, args.legacy, args.events)
               if path is not None):
            raise ValueError('output aliases input')
        _write_report(args.output, data)
    except (OSError, ValueError, RuntimeError):
        parser.exit(2, 'telemetry: report output failed\n')


if __name__ == '__main__':
    main()
