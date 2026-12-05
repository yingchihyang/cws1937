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


class AccessCanaries(unittest.TestCase):
    def test_literal_network_policy_and_embedded_expectations(self):
        policy = json.loads((FIXTURES / "tailnet.json").read_text())
        self.assertEqual(set(policy), {"hosts", "acls", "tests"})
        self.assertEqual(policy["hosts"], {
            "observer-host-fixture": "192.0.2.10",
            "other-host-fixture": "192.0.2.11",
        })
        expected = {
            (OWNER, "tcp"): ({OWNER_PORT}, set()),
            (OBSERVER, "tcp"): ({OBSERVER_PORT}, {OWNER_PORT, OTHER_HOST}),
            ("outsider-fixture@example.com", "tcp"): (set(), {OBSERVER_PORT}),
            ("revoked-fixture@example.com", "tcp"): (set(), {OBSERVER_PORT}),
            (OBSERVER, "udp"): (set(), {OBSERVER_PORT}),
        }
        # Limit the check to literal, single-source/single-destination ACLs.
        rules = policy["acls"]
        self.assertEqual(len(rules), 2)
        for rule in rules:
            self.assertEqual(set(rule), {"action", "src", "proto", "dst"})
            self.assertEqual(rule["action"], "accept")
            self.assertEqual(len(rule["src"]), 1)
            self.assertEqual(len(rule["dst"]), 1)
        allowed = {(rule["src"][0], rule["proto"], rule["dst"][0]) for rule in rules}
        self.assertEqual(allowed, {(OWNER, "tcp", OWNER_PORT), (OBSERVER, "tcp", OBSERVER_PORT)})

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
            "ForceCommand": "/example-fixture/bin/read-approved-snapshot",
        })
