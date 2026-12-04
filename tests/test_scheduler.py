"""Synthetic software verification with arbitrary, uncalibrated ticks."""

import pytest

from cws1937.scheduler import Cadence, Submodel, SubmodelSchedule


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
