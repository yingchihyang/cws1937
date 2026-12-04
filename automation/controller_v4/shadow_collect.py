"""Collect an offline Stage B-0 audit using the Stage A evidence contracts."""

from dataclasses import dataclass
from typing import Protocol

from automation.local_control.telemetry import _timestamp

from .review_evidence import observation_sha256
from .shadow_compare import ShadowHandoff, _HOST_CHECKS, compare_cycles


READINESS_CHECKS = _HOST_CHECKS + (
    "effective_account", "installed_revision", "source_acl_and_ancestors",
    "github_account_scope_audit", "preflight_evidence_hashes", "postflight_evidence_hashes",
    "service_and_timer_invariance", "resource_budget", "independent_audit",
    "secure_channel_and_owner_approval",
)


class CycleReader(Protocol):
    def read_cycle(self, slot: int) -> dict | None:
        """Read a sanitized version 1 LF03B/v4 cycle, or None if unavailable."""


class AssertionReader(Protocol):
    def read_handoff(self, slot: int) -> ShadowHandoff | None:
        """Read independently supplied in-process assertions for the same slot."""


@dataclass(frozen=True)
class FixtureReader:
    """An in-memory fake. Handoffs are authored by tests outside cycle JSON."""

    cycles: tuple[dict | None, ...]
    handoffs: tuple[ShadowHandoff | None, ...] = ()

    def read_cycle(self, slot):
        return self.cycles[slot]

    def read_handoff(self, slot):
        return self.handoffs[slot] if self.handoffs else None


def _read(reader, slot):
    try:
        return reader(slot)
    except OSError:
        return None


def _require_synthetic(cycle):
    if (cycle["expected"]["provenance"] != "synthetic"
            or cycle["review_collection"]["provenance"] != "synthetic"
            or any(row is not None and row["provenance"] != "synthetic"
                   for row in cycle["exports"].values())):
        raise ValueError("expected synthetic provenance")


def _source_audit(cycle, result, handoff):
    collection = cycle["review_collection"]
    sources = {}
    for kind in ("pr", "review", "ci"):
        row = collection[kind]
        sources[kind] = None if row is None else {
            "sha256": observation_sha256(row),
            "observed_at": row["observed_at"],
            "records": len(row["checks"]) if kind == "ci" else 1,
        }
    sources["lf03b"] = [
        entry | {"records": len(cycle["exports"][entry["role"]]["events"])}
        if entry["status"] != "missing" else entry | {"records": None}
        for entry in result["legacy_head_evidence"]["sources"]
    ]
    reviewed = result["review_evidence"]
    final = result["final_review_evidence"]
    gate = result["final_gate"]
    for label, inspected in (("reviewed", reviewed), ("current", final)):
        sources[label + "_readback"] = None
        if (inspected and inspected["collection_authority"] == "CALLER_ATTESTED"
                and inspected["provenance"] == "synthetic" and gate and gate[label]
                and gate[label]["sha256"] == getattr(handoff.gate.recheck, label + "_sha256")):
            pins = getattr(handoff.gate.recheck, label + "_collection")
            view = getattr(handoff, label)
            sources[label + "_readback"] = {
                "authority": "CALLER_ATTESTED",
                "sha256": observation_sha256(view),
                "as_of": inspected["as_of"],
                "protection_sha256": view["protection_sha256"],
                "previous_pr_observed_at": pins.previous_pr_observed_at,
                "seen_review_count": len(pins.seen_review_ids),
                "seen_review_ids_sha256": observation_sha256(sorted(pins.seen_review_ids)),
            }
    sources["legacy_action"] = result["legacy_observation"]
    sources["ledger"] = result["ledger"]
    sources["owner_roadmap"] = result["owner_roadmap"]
    return {
        "provenance": "synthetic",
        "source_authentication": "UNKNOWN",
        "as_of": collection["as_of"],
        "max_age_seconds": collection["max_age_seconds"],
        "monotonic_elapsed_seconds": None,
        "sources": sources,
    }


def _series_drift(samples):
    previous = {}
    conflicts = set()
    for sample in samples:
        collection = sample["review_collection"]
        target = collection["target"]
        key = (target["repository"], target["pr"])
        pair = (target["head_sha"], target["base_sha"])
        cutoff = _timestamp(collection["as_of"])
        if key in previous:
            prior_pair, prior_cutoff = previous[key]
            if pair != prior_pair:
                conflicts.add("cross_cycle_sha_drift")
            if cutoff <= prior_cutoff:
                conflicts.add("cross_cycle_cutoff_replayed")
        previous[key] = (pair, cutoff)
    return conflicts


def collect_cycles(count, reader: CycleReader, *, assertions: AssertionReader | None = None):
    """Run two or three synthetic slots. No live reader or CLI handoff is installed."""
    if type(count) is not int or count not in (2, 3):
        raise ValueError("expected two or three cycles")
    slots = [_read(reader.read_cycle, slot) for slot in range(count)]
    observed = [(slot, cycle) for slot, cycle in enumerate(slots) if cycle is not None]
    cycles = [cycle for _, cycle in observed]

    # Validate submitted envelopes before consuming in-process assertions.
    report = compare_cycles(cycles) if cycles else {
        "schema_version": 2, "status": "UNKNOWN", "authorization": "NONE",
        "host_validation": "not_run", "series_conflicts": [], "cycles": [],
    }
    for cycle in cycles:
        _require_synthetic(cycle)
    handoffs = tuple(_read(assertions.read_handoff, slot) if assertions is not None else None
                     for slot, _ in observed)
    if any(handoff is not None for handoff in handoffs):
        report = compare_cycles(cycles, handoffs=handoffs)

    conflicts = set(report["series_conflicts"]) | _series_drift(cycles)
    results = [{"slot": slot + 1, "v4_advisory_action": "STOP",
                "v4_reason": "cycle_unavailable", "comparison": "INCONCLUSIVE", "audit": None}
               for slot in range(count)]
    for (slot, cycle), result, handoff in zip(observed, report["cycles"], handoffs):
        results[slot].update(result, audit=_source_audit(cycle, result, handoff))
    if conflicts or len(cycles) < count:
        for slot, _ in observed:
            results[slot].update(v4_advisory_action="STOP", comparison="INCONCLUSIVE",
                                 v4_reason="series_conflict" if conflicts else "series_incomplete")
    status = report["status"]
    if conflicts:
        status = "BLOCKED"
    elif status != "BLOCKED" and len(cycles) < count:
        status = "UNKNOWN"
    if status != "COMPARED":
        for result in results:
            if result["v4_advisory_action"] != "STOP":
                result["simulated_advisory_action"] = result["v4_advisory_action"]
                result["v4_advisory_action"] = "STOP"
    return report | {
        "schema_version": 3, "status": status, "cycles": results,
        "host_validation_checks": dict.fromkeys(READINESS_CHECKS, "not_run"),
        "series_conflicts": sorted(conflicts),
    }
