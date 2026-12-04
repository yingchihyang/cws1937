"""Offline tests using the authored fictional Stage A observations."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from automation.controller_v4.shadow_spool import main
from test_controller_v4_shadow_compare import synthetic_cycle


class ShadowSpoolTests(unittest.TestCase):
    def setUp(self):
        # Some development sandboxes expose root-owned ancestors as an unmapped UID.
        self.enterContext(patch("automation.controller_v4.shadow_spool._ROOT_UID",
                                Path("/").stat().st_uid))
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.write_cycle("first.json", synthetic_cycle())
        self.write_cycle("second.json", synthetic_cycle(1))
        self.args = ["--synthetic", "--directory", str(self.directory),
                     "--cycle", "first.json", "--cycle", "second.json"]
        self.report = self.directory / "report.json"

    def write_cycle(self, name, cycle):
        path = self.directory / name
        path.write_text(json.dumps(cycle), encoding="utf-8")
        path.chmod(0o600)

    def assert_rejected(self, args):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr), self.assertRaises(SystemExit) as result:
            main([*args, "--output", self.report.name])
        self.assertEqual(result.exception.code, 2)
        self.assertEqual(stdout.getvalue(), "")
        self.assertNotIn(str(self.directory), stderr.getvalue())
        self.assertFalse(list(self.directory.glob(".shadow-*")))

    def test_unknown_report_is_private_and_deterministic(self):
        with ExitStack() as stack:
            for name in ("socket.socket", "subprocess.Popen", "sqlite3.connect", "os.system"):
                stack.enter_context(patch(name, side_effect=AssertionError(name)))
            self.assertEqual(main([*self.args, "--output", self.report.name]), 3)
            self.assertEqual(main([*self.args, "--output", "again.json"]), 3)
        self.assertEqual(self.report.stat().st_mode & 0o777, 0o600)
        original = self.report.read_bytes()
        self.assertEqual(original, self.report.with_name("again.json").read_bytes())
        self.assert_rejected(self.args)
        self.assertEqual(self.report.read_bytes(), original)
        report = json.loads(original)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertEqual(report["authorization"], "NONE")
        self.assertEqual(report["host_validation"], "not_run")
        self.assertEqual([cycle["v4_advisory_action"] for cycle in report["cycles"]], ["STOP"] * 2)

    def test_three_cycle_report_blocks_head_drift(self):
        cycle = synthetic_cycle(2)
        cycle["expected"]["head_sha"] = "e" * 40
        self.write_cycle("third.json", cycle)
        self.assertEqual(main([*self.args, "--cycle", "third.json", "--output", self.report.name]), 1)
        report = json.loads(self.report.read_bytes())
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(len(report["cycles"]), 3)

    def test_rejects_role_crossover(self):
        cycle = synthetic_cycle()
        cycle["exports"]["reviewer"] = cycle["exports"]["publisher"]
        self.write_cycle("first.json", cycle)
        self.assert_rejected(self.args)
        self.assertFalse(self.report.exists())

    def test_failed_flush_leaves_no_artifact(self):
        with patch("os.fsync", side_effect=OSError("private detail")):
            self.assert_rejected(self.args)
        self.assertFalse(self.report.exists())

    def test_link_failure_and_destination_race_leave_inputs_unchanged(self):
        names = ("first.json", "second.json")
        original = {name: (self.directory / name).read_bytes() for name in names}
        with patch("os.link", side_effect=OSError("private detail")):
            self.assert_rejected(self.args)
        self.assertFalse(self.report.exists())

        link = os.link

        def race(*args, **kwargs):
            self.report.write_bytes(b"other writer")
            link(*args, **kwargs)

        with patch("os.link", side_effect=race):
            self.assert_rejected(self.args)
        self.assertEqual(self.report.read_bytes(), b"other writer")
        self.assertEqual({name: (self.directory / name).read_bytes() for name in names}, original)

    def test_rejects_malformed_legacy_envelopes(self):
        for bad_export in ([], {"schema_version": 1}, {"schema_version": 2}):
            with self.subTest(export=bad_export):
                cycle = synthetic_cycle()
                cycle["exports"]["controller"] = bad_export
                self.write_cycle("first.json", cycle)
                self.assert_rejected(self.args)
                self.assertFalse(self.report.exists())

    def test_opt_in_and_synthetic_provenance(self):
        self.assert_rejected(self.args[1:])
        cycle = synthetic_cycle()
        cycle["exports"]["reviewer"]["provenance"] = "operator_observed"
        self.write_cycle("first.json", cycle)
        self.assert_rejected(self.args)
        self.assertFalse(self.report.exists())

    def test_rejects_malformed_and_oversized_input(self):
        path = self.directory / "first.json"
        for data in (b'{"key":1,"key":2}', b" " * 16385):
            with self.subTest(size=len(data)):
                path.write_bytes(data)
                self.assert_rejected(self.args)
        self.assertFalse(self.report.exists())

    def test_rejects_symlinks_and_unsafe_permissions(self):
        self.directory.chmod(0o750)
        self.assert_rejected(self.args)
        self.directory.chmod(0o700)
        path = self.directory / "first.json"
        path.chmod(0o640)
        self.assert_rejected(self.args)
        path.unlink()
        path.symlink_to("second.json")
        self.assert_rejected(self.args)
        self.write_cycle("safe.json", synthetic_cycle())
        self.report.symlink_to("missing.json")
        safe_args = [*self.args[:4], "safe.json", *self.args[5:]]
        self.assert_rejected(safe_args)
        self.assertTrue(self.report.is_symlink())
        self.assertFalse((self.directory / "missing.json").exists())

        alias = self.directory / "alias"
        alias.symlink_to(self.directory, target_is_directory=True)
        parent = self.directory / "parent"
        parent.mkdir()
        nested = parent / "nested"
        nested.mkdir(mode=0o700)
        for name in ("first.json", "second.json"):
            (self.directory / name).rename(nested / name)
        self.assert_rejected([*self.args[:2], str(alias / "parent" / "nested"), *self.args[3:]])
        parent.chmod(0o777)
        self.assert_rejected([*self.args[:2], str(nested), *self.args[3:]])
        self.assertFalse((nested / self.report.name).exists())
