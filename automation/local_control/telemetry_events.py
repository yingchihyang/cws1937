"""Normalize and replay sanitized legacy observations offline."""

from collections import Counter

# Each role may assert only the observations listed here.
_EVENTS = {
    'controller': {'issue', 'claimed', 'bundle'},
    'publisher': {'pr_updated', 'ci'},
    'reviewer': {'review'},
}
_COMMON = {'id', 'role', 'kind', 'observed_at', 'confidence', 'source'}
_PAYLOAD = {
    'issue': set(),
    'claimed': {'worker'},
    'bundle': {'head_sha', 'branch', 'worker'},
    'pr_updated': {'head_sha', 'branch', 'bundle_status'},
    'ci': {'head_sha', 'ci_status'},
    'review': {'head_sha', 'decision'},
}
_SOURCES = {
    'controller': {'controller_status', 'controller_log'},
    'publisher': {'publisher_status', 'publisher_log'},
    'reviewer': {'reviewer_status', 'reviewer_log'},
}


def validate_requests(value):
    """Validate an instrumented count over a caller-declared interval."""
    if value is not None and (
        not isinstance(value, dict) or value.keys() != {'unit', 'count'}
        or value['unit'] not in ('cycle', 'hour')
        or type(value['count']) is not int or not 0 <= value['count'] <= 2**53 - 1
    ):
        raise ValueError('invalid request counter')


def normalize_events(stream, *, timestamp, identifier, sha, decisions):
    fields = {'schema_version', 'task_id', 'provenance', 'events', 'requests'}
    if stream.keys() != fields or not identifier(stream['task_id']):
        raise ValueError('invalid event stream fields')
    if stream['provenance'] not in ('synthetic', 'operator_observed'):
        raise ValueError('invalid event provenance')
    validate_requests(stream['requests'])
    events = stream['events']
    if not isinstance(events, list) or len(events) > 256:
        raise ValueError('invalid event list')
    for event in events:
        if not isinstance(event, dict):
            raise ValueError('invalid event')
        role, kind = event.get('role'), event.get('kind')
        if not isinstance(role, str) or role not in _EVENTS:
            raise ValueError('invalid observation role')
        if not isinstance(kind, str) or kind not in _EVENTS[role]:
            raise ValueError('invalid role event')
        if event.keys() != _COMMON | _PAYLOAD[kind] or not identifier(event['id']):
            raise ValueError('invalid event fields')
        timestamp(event['observed_at'])
        if event['confidence'] not in ('direct', 'uncertain'):
            raise ValueError('invalid confidence')
        if event['source'] not in tuple(_SOURCES[role]):
            raise ValueError('invalid observation source')
        if 'head_sha' in event and not sha(event['head_sha']):
            raise ValueError('invalid event head or pin')
        if any(not identifier(event[key]) for key in ('worker', 'branch') if key in event):
            raise ValueError('invalid worker or branch alias')
        if kind == 'pr_updated' and event['bundle_status'] != 'published':
            raise ValueError('invalid publication status')
        if kind == 'ci' and event['ci_status'] not in ('pending', 'passed', 'failed', None):
            raise ValueError('invalid CI status')
        if kind == 'review' and event['decision'] not in decisions:
            raise ValueError('invalid review decision')
    return events


def replay(events, *, expected_branch=None):
    """Fold one task's observations, making uncertainty visible in diagnostics."""
    unique = {}
    diagnostics = set()
    for event in events:
        prior = unique.setdefault(event['id'], event)
        if prior != event:
            return {}, ['ambiguous_observation']

    ordered = sorted(unique.values(), key=lambda event: event['observed_at'])
    counts = Counter()
    state = head = pending = branch = review = ci = last_progress = None
    seen_times = set()
    published_heads = set()
    expected = {
        'issue': (None,), 'claimed': ('QUEUED',), 'bundle': ('RUNNING', 'REVISION'),
        'pr_updated': ('RUNNING', 'REVISION'), 'review': ('REVIEW',),
    }
    for event in ordered:
        at, kind = event['observed_at'], event['kind']
        if at in seen_times:
            return {}, ['ambiguous_observation']
        seen_times.add(at)
        if event['confidence'] != 'direct':
            diagnostics.add('provenance_deficiency')
            continue
        if expected_branch is not None and kind in ('bundle', 'pr_updated'):
            if event['branch'] != expected_branch:
                diagnostics.add('branch_mismatch')
        if kind in ('review', 'ci') and event['head_sha'] != head:
            if head is None or (pending is not None and event['head_sha'] == pending[0]):
                diagnostics.add('missing_observation')
            else:
                diagnostics.add('stale_review_pin' if kind == 'review' else 'stale_ci_head')
            continue
        if kind == 'ci':
            ci = event['ci_status']
            continue
        if state not in expected[kind]:
            diagnostics.add('missing_observation')
            continue
        if kind == 'issue':
            state = 'QUEUED'
        elif kind == 'claimed':
            state = 'RUNNING'
        elif kind == 'bundle':
            if pending is not None or event['head_sha'] == head:
                return {}, sorted(diagnostics | {'ambiguous_observation'})
            pending = (event['head_sha'], event['branch'])
        elif kind == 'pr_updated':
            if pending != (event['head_sha'], event['branch']) or branch not in (None, event['branch']):
                diagnostics.add(
                    'publication_pin_mismatch' if expected_branch is not None and pending is not None
                    else 'missing_observation'
                )
                continue
            head, branch = pending
            if expected_branch is not None and head in published_heads:
                diagnostics.add('reused_head')
            published_heads.add(head)
            pending = None
            state, ci = 'REVIEW', None
        elif kind == 'review':
            if expected_branch is not None and ci != 'passed':
                diagnostics.add('review_ci_failed' if ci == 'failed' else 'review_ci_unavailable')
            review = {'decision': event['decision'], 'head_sha': head}
            state = 'REVISION' if event['decision'] == 'REQUEST_CHANGES' else 'APPROVED'
        counts[kind] += 1
        if kind != 'bundle':
            counts[state] += 1
        last_progress = at

    if not ordered:
        diagnostics.add('missing_observation')
    if pending is not None:
        diagnostics.add('publication_pending')
    incomplete = diagnostics & {'missing_observation', 'provenance_deficiency'}
    return {
        'observed_at': ordered[-1]['observed_at'] if ordered else None,
        'head_sha': head if not incomplete else None,
        'state': state if not incomplete and pending is None else None,
        'review': review if not incomplete and pending is None else None,
        'ci_status': ci if not incomplete and pending is None else None,
        'bundle_status': (
            None if incomplete else 'pending' if pending is not None
            else 'published' if head is not None else None
        ),
        'last_progress': last_progress,
        'counts': {
            'phases': {phase: counts[phase] for phase in ('QUEUED', 'RUNNING', 'REVIEW', 'REVISION', 'APPROVED')},
            'published': counts['pr_updated'],
            'reviews': counts['review'],
            'revisions': counts['REVISION'],
            'pending': int(pending is not None),
        } if ordered and not incomplete else None,
        'sync_backlog': int(pending is not None) if ordered and not incomplete else None,
        'sources': sorted({event['source'] for event in ordered}),
        'confidence': 'uncertain' if 'provenance_deficiency' in diagnostics else 'direct' if ordered else None,
    }, sorted(diagnostics)
