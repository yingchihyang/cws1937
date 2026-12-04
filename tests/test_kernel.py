from io import StringIO
import json

import pytest

from cws1937 import (
    Action, AuthorityError, Edge, Formation, Simulation, State, ValidationError
)


def example():
    return Simulation(State(
        formations={
            "central": Formation("central", "nanjing", "A", 500),
            "regional": Formation("regional", "regional", "A", 400),
        },
        stocks={"A": 10, "B": 0, "C": 0},
        edges=(Edge("A", "B", 2, 5), Edge("B", "C", 1, 3)),
    ))


def test_reject_unauthorized_order():
    sim = example()
    with pytest.raises(AuthorityError):
        sim.submit(Action("nanjing", "regional", "B"))
    assert sim.state.formations["regional"].location == "A"


def test_delayed_order_and_visibility():
    sim = example()
    assert "regional" not in sim.observe("nanjing")["formations"]
    sim.submit(Action("nanjing", "central", "B", dispatch_delay=2))
    sim.advance()
    assert sim.state.formations["central"].location == "A"
    sim.advance()
    assert sim.state.formations["central"].location == "A"
    assert sim.observe("nanjing")["formations"]["central"]["movement"]["arrival_tick"] == 4
    sim.advance()
    assert sim.state.formations["central"].location == "A"
    sim.advance()
    assert sim.state.formations["central"].location == "B"
    assert sim.observe("nanjing")["formations"]["central"]["movement"] is None


def test_policy_gets_detached_observation_and_queues_delayed_order():
    sim = example()

    def decide(observation):
        assert set(observation) == {"tick", "formations"}
        assert set(observation["formations"]) == {"central"}
        observation["formations"]["central"]["troops"] = 0
        return Action("nanjing", "central", "B", dispatch_delay=2)

    sim.submit_policy_order("nanjing", decide)
    assert sim.state.formations["central"].troops == 500
    assert sim.state.pending_orders[0][0] == 2
    sim.advance()
    assert not sim.state.movements
    sim.advance()
    assert sim.state.movements[0].destination == "B"
    assert sim.state.formations["central"].location == "A"


@pytest.mark.parametrize("order", [
    Action("regional", "regional", "B"),
    Action("nanjing", "regional", "B"),
])
def test_policy_cannot_queue_orders_outside_its_authority(order):
    sim = example()
    before = sim.state.digest()
    with pytest.raises(AuthorityError):
        sim.submit_policy_order("nanjing", lambda observation: order)
    assert sim.state.digest() == before


def test_policy_can_abstain_and_invalid_result_is_rejected():
    sim = example()
    before = sim.state.digest()
    sim.submit_policy_order("nanjing", lambda observation: None)
    with pytest.raises(ValidationError, match="policy must return"):
        sim.submit_policy_order("nanjing", lambda observation: [])
    assert sim.state.digest() == before


def test_supply_latency_capacity_and_conservation():
    sim = example()
    sim.move_supply("A", "B", 5)
    assert sim.state.total_supply() == 10
    with pytest.raises(ValidationError):
        sim.move_supply("A", "B", 1)
    with pytest.raises(ValidationError):
        sim.move_supply("A", "C", 1)
    sim.advance()
    assert sim.state.stocks["B"] == 0
    sim.advance()
    assert sim.state.stocks["B"] == 5
    sim.move_supply("B", "C", 3)
    sim.advance()
    assert sim.state.stocks["C"] == 3
    assert sim.state.total_supply() == 10


def test_identical_input_replays_identically():
    a, b = example(), example()
    for sim in (a, b):
        sim.submit(Action("nanjing", "central", "B"))
        sim.move_supply("A", "B", 4)
        sim.advance()
        sim.advance()
    assert a.state.digest() == b.state.digest()
    assert a.state.events == b.state.events


def test_seeded_streams_replay_independently_of_other_streams():
    first = Simulation(State(), seed=42)
    replay = Simulation(State(), seed=42)
    other_seed = Simulation(State(), seed=43)

    geography_draws = [first.random_stream("geography").random() for _ in range(4)]
    policy_draws = [first.random_stream("policy").random() for _ in range(2)]

    replay_policy = replay.random_stream("policy")
    assert replay_policy.random() == policy_draws[0]
    assert [replay.random_stream("geography").random() for _ in range(4)] == geography_draws
    assert replay_policy.random() == policy_draws[1]
    assert geography_draws[0] != policy_draws[0]
    assert other_seed.random_stream("geography").random() != geography_draws[0]
    assert len(set(geography_draws)) == len(geography_draws)


def test_random_stream_input_validation():
    with pytest.raises(ValidationError, match="seed"):
        Simulation(State(), seed=None)
    with pytest.raises(ValidationError, match="name"):
        example().random_stream("")


def test_ledger_export_preserves_event_order_and_run_metadata():
    exports = []
    for stream_names in (("policy", "logistics"), ("logistics", "policy")):
        sim = Simulation(example().state, seed=42)
        for name in stream_names:
            sim.random_stream(name)
        sim.submit(Action("nanjing", "central", "B"))
        sim.move_supply("A", "B", 4)
        for _ in range(3):
            sim.advance()

        digest = sim.state.digest()
        destination = StringIO()
        sim.write_ledger(destination, run_id="fixture-run", scenario_id="synthetic")
        exports.append(destination.getvalue())
        assert sim.state.digest() == digest

    assert exports[0] == exports[1]
    assert json.loads(exports[0]) == {
        "schema_version": 1,
        "run_id": "fixture-run",
        "scenario_id": "synthetic",
        "seed": 42,
        "rng_streams": ["logistics", "policy"],
        "tick": 3,
        "state_digest": digest,
        "events": [
            {"tick": 0, "kind": "order_queued", "details": ["nanjing", "central", "1"]},
            {"tick": 0, "kind": "delivery", "details": ["dispatched", "A", "B", "4"]},
            {"tick": 1, "kind": "movement_started", "details": ["nanjing", "central", "A", "B", "3"]},
            {"tick": 2, "kind": "delivery", "details": ["arrived", "A", "B", "4"]},
            {"tick": 3, "kind": "movement_arrived", "details": ["central", "A", "B"]},
        ],
    }


@pytest.mark.parametrize("run_id, scenario_id", [("", "synthetic"), ("fixture-run", " ")])
def test_ledger_requires_run_and_scenario_ids(run_id, scenario_id):
    destination = StringIO()
    with pytest.raises(ValidationError):
        example().write_ledger(destination, run_id=run_id, scenario_id=scenario_id)
    assert destination.getvalue() == ""


def test_invalid_inputs():
    with pytest.raises(ValidationError):
        Edge("A", "B", 0, 3)
    with pytest.raises(ValidationError):
        Action("nanjing", "central", "B", dispatch_delay=0)
    with pytest.raises(ValidationError):
        example().move_supply("A", "B", -1)


def test_orders_cannot_teleport_and_in_transit_order_is_rejected():
    sim = example()
    sim.submit(Action("nanjing", "central", "B"))
    sim.advance()
    assert sim.state.formations["central"].location == "A"
    assert len(sim.state.movements) == 1
    with pytest.raises(ValidationError):
        sim.submit(Action("nanjing", "central", "B"))
    sim.advance()
    assert sim.state.formations["central"].location == "A"
    sim.advance()
    assert sim.state.formations["central"].location == "B"
    assert not sim.state.movements
    assert [e.kind for e in sim.state.events if e.kind.startswith("movement_")] == [
        "movement_started", "movement_arrived"
    ]


def test_competing_orders_do_not_move_formation_twice():
    sim = example()
    sim.submit(Action("nanjing", "central", "B"))
    sim.submit(Action("nanjing", "central", "B"))
    sim.advance()
    assert len(sim.state.movements) == 1
    assert any(e.kind == "order_rejected" and e.details[-1] == "already_in_transit"
               for e in sim.state.events)
