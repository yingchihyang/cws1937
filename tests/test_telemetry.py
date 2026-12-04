"""Authored synthetic snapshots for issue #34 software verification."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from automation.local_control.telemetry import MAX_INPUT_BYTES, compare_legacy_events, compare_snapshots, main


OLD = 'a' * 40
NEW = 'b' * 40


def snapshot(second=0, state='QUEUED', head=None, review=None):
    return {
        'schema_version': 1,
        'provenance': 'synthetic',
        'task_id': 'fixture-34',
        'observed_at': f'2000-01-01T00:00:{second:02d}Z',
        'state': state,
        'head_sha': head,
        'review': review,
    }


class TelemetryTests(unittest.TestCase):
    def test_revision_snapshot_replay_has_no_side_effects(self):
        changes = {'decision': 'REQUEST_CHANGES', 'head_sha': OLD}
        approval = {'decision': 'APPROVE', 'head_sha': NEW}
        queued = snapshot()
        claimed = snapshot(1, 'RUNNING')
        submitted = snapshot(2, 'REVIEW', OLD)
        revision = snapshot(3, 'REVISION', OLD, changes)
        resubmitted = snapshot(4, 'REVIEW', NEW, changes)
        approved = snapshot(5, 'APPROVED', NEW, approval)
        pairs = [
            (queued, None), (claimed, claimed), (submitted, claimed),
            (submitted, submitted), (revision, revision), (resubmitted, revision),
            (resubmitted, resubmitted), (approved, approved),
        ]
        diagnostics = [
            ['missing_observation'], ['head_unavailable'], ['head_unavailable'],
            ['review_unavailable'], [], ['head_mismatch'], ['stale_review_pin'], [],
        ]
        with ExitStack() as stack:
            for target in (
                'socket.socket', 'subprocess.Popen', 'sqlite3.connect', 'builtins.open',
                'io.open', 'os.open', 'os.system', 'os.replace',
                'automation.local_control.Ledger.transition',
                'automation.local_control.shadow.Shadow.ingest',
                'automation.local_control.gateway.Gateway.reconcile',
            ):
                stack.enter_context(patch(target, side_effect=AssertionError(target)))
            reports = [compare_snapshots(*pair) for pair in pairs]
            self.assertEqual(list(reversed(reports)), [compare_snapshots(*pair) for pair in reversed(pairs)])

        self.assertEqual([report['diagnostics'] for report in reports], diagnostics)
        self.assertTrue(reports[4]['review_matches'])
        self.assertIsNone(reports[5]['state_matches'])
        self.assertIsNone(reports[5]['review_matches'])
        self.assertIsNone(reports[6]['review_matches'])
        self.assertTrue(reports[7]['review_matches'])
        self.assertEqual(reports[7]['external_github_requests'], 'unmeasured')

    def test_comparison_gates_and_divergence(self):
        local = snapshot(0, 'APPROVED', NEW, {'decision': 'APPROVE', 'head_sha': NEW})
        legacy = snapshot(0, 'REVISION', NEW, {'decision': 'REQUEST_CHANGES', 'head_sha': NEW})
        report = compare_snapshots(local, legacy)
        self.assertEqual(report['diagnostics'], ['phase_divergence', 'review_divergence'])
        self.assertIs(report['state_matches'], False)
        self.assertIs(report['review_matches'], False)
        report = compare_snapshots(local, legacy | {'task_id': 'different'})
        self.assertEqual(report['diagnostics'], ['task_mismatch'])
        self.assertIsNone(report['same_head'])
        self.assertIsNone(report['state_matches'])
        self.assertIsNone(report['review_matches'])
        report = compare_snapshots(local, legacy | {'state': None, 'review': None})
        self.assertEqual(report['diagnostics'], ['state_unavailable', 'review_unavailable'])
        self.assertIsNone(report['state_matches'])

    def test_cli_rejects_bad_inputs_without_echoing_payload_or_path(self):
        valid = snapshot()
        invalid = [
            b'null', b'{"schema_version":1,"schema_version":1}', b' ' * (MAX_INPUT_BYTES + 1),
            b'[' * 2_000, b'\xff',
            *(json.dumps(valid | fields).encode() for fields in (
                {'schema_version': True}, {'schema_version': 2}, {'provenance': 'operator'},
                {'observed_at': '2000-02-30T00:00:00Z'}, {'head_sha': 'abcdef0'},
                {'review': {'head_sha': NEW}}, {'unexpected': 'fixture-unrecognized'},
                {'review': {'decision': 'APPROVE', 'head_sha': None}},
            )),
        ]
        with tempfile.TemporaryDirectory() as directory:
            local = Path(directory) / 'local.json'
            legacy = Path(directory) / 'fixture-invalid.json'
            local.write_text(json.dumps(valid), encoding='utf-8')
            for payload in invalid:
                with self.subTest(payload=payload[:80]):
                    legacy.write_bytes(payload)
                    with redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
                        with self.assertRaises(SystemExit) as error:
                            main(['--local', str(local), '--legacy', str(legacy)])
                    self.assertEqual(error.exception.code, 2)
                    self.assertEqual(stdout.getvalue(), '')
                    self.assertEqual(stderr.getvalue(), 'telemetry: invalid or unreadable snapshot input\n')
            with redirect_stdout(io.StringIO()) as stdout:
                main(['--local', str(local)])
            self.assertEqual(json.loads(stdout.getvalue()), compare_snapshots(valid))
            legacy.write_text(json.dumps(valid), encoding='utf-8')
            with redirect_stdout(io.StringIO()) as stdout:
                main(['--local', str(local), '--legacy', str(legacy)])
            self.assertEqual(json.loads(stdout.getvalue()), compare_snapshots(valid, valid))


def legacy_event(second, role, kind, **payload):
    return {
        'id': f'event-{second}',
        'role': role,
        'kind': kind,
        'observed_at': snapshot(second)['observed_at'],
        'confidence': 'direct',
        'source': f'{role}_log',
        **payload,
    }


def lifecycle():
    return [
        legacy_event(0, 'controller', 'issue'),
        legacy_event(1, 'controller', 'claimed', worker='fixture-worker'),
        legacy_event(2, 'controller', 'bundle', worker='fixture-worker', branch='fixture-branch', head_sha=OLD),
        legacy_event(3, 'publisher', 'pr_updated', branch='fixture-branch', head_sha=OLD, bundle_status='published'),
        legacy_event(4, 'reviewer', 'review', head_sha=OLD, decision='REQUEST_CHANGES'),
        legacy_event(5, 'controller', 'bundle', worker='fixture-worker', branch='fixture-branch', head_sha=NEW),
        legacy_event(6, 'publisher', 'pr_updated', branch='fixture-branch', head_sha=NEW, bundle_status='published'),
        legacy_event(7, 'reviewer', 'review', head_sha=OLD, decision='APPROVE'),
        legacy_event(8, 'publisher', 'ci', head_sha=NEW, ci_status='passed'),
        legacy_event(9, 'reviewer', 'review', head_sha=NEW, decision='APPROVE'),
    ]


def legacy_stream(events):
    return {
        'schema_version': 1, 'task_id': 'fixture-34', 'provenance': 'synthetic',
        'events': events, 'requests': {'unit': 'cycle', 'count': 12},
    }


def canary(provenance='synthetic'):
    return snapshot(9, 'APPROVED', NEW, {'decision': 'APPROVE', 'head_sha': NEW}) | {
        'schema_version': 2, 'provenance': provenance, 'last_progress': snapshot(9)['observed_at'],
        'sync_backlog': 0, 'requests': {'unit': 'cycle', 'count': 3},
    }


class LegacyTelemetryTests(unittest.TestCase):
    def test_revision_event_replay_is_deterministic_and_read_only(self):
        events = lifecycle()
        with ExitStack() as stack:
            for target in (
                'socket.socket', 'subprocess.Popen', 'sqlite3.connect', 'builtins.open', 'io.open',
                'os.open', 'os.system', 'os.replace', 'automation.local_control.Ledger.transition',
                'automation.local_control.shadow.Shadow.ingest',
                'automation.local_control.gateway.Gateway.reconcile',
            ):
                stack.enter_context(patch(target, side_effect=AssertionError(target)))
            as_of = snapshot(12)['observed_at']
            report = compare_legacy_events(canary(), legacy_stream(events), as_of=as_of)
            retry = compare_legacy_events(
                canary(), legacy_stream([*reversed(events), events[2]]), as_of=as_of,
            )

        self.assertEqual(report, retry)
        self.assertTrue(report['state_matches'])
        self.assertTrue(report['review_matches'])
        self.assertEqual(report['diagnostics'], ['stale_review_pin'])
        self.assertEqual(report['legacy']['review'], {'decision': 'APPROVE', 'head_sha': NEW})
        self.assertEqual(report['legacy']['ci_status'], 'passed')
        self.assertEqual(report['legacy']['age_seconds'], 3)
        self.assertEqual(report['local']['age_seconds'], 3)
        self.assertEqual(report['legacy']['last_progress'], events[-1]['observed_at'])
        self.assertEqual(report['legacy']['counts'], {
            'phases': {'QUEUED': 1, 'RUNNING': 1, 'REVIEW': 2, 'REVISION': 1, 'APPROVED': 1},
            'published': 2, 'reviews': 2, 'revisions': 1, 'pending': 0,
        })
        self.assertEqual(report['analysis_github_requests'], 0)
        self.assertEqual(report['external_github_requests'], {'unit': 'cycle', 'count': 12, 'provenance': 'synthetic'})
        self.assertEqual(report['local_github_requests']['count'], 3)
        self.assertNotIn('fixture-worker', json.dumps(report))
        self.assertNotIn('fixture-branch', json.dumps(report))

    def test_missing_delayed_ambiguous_and_stale_evidence(self):
        events = lifecycle()
        cases = [
            (None, 'missing_observation'),
            (legacy_stream([]), 'missing_observation'),
            (legacy_stream(events[1:]), 'missing_observation'),
            (legacy_stream(events[:3] + events[4:5]), 'missing_observation'),
            (legacy_stream(events[:6]), 'publication_pending'),
            (legacy_stream(events[:6]), 'head_mismatch'),
            (legacy_stream(events[:8]), 'stale_review_pin'),
            (legacy_stream([*events, events[5] | {'head_sha': OLD}]), 'ambiguous_observation'),
            (legacy_stream([*events, events[5] | {'id': 'other-id'}]), 'ambiguous_observation'),
            (legacy_stream(events[:9] + [events[9] | {'confidence': 'uncertain'}]), 'provenance_deficiency'),
            (legacy_stream(events) | {'schema_version': 3}, 'version_mismatch'),
            (legacy_stream(events) | {'task_id': 'another-task'}, 'task_mismatch'),
        ]
        for stream, diagnostic in cases:
            with self.subTest(diagnostic=diagnostic):
                report = compare_legacy_events(canary(), stream)
                self.assertIn(diagnostic, report['diagnostics'])
                self.assertIsNone(report['review_matches'])
                if diagnostic != 'stale_review_pin':
                    self.assertIsNone(report['state_matches'])
        pending = compare_legacy_events(canary(), legacy_stream(events[:6]))
        self.assertEqual(pending['legacy']['bundle_status'], 'pending')
        self.assertEqual(pending['legacy']['sync_backlog'], 1)
        self.assertEqual(pending['legacy']['counts']['pending'], 1)
        stale = compare_legacy_events(canary(), legacy_stream(events[:8]))
        self.assertFalse(stale['state_matches'])
        self.assertEqual(stale['legacy']['review']['head_sha'], OLD)

    def test_role_schema_and_measurement_provenance(self):
        events = lifecycle()
        stream = legacy_stream(events) | {'provenance': 'operator_observed', 'requests': None}
        report = compare_legacy_events(canary('operator_observed'), stream)
        self.assertTrue(report['review_matches'])
        self.assertEqual(report['local_github_requests']['provenance'], 'operator_observed')
        self.assertEqual(report['external_github_requests'], 'unmeasured')
        mixed = compare_legacy_events(canary(), stream)
        self.assertIn('provenance_deficiency', mixed['diagnostics'])
        self.assertIsNone(mixed['state_matches'])
        for fields in (
            {'role': 'controller'}, {'source': 'publisher_log'}, {'confidence': None},
            {'decision': 'APPROVE anyway'}, {'head_sha': 'short'}, {'notes': 'unsupported'},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                compare_legacy_events(canary(), legacy_stream(events[:-1] + [events[-1] | fields]))

    def test_event_cli_atomically_replaces_report_and_preserves_input(self):
        with tempfile.TemporaryDirectory() as directory:
            local, events, out = (Path(directory) / name for name in ('local', 'events', 'report'))
            local.write_text(json.dumps(canary()))
            events.write_text(json.dumps(legacy_stream(lifecycle())))
            out.write_text('old report')
            args = ['--local', str(local), '--events', str(events), '--output']
            with patch('os.replace', side_effect=OSError), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    main([*args, str(out)])
            self.assertEqual(out.read_text(), 'old report')
            self.assertEqual(set(Path(directory).iterdir()), {local, events, out})
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main([*args, str(local)])
            self.assertEqual(json.loads(local.read_text()), canary())
            with redirect_stdout(io.StringIO()) as stdout:
                main([*args, str(out)])
            self.assertEqual(stdout.getvalue(), '')
            self.assertEqual(json.loads(out.read_text()), compare_legacy_events(canary(), legacy_stream(lifecycle())))
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)
