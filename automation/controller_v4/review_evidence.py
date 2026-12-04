"""Normalize one independent review for a read-only Controller v4 policy preview."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from automation.local_control.telemetry import _read_snapshot, _timestamp

from .planner import _has_fields, _integer, _rows, _unique, _version_one
from .policy import _check, _name, _path, _review_id, _sha, evaluate


_SOURCES = {"pr": "pr_metadata", "review": "independent_review", "ci": "ci_checks"}
_VERDICTS = {"APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED"}
_TARGET = ("repository", "issue", "pr", "branch", "head_sha", "base_sha")


@dataclass(frozen=True)
class TrustedCollection:
    """Assertions furnished exclusively by a trusted in-process collector.

    The caller authenticates each source and verifies its completeness, role IDs,
    exact target, newest observations and cutoff before pinning the collection.
    """

    collection_sha256: str
    developer: int
    publisher: int
    reviewer: int
    seen_review_ids: frozenset[int]
    # Last independently recorded PR observation for this repository and PR.
    previous_pr_observed_at: str | None


def observation_sha256(document):
    """Hash canonical sanitized JSON, with keys sorted and no whitespace."""
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return sha256(canonical.encode("ascii")).hexdigest()


def _matches(value, pattern):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def _target(row):
    return (
        _has_fields(row, *_TARGET)
        and _matches(row["repository"], r"[a-z0-9][a-z0-9-]{0,38}/[a-z0-9_.-]{1,100}")
        and _integer(row["issue"], 1) and _integer(row["pr"], 1)
        and _matches(row["branch"], r"[A-Za-z0-9_-][A-Za-z0-9_./-]{0,127}")
        and all(_path(part) and not part.endswith(".lock") for part in row["branch"].split("/"))
        and ".." not in row["branch"]
        and _sha(row["head_sha"]) and _sha(row["base_sha"])
    )


def _change(row):
    return (
        _has_fields(row, "kind", "path", "previous_path")
        and _path(row["path"])
        and (
            row["kind"] in ("add", "modify", "delete") and row["previous_path"] is None
            or row["kind"] in ("rename", "copy") and _path(row["previous_path"])
            and row["previous_path"] != row["path"]
        )
    )


def _changes(rows):
    if not _rows(rows) or not rows or not all(_change(row) for row in rows):
        raise ValueError("invalid diff scope")
    if len({row["path"] for row in rows}) != len(rows):
        raise ValueError("duplicate diff destination")
    return sorted(rows, key=lambda row: row["path"])


def _read_observation(role, row):
    fields = {
        "pr": ("author", "pair_since", "changed_files", "protected", "required_checks"),
        "review": ("id", "reviewer", "decision", "submitted_at", "changed_files"),
        "ci": ("completed_at", "checks"),
    }
    if not _version_one(row, "source", "target", "observed_at", *fields[role]):
        raise ValueError("invalid observation fields")
    if row["source"] != _SOURCES[role] or not _target(row["target"]):
        raise ValueError("invalid observation source or target")
    observed_at = _timestamp(row["observed_at"])
    if role == "pr":
        if (not _integer(row["author"], 1) or type(row["protected"]) is not bool
                or not _unique(row["required_checks"], _name)):
            raise ValueError("invalid PR metadata")
        return observed_at, _timestamp(row["pair_since"]), _changes(row["changed_files"])
    if role == "review":
        if (not _review_id(row["id"]) or not _integer(row["reviewer"], 1)
                or row["decision"] not in ("APPROVE", "REQUEST_CHANGES", "BLOCKED")):
            raise ValueError("invalid review")
        return observed_at, _timestamp(row["submitted_at"]), _changes(row["changed_files"])
    if not _rows(row["checks"]) or not all(_check(check) for check in row["checks"]):
        raise ValueError("invalid CI checks")
    return observed_at, _timestamp(row["completed_at"]), None


def inspect_collection(document, *, trusted=None):
    """Return a redacted advisory report. Invalid version 1 input raises ValueError."""
    if not _version_one(document, "provenance", "target", "as_of", "max_age_seconds",
                        "pr", "review", "ci"):
        raise ValueError("invalid collection fields")
    target = document["target"]
    if (document["provenance"] not in ("synthetic", "operator_observed") or not _target(target)
            or not _integer(document["max_age_seconds"], 1)
            or document["max_age_seconds"] > 86_400):
        raise ValueError("invalid collection metadata")
    cutoff = _timestamp(document["as_of"])
    report = {
        "schema_version": 1,
        "provenance": document["provenance"],
        "as_of": document["as_of"],
        "head_sha": target["head_sha"],
        "base_sha": target["base_sha"],
        "collection_sha256": None,
        "observation_sha256": dict.fromkeys(_SOURCES),
        "observation_age_seconds": dict.fromkeys(_SOURCES),
        "review_recommendation": None,
        "policy": None,
        "authorization": "NONE",
        "host_validation": "not_run",
    }

    def result(status, reason):
        return dict(report, status=status, reasons=[reason])

    parsed = {}
    for role in _SOURCES:
        row = document[role]
        if row is not None:
            parsed[role] = _read_observation(role, row)
            report["observation_sha256"][role] = observation_sha256(row)
    report["collection_sha256"] = observation_sha256(document)

    for role, (observed, event, _) in parsed.items():
        if document[role]["target"] != target:
            return result("BLOCKED", f"{role}_target_mismatch")
        if not event <= observed <= cutoff:
            return result("BLOCKED", f"{role}_time_order")
        age = int((cutoff - observed).total_seconds())
        report["observation_age_seconds"][role] = age
        freshness_time = observed if role == "pr" else event
        if (cutoff - freshness_time).total_seconds() > document["max_age_seconds"]:
            return result("BLOCKED", f"{role}_stale")
    if len(parsed) != len(_SOURCES):
        return result("UNKNOWN", "observation_missing")

    pr, review, ci = (document[role] for role in _SOURCES)
    pr_observed, pair_since, changes = parsed["pr"]
    _, submitted, reviewed_changes = parsed["review"]
    ci_observed, completed, _ = parsed["ci"]
    if not pair_since <= completed < submitted <= pr_observed or ci_observed < submitted:
        return result("BLOCKED", "collection_time_order")
    if changes != reviewed_changes:
        return result("BLOCKED", "diff_scope_mismatch")
    if review["reviewer"] == pr["author"]:
        return result("BLOCKED", "reviewer_is_author")
    if any(check["head_sha"] != target["head_sha"] for check in ci["checks"]):
        return result("BLOCKED", "ci_head_mismatch")

    if (type(trusted) is not TrustedCollection
            or trusted.collection_sha256 != report["collection_sha256"]
            or not all(_integer(actor, 1)
                       for actor in (trusted.developer, trusted.publisher, trusted.reviewer))
            or type(trusted.seen_review_ids) is not frozenset):
        return result("UNKNOWN", "collection_unattested")
    if trusted.reviewer != review["reviewer"] or trusted.reviewer in (
        trusted.developer, trusted.publisher
    ):
        return result("BLOCKED", "reviewer_not_independent")
    if review["id"] in trusted.seen_review_ids:
        return result("BLOCKED", "review_id_replayed")
    if (trusted.previous_pr_observed_at is not None
            and pr_observed <= _timestamp(trusted.previous_pr_observed_at)):
        return result("BLOCKED", "pr_observation_reordered")
    if review["decision"] == "BLOCKED":
        return result("BLOCKED", "reviewer_blocked")

    paths = sorted({path for change in changes
                    for path in (change["path"], change["previous_path"]) if path is not None})
    request = {"schema_version": 1, "operation": "merge" if review["decision"] == "APPROVE"
               else "review", "pr": target["pr"], "head_sha": target["head_sha"], "paths": paths}
    evidence = {
        "schema_version": 1, "pr": target["pr"], "head_sha": target["head_sha"],
        "paths": paths, "author": pr["author"], "fresh": True, "protected": pr["protected"],
        "scope": "unknown", "required_checks": pr["required_checks"], "checks": ci["checks"],
        "reviews": [{"id": review["id"], "reviewer": review["reviewer"], "verified": True,
                     "head_sha": target["head_sha"], "verdict": _VERDICTS[review["decision"]]}],
    }
    policy = evaluate(request, evidence)
    report["policy"] = {key: policy[key] for key in ("decision", "reason")}
    if policy["decision"] != "HUMAN_REQUIRED":
        return result("BLOCKED", policy["reason"])
    report["review_recommendation"] = review["decision"]
    return result("PASS", "human_merge_required" if review["decision"] == "APPROVE"
                  else "changes_requested")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "review-evidence: invalid arguments\n")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("collection", help="private version 1 sanitized collection JSON")
    args = parser.parse_args(argv)
    try:
        report = inspect_collection(_read_snapshot(args.collection, private=True))
    except (OSError, ValueError, RecursionError):
        parser.exit(2, "review-evidence: invalid or unreadable collection\n")
    print(json.dumps(report, sort_keys=True))
    return {"PASS": 0, "BLOCKED": 1, "UNKNOWN": 3}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
