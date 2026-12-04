"""Hand-authored synthetic graph, supplies, formations and ticks."""
from copy import deepcopy
from io import StringIO
import json

import pytest

from cws1937 import (
    Edge, Formation, InvariantError, MultiHopSupplyProposal, Simulation, State,
    SupplyProposal, ValidationError,
)


ROUTE = ("origin", "hub", "destination")


def provenance(input_id):
    return {
        "input_id": input_id,
        "version": "1",
        "source_id": "tests/test_edge_disruptions.py",
        "provenance_class": "assumed",
        "confidence": None,
        "method": "Hand-authored synthetic inputs for software verification.",
    }


def disruption(input_id, source, target, capacity, **bounds):
    return {
        "source": source, "target": target, "capacity": capacity,
        "provenance": provenance(input_id), **bounds,
    }


def world():
    return State(
        stocks={"origin": 12, "hub": 2},
        formations={"unit": Formation("unit", "owner", "hub", 1)},
        edges=(Edge("origin", "hub", 1, 4), Edge("hub", "origin", 1, 4),
               Edge("hub", "destination", 2, 2)),
    )


def replay(start, sim):
    output = StringIO()
    sim.write_ledger(output, run_id="synthetic", scenario_id="synthetic", scenario_inputs=[])
    ledger = json.loads(output.getvalue())
    return Simulation.replay_ledger(start, ledger, expected_ledger_digest=ledger["ledger_digest"])


def test_overlaps_boundaries_and_shared_dispatch_capacity():
    reduced = disruption("reduced", "origin", "hub", 3, start_tick=1, end_tick=4)
    blocked = disruption("blocked", "origin", "hub", 0, start_tick=2, end_tick=3)
    sim = Simulation(world(), edge_disruptions=[reduced, blocked])
    assert sim.digest() == Simulation(world(), edge_disruptions=[blocked, reduced]).digest()
    assert sim.observe_supply(*ROUTE[:2]).remaining_capacity == 4

    sim.advance()
    observation = sim.observe_supply_route(ROUTE)
    assert observation.hops[0].remaining_capacity == 3
    sim.submit_supply(SupplyProposal(1, *ROUTE[:2], 2))
    before = sim.checkpoint()
    with pytest.raises(ValidationError, match="capacity exceeded"):
        sim.submit_multi_hop_supply(MultiHopSupplyProposal(1, ROUTE, 2))
    assert sim.checkpoint() == before
    sim.submit_multi_hop_supply(MultiHopSupplyProposal(1, ROUTE, 1))
    assert sim.observe_supply(*ROUTE[:2]).remaining_capacity == 0

    sim.advance()
    assert sim.state.stocks["hub"] == 4  # One-hop arrives on the blocked edge.
    assert sim.observe_supply(*ROUTE[:2]).remaining_capacity == 0
    assert sim.observe_supply("hub", "origin").remaining_capacity == 4
    before = sim.checkpoint()
    with pytest.raises(ValidationError, match="capacity exceeded"):
        sim.move_supply(*ROUTE[:2], 1)
    with pytest.raises(ValidationError, match="current tick"):
        sim.submit_supply(SupplyProposal(1, *ROUTE[:2], 1))
    assert sim.checkpoint() == before

    sim.advance()
    assert sim.observe_supply(*ROUTE[:2]).remaining_capacity == 3
    sim.advance()
    assert sim.observe_supply(*ROUTE[:2]).remaining_capacity == 4
    assert sim.state.total_supply() == 14


def test_staging_recovery_demand_and_independent_replay():
    windows = [
        disruption("closure", "hub", "destination", 0, start_tick=1, end_tick=2),
        disruption("reduced", "hub", "destination", 1, start_tick=2, end_tick=3),
        disruption("second-closure", "hub", "destination", 0, start_tick=5),
    ]
    demand = {
        **provenance("hub-demand"), "entity_id": "unit", "value": 1,
        "unit": "abstract-supply-units/day", "basis": "scenario-override",
        "valid_from": "2000-01-01", "valid_to": "2000-01-01",
    }
    sim = Simulation(world(), edge_disruptions=windows, daily_demand=[demand])
    start = sim.checkpoint()
    sim.move_supply("hub", "destination", 2)
    for _ in range(2):
        sim.submit_multi_hop_supply(MultiHopSupplyProposal(0, ROUTE, 2))

    sim.advance()
    mid = json.loads(json.dumps(sim.checkpoint()))
    assert [item.arrival_tick for item in sim.state.routed_shipments] == [None, None]
    assert sim.state.stocks["hub"] == 0
    assert sim.state.events[-1].outputs["status"] == "shortage"
    control = Simulation(world())
    control.advance()
    assert sim.policy_observation("owner") == control.policy_observation("owner")

    resumed = Simulation.from_checkpoint(mid)
    for run in (sim, resumed):
        run.advance()
        assert run.state.stocks["destination"] == 2  # In-flight one-hop arrival.
        assert [item.arrival_tick for item in run.state.routed_shipments] == [None, None]
        assert run.state.events[-2].outputs["remaining_capacity"] == 1
        run.advance()
        assert run.observe_supply("hub", "destination").remaining_capacity == 0
        assert [item.arrival_tick for item in run.state.routed_shipments] == [5, None]
        run.advance()
        assert [item.arrival_tick for item in run.state.routed_shipments] == [5, 6]
        for tick in (5, 6):
            run.advance()
            assert run.state.stocks["destination"] == 2 * (tick - 3)
            assert run.state.stocks["hub"] == 0
            assert run.state.total_supply() == 14

    assert sim.digest() == resumed.digest() == replay(start, sim).digest() == replay(mid, resumed).digest()


@pytest.mark.parametrize("changes", [
    {"capacity": True}, {"capacity": 5}, {"target": "missing"},
    {"start_tick": -1}, {"end_tick": 0}, {"end_tick": None}, {"provenance": {}},
])
def test_invalid_disruption_inputs(changes):
    record = disruption("closure", "origin", "hub", 0)
    with pytest.raises(ValidationError):
        Simulation(world(), edge_disruptions=[{**record, **changes}])


def test_checkpoint_validation_and_rollback(monkeypatch):
    record = disruption("closure", "origin", "hub", 0)
    with pytest.raises(ValidationError, match="duplicate"):
        Simulation(world(), edge_disruptions=[record, record])
    old = Simulation(world()).checkpoint()
    assert Simulation.from_checkpoint(old).checkpoint() == old
    sim = Simulation(world(), edge_disruptions=[record])
    start = sim.checkpoint()
    bad = deepcopy(start)
    bad["edge_disruptions"]["version"] = True
    with pytest.raises(ValidationError, match="unsupported edge disruption"):
        Simulation.from_checkpoint(bad)
    bad = deepcopy(start)
    bad["state"]["used_capacity"] = [["origin", "hub", 1]]
    with pytest.raises(ValidationError, match="exceeds disruption cap"):
        Simulation.from_checkpoint(bad)

    def fail(_state):
        raise InvariantError("synthetic transaction failure")

    monkeypatch.setattr(sim, "_resolve_daily_demand", fail)
    with pytest.raises(InvariantError):
        sim.advance()
    assert sim.checkpoint() == start
