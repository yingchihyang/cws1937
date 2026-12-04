"""Verify operator-supplied LF03B evidence offline."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

from .telemetry import (
    _DECISIONS, _age, _identifier, _identity, _read_snapshot, _sha, _timestamp,
    _write_report, compare_snapshots, verify_legacy_head,
)
from .telemetry_events import _EVENTS, _PAYLOAD, _SOURCES, normalize_events, validate_requests


_ROLES = tuple(_EVENTS)
_COMMON = {'id', 'kind', 'observed_at', 'confidence', 'issue', 'pr'}
_CONFLICTS = {'identity_mismatch', 'branch_mismatch', 'provenance_mismatch',
              'ambiguous_observation', 'canary_mismatch'}
_MAX_COUNT = 2**53 - 1
_MISSING_VALUES = {
    'observed_at': '2000-01-01T00:00:00Z', 'confidence': 'uncertain',
    'head_sha': '0' * 40, 'worker': 'unknown', 'branch': 'observed-branch',
    'bundle_status': 'published', 'ci_status': None, 'decision': 'APPROVE',
}


def _fields(record, required, optional=()):
    if (not isinstance(record, dict) or not required <= record.keys()
            or record.keys() - required - set(optional)):
        raise ValueError('invalid evidence fields')


def _number(value):
    return type(value) is int and 0 < value <= _MAX_COUNT


def _branch(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9._/-]{1,255}', value)


def _version(record):
    if type(record['schema_version']) is not int or record['schema_version'] != 1:
        raise ValueError('unsupported evidence version')


def _pins(pins):
    _fields(pins, {'repository', 'issue', 'pr', 'task_id', 'branch', 'head_sha', 'provenance'})
    if (not isinstance(pins['repository'], str)
            or not re.fullmatch(r'[a-z0-9_.-]{1,100}/[a-z0-9_.-]{1,100}', pins['repository'])
            or not _number(pins['issue']) or not _number(pins['pr'])
            or not _identifier(pins['task_id']) or not _branch(pins['branch'])
            or not _sha(pins['head_sha'])
            or pins['provenance'] not in ('synthetic', 'operator_observed')):
        raise ValueError('invalid expected identity')


def _normalize_role(role, export, pins, as_of, max_age, events, seen, reasons):
    """Adapt only the selected role's sanitized records to LF03A events."""
    if export is None:
        reasons.add('source_missing')
        return {'role': role, 'status': 'missing'}

    _fields(export, {'schema_version', 'source', 'provenance', 'repository', 'task_id',
                     'start', 'end', 'observed_at', 'events'}, {'requests', 'backlog'})
    _version(export)
    if export['source'] not in tuple(_SOURCES[role]):
        raise ValueError('invalid role source')
    if export['provenance'] != pins['provenance']:
        reasons.add('provenance_mismatch')
    for field in ('repository', 'task_id'):
        if export[field] is None:
            reasons.add('identity_missing')
        elif export[field] != pins[field]:
            reasons.add('identity_mismatch')

    start, end, observed_at = (export[key] for key in ('start', 'end', 'observed_at'))
    if not _timestamp(start) <= _timestamp(end) <= _timestamp(observed_at):
        raise ValueError('invalid collection interval')
    age = _age(observed_at, as_of)
    interval_age = _age(end, as_of)
    freshness = 'fresh' if interval_age <= max_age else 'stale'
    if freshness == 'stale':
        reasons.add('source_stale')

    requests = export.get('requests')
    validate_requests(requests)
    backlog = export.get('backlog')
    if backlog is not None and (type(backlog) is not int or not 0 <= backlog <= _MAX_COUNT):
        raise ValueError('invalid measured backlog')

    records = export['events']
    if not isinstance(records, list) or len(records) > 256:
        raise ValueError('invalid export event list')
    counts = Counter()
    unknown = set()
    for record in records:
        if not isinstance(record, dict) or record.get('kind') not in tuple(_EVENTS[role]):
            raise ValueError('invalid role observation')
        kind = record['kind']
        _fields(record, {'id', 'kind'}, (_COMMON | _PAYLOAD[kind]) - {'id', 'kind'})
        if not _identifier(record['id']):
            raise ValueError('invalid event identity')
        fingerprint = _identity([role, export['source'], record])
        prior = seen.setdefault(record['id'], fingerprint)
        if prior != fingerprint:
            reasons.add('ambiguous_observation')
        required = (_COMMON | _PAYLOAD[kind]) - {'pr'}
        if role != 'controller':
            required.add('pr')
        missing = {key for key in required if record.get(key) is None}
        if missing & {'issue', 'pr'}:
            reasons.add('identity_missing')
        for field in ('issue', 'pr'):
            number = record.get(field)
            if number is not None:
                if not _number(number):
                    raise ValueError('invalid observed identity')
                if number != pins[field]:
                    reasons.add('identity_mismatch')
        at = record.get('observed_at')
        if at is not None:
            _timestamp(at)
            if not start <= at <= end:
                raise ValueError('event outside collection interval')
        event = {key: value for key, value in record.items() if key not in ('issue', 'pr')}
        event.update(role=role, source=export['source'])
        if event.get('branch') is not None:
            if not _branch(event['branch']):
                raise ValueError('invalid observed branch')
            if event['branch'] != pins['branch']:
                reasons.add('branch_mismatch')
            event['branch'] = 'observed-branch'
        if missing:
            unknown.update(missing)
        payload_missing = missing - {'issue', 'pr'}
        if payload_missing:
            # Validate fields that were supplied without sending the partial record to replay.
            candidate = event | {key: _MISSING_VALUES[key] for key in payload_missing}
            normalize_events(
                {'schema_version': 1, 'task_id': pins['task_id'], 'provenance': pins['provenance'],
                 'events': [candidate], 'requests': None},
                timestamp=_timestamp, identifier=_identifier, sha=_sha, decisions=_DECISIONS,
            )
            reasons.add('partial_observation')
            continue
        events.append(event)
        counts[kind] += 1

    return {
        'role': role, 'source': export['source'], 'status': 'partial' if unknown else 'supplied',
        'provenance': pins['provenance'] if export['provenance'] == pins['provenance'] else 'unknown',
        'sha256': _identity(export), 'start': start, 'end': end, 'observed_at': observed_at,
        'age_seconds': age, 'interval_age_seconds': interval_age,
        'freshness': freshness, 'unknown_event_fields': sorted(unknown),
        'event_counts': dict(counts), 'requests': 'unmeasured' if requests is None else requests,
        'backlog': 'unmeasured' if backlog is None else backlog,
    }


def _compare_canary(canary, pins, as_of, max_age, reasons):
    _fields(canary, {'schema_version', 'repository', 'issue', 'pr', 'branch', 'snapshot'})
    _version(canary)
    for field in ('repository', 'issue', 'pr', 'branch'):
        if canary[field] is None:
            reasons.add('identity_missing')
        elif type(canary[field]) is not type(pins[field]) or canary[field] != pins[field]:
            reasons.add('identity_mismatch')
    snapshot = canary['snapshot']
    _fields(snapshot, {'schema_version', 'provenance', 'task_id', 'observed_at',
                       'head_sha', 'state', 'review'})
    if snapshot['provenance'] != pins['provenance']:
        reasons.add('provenance_mismatch')
    expected = {
        'schema_version': 1, 'provenance': 'synthetic', 'task_id': pins['task_id'],
        'observed_at': as_of, 'head_sha': pins['head_sha'], 'state': 'APPROVED',
        'review': {'head_sha': pins['head_sha'], 'decision': 'APPROVE'},
    }
    comparison = compare_snapshots(expected, snapshot | {'provenance': 'synthetic'})
    matches = {key: comparison[key] for key in
               ('same_task', 'same_head', 'state_matches', 'review_matches')}
    if False in matches.values() or 'stale_review_pin' in comparison['diagnostics']:
        reasons.add('canary_mismatch')
    elif None in matches.values():
        reasons.add('canary_incomplete')
    age = _age(snapshot['observed_at'], as_of)
    if age > max_age:
        reasons.add('canary_stale')
    return {'sha256': _identity(canary), 'observed_at': snapshot['observed_at'],
            'age_seconds': age, 'freshness': 'fresh' if age <= max_age else 'stale',
            'matches': matches, 'diagnostics': comparison['diagnostics']}


def verify_cycle(pins, exports, *, as_of, max_age, canary=None):
    """Return one offline consistency verdict and a redacted evidence manifest."""
    _pins(pins)
    _timestamp(as_of)
    if not _number(max_age):
        raise ValueError('invalid freshness threshold')
    _fields(exports, set(), _ROLES)
    events, seen, reasons = [], {}, set()
    sources = [_normalize_role(role, exports.get(role), pins, as_of, max_age, events, seen, reasons)
               for role in _ROLES]
    stream = {'schema_version': 1, 'task_id': pins['task_id'], 'provenance': pins['provenance'],
              'events': events, 'requests': None}
    replay_input = None if reasons & {'partial_observation', 'source_missing'} else stream
    if replay_input is None:
        normalize_events(stream, timestamp=_timestamp, identifier=_identifier,
                         sha=_sha, decisions=_DECISIONS)
    gate = verify_legacy_head(replay_input, task_id=pins['task_id'], branch='observed-branch',
                              head_sha=pins['head_sha'], provenance=pins['provenance'])
    reasons.update(gate['reasons'])
    canary_report = None
    if canary is not None:
        canary_report = _compare_canary(canary, pins, as_of, max_age, reasons)
    verdict = 'FAIL' if gate['verdict'] == 'FAIL' or reasons & _CONFLICTS else (
        'UNKNOWN' if reasons else 'PASS'
    )
    return gate | {
        'verdict': verdict, 'verified_head_sha': pins['head_sha'] if verdict == 'PASS' else None,
        'reasons': sorted(reasons), 'issue': pins['issue'], 'pr': pins['pr'],
        'scope_sha256': _identity([pins[key] for key in ('repository', 'issue', 'pr', 'head_sha')]),
        'as_of': as_of, 'max_age_seconds': max_age,
        'sources': sources, 'canary': canary_report,
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, 'head evidence: invalid arguments\n')


def _summarize(cycles):
    lines = []
    for index, cycle in enumerate(cycles, 1):
        reasons = ', '.join(cycle['reasons']) or 'none'
        sources = []
        for source in cycle['sources']:
            count = source.get('requests', 'unmeasured')
            requests = count if isinstance(count, str) else f"{count['count']}/{count['unit']}"
            sources.append(f"{source['role']} {source.get('freshness', 'unknown')}, requests {requests}")
        lines.append(f"Cycle {index} {cycle['verdict']} for {cycle['expected_head_sha']}. "
                     f"Reasons {reasons}. {'; '.join(sources)}.")
    return lines


def main(argv=None):
    parser = _Parser(description=__doc__)
    parser.add_argument('--cycle', type=Path, action='append', required=True,
                        help='private cycle descriptor; repeat for up to three cycles')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true', help='read and verify without writing a report')
    mode.add_argument('--output', type=Path, help='write a private JSON report atomically')
    args = parser.parse_args(argv)
    if not 1 <= len(args.cycle) <= 3:
        parser.error('invalid cycle count')

    inputs = []
    cycles = []

    def read(path):
        inputs.append(path)
        return _read_snapshot(path, private=True)

    try:
        for path in args.cycle:
            cycle = read(path)
            _fields(cycle, {'schema_version', 'expected', 'as_of', 'max_age_seconds', 'sources'}, {'canary'})
            _version(cycle)
            _fields(cycle['sources'], set(), _ROLES)
            exports = {role: read(path.parent / filename) for role, filename in cycle['sources'].items()
                       if filename is not None}
            canary = read(path.parent / cycle['canary']) if cycle.get('canary') is not None else None
            cycles.append(verify_cycle(cycle['expected'], exports, as_of=cycle['as_of'],
                                       max_age=cycle['max_age_seconds'], canary=canary))
    except (OSError, ValueError, TypeError, RecursionError):
        parser.exit(2, 'head evidence: invalid or unreadable input\n')

    verdicts = {cycle['verdict'] for cycle in cycles}
    distinct = len({cycle['scope_sha256'] for cycle in cycles}) == len(cycles)
    verdict = ('FAIL' if 'FAIL' in verdicts else 'UNKNOWN'
               if 'UNKNOWN' in verdicts or not distinct else 'PASS')
    acceptance = ('insufficient_cycles' if len(cycles) < 2 else 'duplicate_cycle' if not distinct
                  else 'offline_review_pending')
    report = {
        'schema_version': 1, 'host_validation': 'not_run', 'analysis_github_requests': 0,
        'verdict': verdict, 'acceptance': acceptance, 'cycles': cycles, 'summary': _summarize(cycles),
    }
    if args.check:
        print(f'{verdict} ({len(cycles)} cycles, host validation not run)')
    else:
        try:
            if any(args.output.resolve() == path.resolve() for path in inputs) or (
                args.output.exists() and any(args.output.samefile(path) for path in inputs)
            ):
                raise ValueError('output aliases input')
            _write_report(args.output, json.dumps(report, sort_keys=True) + '\n')
        except (OSError, ValueError, RuntimeError):
            parser.exit(2, 'head evidence: report output failed\n')
    return {'PASS': 0, 'FAIL': 1, 'UNKNOWN': 3}[verdict]


if __name__ == '__main__':
    sys.exit(main())
