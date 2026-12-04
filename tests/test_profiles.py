import copy
import json
from pathlib import Path

import pytest

from cws1937 import State
from cws1937.profiles import (
    ProfileValidationError, load_profile, reporting_invariant_digest,
    validate_catalog, validate_profile,
)

ROOT = Path(__file__).resolve().parents[1]


def fixture(kind="reporting", id="lens"):
    return {
        "schema_version": "0.1", "id": id, "kind": kind,
        "title": "Test", "status": "draft", "description": "Fixture",
        "references": ["SRC-1"], "settings": {},
    }


def test_shipped_profiles_load():
    files = sorted((ROOT / "profiles").glob("*/*.json"))
    assert len(files) >= 3
    for path in files:
        assert load_profile(path)["kind"] == path.parent.name.rstrip("s") or (
            path.parent.name == "evidence" and load_profile(path)["kind"] == "evidence"
        )


def test_reject_unknown_fields_and_versions():
    item = fixture()
    item["unexpected"] = True
    with pytest.raises(ProfileValidationError):
        validate_profile(item)
    item = fixture()
    item["schema_version"] = "999"
    with pytest.raises(ProfileValidationError):
        validate_profile(item)


def test_refuse_unsourced_numeric_override():
    item = fixture(kind="model")
    item["settings"]["numeric_overrides"] = [{"combat_bonus": 0.3}]
    with pytest.raises(ProfileValidationError):
        validate_profile(item)


def test_duplicate_ids_rejected():
    with pytest.raises(ProfileValidationError):
        validate_catalog([fixture(), copy.deepcopy(fixture())])


def test_report_profile_cannot_change_state_digest():
    state = State(stocks={"A": 10})
    original = state.digest()
    a, b = fixture(), fixture()
    b["settings"] = {"groups": ["humanitarian"]}
    assert reporting_invariant_digest(state, a) == original
    assert reporting_invariant_digest(state, b) == original
    assert state.digest() == original
