from dataclasses import replace
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

import pytest

from cws1937 import (
    Action, Edge, Formation, MultiHopSupplyProposal, Simulation, State,
    SupplyProductionProposal, ValidationError,
)
from cws1937.scheduler import Cadence, CounterTransition, Submodel, SubmodelSchedule


LEGACY_FIXTURES = Path(__file__).with_name("fixtures") / "legacy-ledger-v3"


@pytest.mark.parametrize(("anchor", "tick", "digest"), [
    ("initial", 0, "ff1491c430f1bacc75407c9cddf5dd1985eb8fe824bbeeab03dd278811e087e1"),
    ("midpoint", 1, "2aa9c00ab5d5f4ae668b57bc2ac5381b7f143dd3dfcdb07b8654298cdf937d64"),
])
def test_replay_pre_pr_ledger_v3(anchor, tick, digest):
    start = json.loads((LEGACY_FIXTURES / f"{anchor}-checkpoint.json").read_text())
    ledger = json.loads((LEGACY_FIXTURES / f"{anchor}-ledger.json").read_text())
    assert start["state"]["tick"] == tick
    assert ledger["schema_version"] == 3
    assert [record["input_id"] for record in ledger["scenario_inputs"]] == [
        "synthetic-z-extra", "synthetic-a-extra", "synthetic-demand-alpha",
        "synthetic-production-origin",
    ]
    replay = Simulation.replay_ledger(start, ledger, expected_ledger_digest=digest)
    assert replay.checkpoint() == ledger["checkpoint"]
    assert any(event.kind == "supply_produced" for event in replay.state.events)


@pytest.mark.parametrize(("change", "message"), [
    ("reorder", "trusted digest"),
    ("missing_rate", "does not match final checkpoint"),
    ("disruption_conflict", "provenance conflicts"),
    ("duplicate", "duplicate scenario input provenance"),
    ("malformed", "requires non-empty strings"),
    ("event", "does not match final checkpoint"),
])
def test_replay_rejects_modified_pre_pr_ledger_v3(change, message):
    start = json.loads((LEGACY_FIXTURES / "initial-checkpoint.json").read_text())
    ledger = json.loads((LEGACY_FIXTURES / "initial-ledger.json").read_text())
    original_digest = ledger["ledger_digest"]
    inputs = ledger["scenario_inputs"]
    if change == "reorder":
        inputs.reverse()
    elif change == "missing_rate":
        inputs.pop()
    elif change == "disruption_conflict":
        provenance = start["edge_disruptions"]["records"][0]["provenance"]
        inputs.append(provenance | {"source_id": "different-source"})
    elif change == "duplicate":
        inputs.append(inputs[0])
    elif change == "malformed":
        inputs[0]["source_id"] = ""
    else:
        ledger["events"][-1]["source_or_rule_id"] = "different-rule"

    with pytest.raises(ValidationError, match="ledger checksum mismatch"):
        Simulation.replay_ledger(start, ledger)
    del ledger["ledger_digest"]
    ledger["ledger_digest"] = sha256(
        json.dumps(ledger, sort_keys=True, separators=(",", ":")).encode("ascii"),
    ).hexdigest()
    trusted_digest = original_digest if change == "reorder" else None
    with pytest.raises(ValidationError, match=message):
        Simulation.replay_ledger(start, ledger, expected_ledger_digest=trusted_digest)


def assumed_input(name):
    return {
        "input_id": f"synthetic-{name}",
        "version": "1",
        "source_id": "tests/test_cross_domain_tick.py",
        "provenance_class": "assumed",
        "confidence": None,
        "method": "Hand-authored synthetic values for software verification.",
    }


def daily_rate(kind, entity):
    return {
        **assumed_input(f"{kind}-{entity}"),
        "entity_id": entity,
        "unit": "abstract-supply-units/day",
        "valid_from": "2000-01-01",
        "valid_to": "2000-01-31",
        "basis": "scenario-override",
        "value": 2 if kind == "production" else 1,
    }


def test_five_tick_supply_and_movement_replay():
    # Assume synthetic topology, latencies, capacities, force sizes, zero opening
    # supply, and a closure on tick 2. The dates above are fixture metadata.
    production = daily_rate("production", "origin")
    closure = assumed_input("relay-front-closure")
    sim = Simulation(
        State(
            edges=(Edge("origin", "relay", 1, 2), Edge("relay", "front", 1, 2)),
            formations={
                "bravo": Formation("bravo", "owner", "relay", 1),
                "alpha": Formation("alpha", "owner", "front", 1),
            },
        ),
        daily_supply_production=[production],
        daily_demand=[daily_rate("demand", name) for name in ("bravo", "alpha")],
        edge_disruptions=[{
            "source": "relay", "target": "front", "capacity": 0,
            "start_tick": 2, "end_tick": 3, "provenance": closure,
        }],
        schedule=SubmodelSchedule({Submodel.INDUSTRY: Cadence(1, 1)}),
        transitions={Submodel.INDUSTRY: CounterTransition("synthetic", 1)},
        counters={"synthetic": 0},
    )
    start = sim.checkpoint()
    credit = SupplyProductionProposal(
        "synthetic-explicit-credit", 0, 1, "industry", "origin", 2,
        production["input_id"], production["version"], production["source_id"],
    )
    demand = "daily_supply_demand_resolved"
    produced = "supply_produced"
    counter = "submodel_committed"

    def check_tick(run, tick, kinds, outcomes, physical_supply):
        state = run.state
        assert state.tick == tick
        events = [event for event in state.events if event.tick == tick]
        assert [event.kind for event in events] == kinds
        assert [(event.inputs["formation_id"], event.outputs["status"])
                for event in events if event.kind == demand] == outcomes
        assert state.total_supply() == physical_supply
        assert state.total_supply() + sum(
            event.outputs["consumed"] for event in state.events if event.kind == demand
        ) == sum(
            event.outputs["produced"] for event in state.events if event.kind == produced
        )
        assert sum(unit.troops for unit in state.formations.values()) == 2

    both_short = [("alpha", "shortage"), ("bravo", "shortage")]
    tail = [produced, demand, demand, counter]
    sim.advance_with_supply_production(Submodel.INDUSTRY, (credit,))
    check_tick(sim, 1, tail, both_short, 2)
    assert sim.state.stocks == {"origin": 2}
    sim.submit_multi_hop_supply(MultiHopSupplyProposal(1, ("origin", "relay", "front"), 2))
    assert sim.state.total_supply() == 2
    assert sim.state.stocks == {"origin": 0}

    sim.advance()
    check_tick(sim, 2, ["multi_hop_arrived", "multi_hop_waited", *tail], both_short, 4)
    assert sim.state.routed_shipments[0].arrival_tick is None
    assert sim.state.stocks == {"origin": 2}
    sim.submit(Action("owner", "bravo", "front"))
    midpoint = sim.checkpoint()
    resumed = Simulation.from_checkpoint(midpoint)

    for run, initial in ((sim, start), (resumed, midpoint)):
        # Production validation runs after the staged shipment and movement
        # order have been tentatively processed. Rejection rolls both back.
        duplicate = replace(credit, observed_tick=2, tick=3)
        with pytest.raises(ValidationError, match="duplicate production proposal ID"):
            run.advance_with_supply_production(Submodel.INDUSTRY, (duplicate,))
        assert run.checkpoint() == midpoint

        retry = replace(duplicate, proposal_id="synthetic-retry-credit")
        run.advance_with_supply_production(Submodel.INDUSTRY, (retry,))
        check_tick(run, 3, ["multi_hop_entered", "movement_started", produced, demand, counter],
                   [("alpha", "shortage")], 6)
        assert run.state.routed_shipments[0].arrival_tick == 4
        assert run.state.formations["bravo"].location == "relay"

        run.advance()
        check_tick(run, 4, ["multi_hop_delivered", "movement_arrived", *tail],
                   [("alpha", "consumed"), ("bravo", "consumed")], 6)
        assert run.state.formations["bravo"].location == "front"
        assert not run.state.routed_shipments
        assert run.state.stocks == {"origin": 6, "front": 0}

        run.advance()
        check_tick(run, 5, tail, both_short, 8)

        output = StringIO()
        digest = run.write_ledger(output, run_id="synthetic-ticks", scenario_id="synthetic-chain",
                                  scenario_inputs=[assumed_input("world")])
        ledger = json.loads(output.getvalue())
        assert ledger["scenario_inputs"] == [
            daily_rate("demand", "alpha"), daily_rate("demand", "bravo"),
            production, closure, assumed_input("world"),
        ]
        assert [event["sequence"] for event in ledger["events"]] == list(range(len(run.state.events)))
        ticks = [event["tick"] for event in ledger["events"]]
        assert ticks == sorted(ticks)
        replay = Simulation.replay_ledger(initial, ledger, expected_ledger_digest=digest)
        assert replay.checkpoint() == run.checkpoint()

    assert resumed.checkpoint() == sim.checkpoint()


@pytest.fixture
def provenance_config():
    state = State(
        edges=(Edge("origin", "front", 1, 2),),
        formations={"alpha": Formation("alpha", "owner", "front", 1)},
    )
    demand = daily_rate("demand", "alpha")
    production = daily_rate("production", "origin")
    closure = {
        "source": "origin", "target": "front", "capacity": 0,
        "provenance": assumed_input("closure"),
    }
    return state, demand, production, closure


@pytest.mark.parametrize("pair", [("demand", "production"), ("demand", "closure"),
                                  ("production", "closure")])
def test_configured_identity_conflicts_on_construction_and_restore(provenance_config, pair):
    state, demand, production, closure = provenance_config
    records = {"demand": demand, "production": production, "closure": closure["provenance"]}
    sim = Simulation(state, daily_demand=[demand], daily_supply_production=[production],
                     edge_disruptions=[closure])
    sim.advance()
    checkpoint = sim.checkpoint()
    left, right = pair
    records[right]["input_id"] = records[left]["input_id"]
    with pytest.raises(ValidationError, match="provenance conflicts"):
        Simulation(state, daily_demand=[demand], daily_supply_production=[production],
                   edge_disruptions=[closure])

    checkpoint["daily_demand"]["rates"] = [demand]
    checkpoint["daily_supply_production"]["rates"] = [production]
    checkpoint["edge_disruptions"]["records"] = [closure]
    with pytest.raises(ValidationError, match="provenance conflicts"):
        Simulation.from_checkpoint(checkpoint)


def test_provenance_merge_is_canonical(provenance_config):
    state, demand, production, closure = provenance_config
    another_window = closure | {"provenance": demand, "start_tick": 2}
    windows = [closure, another_window]
    caller_records = [assumed_input("world"), closure["provenance"], demand, production]
    exports = []
    for schedule, inputs in ((windows, caller_records), (windows[::-1], caller_records[::-1])):
        sim = Simulation(state, daily_demand=[demand], daily_supply_production=[production],
                         edge_disruptions=schedule)
        sim.advance()
        output = StringIO()
        digest = sim.write_ledger(output, run_id="synthetic", scenario_id="synthetic",
                                  scenario_inputs=[*inputs, demand])
        exports.append((output.getvalue(), digest))

        for record in caller_records:
            with pytest.raises(ValidationError, match="provenance conflicts"):
                sim.write_ledger(StringIO(), run_id="synthetic", scenario_id="synthetic",
                                 scenario_inputs=[*inputs, record | {"source_id": "different"}])

    assert exports[0] == exports[1]
    ledger = json.loads(exports[0][0])
    assert ledger["scenario_inputs"] == [closure["provenance"], demand, production,
                                         assumed_input("world")]


@pytest.mark.parametrize("tamper", ["missing", "source", "malformed"])
def test_replay_rejects_rechecksummed_disruption_provenance(provenance_config, tamper):
    state, demand, production, closure = provenance_config
    sim = Simulation(state, daily_demand=[demand], daily_supply_production=[production],
                     edge_disruptions=[closure])
    initial = sim.checkpoint()
    output = StringIO()
    sim.write_ledger(output, run_id="synthetic", scenario_id="synthetic")
    ledger = json.loads(output.getvalue())
    inputs = ledger["scenario_inputs"]
    assert inputs[0] == closure["provenance"]
    if tamper == "missing":
        inputs.pop(0)
    elif tamper == "source":
        inputs[0]["source_id"] = "different"
    else:
        inputs[0]["method"] = None
    del ledger["ledger_digest"]
    ledger["ledger_digest"] = sha256(
        json.dumps(ledger, sort_keys=True, separators=(",", ":")).encode("ascii"),
    ).hexdigest()
    with pytest.raises(ValidationError, match="invalid replay"):
        Simulation.replay_ledger(initial, ledger)
