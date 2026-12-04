from io import StringIO
import json

import pytest

from cws1937 import (
    Edge, Formation, InvariantError, MultiHopSupplyProposal, Simulation, State, ValidationError,
)


# All locations, stock, troop counts, travel times and capacities are hand-authored
# synthetic inputs. They exercise the kernel and carry no historical estimates.
ROUTE = ("origin", "junction", "destination")
PROVENANCE = {
    "input_id": "multi-hop-fixture",
    "version": "1",
    "source_id": "tests/test_multi_hop_supply.py",
    "provenance_class": "assumed",
    "confidence": None,
    "method": "Hand-authored abstract network and quantities for software verification.",
}


def rate(formation):
    return {
        **PROVENANCE,
        "input_id": f"synthetic-rate-{formation}",
        "entity_id": formation,
        "unit": "abstract-supply-units/day",
        "valid_from": "2000-01-01",
        "valid_to": "2000-01-31",
        "basis": "scenario-override",
        "value": 2,
    }


def world():
    return State(
        stocks={"origin": 9, "other": 3},
        edges=(
            Edge("origin", "junction", 1, 5),
            Edge("other", "junction", 1, 3),
            Edge("junction", "destination", 2, 4),
            Edge("destination", "terminal", 3, 2),
        ),
        formations={
            node: Formation(node, "owner", node, 1)
            for node in ("origin", "junction", "destination")
        },
    )


@pytest.mark.parametrize(("nodes", "delivery_tick"), [(ROUTE, 3), ((*ROUTE, "terminal"), 6)])
def test_exact_arrival_without_intermediate_stock(nodes, delivery_tick):
    sim = Simulation(world())
    control = Simulation(world())
    observation = sim.observe_supply_route(nodes)
    assert observation.tick == 0
    assert observation.available_stock == 9
    assert [hop.travel_days for hop in observation.hops] == [1, 2, 3][:len(nodes) - 1]
    sim.submit_multi_hop_supply(MultiHopSupplyProposal(observation.tick, nodes, 2))
    assert sim.state.used_capacity == {("origin", "junction"): 2}
    for _ in range(delivery_tick - 1):
        sim.advance()
        control.advance()
        assert sim.state.stocks == {"origin": 7, "other": 3}
        assert sim.state.total_supply() == 12
        assert sim.policy_observation("owner") == control.policy_observation("owner")
    sim.advance()
    assert sim.state.stocks[nodes[-1]] == 2
    assert sim.state.events[-1].kind == "multi_hop_delivered"
    assert sim.state.events[-1].tick == delivery_tick
    assert sim.state.total_supply() == 12


def test_downstream_wait_daily_demand_and_replay():
    sim = Simulation(world(), daily_demand=[rate(node) for node in ROUTE])
    initial = sim.checkpoint()
    sim.submit_multi_hop_supply(MultiHopSupplyProposal(0, ROUTE, 3))
    sim.submit_multi_hop_supply(MultiHopSupplyProposal(0, ("other", *ROUTE[1:]), 3))

    # Reverse the active collection to check that dispatch sequence governs entry.
    before_advance = sim.checkpoint()
    before_advance["state"]["multi_hop_supply"]["shipments"].reverse()
    reversed_run = Simulation.from_checkpoint(before_advance)
    for run in (sim, reversed_run):
        run.advance()
        shipments = run.state.routed_shipments
        assert [item.arrival_tick for item in shipments] == [3, None]
        assert [item.dispatch_sequence for item in shipments] == [0, 1]
        assert run.state.used_capacity == {("junction", "destination"): 3}
        assert "junction" not in run.state.stocks
        assert any(event.kind == "multi_hop_waited" for event in run.state.events)
        before = run.checkpoint()
        with pytest.raises(ValidationError, match="insufficient stock"):
            run.move_supply("junction", "destination", 1)
        assert run.checkpoint() == before
    assert sim.checkpoint() == reversed_run.checkpoint()

    midpoint = json.loads(json.dumps(sim.checkpoint()))
    resumed = Simulation.from_checkpoint(midpoint)
    for run, start in ((sim, initial), (resumed, midpoint)):
        for _ in range(3):
            run.advance()
            consumed = sum(event.outputs["consumed"] for event in run.state.events
                           if event.kind == "daily_supply_demand_resolved")
            assert run.state.total_supply() + consumed == 12
        deliveries = [event for event in run.state.events if event.kind == "multi_hop_delivered"]
        assert [(event.tick, event.inputs["dispatch_sequence"]) for event in deliveries] == [(3, 0), (4, 1)]
        assert run.state.stocks["destination"] == 2
        junction_demand = [event for event in run.state.events
                           if event.inputs.get("formation_id") == "junction"]
        assert len(junction_demand) == 4
        assert all(event.outputs["status"] == "shortage" for event in junction_demand)
        output = StringIO()
        digest = run.write_ledger(output, run_id="synthetic", scenario_id="synthetic-routes",
                                  scenario_inputs=[PROVENANCE])
        ledger = json.loads(output.getvalue())
        assert PROVENANCE in ledger["scenario_inputs"]
        replay = Simulation.replay_ledger(start, ledger, expected_ledger_digest=digest)
        assert replay.checkpoint() == run.checkpoint()
    assert resumed.checkpoint() == sim.checkpoint()


def test_shared_stock_and_edge_capacity_with_one_hop_dispatch():
    sim = Simulation(world(), daily_demand=[rate("origin")])
    initial = sim.checkpoint()
    sim.advance()
    sim.move_supply("origin", "junction", 4)
    start = sim.checkpoint()
    with pytest.raises(ValidationError, match="capacity exceeded"):
        sim.submit_multi_hop_supply(MultiHopSupplyProposal(1, ROUTE, 2))
    assert sim.checkpoint() == start
    sim.advance()
    sim.submit_multi_hop_supply(MultiHopSupplyProposal(2, ROUTE, 1))
    start = sim.checkpoint()
    with pytest.raises(ValidationError, match="insufficient stock"):
        sim.move_supply("origin", "junction", 1)
    assert sim.checkpoint() == start
    sim.advance()
    # Downstream entry at the boundary shares that day's counter with one-hop dispatch.
    start = sim.checkpoint()
    with pytest.raises(ValidationError, match="capacity exceeded"):
        sim.move_supply("junction", "destination", 4)
    assert sim.checkpoint() == start
    sim.move_supply("junction", "destination", 3)
    assert sim.state.used_capacity[("junction", "destination")] == 4
    output = StringIO()
    sim.write_ledger(output, run_id="synthetic", scenario_id="synthetic-mixed-dispatch",
                     scenario_inputs=[PROVENANCE])
    assert Simulation.replay_ledger(initial, json.loads(output.getvalue())).digest() == sim.digest()


@pytest.mark.parametrize(("tick", "nodes", "amount"), [
    (0, ROUTE, 0), (0, ROUTE, -1), (0, ROUTE, 1.0), (0, ROUTE, True),
    (0, ("origin", "junction", "origin"), 1),
    (0, ROUTE[:2], 1), (0, ROUTE[::-1], 1),
    (0, ("origin", "junction", "unknown"), 1),
    (0, ROUTE, 5), (1, ROUTE, 1),
])
def test_invalid_dispatch_is_atomic(tick, nodes, amount):
    sim = Simulation(world())
    start = sim.checkpoint()
    with pytest.raises(ValidationError):
        sim.submit_multi_hop_supply(MultiHopSupplyProposal(tick, nodes, amount))
    assert sim.checkpoint() == start


def test_failed_advance_rolls_back_route_progression(monkeypatch):
    sim = Simulation(world())
    sim.submit_multi_hop_supply(MultiHopSupplyProposal(0, ROUTE, 3))
    start = sim.checkpoint()
    verify = State.verify

    def verify_with_extra_loss(state):
        state.stocks["origin"] -= 1
        verify(state)

    monkeypatch.setattr(State, "verify", verify_with_extra_loss)
    with pytest.raises(InvariantError, match="supply not conserved"):
        sim.advance()
    assert sim.checkpoint() == start


def test_restore_rejects_unknown_route_state_version():
    sim = Simulation(world())
    sim.submit_multi_hop_supply(MultiHopSupplyProposal(0, ROUTE, 1))
    checkpoint = sim.checkpoint()
    checkpoint["state"]["multi_hop_supply"]["version"] = 2
    with pytest.raises(ValidationError, match="unsupported multi-hop supply version"):
        Simulation.from_checkpoint(checkpoint)
