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
    assert sim.state.formations["central"].location == "B"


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


def test_invalid_inputs():
    with pytest.raises(ValidationError):
        Edge("A", "B", 0, 3)
    with pytest.raises(ValidationError):
        Action("nanjing", "central", "B", dispatch_delay=0)
    with pytest.raises(ValidationError):
        example().move_supply("A", "B", -1)
