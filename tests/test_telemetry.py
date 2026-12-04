"""Authored synthetic snapshots for issue #34 software verification."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from automation.local_control.telemetry import MAX_INPUT_BYTES, compare_snapshots, main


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
