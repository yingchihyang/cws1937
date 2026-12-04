"""Strict stdlib validation for CWS1937 profile descriptors v0.1.

This validates metadata and prevents unproven numerical overrides from being
silently accepted. It is not a historical parameter loader yet.
"""
from __future__ import annotations

import json
from pathlib import Path

KINDS = frozenset({"evidence", "model", "agent", "reporting", "scenario"})
REQUIRED = frozenset({"schema_version", "id", "kind", "title", "status",
                       "description", "references", "settings"})
STATUSES = frozenset({"draft", "reviewed", "validated"})


class ProfileValidationError(ValueError):
    pass


def validate_profile(profile: object, *, expected_kind: str | None = None) -> dict:
    if not isinstance(profile, dict):
        raise ProfileValidationError("profile must be an object")
    if set(profile) != REQUIRED:
        raise ProfileValidationError(f"missing/unknown profile keys: {sorted(set(profile) ^ REQUIRED)}")
    if profile["schema_version"] != "0.1":
        raise ProfileValidationError("unsupported schema version")
    if profile["kind"] not in KINDS or (expected_kind and profile["kind"] != expected_kind):
        raise ProfileValidationError("unknown or mismatched profile kind")
    if profile["status"] not in STATUSES:
        raise ProfileValidationError("invalid review status")
    import re
    if not isinstance(profile["id"], str) or not re.fullmatch(r"[a-z][a-z0-9_-]+", profile["id"]):
        raise ProfileValidationError("invalid profile ID")
    for key in ("title", "description"):
        if not isinstance(profile[key], str) or not profile[key].strip():
            raise ProfileValidationError(f"missing {key}")
    refs = profile["references"]
    if not isinstance(refs, list) or not all(isinstance(v, str) and v.strip() for v in refs) or len(refs) != len(set(refs)):
        raise ProfileValidationError("references must be unique non-empty strings")
    if not isinstance(profile["settings"], dict):
        raise ProfileValidationError("settings must be an object")
    # Refuse quantitative changes until evidence-backed override contracts exist.
    if "numeric_overrides" in profile["settings"] and profile["settings"]["numeric_overrides"] != []:
        raise ProfileValidationError("numerical overrides not yet supported; do not silently infer them")
    return profile


def load_profile(path: str | Path, *, expected_kind: str | None = None) -> dict:
    p = Path(path)
    with p.open(encoding="utf-8") as f:
        data = json.load(f)
    return validate_profile(data, expected_kind=expected_kind)


def validate_catalog(profiles: list[dict]) -> None:
    seen: set[tuple[str, str]] = set()
    for profile in profiles:
        validate_profile(profile)
        key = (profile["kind"], profile["id"])
        if key in seen:
            raise ProfileValidationError(f"duplicate profile: {key}")
        seen.add(key)


def reporting_invariant_digest(world_state, reporting_profile: dict) -> str:
    """Changing reporting configuration must not mutate or affect world state.

    Deliberately ignores profile contents after validating reporting kind.
    """
    validate_profile(reporting_profile, expected_kind="reporting")
    return world_state.digest()
