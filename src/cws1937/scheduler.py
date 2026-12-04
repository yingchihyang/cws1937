"""Periodic submodel schedules, transition rules, and delayed message contracts."""

from dataclasses import asdict, dataclass, replace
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


class MessageKind(str, Enum):
    OBSERVATION = "observation"
    FUTURE_INCREMENT = "future_increment"


def _integer(value: object, name: str, minimum: int | None = None) -> None:
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError(f"invalid {name}")


@dataclass(frozen=True)
class MessageRequest:
    """An observation samples the sender's counter before commit."""

    recipient: Submodel
    delay: int
    kind: MessageKind
    increment: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.recipient, Submodel) or not isinstance(self.kind, MessageKind):
            raise ValueError("invalid message recipient or kind")
        _integer(self.delay, "message delay", 1)
        if self.kind is MessageKind.FUTURE_INCREMENT:
            _integer(self.increment, "future increment")
        elif self.increment is not None:
            raise ValueError("observation requests sample the sender's counter")


@dataclass(frozen=True)
class CounterTransition:
    """A deterministic rule for an abstract, scenario-configured counter."""

    counter: str
    increment: int
    outbox: tuple[MessageRequest, ...] = ()
    observation_source: Submodel | None = None

    def __post_init__(self) -> None:
        if type(self.counter) is not str or not self.counter.strip():
            raise ValueError("invalid counter name")
        _integer(self.increment, "counter increment")
        if type(self.outbox) is not tuple or any(
                not isinstance(message, MessageRequest) for message in self.outbox):
            raise ValueError("invalid transition outbox")
        if self.observation_source is not None and not isinstance(self.observation_source, Submodel):
            raise ValueError("invalid observation source")


@dataclass(frozen=True)
class DelayedMessage:
    sender: Submodel
    recipient: Submodel
    dispatch_tick: int
    effective_tick: int
    sequence: int
    kind: MessageKind
    value: int

    def __post_init__(self) -> None:
        if (not isinstance(self.sender, Submodel) or not isinstance(self.recipient, Submodel)
                or self.sender is self.recipient or not isinstance(self.kind, MessageKind)):
            raise ValueError("invalid cross-module message")
        _integer(self.dispatch_tick, "dispatch tick", 1)
        _integer(self.effective_tick, "effective tick", self.dispatch_tick + 1)
        _integer(self.sequence, "message sequence", 0)
        _integer(self.value, "message value")
        if self.kind is MessageKind.OBSERVATION and self.value < 0:
            raise ValueError("invalid observed counter value")


@dataclass(frozen=True)
class SchedulerState:
    """Immutable scheduler configuration and runtime data at a tick boundary."""

    schedule: SubmodelSchedule
    transitions: tuple[tuple[Submodel, CounterTransition], ...]
    counters: tuple[tuple[str, int], ...]
    pending: tuple[DelayedMessage, ...] = ()
    next_sequence: int = 0

    @classmethod
    def configure(cls, schedule: SubmodelSchedule, transitions: Mapping[Submodel, CounterTransition],
                  counters: Mapping[str, int]) -> "SchedulerState":
        if any(not isinstance(module, Submodel) for module in transitions):
            raise ValueError("invalid transition module")
        if any(type(name) is not str or not name.strip() for name in counters):
            raise ValueError("invalid counter name")
        return cls(schedule, tuple((module, transitions[module]) for module in Submodel
                                   if module in transitions), tuple(sorted(counters.items())))

    def verify(self, tick: int) -> None:
        enabled = tuple(module for module, _ in self.schedule.cadences)
        if tuple(module for module, _ in self.transitions) != enabled:
            raise ValueError("each enabled module requires exactly one transition")
        counters = dict(self.counters)
        if tuple(sorted(counters.items())) != self.counters:
            raise ValueError("noncanonical counters")
        for value in counters.values():
            _integer(value, "counter value", 0)
        for module, rule in self.transitions:
            if not isinstance(rule, CounterTransition) or rule.counter not in counters:
                raise ValueError("transition requires a configured counter")
            if rule.observation_source is not None and (
                    rule.observation_source not in enabled or rule.observation_source is module):
                raise ValueError("observation source must be another enabled module")
            if any(request.recipient not in enabled or request.recipient is module
                   for request in rule.outbox):
                raise ValueError("message recipient must be another enabled module")
        _integer(self.next_sequence, "next message sequence", 0)
        cadences = dict(self.schedule.cadences)
        previous = -1
        for message in self.pending:
            if (message.sender not in enabled or message.recipient not in enabled
                    or message.dispatch_tick > tick
                    or not previous < message.sequence < self.next_sequence):
                raise ValueError("invalid pending message schedule")
            sender = cadences[message.sender]
            recipient = cadences[message.recipient]
            first_eligible = max(message.effective_tick, recipient.first_tick)
            delivery_tick = first_eligible + (recipient.first_tick - first_eligible) % recipient.interval
            if (message.dispatch_tick < sender.first_tick
                    or (message.dispatch_tick - sender.first_tick) % sender.interval != 0
                    or delivery_tick <= tick):
                raise ValueError("pending message missed its dispatch or delivery cadence")
            previous = message.sequence

    def record(self) -> dict:
        return {
            "schema_version": 1,
            "cadences": [[module.value, asdict(cadence)] for module, cadence in self.schedule.cadences],
            "transitions": [[module.value, asdict(rule)] for module, rule in self.transitions],
            "counters": dict(self.counters),
            "pending": [asdict(message) for message in self.pending],
            "next_sequence": self.next_sequence,
        }

    @classmethod
    def from_record(cls, record: dict) -> "SchedulerState":
        if type(record["schema_version"]) is not int or record["schema_version"] != 1:
            raise ValueError("unsupported scheduler schema version")
        cadences = [(Submodel(module), Cadence(**cadence)) for module, cadence in record["cadences"]]
        transitions = []
        for module, rule in record["transitions"]:
            source = rule["observation_source"]
            outbox = tuple(MessageRequest(
                **{**request, "recipient": Submodel(request["recipient"]),
                   "kind": MessageKind(request["kind"])}
            ) for request in rule["outbox"])
            transitions.append((Submodel(module), CounterTransition(
                **{**rule, "outbox": outbox, "observation_source": None if source is None else Submodel(source)}
            )))
        if len(dict(cadences)) != len(cadences) or len(dict(transitions)) != len(transitions):
            raise ValueError("duplicate serialized submodel")
        configured = cls.configure(SubmodelSchedule(dict(cadences)), dict(transitions), record["counters"])
        pending = tuple(DelayedMessage(
            **{**message, "sender": Submodel(message["sender"]),
               "recipient": Submodel(message["recipient"]), "kind": MessageKind(message["kind"])}
        ) for message in record["pending"])
        return replace(configured, pending=pending, next_sequence=record["next_sequence"])
