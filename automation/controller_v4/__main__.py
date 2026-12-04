"""Print a Controller v4 dry-run decision for a private synthetic JSON fixture."""

import argparse
import json

from automation.local_control.telemetry import _read_snapshot

from .planner import _version_one
from .policy import evaluate
from .supervisor import preview
from .synthetic import fixture_roadmap


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "controller-v4: invalid arguments\n")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("fixture")
    args = parser.parse_args(argv)
    try:
        fixture = _read_snapshot(args.fixture, private=True)
        if not _version_one(fixture, "provenance", "snapshot", "observed_ledger",
                            "current_ledger", "policy_request", "policy_evidence"):
            raise ValueError
        if fixture["provenance"] != "synthetic":
            raise ValueError
        report = preview(fixture_roadmap(), fixture["snapshot"], fixture["observed_ledger"],
                         fixture["current_ledger"])
        policy = evaluate(fixture["policy_request"], fixture["policy_evidence"])
        report.update(provenance="synthetic", policy=policy,
                      rationale=f"Planner: {report['decision']['action']} "
                                f"({report['decision']['reason']}). Policy: "
                                f"{policy['decision']} ({policy['reason']}).")
        print(json.dumps(report, sort_keys=True))
    except (OSError, ValueError, RecursionError):
        parser.exit(2, "controller-v4: invalid or unreadable fixture\n")


if __name__ == "__main__":
    main()
