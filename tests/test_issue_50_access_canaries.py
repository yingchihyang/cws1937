"""Offline checks for the hand-authored synthetic issue #50 policy examples."""

import json
from pathlib import Path
import unittest


FIXTURES = Path(__file__).parent / "fixtures" / "issue-50"
OBSERVER = "tag:observer-client-fixture"
OWNER = "owner-fixture@example.com"
OBSERVER_PORT = "observer-host-fixture:2222"
OWNER_PORT = "observer-host-fixture:22"
OTHER_HOST = "other-host-fixture:2222"
SHELL = "/example-fixture/bin/dash"
READER = "/example-fixture/bin/read-approved-snapshot"
FORCED_COMMAND = f"exec {READER}"
HOME = "/example-fixture/home"
SNAPSHOT = "/example-fixture/view/approved-snapshot"
STARTUP_FILES = ("/etc/profile", f"{HOME}/.profile")

# Symbolic pins and effective access claims supplied by the synthetic inventory.
PINS = {SHELL: "approved-static-dash", READER: "approved-static-reader"}
SESSION_ENV = {
    "HOME": HOME,
    "LOGNAME": "observer-fixture",
    "USER": "observer-fixture",
    "SHELL": SHELL,
    "PATH": "/example-fixture/bin",
    "SSH_CLIENT": "192.0.2.11 40000 2222",
    "SSH_CONNECTION": "192.0.2.11 40000 192.0.2.10 2222",
}
FILES = {*PINS, *STARTUP_FILES, SNAPSHOT, "/example-fixture/keys/observer-fixture"}
DIRECTORIES = {str(parent) for path in FILES for parent in Path(path).parents}
DIRECTORIES.add("/etc/ssh")  # Protect the absence of the system sshrc.


class ForceCommandCanaries(unittest.TestCase):
    def setUp(self):
        self.fs = {
            path: {"kind": kind, "uid": 0, "observer_writable": False}
            for kind, paths in (("directory", DIRECTORIES), ("file", FILES))
            for path in paths
        }
        self.session = {
            "shell": SHELL,
            "shell_argv": ["dash", "-c", FORCED_COMMAND],
            "environment": SESSION_ENV.copy(),
            "startup_reads": [],
            "executables": {
                path: {"pin": pin, "dependencies": []} for path, pin in PINS.items()
            },
            "reader_argv": [READER],
            "reader_data_reads_allowed": [SNAPSHOT],
            "production_writes_allowed": [],
        }

    def assert_snapshot_boundary(self):
        # Compare modeled observations with the closed design. Unknown paths,
        # privileges, executable dependencies and environment fail the canary.
        self.assertEqual(self.session["shell"], SHELL)
        self.assertEqual(self.session["shell_argv"], ["dash", "-c", FORCED_COMMAND])
        self.assertEqual(self.session["environment"], SESSION_ENV)
        self.assertEqual(self.session["startup_reads"], [])
        self.assertEqual(set(self.fs), FILES | DIRECTORIES)
        for path, entry in self.fs.items():
            kind = "directory" if path in DIRECTORIES else "file"
            self.assertEqual(
                entry, {"kind": kind, "uid": 0, "observer_writable": False}, path
            )
        self.assertEqual(self.session["executables"], {
            path: {"pin": pin, "dependencies": []} for path, pin in PINS.items()
        })
        self.assertEqual(self.session["reader_argv"], [READER])
        self.assertEqual(self.session["reader_data_reads_allowed"], [SNAPSHOT])
        self.assertEqual(self.session["production_writes_allowed"], [])

    def test_fixed_snapshot_request(self):
        self.assert_snapshot_boundary()

    def test_rejects_writable_file_or_ancestor(self):
        for path in (*STARTUP_FILES, HOME, "/example-fixture", "/example-fixture/bin"):
            with self.subTest(path=path):
                original = self.fs[path]
                self.fs[path] = {**original, "observer_writable": True}
                with self.assertRaises(AssertionError):
                    self.assert_snapshot_boundary()
                self.fs[path] = original

    def test_rejects_unexpected_environment(self):
        for name, value in {
            "BASH_ENV": "/unapproved/startup",
            "ENV": "/unapproved/startup",
            "PATH": "/unapproved/bin:/example-fixture/bin",
            "SSH_ORIGINAL_COMMAND": "arbitrary-command /unapproved/path",
        }.items():
            with self.subTest(variable=name):
                self.session["environment"] = {**SESSION_ENV, name: value}
                with self.assertRaises(AssertionError):
                    self.assert_snapshot_boundary()
        self.session["environment"] = {**SESSION_ENV, "SSH_ORIGINAL_COMMAND": ""}
        with self.assertRaises(AssertionError):
            self.assert_snapshot_boundary()

    def test_rejects_unapproved_execution_or_data_access(self):
        approved = self.session.copy()
        for field, value in [
            ("shell", "/unapproved/shell"),
            ("shell_argv", ["-dash", "-c", FORCED_COMMAND]),
            ("shell_argv", ["dash", "-c", f"{FORCED_COMMAND} /unapproved/path"]),
            ("startup_reads", ["/etc/ssh/sshrc"]),
            ("reader_argv", [READER, "/unapproved/path"]),
            ("reader_data_reads_allowed", [SNAPSHOT, "/unapproved/private-data"]),
            ("production_writes_allowed", ["/unapproved/service-data"]),
        ]:
            with self.subTest(field=field, value=value):
                self.session = {**approved, field: value}
                with self.assertRaises(AssertionError):
                    self.assert_snapshot_boundary()

    def test_rejects_changed_pin_or_interpreter_dependency(self):
        for path in PINS:
            for changed in (
                {"pin": "changed-build", "dependencies": []},
                {"pin": PINS[path], "dependencies": ["/unapproved/interpreter"]},
            ):
                with self.subTest(path=path, changed=changed):
                    self.session["executables"][path] = changed
                    with self.assertRaises(AssertionError):
                        self.assert_snapshot_boundary()
                    self.session["executables"][path] = {"pin": PINS[path], "dependencies": []}


class AccessCanaries(unittest.TestCase):
    def assert_literal_network_policy(self, policy, *, observer_allowed):
        # Reject policy constructs this mock cannot evaluate, including
        # additive grants and selectors that require membership expansion.
        self.assertEqual(set(policy), {"hosts", "tagOwners", "acls", "tests"})
        self.assertEqual(policy["tagOwners"], {OBSERVER: [OWNER]})
        self.assertEqual(policy["hosts"], {
            "observer-host-fixture": "192.0.2.10",
            "other-host-fixture": "192.0.2.11",
        })
        observer_accept = {OBSERVER_PORT} if observer_allowed else set()
        observer_deny = {OWNER_PORT, OTHER_HOST, OBSERVER_PORT} - observer_accept
        expected = {
            (OWNER, "tcp"): ({OWNER_PORT}, set()),
            (OBSERVER, "tcp"): (observer_accept, observer_deny),
            ("outsider-fixture@example.com", "tcp"): (set(), {OBSERVER_PORT}),
            (OBSERVER, "udp"): (set(), {OBSERVER_PORT}),
        }
        # Limit the check to literal, single-source/single-destination ACLs.
        rules = policy["acls"]
        for rule in rules:
            self.assertEqual(set(rule), {"action", "src", "proto", "dst"})
            self.assertEqual(rule["action"], "accept")
            self.assertEqual(len(rule["src"]), 1)
            self.assertEqual(len(rule["dst"]), 1)
        allowed = {(rule["src"][0], rule["proto"], rule["dst"][0]) for rule in rules}
        expected_allows = {
            (*key, dst) for key, (accept, _) in expected.items() for dst in accept
        }
        self.assertEqual(allowed, expected_allows)
        self.assertEqual(len(rules), len(expected_allows))

        pending = expected.copy()
        for case in policy["tests"]:
            self.assertLessEqual(set(case), {"src", "proto", "accept", "deny"})
            key = (case["src"], case["proto"])
            accept, deny = pending.pop(key)
            self.assertEqual(set(case.get("accept", [])), accept)
            self.assertEqual(set(case.get("deny", [])), deny)
            for dst in accept:
                self.assertIn((*key, dst), allowed)
            for dst in deny:
                self.assertNotIn((*key, dst), allowed)
        self.assertFalse(pending)

    def test_same_observer_loses_access_and_owner_retains_access(self):
        for filename, observer_allowed in [
            ("tailnet.json", True),
            ("tailnet-after.json", False),
        ]:
            with self.subTest(fixture=filename):
                policy = json.loads((FIXTURES / filename).read_text())
                self.assert_literal_network_policy(policy, observer_allowed=observer_allowed)

    def test_revocation_rejects_residual_acl_paths(self):
        for source in [OBSERVER, OWNER, "group:fixture", "tag:alternate-fixture", "*"]:
            with self.subTest(source=source):
                policy = json.loads((FIXTURES / "tailnet-after.json").read_text())
                policy["acls"].append({
                    "action": "accept",
                    "src": [source],
                    "proto": "tcp",
                    "dst": [OBSERVER_PORT],
                })
                with self.assertRaises(AssertionError):
                    self.assert_literal_network_policy(policy, observer_allowed=False)

    def test_revocation_rejects_additive_grants(self):
        policy = json.loads((FIXTURES / "tailnet-after.json").read_text())
        policy["grants"] = [{
            "src": [OBSERVER],
            "dst": ["observer-host-fixture"],
            "ip": ["tcp:2222"],
        }]
        with self.assertRaises(AssertionError):
            self.assert_literal_network_policy(policy, observer_allowed=False)

    def test_observer_listener_fixture_is_closed_to_other_users_and_forwarding(self):
        lines = (FIXTURES / "sshd_config").read_text().splitlines()
        directives = [line.split(maxsplit=1) for line in lines if line and not line.startswith("#")]
        config = dict(directives)
        self.assertEqual(len(config), len(directives))
        self.assertEqual(config, {
            "Port": "2222",
            "ListenAddress": "192.0.2.10",
            "AllowUsers": "observer-fixture",
            "PermitRootLogin": "no",
            "AuthenticationMethods": "publickey",
            "PubkeyAuthentication": "yes",
            "PasswordAuthentication": "no",
            "KbdInteractiveAuthentication": "no",
            "AuthorizedKeysFile": "/example-fixture/keys/%u",
            "StrictModes": "yes",
            "DisableForwarding": "yes",
            "PermitTunnel": "no",
            "PermitTTY": "no",
            "PermitUserRC": "no",
            "PermitUserEnvironment": "no",
            "MaxSessions": "1",
            "ForceCommand": FORCED_COMMAND,
        })
