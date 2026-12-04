"""Normalize one independent review for a read-only Controller v4 policy preview."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile

from automation.local_control.telemetry import _read_snapshot, _timestamp

from .planner import _has_fields, _integer, _rows, _unique, _version_one
from .policy import _check, _name, _path, _review_id, _sha, evaluate, review_reason
from .supervisor import _ledger, preview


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


@dataclass(frozen=True)
class TrustedSupervisorState:
    """Pins supplied by the host from current, independently collected state."""

    target_sha256: str
    snapshot_sha256: str
    ledger_sha256: str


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
        "max_age_seconds": document["max_age_seconds"],
        "issue": target["issue"],
        "pr": target["pr"],
        "target_sha256": observation_sha256(target),
        "head_sha": target["head_sha"],
        "base_sha": target["base_sha"],
        "collection_sha256": None,
        "observation_sha256": dict.fromkeys(_SOURCES),
        "observation_age_seconds": dict.fromkeys(_SOURCES),
        "review_recommendation": None,
        "policy": None,
        "collection_authority": "UNATTESTED",
        "authorization": "NONE",
        "host_validation": "not_run",
    }

    def result(status, reason):
        available = {role: digest is not None
                     for role, digest in report["observation_sha256"].items()}
        available.update(policy=report["policy"] is not None,
                         recommendation=report["review_recommendation"] is not None)
        return dict(report, status=status, reasons=[reason],
                    known_fields=sorted(key for key, known in available.items() if known),
                    unknown_fields=sorted(key for key, known in available.items() if not known))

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
            or type(trusted.seen_review_ids) is not frozenset
            or not all(_review_id(review_id) for review_id in trusted.seen_review_ids)):
        return result("UNKNOWN", "collection_unattested")
    if trusted.reviewer != review["reviewer"] or trusted.reviewer in (
        trusted.developer, trusted.publisher
    ):
        return result("BLOCKED", "reviewer_not_independent")
    if review["id"] in trusted.seen_review_ids:
        return result("BLOCKED", "review_id_replayed")
    if trusted.previous_pr_observed_at is not None:
        try:
            watermark = _timestamp(trusted.previous_pr_observed_at)
        except ValueError:
            return result("UNKNOWN", "invalid_pr_watermark")
        if pr_observed <= watermark:
            return result("BLOCKED", "pr_observation_reordered")
    report["collection_authority"] = "CALLER_ATTESTED"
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


def preview_review(document, binding, snapshot, observed, current, *,
                   trusted=None, state=None):
    """Reconcile a collection with trusted current state through the existing supervisor."""
    report = inspect_collection(document, trusted=trusted)
    report.update(supervisor_authority="UNATTESTED", supervisor=None, revision_key=None)
    if report["status"] != "PASS":
        return report

    def blocked(status, reason):
        return dict(report, status=status, reasons=[reason])

    if type(state) is not TrustedSupervisorState:
        return blocked("UNKNOWN", "supervisor_unattested")
    if state.target_sha256 != report["target_sha256"]:
        return blocked("BLOCKED", "current_target_mismatch")
    if snapshot is None or not _ledger(observed) or not _ledger(current):
        return blocked("UNKNOWN", "supervisor_state_unavailable")
    if (state.snapshot_sha256 != observation_sha256(snapshot)
            or state.ledger_sha256 != observation_sha256(current)):
        return blocked("BLOCKED", "supervisor_pin_mismatch")
    if observed != current:
        return blocked("BLOCKED", "ledger_drift")
    if (current["issue"], current["pr"], current["head_sha"], current["author"]) != (
        report["issue"], report["pr"], report["head_sha"], document["pr"]["author"]
    ):
        return blocked("BLOCKED", "ledger_target_mismatch")
    report["supervisor_authority"] = "CALLER_ATTESTED"

    review = document["review"]
    recommendation = report["review_recommendation"]
    normalized = {"id": review["id"], "reviewer": review["reviewer"],
                  "head_sha": report["head_sha"], "verified": True,
                  "verdict": _VERDICTS[recommendation]}
    if current["reviews"] and current["reviews"] != [normalized]:
        reason = review_reason(current["reviews"], current["author"], report["head_sha"], None)
        return blocked("BLOCKED", reason or "ledger_review_conflict")
    ledger = dict(current, reviews=[normalized])
    decision = preview(binding, snapshot, ledger, ledger)["decision"]
    if decision["action"] == "BLOCKED":
        return blocked("BLOCKED", decision["reason"])
    revise = recommendation == "REQUEST_CHANGES"
    expected = ("REVISE", "changes_requested") if revise else ("WAIT", "active_pr")
    if (decision["action"], decision["reason"]) != expected:
        return blocked("BLOCKED", "supervisor_action_mismatch")
    report["supervisor"] = dict(
        decision, action="REVISE" if revise else "HUMAN_MERGE_GATE",
        reason="changes_requested" if revise else "human_merge_required",
        issue=report["issue"], ledger_version=current["version"],
    )
    if revise:
        # Stable across recollection of the same review. The host tracks consumed reviews.
        report["revision_key"] = observation_sha256([
            document["target"]["repository"], report["pr"], review["id"],
        ])
    return report


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "review-evidence: invalid arguments\n")


def _inspect_series(documents):
    reports = [inspect_collection(document) for document in documents]
    reference = tuple(documents[0]["target"][key] for key in _TARGET[:4])
    reasons = {reason for report in reports if report["status"] == "BLOCKED"
               for reason in report["reasons"]}
    review_ids, heads = set(), set()
    previous_cutoff = previous_pr_time = previous_head = None
    for document in documents:
        target = document["target"]
        if tuple(target[key] for key in _TARGET[:4]) != reference:
            reasons.add("series_target_mismatch")
        cutoff = _timestamp(document["as_of"])
        if previous_cutoff is not None and cutoff <= previous_cutoff:
            reasons.add("series_cutoff_reordered")
        previous_cutoff = cutoff
        if document["pr"] is not None:
            observed = _timestamp(document["pr"]["observed_at"])
            if previous_pr_time is not None and observed <= previous_pr_time:
                reasons.add("pr_observation_reordered")
            previous_pr_time = observed
        if document["review"] is not None:
            review_id = document["review"]["id"]
            if review_id in review_ids:
                reasons.add("review_id_replayed")
            review_ids.add(review_id)
        head = target["head_sha"]
        if head != previous_head and head in heads:
            reasons.add("series_head_rollback")
        heads.add(head)
        previous_head = head
    return {"schema_version": 1, "host_validation": "not_run", "authorization": "NONE",
            "status": "BLOCKED" if reasons else "UNKNOWN",
            "reasons": sorted(reasons) or ["series_unattested"], "cycles": reports}


def _write_private_report(path, data):
    # Publish a complete 0600 file atomically and refuse existing names, including symlinks.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("collection", nargs="+", help="one to three private version 1 collections")
    parser.add_argument("--output", type=Path, help="create a private JSON report atomically")
    args = parser.parse_args(argv)
    if len(args.collection) > 3:
        parser.error("invalid collection count")
    try:
        documents = [_read_snapshot(path, private=True) for path in args.collection]
        report = inspect_collection(documents[0]) if len(documents) == 1 else _inspect_series(documents)
    except (OSError, ValueError, RecursionError):
        parser.exit(2, "review-evidence: invalid or unreadable collection\n")
    data = json.dumps(report, sort_keys=True) + "\n"
    if args.output is None:
        print(data, end="")
    else:
        try:
            _write_private_report(args.output, data)
        except (OSError, ValueError):
            parser.exit(2, "review-evidence: report output failed\n")
    return {"PASS": 0, "BLOCKED": 1, "UNKNOWN": 3}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
