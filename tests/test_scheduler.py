"""Synthetic software verification with arbitrary, uncalibrated ticks."""

import io
import json

import pytest

from cws1937 import Edge, Simulation, State, ValidationError
from cws1937.scheduler import (
    Cadence, CounterTransition, MessageKind, MessageRequest, Submodel, SubmodelSchedule,
)


def test_due_ticks_and_coincident_order():
    expected_ticks = {
        Submodel.LOGISTICS: (2, 4, 6, 8, 10, 12),
        Submodel.POLITICAL: (3, 6, 9, 12),
        Submodel.INDUSTRY: (2, 7, 12),
        Submodel.ECONOMY: (4, 12),
        Submodel.POPULATION: (5, 12),
        Submodel.DIPLOMACY: (1, 12),
    }
    inputs = {
        module: Cadence(ticks[1] - ticks[0], ticks[0])
        for module, ticks in reversed(tuple(expected_ticks.items()))
    }
    schedule = SubmodelSchedule(inputs)
    resumed_schedule = SubmodelSchedule(inputs)
    inputs.clear()

    uninterrupted = [schedule.due(tick) for tick in range(13)]
    assert uninterrupted == [
        tuple(module for module, ticks in expected_ticks.items() if tick in ticks)
        for tick in range(13)
    ]
    assert [resumed_schedule.due(tick) for tick in range(7, 13)] == uninterrupted[7:]


def test_changing_one_cadence_only_changes_that_modules_due_ticks():
    logistics = Submodel.LOGISTICS
    industry = Submodel.INDUSTRY
    original = SubmodelSchedule({logistics: Cadence(2, 1), industry: Cadence(3, 2)})
    changed = SubmodelSchedule({logistics: Cadence(1, 1), industry: Cadence(3, 2)})

    assert original.due(2) == (industry,)
    assert changed.due(2) == (logistics, industry)
    for tick in range(100):
        assert (industry in original.due(tick)) == (industry in changed.due(tick))


@pytest.mark.parametrize("value", [0, -1, True, 1.0, "1"])
def test_invalid_cadence(value):
    with pytest.raises(ValueError, match="interval"):
        Cadence(value, 1)
    with pytest.raises(ValueError, match="first_tick"):
        Cadence(1, value)


@pytest.mark.parametrize("tick", [-1, True, 1.0, "1"])
def test_invalid_tick(tick):
    with pytest.raises(ValueError, match="tick"):
        SubmodelSchedule({}).due(tick)


def test_advance_runs_all_six_due_transitions_on_independent_cadences():
    modules = tuple(Submodel)
    schedule = SubmodelSchedule({module: Cadence(index, 1)
                                 for index, module in enumerate(modules, 1)})
    sim = Simulation(State(), schedule=schedule,
                     transitions={module: CounterTransition(module.value, 1) for module in modules},
                     counters=dict.fromkeys((module.value for module in modules), 0))
    sim.advance()
    assert [event.actor_id for event in sim.state.events] == [module.value for module in modules]
    assert all(event.kind == "submodel_committed" for event in sim.state.events)
    sim.advance()
    assert dict(sim.state.scheduler.counters) == {
        module.value: 2 if module is Submodel.LOGISTICS else 1 for module in modules
    }


def test_conflicting_writes_are_all_rejected_and_independent_writes_commit():
    logistics, political, industry = tuple(Submodel)[:3]
    sim = Simulation(
        State(), schedule=SubmodelSchedule({industry: Cadence(1, 1), political: Cadence(2, 1),
                                            logistics: Cadence(1, 1)}),
        transitions={industry: CounterTransition("independent", 3),
                     political: CounterTransition("shared", 2),
                     logistics: CounterTransition("shared", 1, (
                         MessageRequest(industry, 1, MessageKind.FUTURE_INCREMENT, 99),
                     ))},
        counters={"shared": 0, "independent": 0},
    )
    sim.advance()
    assert dict(sim.state.scheduler.counters) == {"shared": 0, "independent": 3}
    rejected, other_rejected, committed = sim.state.events
    assert [event.actor_id for event in sim.state.events] == ["logistics", "political", "industry"]
    for event in (rejected, other_rejected):
        assert event.kind == "submodel_rejected"
        assert event.inputs["previous_value"] == 0
        assert event.outputs["reason"] == "conflicting_write"
    assert committed.kind == "submodel_committed"
    assert sim.state.scheduler.pending == ()
    sim.advance()
    assert dict(sim.state.scheduler.counters) == {"shared": 1, "independent": 6}


def message_simulation():
    logistics, political, industry = tuple(Submodel)[:3]
    return Simulation(
        State(), schedule=SubmodelSchedule({logistics: Cadence(2, 1), political: Cadence(4, 1),
                                            industry: Cadence(1, 1)}),
        transitions={
            logistics: CounterTransition("sender", 2, (
                MessageRequest(political, 3, MessageKind.OBSERVATION),
                MessageRequest(political, 1, MessageKind.FUTURE_INCREMENT, 7),
                MessageRequest(political, 1, MessageKind.FUTURE_INCREMENT, 2),
            )),
            political: CounterTransition("recipient", 1, observation_source=logistics),
            industry: CounterTransition("unaddressed", 1, observation_source=logistics),
        },
        counters={"sender": 3, "recipient": 0, "unaddressed": 0},
    )


def test_delayed_messages_are_recipient_only_and_wait_for_due_tick():
    sim = message_simulation()
    for _ in range(4):
        sim.advance()
    assert dict(sim.state.scheduler.counters) == {"sender": 7, "recipient": 1, "unaddressed": 4}
    assert [message.effective_tick for message in sim.state.scheduler.pending] == [4, 2, 2, 6, 4, 4]
    assert all(event.kind != "message_delivered" for event in sim.state.events)

    sim.advance()
    delivered = [event for event in sim.state.events if event.kind == "message_delivered"]
    assert [event.inputs["sequence"] for event in delivered] == [1, 2, 0, 4, 5]
    assert {(event.tick, event.actor_id) for event in delivered} == {(5, "political")}
    assert dict(sim.state.scheduler.counters) == {"sender": 9, "recipient": 23, "unaddressed": 5}
    assert [message.sequence for message in sim.state.scheduler.pending] == [3, 6, 7, 8]


def test_checkpoint_resume_and_ledger_replay_with_messages_in_flight():
    uninterrupted = message_simulation()
    initial = uninterrupted.checkpoint()
    for _ in range(4):
        uninterrupted.advance()
    midpoint = json.loads(json.dumps(uninterrupted.checkpoint()))
    assert len(midpoint["state"]["scheduler"]["pending"]) == 6
    resumed = Simulation.from_checkpoint(midpoint)
    for _ in range(6):
        uninterrupted.advance()
        resumed.advance()

    assert resumed.checkpoint() == uninterrupted.checkpoint()
    assert resumed.digest() == uninterrupted.digest()
    for simulation, starting_checkpoint in ((resumed, midpoint), (uninterrupted, initial)):
        output = io.StringIO()
        digest = simulation.write_ledger(output, run_id="synthetic", scenario_id="synthetic")
        ledger = json.loads(output.getvalue())
        replay = Simulation.replay_ledger(starting_checkpoint, ledger, expected_ledger_digest=digest)
        assert replay.checkpoint() == uninterrupted.checkpoint()


@pytest.mark.parametrize("bad_module", ["logistics", "unknown"])
def test_checkpoint_rejects_duplicate_and_unknown_modules(bad_module):
    checkpoint = json.loads(json.dumps(message_simulation().checkpoint()))
    cadences = checkpoint["state"]["scheduler"]["cadences"]
    cadences.append([bad_module, dict(cadences[0][1])])
    with pytest.raises(ValidationError, match="invalid checkpoint"):
        Simulation.from_checkpoint(checkpoint)


def test_failed_transition_rolls_back_deliveries_events_and_entire_tick():
    logistics, political = tuple(Submodel)[:2]
    sim = Simulation(
        State(stocks={"source": 1}, edges=(Edge("source", "sink", 2, 1),)),
        schedule=SubmodelSchedule({logistics: Cadence(1, 1), political: Cadence(1, 2)}),
        transitions={
            logistics: CounterTransition("sender", 1, (
                MessageRequest(political, 1, MessageKind.FUTURE_INCREMENT, -2),
            )),
            political: CounterTransition("recipient", 1),
        },
        counters={"sender": 0, "recipient": 0},
    )
    sim.move_supply("source", "sink", 1)
    sim.advance()
    checkpoint = sim.checkpoint()
    assert len(sim.state.scheduler.pending) == 1
    assert len(sim.state.in_transit) == 1

    for _ in range(2):
        with pytest.raises(ValidationError, match="political proposed a negative counter"):
            sim.advance()
        assert sim.checkpoint() == checkpoint
