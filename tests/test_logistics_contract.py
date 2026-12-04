from io import StringIO
import json

import pytest

from cws1937 import Edge, Simulation, State, SupplyObservation, SupplyProposal, ValidationError


def synthetic_simulation():
    # Hand-authored to exercise distinct stock, capacity, and latency limits.
    return Simulation(State(
        stocks={"origin": 4, "destination": 0, "other": 1},
        edges=(Edge("origin", "destination", 2, 3),),
    ))


@pytest.mark.parametrize("second_amount", [1, 2])
def test_same_tick_observations_use_live_route_capacity(second_amount):
    sim = synthetic_simulation()
    observed = sim.observe_supply("origin", "destination")
    assert observed == SupplyObservation(0, "origin", "destination", 4, 3, 2)
    first = SupplyProposal(observed.tick, observed.source, observed.destination, 2)
    second = SupplyProposal(observed.tick, observed.source, observed.destination, second_amount)
    sim.submit_supply(first)
    assert sim.observe_supply("origin", "destination") == SupplyObservation(
        observed.tick, "origin", "destination", 2, 1, 2,
    )

    if second_amount == 1:
        sim.submit_supply(second)
        assert sim.state.stocks["origin"] == 1
        assert sim.observe_supply("origin", "destination").remaining_capacity == 0
        assert [delivery.amount for delivery in sim.state.in_transit] == [2, 1]
    else:
        before = sim.checkpoint()
        with pytest.raises(ValidationError, match="route capacity exceeded"):
            sim.submit_supply(second)
        assert sim.checkpoint() == before


def test_outgoing_routes_compete_for_shared_source_inventory():
    sim = Simulation(State(
        stocks={"origin": 4, "destination": 0, "other": 0},
        edges=(Edge("origin", "destination", 2, 3), Edge("origin", "other", 2, 3)),
    ))
    first = sim.observe_supply("origin", "destination")
    second = sim.observe_supply("origin", "other")
    sim.submit_supply(SupplyProposal(first.tick, first.source, first.destination, 3))

    live = sim.observe_supply(second.source, second.destination)
    assert live == SupplyObservation(second.tick, "origin", "other", 1, 3, 2)
    before = sim.checkpoint()
    before_state = sim.state
    with pytest.raises(ValidationError, match="insufficient stock"):
        sim.submit_supply(SupplyProposal(second.tick, second.source, second.destination, 2))
    after_state = sim.state
    assert after_state.stocks["origin"] == 1
    assert all(stock >= 0 for stock in after_state.stocks.values())
    assert after_state.in_transit == before_state.in_transit
    assert after_state.events == before_state.events
    assert sim.checkpoint() == before


@pytest.mark.parametrize(("proposal", "error"), [
    (SupplyProposal(0, "destination", "origin", 1), "no supply route"),
    (SupplyProposal(0, "origin", "destination", 5), "insufficient stock"),
    (SupplyProposal(1, "origin", "destination", 1), "current tick"),
])
def test_rejected_proposals_leave_checkpoint_intact(proposal, error):
    sim = synthetic_simulation()
    before = sim.checkpoint()
    with pytest.raises(ValidationError, match=error):
        sim.submit_supply(proposal)
    assert sim.checkpoint() == before


def test_dispatch_with_shipment_in_flight_resumes_and_replays():
    sim = synthetic_simulation()
    direct = synthetic_simulation()
    initial = sim.checkpoint()
    sim.submit_supply(SupplyProposal(0, "origin", "destination", 3))
    direct.move_supply("origin", "destination", 3)
    assert sim.checkpoint() == direct.checkpoint()
    sim.advance()
    assert sim.state.stocks["destination"] == 0
    assert sim.state.total_supply() == 5
    assert sim.observe_supply("origin", "destination").remaining_capacity == 3
    with pytest.raises(ValidationError, match="current tick"):
        sim.submit_supply(SupplyProposal(0, "origin", "destination", 1))

    midpoint = json.loads(json.dumps(sim.checkpoint()))
    resumed = Simulation.from_checkpoint(midpoint)
    resumed.advance()
    sim.advance()
    direct.advance()
    direct.advance()
    assert resumed.checkpoint() == sim.checkpoint()
    assert direct.checkpoint() == sim.checkpoint()
    assert sim.state.stocks["destination"] == 3
    assert sim.state.total_supply() == 5

    output = StringIO()
    direct_output = StringIO()
    ledger_metadata = {
        "run_id": "synthetic",
        "scenario_id": "synthetic-logistics",
        "scenario_inputs": [{
            "input_id": "dispatch-fixture",
            "version": "1",
            "source_id": "tests/test_logistics_contract.py",
            "provenance_class": "assumed",
            "confidence": None,
            "method": "Hand-authored abstract route and stock test inputs.",
        }],
    }
    digest = sim.write_ledger(output, **ledger_metadata)
    assert direct.write_ledger(direct_output, **ledger_metadata) == digest
    assert direct_output.getvalue() == output.getvalue()
    replay = Simulation.replay_ledger(initial, json.loads(output.getvalue()),
                                      expected_ledger_digest=digest)
    assert replay.checkpoint() == sim.checkpoint()
