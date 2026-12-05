import copy
import hashlib

import pytest

from cws1937.manifest import ManifestError, assert_replay_match, make_manifest, verify_manifest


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


def test_manifest_checksum_and_identity_tampering_rejected():
    good = manifest()
    verify_manifest(good)
    forged = [
        {"result": {"final_state_sha256": "x", "event_log_sha256": "y"}},
        {**good, "simulation_id": "0" * 64},
        {**good, "manifest_sha256": "0" * 64},
        {**good, "schema_version": "999"},
        {**good, "execution_binding": "verified"},
    ]
    altered = copy.deepcopy(good)
    altered["simulation_identity"]["seed"] = 99
    forged.append(altered)
    for candidate in forged:
        with pytest.raises(ManifestError):
            assert_replay_match(candidate, candidate)


def test_manifest_result_format_and_required_fields():
    good = manifest()
    invalid = copy.deepcopy(good)
    invalid["result"]["event_log_sha256"] = "invalid"
    with pytest.raises(ManifestError):
        verify_manifest(invalid)
    missing = copy.deepcopy(good)
    del missing["simulation_identity"]["initial_state_sha256"]
    with pytest.raises(ManifestError):
        verify_manifest(missing)
    extra = {**good, "untrusted": True}
    with pytest.raises(ManifestError):
        verify_manifest(extra)


def test_attachment_hashes_explicitly_not_executed():
    good = manifest()
    assert good["execution_binding"] == "unverified"
    assert "uninterpreted_attachments_sha256" in good["simulation_identity"]
    assert "inputs_sha256" not in good["simulation_identity"]
