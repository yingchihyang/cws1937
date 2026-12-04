from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json

import pytest

from cws1937 import Edge, Formation, MultiHopSupplyProposal, Simulation, State, ValidationError
from cws1937.scheduler import Cadence, CounterTransition, Submodel, SubmodelSchedule


def rate(entity="depot", amount=4, *, role="production"):
    return {
        "input_id": f"synthetic-{role}-{entity}",
        "version": "1",
        "source_id": "tests/test_supply_production.py",
        "provenance_class": "assumed",
        "confidence": None,
        "method": "Hand-authored synthetic values for software verification.",
        "entity_id": entity,
        "unit": "abstract-supply-units/day",
        "valid_from": "2000-01-01",
        "valid_to": "2000-01-31",
        "basis": "scenario-override",
        "value": amount,
    }


def world():
    # Synthetic locations, troop counts, stock, transit days, and capacity.
    return State(
        stocks={"origin": 2},
        formations={
            name: Formation(name, "owner", "depot", 1) for name in ("zulu", "alpha")
        },
        edges=(Edge("origin", "depot", 1, 2), Edge("depot", "end", 1, 2)),
    )


def test_arrival_production_demand_and_dispatch_share_stock_in_order():
    sim = Simulation(
        world(), daily_supply_production=[rate()],
        daily_demand=[rate("zulu", 4, role="demand"), rate("alpha", 3, role="demand")],
    )
    initial_supply = sim.state.total_supply()
    sim.move_supply("origin", "depot", 2)
    sim.advance()
    arrival, credit, alpha, zulu = sim.state.events[-4:]
    assert [event.kind for event in (arrival, credit, alpha, zulu)] == [
        "supply_arrived", "supply_produced",
        "daily_supply_demand_resolved", "daily_supply_demand_resolved",
    ]
    assert credit.tick == credit.inputs["tick"] == 1
    assert credit.actor_id == "industry"
    assert credit.source_or_rule_id == "industry.supply_production.v1"
    assert credit.inputs["location"] == "depot"
    assert credit.inputs["input_id"] == rate()["input_id"]
    assert credit.inputs["source_id"] == rate()["source_id"]
    assert credit.outputs["produced"] == 4
    assert alpha.inputs["formation_id"] == "alpha"
    assert alpha.outputs["available_stock"] == 6
    assert zulu.outputs["status"] == "shortage"
    sim.move_supply("depot", "end", 2)
    assert sim.state.stocks["depot"] == 1
    assert sim.state.total_supply() + alpha.outputs["consumed"] == initial_supply + 4


@pytest.mark.parametrize("rates", [
    [rate("unknown")], [rate(amount=-1)], [rate(amount=True)], [rate(amount=1.5)],
    [rate(), rate()], [rate(), rate() | {"input_id": "second-rate"}],
    [rate() | {"unit": "kg/day"}], [rate() | {"source_id": ""}],
    [rate() | {"provenance_class": "primary"}],
])
def test_invalid_production_config_is_rejected(rates):
    with pytest.raises(ValidationError):
        Simulation(world(), daily_supply_production=rates)


def test_zero_production_and_canonical_order_are_private():
    rates = [rate("end", 0), rate("depot")]
    first = Simulation(world(), daily_supply_production=rates)
    second = Simulation(world(), daily_supply_production=rates[::-1])
    control = Simulation(world())
    for sim in (first, second, control):
        sim.advance()
    assert first.digest() == second.digest()
    assert first.policy_observation("owner") == control.policy_observation("owner")
    assert [(event.inputs["location"], event.outputs["produced"])
            for event in first.state.events] == [("depot", 4), ("end", 0)]
    assert "end" not in first.state.stocks
    assert "daily_supply_production" not in control.checkpoint()


def test_scheduler_failure_rolls_back_production_arrival_and_demand():
    sim = Simulation(
        world(), daily_supply_production=[rate()], daily_demand=[rate("alpha", role="demand")],
        schedule=SubmodelSchedule({Submodel.INDUSTRY: Cadence(1, 1)}),
        transitions={Submodel.INDUSTRY: CounterTransition("synthetic", -1)},
        counters={"synthetic": 0},
    )
    sim.move_supply("origin", "depot", 1)
    start = sim.checkpoint()
    for _ in range(2):
        with pytest.raises(ValidationError, match="industry proposed a negative counter"):
            sim.advance()
        assert sim.checkpoint() == start


def ledger_for(sim, **kwargs):
    output = StringIO()
    digest = sim.write_ledger(output, run_id="synthetic", scenario_id="production", **kwargs)
    return json.loads(output.getvalue()), digest


def test_replay_regenerates_credits_from_start_and_midpoint():
    sim = Simulation(world(), daily_supply_production=[rate()])
    start = sim.checkpoint()
    sim.advance()
    midpoint = sim.checkpoint()
    resumed = Simulation.from_checkpoint(midpoint)
    for run, initial in ((sim, start), (resumed, midpoint)):
        run.move_supply("depot", "end", 2)
        run.advance()
        ledger, digest = ledger_for(run)
        assert ledger["scenario_inputs"] == [rate()]
        replay = Simulation.replay_ledger(initial, ledger, expected_ledger_digest=digest)
        assert replay.checkpoint() == run.checkpoint()
        assert [event.tick for event in replay.state.events if event.kind == "supply_produced"] == [1, 2]
    assert resumed.checkpoint() == sim.checkpoint()
    with pytest.raises(ValidationError, match="provenance conflicts"):
        ledger_for(sim, scenario_inputs=[rate(amount=8)])


def test_produced_stock_can_route_through_a_disrupted_edge_after_retry():
    sim = Simulation(
        world(), daily_supply_production=[rate("origin", 2)],
        edge_disruptions=[{
            "source": "depot", "target": "end", "capacity": 0, "start_tick": 2, "end_tick": 3,
            "provenance": {
                "input_id": "synthetic-closure", "version": "1",
                "source_id": "tests/test_supply_production.py", "provenance_class": "assumed",
                "confidence": None, "method": "Hand-authored synthetic disruption window.",
            },
        }],
    )
    start = sim.checkpoint()
    sim.advance()
    sim.submit_multi_hop_supply(MultiHopSupplyProposal(1, ("origin", "depot", "end"), 2))
    sim.advance()
    assert sim.state.routed_shipments[0].arrival_tick is None
    assert "depot" not in sim.state.stocks
    for _ in range(2):
        sim.advance()
    assert sim.state.stocks["end"] == 2
    assert sim.state.total_supply() == 10
    ledger, digest = ledger_for(sim)
    replay = Simulation.replay_ledger(start, ledger, expected_ledger_digest=digest)
    assert replay.checkpoint() == sim.checkpoint()


def test_replay_rejects_duplicate_credit_in_self_consistent_ledger():
    sim = Simulation(world(), daily_supply_production=[rate()])
    start = sim.checkpoint()
    sim.advance()
    ledger, _ = ledger_for(sim)

    def digest(record):
        return sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    final = ledger["checkpoint"]
    final["state"]["events"].append(deepcopy(final["state"]["events"][-1]))
    final["state"]["stocks"]["depot"] += 4
    ledger["events"].append(ledger["events"][-1] | {"sequence": 1})
    ledger["simulation_digest"] = digest(final)
    del ledger["ledger_digest"]
    ledger["ledger_digest"] = digest(ledger)
    with pytest.raises(ValidationError, match="replayed state or events do not match ledger"):
        Simulation.replay_ledger(start, ledger)
