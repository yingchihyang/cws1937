import copy
import hashlib

import pytest

from cws1937.manifest import ManifestError, assert_replay_match, make_manifest


REV = "a" * 40
H0 = hashlib.sha256(b"initial").hexdigest()
H1 = hashlib.sha256(b"result").hexdigest()
EV = hashlib.sha256(b"events").hexdigest()


def profile(kind, *, settings=None):
    return {
        "schema_version": "0.1", "id": "test_profile", "kind": kind,
        "title": "Synthetic", "status": "draft", "description": "Uncalibrated",
        "references": ["synthetic"], "settings": settings or {},
    }


def manifest(**overrides):
    args = dict(revision=REV, seed=7, inputs={"scenario": b'{"a":1}'},
                profiles={"model": profile("model"), "reporting": profile("reporting")},
                initial_state_digest=H0, final_state_digest=H1, event_digest=EV)
    args.update(overrides)
    return make_manifest(**args)


def test_manifest_is_order_independent_and_repeatable():
    a = manifest(inputs={"scenario": b"data", "map": b"graph"})
    b = manifest(inputs={"map": b"graph", "scenario": b"data"})
    assert a == b
    assert a["simulation_id"] == b["simulation_id"]
    assert_replay_match(a, b)
    assert a["validation"]["historical_validation"] == "not_run"


def test_seed_revision_input_and_model_are_run_identity():
    base = manifest()
    for changed in (
        manifest(seed=8),
        manifest(revision="b" * 40),
        manifest(inputs={"scenario": b'{"a":2}'}),
        manifest(profiles={"model": profile("model", settings={"policy": "alternate"})}),
        manifest(initial_state_digest=H1),
    ):
        assert changed["simulation_id"] != base["simulation_id"]
        with pytest.raises(ManifestError):
            assert_replay_match(base, changed)


def test_reporting_lens_cannot_change_simulation_identity():
    a = manifest()
    b = manifest(profiles={"model": profile("model"),
                           "reporting": profile("reporting", settings={"view": "other"})})
    assert a["simulation_id"] == b["simulation_id"]
    assert a["manifest_sha256"] != b["manifest_sha256"]
    assert_replay_match(a, b)


def test_replay_detects_drift_and_missing_results():
    base = manifest()
    with pytest.raises(ManifestError, match="nondeterministic"):
        assert_replay_match(base, manifest(event_digest=H0))
    with pytest.raises(ManifestError, match="complete"):
        assert_replay_match(base, manifest(event_digest=None))


@pytest.mark.parametrize("override", [
    {"revision": "head"},
    {"revision": "A" * 40},
    {"seed": True},
    {"seed": 2**64},
    {"inputs": {}},
    {"inputs": {"../file": b"bytes"}},
    {"inputs": {"scenario": "not bytes"}},
    {"initial_state_digest": "bad"},
    {"profiles": {"model": profile("reporting")}},
    {"profiles": {"model": profile("model", settings={"numeric_overrides": [{"bonus": 10}]})}},
])
def test_bad_identity_fails_closed(override):
    with pytest.raises((ManifestError, ValueError)):
        manifest(**override)


def test_result_digests_affect_manifest_not_run_identity():
    a = manifest()
    b = manifest(final_state_digest=H0)
    assert a["simulation_id"] == b["simulation_id"]
    assert a["manifest_sha256"] != b["manifest_sha256"]


def test_manifest_inputs_not_mutated():
    original = profile("model")
    before = copy.deepcopy(original)
    manifest(profiles={"model": original})
    assert original == before
