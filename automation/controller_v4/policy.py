"""Pure, hypothetical review and merge policy for SHA-pinned observations."""

import re

from .planner import _has_fields, _integer, _rows, _unique, _version_one


def _sha(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{40}", value) is not None


def _name(value):
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,79}", value)


def _path(value):
    return (
        type(value) is str
        and len(value) <= 512
        and all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*|\.[A-Za-z0-9_][A-Za-z0-9_.-]*",
                             part) and not part.endswith(".") for part in value.split("/"))
    )


def classify_path(path):
    if not _path(path):
        return "denied"
    parts = path.lower().split("/")
    if any(part in {".github", ".git", ".aws", ".ssh", ".codex", ".agents", "credentials",
                    "secrets", "scripts", "systemd", "automation"} or
           part.startswith((".env", "dockerfile", "publisher", "credential", "secret")) or
           part.endswith((".key", ".pem", ".service", ".timer")) for part in parts):
        return "denied"
    name = parts[-1]
    if name.startswith(("license", "copying", "requirements", "docker-compose")) or name in {
        "pyproject.toml", "setup.py", "setup.cfg", "pipfile", "pipfile.lock", "poetry.lock",
        "uv.lock", "package.json", "package-lock.json", "tox.ini", "pytest.ini", "makefile",
        "compose.yml", "compose.yaml", "conftest.py", "__init__.py",
    } or name.endswith((".yml", ".yaml", ".lock")):
        return "human"
    if (path.startswith("tests/") and name.startswith("test_") and name.endswith(".py")
            or path.startswith("docs/") and name.endswith(".md") and
            not any(term in path.lower() for term in
                    ("roadmap", "mas.md", "architecture", "provenance", "semantics",
                     "military", "economy", "controller", "policy", "auth"))):
        return "eligible"
    return "human"


def _review_id(value):
    # GitHub review IDs already exceed the planner's 32-bit issue and budget range.
    return type(value) is int and 0 < value <= 2**63 - 1


def _review(row):
    return (
        _has_fields(row, "id", "reviewer", "head_sha", "verdict", "verified")
        and _review_id(row["id"]) and _integer(row["reviewer"], 1)
        and _sha(row["head_sha"]) and type(row["verified"]) is bool
        and row["verdict"] in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED")
    )


def review_reason(reviews, author, head, verdict):
    if not _rows(reviews) or not all(_review(row) for row in reviews):
        return "invalid_reviews"
    if (len({row["id"] for row in reviews}) != len(reviews)
            or len({row["reviewer"] for row in reviews}) != len(reviews)):
        return "duplicate_review"
    if not reviews:
        return "review_missing"
    if any(row["head_sha"] != head for row in reviews):
        return "stale_review"
    if any(row["reviewer"] == author or not row["verified"] for row in reviews):
        return "review_not_independent"
    if (verdict is not None and not any(row["verdict"] == verdict for row in reviews)) or (
        verdict == "APPROVED" and any(row["verdict"] == "CHANGES_REQUESTED" for row in reviews)
    ):
        return "review_verdict"
    return None


def _check(row):
    return (
        _has_fields(row, "name", "head_sha", "status")
        and _name(row["name"]) and _sha(row["head_sha"])
        and row["status"] in ("success", "failure", "pending")
    )


def evaluate(request, evidence, *, preapproved_paths=()):
    """Evaluate the latest supplied state. Preapproval comes from the trusted host."""
    def result(decision, reason):
        return {"schema_version": 1, "decision": decision, "reason": reason,
                "pr": request["pr"] if valid_request else None,
                "head_sha": request["head_sha"] if valid_request else None}

    valid_request = (
        _version_one(request, "operation", "pr", "head_sha", "paths")
        and request["operation"] in ("review", "merge")
        and _integer(request["pr"], 1) and _sha(request["head_sha"])
        and _unique(request["paths"], _path) and bool(request["paths"])
    )
    if not valid_request:
        return result("DENY", "invalid_request")
    if not (
        _version_one(evidence, "pr", "head_sha", "paths", "author", "fresh", "protected",
                     "required_checks", "checks", "reviews", "scope")
        and _integer(evidence["pr"], 1) and _sha(evidence["head_sha"])
        and _unique(evidence["paths"], _path) and _integer(evidence["author"], 1)
        and type(evidence["fresh"]) is bool and type(evidence["protected"]) is bool
        and evidence["scope"] in ("routine", "human", "unknown")
        and _unique(evidence["required_checks"], _name)
        and _rows(evidence["checks"]) and all(_check(row) for row in evidence["checks"])
    ):
        return result("DENY", "invalid_evidence")
    if not evidence["fresh"] or evidence["pr"] != request["pr"]:
        return result("DENY", "stale_or_mismatched_evidence")
    head = request["head_sha"]
    if evidence["head_sha"] != head:
        return result("DENY", "head_drift")
    if set(evidence["paths"]) != set(request["paths"]):
        return result("DENY", "scope_drift")
    classifications = {classify_path(path) for path in evidence["paths"]}
    if "denied" in classifications:
        return result("DENY", "protected_path")
    if not evidence["protected"]:
        return result("DENY", "branch_protection_missing")
    required = set(evidence["required_checks"]) | {"Python tests"}
    checks = {row["name"]: row for row in evidence["checks"]}
    if len(checks) != len(evidence["checks"]) or any(
        name not in checks or checks[name]["head_sha"] != head
        or checks[name]["status"] != "success" for name in required
    ):
        return result("DENY", "required_ci_unverified")
    verdict = "APPROVED" if request["operation"] == "merge" else None
    reason = review_reason(evidence["reviews"], evidence["author"], head, verdict)
    if reason is not None:
        return result("DENY", reason)
    if (evidence["scope"] != "routine" or classifications != {"eligible"}
            or type(preapproved_paths) is not tuple or not all(_path(path) for path in preapproved_paths)
            or not set(evidence["paths"]) <= set(preapproved_paths)):
        return result("HUMAN_REQUIRED", "scope_requires_human")
    return result("ALLOW", "preapproved_scope")
