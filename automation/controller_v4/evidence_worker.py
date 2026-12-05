"""Private, Linux-only mock worker. All authority and evidence are synthetic."""

from dataclasses import dataclass
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import resource
import secrets
import stat
from time import monotonic, process_time
from typing import Protocol

from .evidence_job import (
    JOB_KIND, MAX_MANIFEST_BYTES, JobDecision, JobPins, ReplayState,
    _identifier, _integer, _unique_object, verify_job,
)
from .shadow_collect import FixtureReader, collect_cycles
from .shadow_compare import ShadowHandoff
from .shadow_spool import _private_directory, _write_report


_STATE = "replay.json"
_MAX_STATE = 256 * 1024
_MAX_FIXTURES = 256 * 1024
_OPERATIONS = {JOB_KIND: collect_cycles}
_TARGET_FIELDS = ("repository", "issue", "pr", "head_sha", "base_sha")


@dataclass(frozen=True)
class FixtureApproval:
    """An independently provisioned synthetic owner record."""

    pins: JobPins
    valid_from: int
    expires_at: int
    revoked: bool = False


@dataclass(frozen=True)
class FixtureSources:
    """An independent fixture catalog entry, scoped to one approved manifest."""

    sources: tuple[tuple[str, str], ...]
    bundle_sha256: str
    handoffs: tuple[ShadowHandoff | None, ...] = ()


@dataclass(frozen=True)
class ReplayControl:
    """An independent replay floor and owner cancellation watermark."""

    floor: ReplayState
    cancelled_through: int = 0


class FixtureTrust(Protocol):
    def approval(self, digest: str) -> FixtureApproval | None: ...
    def sources(self, digest: str) -> FixtureSources | None: ...
    def replay(self, repository: str) -> ReplayControl | None: ...


@dataclass(frozen=True)
class SealedFixtures:
    """Fake trust adapter populated by the test harness, outside job JSON."""

    owner_id: int
    approvals: tuple[FixtureApproval, ...]
    catalog: tuple[tuple[str, FixtureSources], ...]
    control: ReplayControl

    def approval(self, digest):
        matches = [row for row in self.approvals
                   if row.pins.manifest_sha256 == digest]
        if len(matches) == 1 and matches[0].pins.owner_id == self.owner_id:
            return matches[0]
        return None

    def sources(self, digest):
        matches = [row for key, row in self.catalog if key == digest]
        return matches[0] if len(matches) == 1 else None

    def replay(self, repository):
        return self.control if self.control.floor.repository == repository else None


def _json(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)


def _encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"


def _valid_state(state, repository):
    return (type(state) is ReplayState and state.repository == repository
            and _integer(state.watermark, 0) and type(state.nonces) is frozenset
            and all(_identifier(nonce) for nonce in state.nonces))


def _read_state(directory, repository):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(_STATE, flags, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or info.st_size > _MAX_STATE):
            raise ValueError("unsafe replay state")
        row = _json(stream.read(_MAX_STATE + 1))
    if (type(row) is not dict or row.keys() != {"version", "repository", "watermark", "nonces"}
            or not _integer(row["version"], 1, 1) or type(row["nonces"]) is not list
            or not all(_identifier(nonce) for nonce in row["nonces"])):
        raise ValueError("invalid replay state")
    state = ReplayState(row["repository"], row["watermark"], frozenset(row["nonces"]))
    if not _valid_state(state, repository) or len(state.nonces) != len(row["nonces"]):
        raise ValueError("invalid replay state")
    return state


def _state_text(state):
    data = _encode({"version": 1, "repository": state.repository,
                    "watermark": state.watermark, "nonces": sorted(state.nonces)})
    if len(data) > _MAX_STATE:
        raise ValueError("replay storage exhausted")
    return data


def initialize_fixture_store(path: Path, repository: str):
    """Explicit test-harness provisioning. An existing store is never reset."""
    with _private_directory(path) as directory:
        _write_report(directory, _STATE, _state_text(ReplayState(repository, 0, frozenset())))
        os.fsync(directory)


def _commit(directory, state):
    temporary = ".replay-" + secrets.token_hex(16)
    _write_report(directory, temporary, _state_text(state))
    try:
        os.replace(temporary, _STATE, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass


def _claim(directory, trust, manifest, pins, now):
    fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        state = _read_state(directory, pins.repository)
        control = trust.replay(pins.repository)
        if (type(control) is not ReplayControl or not _valid_state(control.floor, pins.repository)
                or not _integer(control.cancelled_through, 0)
                or state.watermark < control.floor.watermark or not state.nonces >= control.floor.nonces):
            return JobDecision("DENY", "replay_state_unavailable")
        if control.cancelled_through > state.watermark:
            state = ReplayState(state.repository, control.cancelled_through, state.nonces)
            _commit(directory, state)
        result = verify_job(manifest, pins=pins, state=state, now=now)
        if result.next_state is not None:
            _commit(directory, result.next_state)
        return result
    finally:
        fcntl.flock(directory, fcntl.LOCK_UN)


def _check_budget(started, budget):
    if (monotonic() - started[0] > budget["wall_seconds"]
            or process_time() - started[1] > budget["cpu_seconds"]
            or resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024 > budget["rss_bytes"]):
        raise TimeoutError("fixture resource budget exceeded")


def _cycle_summary(row, cycle):
    audit = row["audit"]
    collection = cycle["review_collection"] if cycle is not None else {}
    ci = collection.get("ci")
    return {
        "slot": row["slot"], "captured_utc": audit["as_of"] if audit else None,
        "input_sha256": row.get("input_sha256"), "reported_review": row.get("reported_review"),
        "ci_observation_sha256": audit["sources"]["ci"]["sha256"] if ci is not None else None,
        "ci_identity": row.get("reviewed_ci"),
        "branch_protection": audit["sources"]["reviewed_readback"] if audit else None,
        "ledger": row.get("ledger"), "owner_roadmap": row.get("owner_roadmap"),
        "legacy_action": row.get("legacy_action"), "v4_advisory_action": row["v4_advisory_action"],
        "reason": row["v4_reason"], "comparison": row["comparison"],
    }


def run_fixture_job(manifest: bytes, bundle: bytes, *, trust: FixtureTrust, path: Path, now: int):
    """Consume one approved fixture job before collection and publish privately.

    The caller supplies the private scratch directory and trusted test doubles.
    Job bytes cannot select a path, reader, command, or report name.
    """
    started = monotonic(), process_time()
    if type(manifest) is not bytes or len(manifest) > MAX_MANIFEST_BYTES or not _integer(now, 0):
        return JobDecision("DENY", "invalid_manifest_or_clock")
    digest = sha256(manifest).hexdigest()
    try:
        approval = trust.approval(digest)
        if (type(approval) is not FixtureApproval or type(approval.pins) is not JobPins
                or approval.revoked is not False or not _integer(approval.valid_from, 0)
                or not _integer(approval.expires_at)
                or not approval.valid_from <= now < approval.expires_at):
            return JobDecision("DENY", "fixture_approval_unavailable")
        pins = approval.pins
        source = trust.sources(digest)
        if (type(source) is not FixtureSources or source.sources != pins.sources
                or type(bundle) is not bytes or len(bundle) > _MAX_FIXTURES
                or sha256(bundle).hexdigest() != source.bundle_sha256):
            return JobDecision("DENY", "fixture_sources_unavailable")

        # Preflight the sealed inputs before committing any replay transition.
        result = verify_job(manifest, pins=pins,
                            state=ReplayState(pins.repository, 0, frozenset()), now=now)
        if result.next_state is None:
            return result
        job = _json(manifest)
        budget = job["budget"]
        _check_budget(started, budget)
        cycles = _json(bundle)
        target = {key: job[key] for key in _TARGET_FIELDS}
        if type(cycles) is not list or len(cycles) != job["max_cycles"]:
            return JobDecision("DENY", "fixture_cycle_count")
        handoffs = source.handoffs
        if type(handoffs) is not tuple or (handoffs and len(handoffs) != len(cycles)):
            return JobDecision("DENY", "fixture_sources_unavailable")
        for slot, cycle in enumerate(cycles):
            handoff = handoffs[slot] if handoffs else None
            if cycle is None:
                if handoff is not None:
                    return JobDecision("DENY", "fixture_sources_unavailable")
                continue
            collection = cycle["review_collection"]
            observed = collection["target"]
            if any(type(observed[key]) is not type(value) or observed[key] != value
                   for key, value in target.items()):
                return JobDecision("DENY", "fixture_target_mismatch")
            for kind, field, expected in (("pr", "author", pins.author_id),
                                           ("review", "reviewer", pins.reviewer_id)):
                row = collection[kind]
                if row is not None and (type(row[field]) is not int or row[field] != expected):
                    return JobDecision("DENY", "fixture_role_mismatch")
            if handoff is not None and (
                type(handoff) is not ShadowHandoff
                or handoff.reviewed["collection"] != collection
                or handoff.current["collection"]["target"] != observed
                or any(view["protection_sha256"] != pins.protection_sha256
                       for view in (handoff.reviewed, handoff.current))
            ):
                return JobDecision("DENY", "fixture_handoff_scope_mismatch")
        _check_budget(started, budget)
        with _private_directory(path) as directory:
            result = _claim(directory, trust, manifest, pins, now)
            if result.next_state is None:
                return result
            _check_budget(started, budget)
            reader = FixtureReader(tuple(cycles), handoffs)
            collected = _OPERATIONS[job["job_kind"]](len(cycles), reader, assertions=reader)
            report = {
                "schema_version": 1, "provenance": "synthetic", "confidence": "UNKNOWN",
                "authorization": "NONE", "host_validation": "not_run",
                "source_authentication": "UNKNOWN", "target": target,
                "manifest_sha256": digest, "fixture_sha256": source.bundle_sha256,
                "source_ids": dict(pins.sources), "branch_protection_pin": pins.protection_sha256,
                "budget": budget, "requests_used": 0, "status": collected["status"],
                "series_conflicts": collected["series_conflicts"],
                "cycles": [_cycle_summary(row, cycle)
                           for row, cycle in zip(collected["cycles"], cycles)],
            }
            data = _encode(report | {"report_sha256": sha256(_encode(report).encode()).hexdigest()})
            if len(data.encode()) > budget["output_bytes"]:
                return JobDecision("DENY", "fixture_output_budget")
            _check_budget(started, budget)
            name = f"report-{digest}.json"
            _write_report(directory, name, data)
            try:
                os.fsync(directory)
                _check_budget(started, budget)
            except OSError:
                os.unlink(name, dir_fd=directory)
                raise
            return JobDecision("COLLECTED_OFFLINE", "fixture_report_written")
    except TimeoutError:
        return JobDecision("DENY", "fixture_resource_budget")
    except (OSError, ValueError, RecursionError, TypeError, KeyError, AttributeError):
        return JobDecision("DENY", "fixture_job_unavailable")
