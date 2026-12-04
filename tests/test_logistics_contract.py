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


def test_supply_observation_and_same_tick_conflict():
    sim = synthetic_simulation()
    observed = sim.observe_supply("origin", "destination")
    assert observed == SupplyObservation(0, "origin", "destination", 4, 3, 2)
    proposal = SupplyProposal(observed.tick, observed.source, observed.destination, 2)
    sim.submit_supply(proposal)
    before = sim.checkpoint()
    with pytest.raises(ValidationError, match="route capacity exceeded"):
        sim.submit_supply(proposal)
    assert sim.checkpoint() == before
    assert observed.remaining_capacity == 3
    assert sim.observe_supply("origin", "destination").remaining_capacity == 1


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
    initial = sim.checkpoint()
    sim.submit_supply(SupplyProposal(0, "origin", "destination", 3))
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
    assert resumed.checkpoint() == sim.checkpoint()
    assert sim.state.stocks["destination"] == 3
    assert sim.state.total_supply() == 5

    output = StringIO()
    digest = sim.write_ledger(output, run_id="synthetic", scenario_id="synthetic-logistics",
                              scenario_inputs=[{
                                  "input_id": "dispatch-fixture",
                                  "version": "1",
                                  "source_id": "tests/test_logistics_contract.py",
                                  "provenance_class": "assumed",
                                  "confidence": None,
                                  "method": "Hand-authored abstract route and stock test inputs.",
                              }])
    replay = Simulation.replay_ledger(initial, json.loads(output.getvalue()),
                                      expected_ledger_digest=digest)
    assert replay.checkpoint() == sim.checkpoint()
