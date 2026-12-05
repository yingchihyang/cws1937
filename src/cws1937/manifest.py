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

MANIFEST_VERSION = "1.1"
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
    execution_contract: dict | None = None,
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
    if execution_contract is not None:
        verify_execution_contract(execution_contract)
    simulation_profiles = {key: value for key, value in profile_hashes.items()
                           if key != "reporting"}
    simulation_identity = {
        "revision": revision, "seed": seed,
        "uninterpreted_attachments_sha256": dict(sorted(input_hashes.items())),
        "simulation_profiles_sha256": dict(sorted(simulation_profiles.items())),
        "initial_state_sha256": initial_state_digest,
        "execution_contract": execution_contract,
    }
    manifest = {
        "schema_version": MANIFEST_VERSION,
        "execution_binding": "unverified",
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


def verify_execution_contract(contract: object) -> None:
    """Validate metadata for an actually executed daily-advance plan."""
    if type(contract) is not dict or set(contract) != {
        "kind", "days", "event_serialization", "python_implementation",
        "python_version", "checkpoint_schema",
    }:
        raise ManifestError("unsupported execution contract")
    if contract["kind"] != "daily_advance_v1":
        raise ManifestError("unsupported execution plan kind")
    if type(contract["days"]) is not int or not 0 <= contract["days"] <= 366:
        raise ManifestError("invalid executed day count")
    if contract["event_serialization"] != "event_dataclass_canonical_json_v1":
        raise ManifestError("unsupported event serialization")
    if (type(contract["python_implementation"]) is not str
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", contract["python_implementation"])):
        raise ManifestError("invalid Python implementation")
    version = contract["python_version"]
    if (type(version) is not list or len(version) != 3
            or any(type(v) is not int or not 0 <= v < 1000 for v in version)):
        raise ManifestError("invalid Python version")
    if type(contract["checkpoint_schema"]) is not int or contract["checkpoint_schema"] not in (1, 2):
        raise ManifestError("unsupported kernel checkpoint schema")


def verify_manifest(manifest: object) -> None:
    """Fail closed on altered, incomplete, or unsupported manifest records.

    A recomputed checksum establishes internal consistency, not authenticity.
    Host authentication of Git refs, artifact bytes and execution remains separate.
    """
    required = {
        "schema_version", "execution_binding", "simulation_identity",
        "simulation_id", "profiles_sha256", "result", "validation",
        "manifest_sha256",
    }
    if type(manifest) is not dict or set(manifest) != required:
        raise ManifestError("incorrect manifest fields")
    if manifest["schema_version"] != MANIFEST_VERSION:
        raise ManifestError("unsupported manifest version")
    if manifest["execution_binding"] != "unverified":
        raise ManifestError("unsupported execution binding")
    identity = manifest["simulation_identity"]
    identity_keys = {
        "revision", "seed", "uninterpreted_attachments_sha256",
        "simulation_profiles_sha256", "initial_state_sha256",
        "execution_contract",
    }
    if type(identity) is not dict or set(identity) != identity_keys:
        raise ManifestError("incorrect simulation identity fields")
    if (type(identity["revision"]) is not str
            or not REVISION.fullmatch(identity["revision"])
            or type(identity["seed"]) is not int
            or not -(2**63) <= identity["seed"] < 2**63):
        raise ManifestError("invalid revision or seed")
    if (type(identity["initial_state_sha256"]) is not str
            or not HEX64.fullmatch(identity["initial_state_sha256"])):
        raise ManifestError("invalid initial-state digest")

    def verify_hash_map(value: object, *, nonempty: bool = False) -> None:
        if type(value) is not dict or (nonempty and not value):
            raise ManifestError("invalid digest map")
        for key, digest in value.items():
            if (type(key) is not str
                    or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,127}", key)
                    or type(digest) is not str or not HEX64.fullmatch(digest)):
                raise ManifestError("invalid digest map entry")

    if identity["execution_contract"] is not None:
        verify_execution_contract(identity["execution_contract"])
    attachments = identity["uninterpreted_attachments_sha256"]
    sim_profiles = identity["simulation_profiles_sha256"]
    all_profiles = manifest["profiles_sha256"]
    verify_hash_map(attachments, nonempty=True)
    verify_hash_map(sim_profiles)
    verify_hash_map(all_profiles)
    if ("reporting" in sim_profiles
            or {k: v for k, v in all_profiles.items() if k != "reporting"} != sim_profiles):
        raise ManifestError("simulation profiles inconsistent with manifest")
    result = manifest["result"]
    if type(result) is not dict or set(result) != {
        "final_state_sha256", "event_log_sha256",
    }:
        raise ManifestError("invalid result fields")
    for value in result.values():
        if value is not None and (type(value) is not str or not HEX64.fullmatch(value)):
            raise ManifestError("invalid result digest")
    validation = manifest["validation"]
    if type(validation) is not dict or validation != {
        "software_verification": "not_run",
        "historical_calibration": "not_run",
        "historical_validation": "not_run",
    }:
        raise ManifestError("unsupported validation status")
    if (type(manifest["simulation_id"]) is not str
            or manifest["simulation_id"] != sha256(canonical_bytes(identity))):
        raise ManifestError("simulation identity checksum mismatch")
    supplied = manifest["manifest_sha256"]
    body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    if type(supplied) is not str or supplied != sha256(canonical_bytes(body)):
        raise ManifestError("manifest checksum mismatch")


def assert_replay_match(reference: dict, candidate: dict) -> None:
    """Reject same-identity reruns with differing final/event digests."""
    verify_manifest(reference)
    verify_manifest(candidate)
    if reference["simulation_id"] != candidate["simulation_id"]:
        raise ManifestError("different simulation identity")
    a, b = reference.get("result"), candidate.get("result")
    if not isinstance(a, dict) or not isinstance(b, dict):
        raise ManifestError("missing results")
    if any(a.get(key) is None or b.get(key) is None
           for key in ("final_state_sha256", "event_log_sha256")):
        raise ManifestError("replay comparison requires complete results")
    if a != b:
        raise ManifestError("nondeterministic replay result")
