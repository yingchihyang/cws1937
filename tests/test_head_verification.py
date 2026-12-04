"""Authored synthetic role events for issue #36 software verification."""

from contextlib import ExitStack
import unittest
from unittest.mock import patch

from automation.local_control.telemetry import verify_legacy_head


OLD = 'a' * 40
NEW = 'b' * 40
TASK = 'fixture-36'
BRANCH = 'fixture-branch'


def stream():
    records = [
        ('controller', 'issue', {}),
        ('controller', 'claimed', {'worker': 'fixture-worker'}),
    ]
    for head, decision in ((OLD, 'REQUEST_CHANGES'), (NEW, 'APPROVE')):
        records.extend([
            ('controller', 'bundle', {'head_sha': head, 'branch': BRANCH, 'worker': 'fixture-worker'}),
            ('publisher', 'pr_updated', {'head_sha': head, 'branch': BRANCH, 'bundle_status': 'published'}),
            ('publisher', 'ci', {'head_sha': head, 'ci_status': 'passed'}),
            ('reviewer', 'review', {'head_sha': head, 'decision': decision}),
        ])
    return {
        'schema_version': 1, 'task_id': TASK, 'provenance': 'synthetic', 'requests': None,
        'events': [
            {
                'id': f'fixture-{index}', 'role': role, 'kind': kind,
                'observed_at': f'2000-01-01T00:00:{index:02}Z',
                'source': f'{role}_log', 'confidence': 'direct', **payload,
            }
            for index, (role, kind, payload) in enumerate(records)
        ],
    }


def verify(evidence, **overrides):
    pins = dict(task_id=TASK, branch=BRANCH, head_sha=NEW, provenance='synthetic')
    return verify_legacy_head(evidence, **(pins | overrides))


class HeadVerificationTests(unittest.TestCase):
    def test_revision_and_idempotent_reordering_are_offline(self):
        evidence = stream()
        events = evidence['events']
        with ExitStack() as stack:
            for target in ('socket.socket', 'subprocess.Popen', 'sqlite3.connect',
                           'builtins.open', 'io.open', 'os.open', 'os.replace'):
                stack.enter_context(patch(target, side_effect=AssertionError(target)))
            result = verify(evidence)
            retry = verify(evidence | {'events': [*reversed(events), events[2]]})
        self.assertEqual(result, retry)
        self.assertEqual(result['verdict'], 'PASS')
        self.assertEqual(result['verified_head_sha'], NEW)
        self.assertEqual(result['reasons'], [])
        self.assertEqual(result['host_validation'], 'not_run')

    def test_conflicts_fail_closed(self):
        evidence = stream()
        events = evidence['events']
        cases = [
            (events, {'head_sha': OLD}, 'head_mismatch'),
            (events, {'branch': 'other'}, 'branch_mismatch'),
            (events, {'task_id': 'other'}, 'task_mismatch'),
            (events, {'provenance': 'operator_observed'}, 'provenance_mismatch'),
            (events[:7] + [events[7] | {'head_sha': OLD}] + events[8:], {}, 'publication_pin_mismatch'),
            (events[:9] + [events[9] | {'head_sha': OLD}], {}, 'stale_review_pin'),
            (events[:8] + [events[8] | {'head_sha': OLD}] + events[9:], {}, 'stale_ci_head'),
            (events[:8] + [events[8] | {'ci_status': 'failed'}] + events[9:], {}, 'review_ci_failed'),
            ([*events, events[2] | {'head_sha': NEW}], {}, 'ambiguous_observation'),
            (events[:9] + [events[9] | {'observed_at': events[8]['observed_at']}], {}, 'ambiguous_observation'),
        ]
        for records, pins, reason in cases:
            with self.subTest(reason=reason):
                result = verify(evidence | {'events': records}, **pins)
                self.assertEqual(result['verdict'], 'FAIL')
                self.assertIsNone(result['verified_head_sha'])
                self.assertIn(reason, result['reasons'])

    def test_gaps_do_not_verify_a_head(self):
        evidence = stream()
        events = evidence['events']
        after_review = events[8] | {'observed_at': '2000-01-01T00:00:10Z'}
        cases = [
            (None, 'missing_observation'),
            (evidence | {'events': events[:7]}, 'publication_pending'),
            (evidence | {'events': events[:9]}, 'approval_unavailable'),
            (evidence | {'events': events[:4] + events[5:]}, 'review_ci_unavailable'),
            (evidence | {'events': events[:8] + [events[9], after_review]}, 'review_ci_unavailable'),
            (evidence | {'events': events[:9] + [events[9] | {'confidence': 'uncertain'}]},
             'provenance_deficiency'),
            (evidence | {'schema_version': 2}, 'version_mismatch'),
        ]
        for records, reason in cases:
            with self.subTest(reason=reason):
                result = verify(records)
                self.assertEqual(result['verdict'], 'UNKNOWN')
                self.assertIsNone(result['verified_head_sha'])
                self.assertIn(reason, result['reasons'])
