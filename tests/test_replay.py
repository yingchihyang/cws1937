import pytest

from cws1937 import State
from cws1937.manifest import ManifestError, assert_replay_match
from cws1937.replay import compare_daily_replays, run_daily_replay

REV = "a" * 40


def args():
    return dict(initial=State(stocks={"depot": 12}), days=3,
                revision=REV, seed=7, inputs={"scenario": b"synthetic"},
                profiles={})


def test_actual_kernel_replay_is_deterministic():
    a, b = compare_daily_replays(**args())
    assert a == b
    assert a["result"]["final_state_sha256"] is not None
    assert a["result"]["event_log_sha256"] is not None
    assert a["validation"]["historical_validation"] == "not_run"


def test_days_change_run_identity_and_actual_end_state():
    a = run_daily_replay(**args())
    b = run_daily_replay(**{**args(), "days": 4})
    assert a["simulation_id"] != b["simulation_id"]
    assert a["result"]["final_state_sha256"] != b["result"]["final_state_sha256"]


def test_reporting_lens_change_cannot_change_engine_output():
    lens = {
        "schema_version": "0.1", "id": "test_lens", "kind": "reporting",
        "title": "Synthetic", "status": "draft", "description": "Uncalibrated",
        "references": ["synthetic"], "settings": {"view": "humanitarian"},
    }
    a = run_daily_replay(**args())
    b = run_daily_replay(**{**args(), "profiles": {"reporting": lens}})
    assert a["simulation_id"] == b["simulation_id"]
    assert a["result"] == b["result"]
    assert_replay_match(a, b)


@pytest.mark.parametrize("bad_days", [-1, 367, 1.0, True])
def test_bad_run_bounds_rejected(bad_days):
    with pytest.raises(ManifestError):
        run_daily_replay(**{**args(), "days": bad_days})


def test_no_silent_model_settings_or_reserved_manifest_input():
    model = {
        "schema_version": "0.1", "id": "test_model", "kind": "model",
        "title": "Synthetic", "status": "draft", "description": "Uncalibrated",
        "references": [], "settings": {},
    }
    with pytest.raises(ManifestError, match="not integrated"):
        run_daily_replay(**{**args(), "profiles": {"model": model}})
    with pytest.raises(ManifestError, match="reserved"):
        run_daily_replay(**{**args(), "inputs": {"run_plan": b"fake"}})


def test_input_change_changes_identity_without_fabricating_historical_effect():
    a = run_daily_replay(**args())
    b = run_daily_replay(**{**args(), "inputs": {"scenario": b"another text"}})
    assert a["simulation_id"] != b["simulation_id"]
    assert a["result"] == b["result"]
