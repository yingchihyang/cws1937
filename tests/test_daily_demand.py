from io import StringIO
import json

import pytest

from cws1937 import (
    Action, Edge, Formation, InvariantError, Simulation, State,
    SupplyConsumptionRequest, ValidationError,
)


def rate(formation_id, amount=2):
    return {
        "input_id": f"synthetic-rate-{formation_id}",
        "version": "1",
        "source_id": "tests/test_daily_demand.py",
        "provenance_class": "assumed",
        "confidence": None,
        "method": "Hand-authored synthetic demand for software verification.",
        "entity_id": formation_id,
        "unit": "abstract-supply-units/day",
        "valid_from": "2000-01-01",
        "valid_to": "2000-01-31",
        "basis": "scenario-override",
        "value": amount,
    }


def world(*formation_ids):
    # Synthetic locations, stock, transit time, capacity and troop counts.
    return State(
        stocks={"origin": 3},
        formations={key: Formation(key, "owner", "origin", 1) for key in formation_ids},
        edges=(Edge("origin", "destination", 1, 3),),
    )


def test_demand_follows_supply_and_formation_arrivals():
    sim = Simulation(world("alpha"), daily_demand=[rate("alpha")])
    sim.submit(Action("owner", "alpha", "destination"))
    sim.advance()
    assert [event.kind for event in sim.state.events] == ["order_queued", "movement_started"]
    assert sim.state.stocks == {"origin": 3}

    sim.move_supply("origin", "destination", 3)
    sim.advance()
    assert [event.kind for event in sim.state.events[-3:]] == [
        "supply_arrived", "movement_arrived", "daily_supply_demand_resolved",
    ]
    assert sim.state.events[-1].outputs == {
        "status": "consumed", "location": "destination", "available_stock": 3, "consumed": 2,
    }
    assert sim.state.total_supply() == 1
    assert sim.consume_supply(SupplyConsumptionRequest(2, "owner", "alpha", 1)).status == "consumed"


def test_competition_is_canonical_and_shortage_is_private():
    inputs = [rate("zulu"), rate("alpha")]
    first = Simulation(world("zulu", "alpha"), daily_demand=inputs)
    second = Simulation(world("alpha", "zulu"), daily_demand=inputs[::-1])
    control = Simulation(world("alpha", "zulu"))
    control.advance()
    for sim in (first, second):
        sim.advance()
        consumed, shortage = sim.state.events
        assert consumed.inputs["formation_id"] == "alpha"
        assert shortage.inputs["formation_id"] == "zulu"
        assert shortage.outputs == {
            "status": "shortage", "location": "origin", "available_stock": 1, "consumed": 0,
        }
        assert sim.state.total_supply() == 1
        assert shortage.source_or_rule_id == "logistics.daily_demand.v1"
        assert shortage.inputs["source_id"] == inputs[0]["source_id"]
        assert shortage.inputs["input_id"] == inputs[0]["input_id"]
        assert shortage.inputs["input_version"] == inputs[0]["version"]
        assert sim.policy_observation("owner") == control.policy_observation("owner")
    assert first.digest() == second.digest()


def test_trusted_dispatch_sees_stock_after_current_tick_demand():
    sim = Simulation(world("alpha"), daily_demand=[rate("alpha")])
    sim.advance()
    before = sim.checkpoint()
    with pytest.raises(ValidationError, match="insufficient stock"):
        sim.move_supply("origin", "destination", 2)
    assert sim.checkpoint() == before
    sim.move_supply("origin", "destination", 1)
    assert sim.state.total_supply() == 1


@pytest.mark.parametrize("config", [None, [], [rate("alpha", 0)]])
def test_zero_or_unconfigured_demand_is_inactive(config):
    sim = Simulation(world("alpha", "other"), daily_demand=config)
    start = sim.checkpoint()
    sim.advance()
    assert not sim.state.events
    assert sim.state.total_supply() == 3
    assert Simulation.from_checkpoint(start).checkpoint() == start


@pytest.mark.parametrize("config", [
    [rate("unknown")], [rate("alpha"), rate("alpha") | {"version": "2"}],
    [rate("alpha", -1)], [rate("alpha", True)], [rate("alpha", None)],
    [rate("alpha", 1.0)], [rate("alpha") | {"unit": "kg/day"}],
    [rate("alpha") | {"source_id": ""}], [rate("alpha") | {"provenance_class": "primary"}],
])
def test_invalid_config_is_rejected(config):
    with pytest.raises(ValidationError):
        Simulation(world("alpha"), daily_demand=config)


def test_failed_tick_rolls_back_arrival_and_demand(monkeypatch):
    sim = Simulation(world("alpha"), daily_demand=[rate("alpha")])
    sim.move_supply("origin", "destination", 1)
    start = sim.checkpoint()
    verify = State.verify

    def verify_with_extra_loss(state):
        state.stocks["destination"] -= 1
        verify(state)

    monkeypatch.setattr(State, "verify", verify_with_extra_loss)
    with pytest.raises(InvariantError, match="supply not conserved"):
        sim.advance()
    assert sim.checkpoint() == start


def test_replay_recomputes_demand_from_initial_and_resumed_checkpoints():
    configured_rate = rate("alpha")
    sim = Simulation(world("alpha"), daily_demand=[configured_rate])
    initial = sim.checkpoint()
    sim.advance()
    midpoint = json.loads(json.dumps(sim.checkpoint()))
    resumed = Simulation.from_checkpoint(midpoint)

    metadata = {"run_id": "synthetic", "scenario_id": "synthetic-demand", "scenario_inputs": []}
    for run, start in ((sim, initial), (resumed, midpoint)):
        run.advance()
        assert run.state.events[-1].outputs["status"] == "shortage"
        run.consume_supply(SupplyConsumptionRequest(2, "owner", "alpha", 1))
        output = StringIO()
        digest = run.write_ledger(output, **metadata)
        ledger = json.loads(output.getvalue())
        assert ledger["scenario_inputs"] == [configured_rate]
        replay = Simulation.replay_ledger(start, ledger, expected_ledger_digest=digest)
        assert replay.checkpoint() == run.checkpoint()

    assert resumed.checkpoint() == sim.checkpoint()
    with pytest.raises(ValidationError, match="provenance conflicts"):
        sim.write_ledger(StringIO(), **(metadata | {"scenario_inputs": [rate("alpha", 42)]}))
    midpoint["daily_demand"]["version"] = True
    with pytest.raises(ValidationError, match="unsupported daily demand version"):
        Simulation.from_checkpoint(midpoint)
