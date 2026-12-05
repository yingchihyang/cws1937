"""G0 reproducibility manifest: deterministic identifiers, not historical validation.

Inputs are raw bytes, profile descriptors are validated and hashed canonically.
The caller supplies a trusted revision string; this module does not authenticate Git
or imply a run has passed verification or historical calibration.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

from .profiles import validate_profile

MANIFEST_VERSION = "1.0"
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
REVISION = re.compile(r"[0-9a-f]{40}\Z")


class ManifestError(ValueError):
    """Missing, ambiguous, or unsupported run identity."""


def canonical_bytes(value: Any) -> bytes:
    """Canonical JSON for JSON-compatible values only; reject NaN/Infinity."""
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True, allow_nan=False).encode("ascii")
    except (TypeError, ValueError, OverflowError) as exc:
        raise ManifestError("non-canonical JSON input") from exc


def sha256(data: bytes) -> str:
    if type(data) is not bytes:
        raise ManifestError("expected exact input bytes")
    return hashlib.sha256(data).hexdigest()


def make_manifest(
    *, revision: str, seed: int, inputs: Mapping[str, bytes],
    profiles: Mapping[str, dict], initial_state_digest: str,
    final_state_digest: str | None = None,
    event_digest: str | None = None,
) -> dict:
    """Build a reproducible manifest without running the engine.

    Names are logical identifiers, NOT filesystem paths; no disk reads or
    environmental timestamps. Reporting profiles remain separately identified:
    their hash is excluded from the simulation identity.
    """
    if type(revision) is not str or not REVISION.fullmatch(revision):
        raise ManifestError("revision must be full lowercase 40-hex commit SHA")
    if type(seed) is not int or not -(2**63) <= seed < 2**63:
        raise ManifestError("seed must be signed 64-bit integer")
    for value in (initial_state_digest, final_state_digest, event_digest):
        if value is not None and (type(value) is not str or not HEX64.fullmatch(value)):
            raise ManifestError("digest must be lowercase SHA-256")
    if not isinstance(inputs, Mapping) or not inputs:
        raise ManifestError("at least one exact input required")
    if not isinstance(profiles, Mapping):
        raise ManifestError("profiles must be a mapping")
    def check_name(name: str) -> None:
        if type(name) is not str or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,127}", name):
            raise ManifestError("invalid logical identifier")
    input_hashes = {}
    for name, value in inputs.items():
        check_name(name)
        input_hashes[name] = sha256(value)
    profile_hashes = {}
    profile_ids = set()
    for name, profile in profiles.items():
        check_name(name)
        validate_profile(profile)
        if name != profile["kind"]:
            raise ManifestError("profile key must match profile kind")
        identity = (profile["kind"], profile["id"])
        if identity in profile_ids:
            raise ManifestError("duplicate profile identity")
        profile_ids.add(identity)
        profile_hashes[name] = sha256(canonical_bytes(profile))
    simulation_profiles = {key: value for key, value in profile_hashes.items()
                           if key != "reporting"}
    simulation_identity = {
        "revision": revision, "seed": seed,
        "inputs_sha256": dict(sorted(input_hashes.items())),
        "simulation_profiles_sha256": dict(sorted(simulation_profiles.items())),
        "initial_state_sha256": initial_state_digest,
    }
    manifest = {
        "schema_version": MANIFEST_VERSION,
        "simulation_identity": simulation_identity,
        "simulation_id": sha256(canonical_bytes(simulation_identity)),
        "profiles_sha256": dict(sorted(profile_hashes.items())),
        "result": {
            "final_state_sha256": final_state_digest,
            "event_log_sha256": event_digest,
        },
        "validation": {
            "software_verification": "not_run",
            "historical_calibration": "not_run",
            "historical_validation": "not_run",
        },
    }
    manifest["manifest_sha256"] = sha256(canonical_bytes(manifest))
    return manifest


def assert_replay_match(reference: dict, candidate: dict) -> None:
    """Reject same-identity reruns with differing final/event digests."""
    if reference.get("simulation_id") != candidate.get("simulation_id"):
        raise ManifestError("different simulation identity")
    a, b = reference.get("result"), candidate.get("result")
    if not isinstance(a, dict) or not isinstance(b, dict):
        raise ManifestError("missing results")
    if any(a.get(key) is None or b.get(key) is None
           for key in ("final_state_sha256", "event_log_sha256")):
        raise ManifestError("replay comparison requires complete results")
    if a != b:
        raise ManifestError("nondeterministic replay result")
