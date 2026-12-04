"""Pure admission policy for synthetic evidence jobs (issue #49)."""

from dataclasses import dataclass, replace
from hashlib import sha256
from hmac import compare_digest
import json
import re


MAX_MANIFEST_BYTES = 4096
MAX_INTEGER = 2**53 - 1
JOB_KIND = "shadow_collect"
SOURCE_KINDS = frozenset({
    "lf03b", "controller_action", "pull_request", "review", "ci",
    "protection", "ledger_and_replay", "owner_roadmap",
})
# Provisional offline ceilings, in the units encoded in each key.
BUDGET_LIMITS = (
    ("wall_seconds", 60),
    ("cpu_seconds", 30),
    ("rss_bytes", 128 * 1024 * 1024),
    ("output_bytes", 64 * 1024),
    ("requests", 0),
)
MANIFEST_FIELDS = frozenset({
    "schema_version", "provenance", "repository", "issue", "pr",
    "head_sha", "base_sha", "job_kind", "sources", "protection_sha256",
    "owner_id", "reviewer_id", "authorization_ref", "nonce", "watermark",
    "expires_at", "max_cycles", "budget",
})


@dataclass(frozen=True)
class JobPins:
    """Caller assertions from outside the manifest trust boundary."""

    manifest_sha256: str
    repository: str
    issue: int
    pr: int
    head_sha: str
    base_sha: str
    owner_id: int
    reviewer_id: int
    author_id: int
    authorization_ref: str
    protection_sha256: str
    sources: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ReplayState:
    """Latest caller-owned replay snapshot for one repository."""

    repository: str
    watermark: int
    nonces: frozenset[str]


@dataclass(frozen=True)
class JobDecision:
    verdict: str
    reason: str
    next_state: ReplayState | None = None
    authorization: str = "NONE"
    host_validation: str = "not_run"


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _integer(value, minimum=1, maximum=MAX_INTEGER):
    return type(value) is int and minimum <= value <= maximum


def _matches(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _identifier(value):
    return _matches(value, r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")


def _valid_manifest(job):
    if not isinstance(job, dict) or job.keys() != MANIFEST_FIELDS:
        return False
    if not (
        _integer(job["schema_version"], 1, 1)
        and job["provenance"] == "synthetic"
        and job["job_kind"] == JOB_KIND
        and _matches(job["repository"], r"[a-z0-9_-]{1,100}/[a-z0-9_.-]{1,100}")
        and _matches(job["head_sha"], r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
        and _matches(job["base_sha"], rf"[a-f0-9]{{{len(job['head_sha'])}}}")
        and _matches(job["protection_sha256"], r"[a-f0-9]{64}")
        and all(_identifier(job[key]) for key in ("nonce", "authorization_ref"))
        and all(_integer(job[key]) for key in (
            "issue", "pr", "owner_id", "reviewer_id", "watermark", "expires_at",
        ))
        and _integer(job["max_cycles"], 2, 3)
    ):
        return False
    sources = job["sources"]
    budget = job["budget"]
    return (
        isinstance(sources, dict) and sources.keys() == SOURCE_KINDS
        and all(_identifier(value) for value in sources.values())
        and isinstance(budget, dict)
        and budget.keys() == {key for key, _ in BUDGET_LIMITS}
        and all(
            _integer(budget[key], 1 if ceiling else 0, ceiling)
            for key, ceiling in BUDGET_LIMITS
        )
    )


def verify_job(
    manifest: bytes, *, pins: JobPins | None, state: ReplayState | None, now: int,
) -> JobDecision:
    """Check one manifest, returning a proposed replay transition on admission.

    The caller supplies structural pins, current replay state and UTC Unix
    seconds. This function performs no execution, collection or persistence.
    """
    if not isinstance(manifest, bytes) or len(manifest) > MAX_MANIFEST_BYTES:
        return JobDecision("DENY", "invalid_manifest")
    if (
        type(pins) is not JobPins
        or not _matches(pins.manifest_sha256, r"[a-f0-9]{64}")
        or not compare_digest(sha256(manifest).hexdigest(), pins.manifest_sha256)
    ):
        return JobDecision("DENY", "approval_digest_mismatch")
    try:
        job = json.loads(manifest.decode("utf-8"), object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        return JobDecision("DENY", "invalid_manifest")
    if not _valid_manifest(job):
        return JobDecision("DENY", "invalid_manifest")
    if any(job[key] != getattr(pins, key) for key in (
        "repository", "issue", "pr", "head_sha", "base_sha", "owner_id",
        "reviewer_id", "authorization_ref", "protection_sha256",
    )) or tuple(sorted(job["sources"].items())) != pins.sources:
        return JobDecision("DENY", "scope_mismatch")
    if (
        not all(_integer(value) for value in (pins.owner_id, pins.reviewer_id, pins.author_id))
        or pins.reviewer_id in (pins.owner_id, pins.author_id)
    ):
        return JobDecision("DENY", "role_conflict")
    if not _integer(now, 0) or not now < job["expires_at"]:
        return JobDecision("DENY", "expired_or_invalid_clock")
    if (
        type(state) is not ReplayState
        or state.repository != job["repository"]
        or not _integer(state.watermark, 0)
        or not isinstance(state.nonces, frozenset)
        or not all(_identifier(nonce) for nonce in state.nonces)
    ):
        return JobDecision("DENY", "replay_state_unavailable")
    if job["watermark"] <= state.watermark or job["nonce"] in state.nonces:
        return JobDecision("DENY", "replayed_or_revoked")
    return JobDecision("ADMIT_OFFLINE", "manifest_verified", replace(
        state, watermark=job["watermark"], nonces=state.nonces | {job["nonce"]},
    ))
