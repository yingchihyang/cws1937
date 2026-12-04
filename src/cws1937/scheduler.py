"""Plan periodic submodel updates against absolute simulation ticks."""

from dataclasses import dataclass
from enum import Enum
from typing import Mapping


class Submodel(str, Enum):
    LOGISTICS = "logistics"
    POLITICAL = "political"
    INDUSTRY = "industry"
    ECONOMY = "economy"
    POPULATION = "population"
    DIPLOMACY = "diplomacy"


@dataclass(frozen=True)
class Cadence:
    """Run at first_tick and every interval ticks thereafter."""

    interval: int
    first_tick: int

    def __post_init__(self) -> None:
        for name in ("interval", "first_tick"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True)
class SubmodelSchedule:
    """An immutable set of cadences in provisional planning order."""

    cadences: tuple[tuple[Submodel, Cadence], ...]

    def __init__(self, cadences: Mapping[Submodel, Cadence]) -> None:
        for module, cadence in cadences.items():
            if not isinstance(module, Submodel) or not isinstance(cadence, Cadence):
                raise ValueError("cadences must map Submodel members to Cadence values")
        object.__setattr__(
            self, "cadences",
            tuple((module, cadences[module]) for module in Submodel if module in cadences),
        )

    def due(self, tick: int) -> tuple[Submodel, ...]:
        """Return the configured modules due at the supplied absolute tick."""
        if type(tick) is not int or tick < 0:
            raise ValueError("tick must be a nonnegative integer")
        return tuple(
            module for module, cadence in self.cadences
            if tick >= cadence.first_tick
            and (tick - cadence.first_tick) % cadence.interval == 0
        )
