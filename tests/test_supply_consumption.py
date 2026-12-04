from io import StringIO
import json

import pytest

from cws1937 import (
    Action, AuthorityError, Edge, Formation, InvariantError, Simulation, State,
    SupplyConsumptionRequest, SupplyConsumptionResult, SupplyProposal, ValidationError,
)


def synthetic_simulation():
    # Hand-authored abstract values chosen to exercise contention and delayed arrival.
    return Simulation(State(
        stocks={"origin": 4},
        formations={
            "local": Formation("local", "owner", "origin", 1),
            "remote": Formation("remote", "owner", "destination", 1),
        },
        edges=(Edge("origin", "destination", 2, 3),),
    ))


@pytest.mark.parametrize("dispatch_first", [False, True])
def test_consumption_and_dispatch_contend_in_submission_order(dispatch_first):
    sim = synthetic_simulation()
    dispatch = SupplyProposal(0, "origin", "destination", 3)
    consumption = SupplyConsumptionRequest(0, "owner", "local", 3)

    if dispatch_first:
        sim.submit_supply(dispatch)
        before = sim.state
        assert sim.consume_supply(consumption) == SupplyConsumptionResult(
            "shortage", "origin", 1, 0,
        )
        after = sim.state
        assert after.stocks == before.stocks
        assert after.in_transit == before.in_transit
        assert after.used_capacity == before.used_capacity
        assert after.events[-1].outputs["status"] == "shortage"
        assert after.total_supply() == before.total_supply() == 4
    else:
        assert sim.consume_supply(consumption) == SupplyConsumptionResult(
            "consumed", "origin", 4, 3,
        )
        before = sim.checkpoint()
        with pytest.raises(ValidationError, match="insufficient stock"):
            sim.submit_supply(dispatch)
        assert sim.checkpoint() == before
        assert sim.state.total_supply() == 1


@pytest.mark.parametrize("amount", [0, -1, True, 1.0, "1"])
def test_consumption_requires_positive_integer(amount):
    with pytest.raises(ValidationError, match="positive integer"):
        SupplyConsumptionRequest(0, "owner", "local", amount)


@pytest.mark.parametrize(("request_args", "error", "match"), [
    ((1, "owner", "local", 1), ValidationError, "current tick"),
    ((0, "owner", "unknown", 1), ValidationError, "unknown formation"),
    ((0, "other", "local", 1), AuthorityError, "does not own"),
])
def test_invalid_requests_leave_checkpoint_intact(request_args, error, match):
    sim = synthetic_simulation()
    before = sim.checkpoint()
    with pytest.raises(error, match=match):
        sim.consume_supply(SupplyConsumptionRequest(*request_args))
    assert sim.checkpoint() == before


def test_formation_in_transit_cannot_consume_at_its_departure_location():
    sim = synthetic_simulation()
    sim.submit(Action("owner", "local", "destination"))
    sim.advance()
    before = sim.checkpoint()
    with pytest.raises(ValidationError, match="formation is in transit"):
        sim.consume_supply(SupplyConsumptionRequest(1, "owner", "local", 1))
    assert sim.checkpoint() == before


def test_policy_cannot_submit_consumption():
    sim = synthetic_simulation()
    before = sim.checkpoint()
    proposal = json.dumps({
        "schema_version": 1, "tick": 0,
        "action": {"kind": "consume_supply", "formation_id": "local", "amount": 1},
    }).encode()
    with pytest.raises(ValidationError, match="invalid policy action"):
        sim.submit_policy_proposal("owner", proposal)
    assert sim.checkpoint() == before


def test_unjournaled_stock_loss_rolls_back_consumption(monkeypatch):
    sim = synthetic_simulation()
    before = sim.checkpoint()
    verify = State.verify

    def verify_with_extra_loss(state):
        state.stocks["origin"] -= 1
        verify(state)

    monkeypatch.setattr(State, "verify", verify_with_extra_loss)
    with pytest.raises(InvariantError, match="supply not conserved"):
        sim.consume_supply(SupplyConsumptionRequest(0, "owner", "local", 2))
    assert sim.checkpoint() == before


def test_mixed_ledger_and_checkpoint_replay_with_delivery_in_flight():
    sim = synthetic_simulation()
    initial = sim.checkpoint()
    sim.consume_supply(SupplyConsumptionRequest(0, "owner", "local", 1))
    sim.submit_supply(SupplyProposal(0, "origin", "destination", 3))
    assert sim.consume_supply(SupplyConsumptionRequest(0, "owner", "remote", 3)).status == "shortage"
    assert "destination" not in sim.state.stocks
    sim.advance()
    midpoint = json.loads(json.dumps(sim.checkpoint()))
    resumed = Simulation.from_checkpoint(midpoint)

    metadata = {
        "run_id": "synthetic",
        "scenario_id": "synthetic-consumption",
        "scenario_inputs": [{
            "input_id": "consumption-fixture",
            "version": "1",
            "source_id": "tests/test_supply_consumption.py",
            "provenance_class": "assumed",
            "confidence": None,
            "method": "Hand-authored abstract quantities, locations and travel time.",
        }],
    }
    for run, start in ((sim, initial), (resumed, midpoint)):
        run.advance()
        assert run.consume_supply(SupplyConsumptionRequest(2, "owner", "remote", 3)) == (
            SupplyConsumptionResult("consumed", "destination", 3, 3)
        )
        assert run.state.total_supply() == 0
        output = StringIO()
        digest = run.write_ledger(output, **metadata)
        ledger = json.loads(output.getvalue())
        assert [event["event_type"] for event in ledger["events"]] == [
            "supply_consumption_resolved", "supply_dispatched", "supply_consumption_resolved",
            "supply_arrived", "supply_consumption_resolved",
        ]
        consumption = ledger["events"][-1]
        assert consumption["source_or_rule_id"] == "logistics.consumption.v1"
        assert consumption["actor_id"] == "owner"
        assert consumption["outputs"]["consumed"] == 3
        replay = Simulation.replay_ledger(start, ledger, expected_ledger_digest=digest)
        assert replay.checkpoint() == run.checkpoint()

    assert resumed.checkpoint() == sim.checkpoint()
