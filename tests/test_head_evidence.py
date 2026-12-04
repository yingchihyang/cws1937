"""Synthetic verification of the private, offline LF03B entry point."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from automation.local_control.head_evidence import main, verify_cycle
from test_head_verification import BRANCH, NEW, TASK, stream


AT = '2000-01-01T00:00:11Z'
PINS = {
    'repository': 'fixture/repository', 'issue': 36, 'pr': 37, 'task_id': TASK,
    'branch': 'agent/' + BRANCH, 'head_sha': NEW, 'provenance': 'synthetic',
}


def exports():
    result = {}
    for entry in stream()['events']:
        role = entry['role']
        export = result.setdefault(role, {
            'schema_version': 1, 'source': entry['source'], 'provenance': 'synthetic',
            'repository': PINS['repository'], 'task_id': TASK, 'start': '2000-01-01T00:00:00Z',
            'end': AT, 'observed_at': AT, 'events': [],
        })
        event = {key: value for key, value in entry.items() if key not in ('role', 'source')}
        event['issue'] = 36
        if role != 'controller':
            event['pr'] = 37
        if 'branch' in event:
            event['branch'] = PINS['branch']
        export['events'].append(event)
    return result


class EvidenceTests(unittest.TestCase):
    def verify(self, records, **kwargs):
        return verify_cycle(PINS, records, as_of=AT, max_age=4, **kwargs)

    def test_scoped_manifest_and_canary(self):
        records = exports()
        records['publisher']['requests'] = {'unit': 'cycle', 'count': 0}
        records['publisher']['backlog'] = 0
        canary = {key: PINS[key] for key in ('repository', 'issue', 'pr', 'branch')} | {
            'schema_version': 1, 'snapshot': {
                'schema_version': 1, 'provenance': 'synthetic', 'task_id': TASK,
                'observed_at': AT, 'head_sha': NEW, 'state': 'APPROVED',
                'review': {'head_sha': NEW, 'decision': 'APPROVE'},
            },
        }
        report = self.verify(records, canary=canary)
        self.assertEqual(report['verdict'], 'PASS')
        self.assertEqual(report['host_validation'], 'not_run')
        self.assertEqual(report, self.verify(records, canary=canary))
        sources = {source['role']: source for source in report['sources']}
        self.assertEqual(sources['publisher']['requests'], {'unit': 'cycle', 'count': 0})
        self.assertEqual(sources['publisher']['backlog'], 0)
        self.assertEqual(sources['reviewer']['backlog'], 'unmeasured')
        self.assertTrue(all(report['canary']['matches'].values()))
        canary['snapshot']['review']['head_sha'] = 'a' * 40
        self.assertEqual(self.verify(records, canary=canary)['verdict'], 'FAIL')

    def test_missing_and_conflicting_identity(self):
        records = exports()
        publication = records['publisher']['events'][0]
        publication.pop('pr')
        report = self.verify(records)
        self.assertEqual(report['verdict'], 'UNKNOWN')
        self.assertIn('identity_missing', report['reasons'])
        publication['pr'] = 38
        records['publisher']['events'].append(publication | {'pr': 37})
        report = self.verify(records)
        self.assertEqual(report['verdict'], 'FAIL')
        self.assertIn('identity_mismatch', report['reasons'])
        self.assertIn('ambiguous_observation', report['reasons'])
        self.assertIsNone(report['verified_head_sha'])

    def test_partial_role_and_stale_observation(self):
        records = exports()
        records['reviewer']['events'][-1].pop('decision')
        report = self.verify(records)
        self.assertEqual(report['verdict'], 'UNKNOWN')
        self.assertIn('partial_observation', report['reasons'])
        del records['reviewer']
        self.assertIn('source_missing', self.verify(records)['reasons'])
        report = verify_cycle(PINS, exports(), as_of='2000-01-01T00:00:16Z', max_age=4)
        self.assertEqual(report['verdict'], 'UNKNOWN')
        self.assertIn('source_stale', report['reasons'])
        records = exports()
        for export in records.values():
            export['observed_at'] = '2000-01-01T00:00:16Z'
        report = verify_cycle(PINS, records, as_of='2000-01-01T00:00:16Z', max_age=4)
        self.assertIn('source_stale', report['reasons'])
        records = exports()
        records['controller']['events'].append(records['reviewer']['events'][0])
        with self.assertRaises(ValueError):
            self.verify(records)


class EvidenceCliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.cycle = self.make_cycle(self.root, PINS, exports())

    def write(self, path, data):
        path.write_text(json.dumps(data), encoding='utf-8')
        path.chmod(0o600)
        return path

    def make_cycle(self, root, pins, records):
        sources = {}
        for role, record in records.items():
            sources[role] = self.write(root / f'{role}.json', record).name
        return self.write(root / 'cycle.json', {
            'schema_version': 1, 'expected': pins, 'as_of': AT,
            'max_age_seconds': 4, 'sources': sources,
        })

    def test_check_runs_offline_without_writes(self):
        before = {path: path.read_bytes() for path in self.root.iterdir()}
        with ExitStack() as stack:
            for target in ('socket.socket', 'subprocess.Popen', 'sqlite3.connect',
                           'os.replace', 'tempfile.NamedTemporaryFile'):
                stack.enter_context(patch(target, side_effect=AssertionError(target)))
            output = stack.enter_context(redirect_stdout(io.StringIO()))
            self.assertEqual(main(['--cycle', str(self.cycle), '--check']), 0)
        self.assertIn('host validation not run', output.getvalue())
        self.assertEqual(before, {path: path.read_bytes() for path in self.root.iterdir()})

    def test_permission_denial_and_redaction(self):
        output = self.root / 'report.json'
        error = io.StringIO()
        with patch('os.open', side_effect=PermissionError('private-token')), redirect_stderr(error):
            with self.assertRaises(SystemExit) as failure:
                main(['--cycle', str(self.cycle), '--output', str(output)])
        self.assertEqual(failure.exception.code, 2)
        self.assertEqual(error.getvalue(), 'head evidence: invalid or unreadable input\n')
        self.assertFalse(output.exists())
        with redirect_stderr(io.StringIO()) as error:
            with self.assertRaises(SystemExit):
                main(['--cycle', str(self.cycle), '--check', '--private-token'])
        self.assertNotIn('private-token', error.getvalue())
        self.write(self.root / 'reviewer.json', exports()['reviewer'] | {'raw': 'private-token'})
        with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            main(['--cycle', str(self.cycle), '--output', str(output)])
        self.assertNotIn('private-token', error.getvalue())
        self.assertFalse(output.exists())

    def test_rejects_nonprivate_links_and_oversize_inputs(self):
        source = self.root / 'reviewer.json'
        source.chmod(0o644)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(['--cycle', str(self.cycle), '--check'])
        source.chmod(0o600)
        link = self.root / 'link.json'
        link.symlink_to(self.cycle)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(['--cycle', str(link), '--check'])
        source.write_bytes(b' ' * 16385)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(['--cycle', str(self.cycle), '--check'])

    def test_two_cycle_report_is_private_and_redacted(self):
        root = self.root / 'second'
        root.mkdir()
        records = exports()
        for export in records.values():
            for event in export['events']:
                event['issue'] = 39
                if 'pr' in event:
                    event['pr'] = 40
        second = self.make_cycle(root, PINS | {'issue': 39, 'pr': 40}, records)
        output = self.root / 'report.json'
        self.assertEqual(main(['--cycle', str(self.cycle), '--cycle', str(second),
                               '--output', str(output)]), 0)
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        data = output.read_text()
        report = json.loads(data)
        self.assertEqual(report['acceptance'], 'offline_review_pending')
        self.assertEqual(report['analysis_github_requests'], 0)
        self.assertEqual(len(report['summary']), 2)
        for private in (TASK, 'fixture-worker', PINS['branch'], str(self.root)):
            self.assertNotIn(private, data)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(['--cycle', str(self.cycle), '--output', str(self.root / 'controller.json')])
