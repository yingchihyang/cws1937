"""Small, deterministic and auditable M1 kernel.

All quantities are *abstract integer units*, not inferred historical figures.
An action is queued for delivery on a later tick; the engine checks the issuing
actor's authority against the recipient formation when it executes the order.

There is deliberately NO combat formula, economic model, or political obedience
probability yet. Independent troop compliance is a research problem, not a random
number chosen for game balance.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from copy import deepcopy
from datetime import date
from math import isfinite
from dataclasses import asdict, dataclass, field, replace
from typing import Literal, TextIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
import os
import operator
import hashlib
import json
from random import Random

from .scheduler import (
    CounterTransition, DelayedMessage, MessageKind, SchedulerState, Submodel, SubmodelSchedule,
)

OrderKind = Literal["move"]
CHECKPOINT_VERSION = 2
LEGACY_LEDGER_VERSION = 3
LEDGER_VERSION = 4
PROVENANCE_VERSION = 1
POLICY_VERSION = 1
DAILY_DEMAND_VERSION = 1
DAILY_DEMAND_RULE = "logistics.daily_demand.v1"
SUPPLY_PRODUCTION_VERSION = 1
SUPPLY_PRODUCTION_RULE = "industry.supply_production.v1"
BUILTIN_PRODUCTION_PREFIX = "builtin:"
MULTI_HOP_VERSION = 1
EDGE_DISRUPTION_VERSION = 1
EDGE_DISRUPTION_RULE = "logistics.edge_disruption.v1"
MAX_PROPOSAL_BYTES = 4096
EventKind = Literal[
    "order_queued", "order_rejected", "movement_started", "movement_arrived",
    "supply_dispatched", "supply_arrived", "submodel_committed", "submodel_rejected",
    "message_dispatched", "message_delivered", "supply_consumption_resolved",
    "daily_supply_demand_resolved", "supply_produced",
    "multi_hop_dispatched", "multi_hop_arrived", "multi_hop_entered",
    "multi_hop_waited", "multi_hop_delivered",
]


class ValidationError(ValueError):
    pass


class AuthorityError(ValidationError):
    pass


class InvariantError(RuntimeError):
    pass


@dataclass(frozen=True)
class Stockpile:
    """Supply stockpile, measured in abstract indivisible supply units."""
    location: str
    amount: int

    def __post_init__(self):
        if not self.location or self.amount < 0:
            raise ValidationError("invalid stockpile")


@dataclass(frozen=True)
class Edge:
    """Directed road/rail segment. Travel latency >=1 day and capacity/day."""
    source: str
    target: str
    days: int
    daily_capacity: int

    def __post_init__(self):
        if (not self.source or not self.target or self.source == self.target
                or self.days < 1 or self.daily_capacity < 0):
            raise ValidationError("invalid edge")


@dataclass(frozen=True)
class Formation:
    id: str
    owner: str
    location: str
    troops: int

    def __post_init__(self):
        if not self.id or not self.owner or not self.location or self.troops < 0:
            raise ValidationError("invalid formation")


@dataclass(frozen=True)
class Action:
    actor: str
    formation_id: str
    destination: str
    kind: OrderKind = "move"
    # Submission is queued for execution after dispatch_delay whole ticks.
    dispatch_delay: int = 1

    def __post_init__(self):
        if (any(type(value) is not str or not value.strip()
                for value in (self.actor, self.formation_id, self.destination))
                or type(self.kind) is not str or self.kind != "move"
                or type(self.dispatch_delay) is not int or self.dispatch_delay < 1):
            raise ValidationError("unsupported or invalid action")


@dataclass(frozen=True)
class SupplyObservation:
    """Committed dispatch inputs for one directed route, in abstract units."""

    tick: int
    source: str
    destination: str
    available_stock: int
    remaining_capacity: int
    travel_days: int


@dataclass(frozen=True)
class SupplyProposal:
    """Request a one-hop dispatch based on the given simulation tick."""

    observed_tick: int
    source: str
    destination: str
    amount: int

    def __post_init__(self) -> None:
        if type(self.observed_tick) is not int or self.observed_tick < 0:
            raise ValidationError("invalid observed tick")
        if any(type(value) is not str or not value.strip()
               for value in (self.source, self.destination)):
            raise ValidationError("invalid supply route endpoints")
        if type(self.amount) is not int or self.amount <= 0:
            raise ValidationError("transfer must be a positive integer")


@dataclass(frozen=True)
class MultiHopSupplyObservation:
    tick: int
    available_stock: int
    hops: tuple[SupplyObservation, ...]


def _validate_route_nodes(nodes: tuple[str, ...]) -> None:
    if (type(nodes) is not tuple or len(nodes) < 3
            or any(type(node) is not str or not node.strip() for node in nodes)
            or len(set(nodes)) != len(nodes)):
        raise ValidationError("supply route requires at least three distinct node IDs")


@dataclass(frozen=True)
class MultiHopSupplyProposal:
    """Request a fixed directed route from the trusted logistics planner."""

    observed_tick: int
    nodes: tuple[str, ...]
    amount: int

    def __post_init__(self) -> None:
        _validate_route_nodes(self.nodes)
        if type(self.observed_tick) is not int or self.observed_tick < 0:
            raise ValidationError("invalid observed tick")
        if type(self.amount) is not int or self.amount <= 0:
            raise ValidationError("transfer must be a positive integer")


@dataclass(frozen=True)
class RoutedShipment:
    nodes: tuple[str, ...]
    amount: int
    dispatch_sequence: int
    next_node: int
    arrival_tick: int | None

    def record(self) -> dict:
        return {**asdict(self), "nodes": list(self.nodes)}


@dataclass(frozen=True)
class SupplyConsumptionRequest:
    """Request supply from the current location of an owned formation."""

    observed_tick: int
    actor: str
    formation_id: str
    amount: int

    def __post_init__(self) -> None:
        if type(self.observed_tick) is not int or self.observed_tick < 0:
            raise ValidationError("invalid observed tick")
        if any(type(value) is not str or not value.strip()
               for value in (self.actor, self.formation_id)):
            raise ValidationError("invalid actor or formation identifier")
        if type(self.amount) is not int or self.amount <= 0:
            raise ValidationError("consumption must be a positive integer")


@dataclass(frozen=True)
class SupplyConsumptionResult:
    status: Literal["consumed", "shortage"]
    location: str
    available_stock: int
    consumed: int


@dataclass(frozen=True)
class Delivery:
    source: str
    destination: str
    amount: int
    arrival_tick: int
    dispatch_sequence: int | None = None

    def __post_init__(self):
        if self.amount < 0 or self.arrival_tick < 1:
            raise ValidationError("invalid delivery")


@dataclass(frozen=True)
class Movement:
    """One formation traversing one edge; arrives on a future daily tick."""
    formation_id: str
    source: str
    destination: str
    arrival_tick: int
    order_sequence: int | None = None

    def __post_init__(self):
        if not self.formation_id or not self.source or not self.destination or self.source == self.destination or self.arrival_tick < 1:
            raise ValidationError("invalid movement")


@dataclass(frozen=True)
class SupplyProductionProposal:
    """Industry's proposed credit for the next daily production phase."""

    proposal_id: str
    observed_tick: int
    tick: int
    producer: str
    location: str
    amount: int
    input_id: str
    input_version: str
    source_id: str
    rule_id: str = SUPPLY_PRODUCTION_RULE
    schema_version: int = SUPPLY_PRODUCTION_VERSION

    def __post_init__(self) -> None:
        if any(type(value) is not str or not value.strip() for value in (
            self.proposal_id, self.producer, self.location, self.input_id,
            self.input_version, self.source_id, self.rule_id,
        )):
            raise ValidationError("production proposal requires nonempty text fields")
        if (type(self.observed_tick) is not int or self.observed_tick < 0
                or type(self.tick) is not int or self.tick != self.observed_tick + 1):
            raise ValidationError("invalid production proposal ticks")
        if type(self.amount) is not int or self.amount < 0:
            raise ValidationError("production amount must be a nonnegative integer")
        if (type(self.schema_version) is not int or self.schema_version != SUPPLY_PRODUCTION_VERSION
                or self.rule_id != SUPPLY_PRODUCTION_RULE):
            raise ValidationError("unsupported production proposal rule or version")


@dataclass(frozen=True)
class Event:
    tick: int
    kind: EventKind
    actor_id: str | None
    inputs: dict[str, str | int | list[str] | None]
    outputs: dict[str, str | int | None]
    source_or_rule_id: str
    rng_stream: str | None = None


@dataclass
class State:
    tick: int = 0
    formations: dict[str, Formation] = field(default_factory=dict)
    stocks: dict[str, int] = field(default_factory=dict)
    edges: tuple[Edge, ...] = ()
    pending_orders: list[tuple[int, int, Action]] = field(default_factory=list)
    in_transit: list[Delivery] = field(default_factory=list)
    movements: list[Movement] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)

    # Sequence and current-day capacity are committed with world state.
    next_sequence: int = 0
    used_capacity: dict[tuple[str, str], int] = field(default_factory=dict)

    scheduler: SchedulerState | None = None
    routed_shipments: list[RoutedShipment] = field(default_factory=list)

    def verify(self) -> None:
        if type(self.next_sequence) is not int or self.next_sequence < 0:
            raise InvariantError("invalid order sequence counter")
        if (type(self.tick) is not int or self.tick < 0
                or any(type(v) is not int or v < 0 for v in self.stocks.values())):
            raise InvariantError("negative tick or stock")
        if any(key != f.id or f.troops < 0 for key, f in self.formations.items()):
            raise InvariantError("invalid formation identity or troop count")
        if any(d.amount < 0 or d.arrival_tick <= self.tick for d in self.in_transit):
            raise InvariantError("invalid in-transit stock")
        if any(m.arrival_tick <= self.tick or m.formation_id not in self.formations for m in self.movements):
            raise InvariantError("invalid formation movement")
        if len({m.formation_id for m in self.movements}) != len(self.movements):
            raise InvariantError("duplicate formation movement")
        sequences = [seq for _, seq, _ in self.pending_orders]
        if (any(type(t) is not int or t <= self.tick for t, _, _ in self.pending_orders)
                or any(type(seq) is not int or not 0 <= seq < self.next_sequence
                       for seq in sequences) or len(set(sequences)) != len(sequences)):
            raise InvariantError("invalid pending order schedule")
        routes = {(e.source, e.target): e.daily_capacity for e in self.edges}
        if len(routes) != len(self.edges):
            raise InvariantError("duplicate directed edge")
        if any(route not in routes or type(used) is not int or not 0 <= used <= routes[route]
               for route, used in self.used_capacity.items()):
            raise InvariantError("invalid daily capacity usage")
        seen = set()
        for shipment in self.routed_shipments:
            _validate_route_nodes(shipment.nodes)
            sequence = shipment.dispatch_sequence
            if (type(shipment.amount) is not int or shipment.amount <= 0
                    or any(shipment.amount > routes.get(route, 0)
                           for route in zip(shipment.nodes, shipment.nodes[1:]))
                    or type(sequence) is not int or not 0 <= sequence < len(self.events)
                    or sequence in seen
                    or type(shipment.next_node) is not int
                    or not 1 <= shipment.next_node < len(shipment.nodes)):
                raise InvariantError("invalid routed shipment")
            dispatch = self.events[sequence]
            if (dispatch.kind != "multi_hop_dispatched"
                    or dispatch.inputs.get("nodes") != list(shipment.nodes)
                    or dispatch.inputs.get("amount") != shipment.amount):
                raise InvariantError("routed shipment does not match its dispatch")
            arrival = shipment.arrival_tick
            if (arrival is None and shipment.next_node == 1
                    or arrival is not None and (type(arrival) is not int or arrival <= self.tick)):
                raise InvariantError("invalid routed shipment arrival")
            seen.add(sequence)

        if self.scheduler is not None:
            self.scheduler.verify(self.tick)

    def total_supply(self) -> int:
        return (sum(self.stocks.values()) + sum(d.amount for d in self.in_transit)
                + sum(shipment.amount for shipment in self.routed_shipments))

    def digest(self) -> str:
        """Stable hash of state and audit log for reproducibility checks."""
        return _digest(self._record())

    def _record(self) -> dict:
        return {
            **({"scheduler": self.scheduler.record()} if self.scheduler is not None else {}),
            **({"multi_hop_supply": {
                "version": MULTI_HOP_VERSION,
                "shipments": [shipment.record() for shipment in self.routed_shipments],
            }} if self.routed_shipments else {}),
            "tick": self.tick,
            "formations": {key: asdict(value) for key, value in self.formations.items()},
            "stocks": dict(self.stocks),
            "edges": [asdict(edge) for edge in self.edges],
            "pending_orders": [[tick, seq, asdict(action)] for tick, seq, action in self.pending_orders],
            "in_transit": [asdict(delivery) for delivery in self.in_transit],
            "movements": [asdict(movement) for movement in self.movements],
            "events": [asdict(event) for event in self.events],
            "next_sequence": self.next_sequence,
            "used_capacity": [[*route, used] for route, used in sorted(self.used_capacity.items())],
        }


def _digest(record: dict) -> str:
    return hashlib.sha256(_canonical_json(record)).hexdigest()


def _canonical_json(record: object) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _unique_fields(pairs: list[tuple]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValidationError("duplicate JSON field")
    return fields


def _rng_state(record: list) -> tuple:
    version, internal, cached_gaussian = record
    if (version != 3 or len(internal) != 625
            or any(type(word) is not int or not 0 <= word < 2**32 for word in internal[:-1])
            or type(internal[-1]) is not int or not 0 <= internal[-1] <= 624
            or (cached_gaussian is not None and type(cached_gaussian) not in (float, int))):
        raise ValidationError("invalid Python MT19937 state")
    return version, tuple(internal), cached_gaussian


def _scenario_provenance(records: list[dict], *, unique: bool = True) -> list[dict]:
    required = {"input_id", "version", "source_id", "provenance_class", "confidence", "method"}
    numeric_fields = {"entity_id", "unit", "valid_from", "valid_to", "basis"}
    value_fields = {"value", "lower", "upper"}
    allowed = required | numeric_fields | value_fields | {"source_locator"}

    def has_text(value):
        return type(value) is str and bool(value.strip())

    def is_number(value):
        return type(value) is int or (type(value) is float and isfinite(value))

    if type(records) is not list:
        raise ValidationError("scenario input provenance must be a list")
    seen = set()
    for record in records:
        if type(record) is not dict or not required <= record.keys() <= allowed:
            raise ValidationError("invalid scenario input provenance fields")
        if not all(has_text(record[field]) for field in required - {"confidence"}):
            raise ValidationError("scenario input provenance requires non-empty strings")
        category = record["provenance_class"]
        if category not in ("primary", "scholarly-secondary", "derived", "assumed"):
            raise ValidationError("invalid scenario input provenance class")
        confidence = record["confidence"]
        if confidence is not None and (not is_number(confidence) or not 0 <= confidence <= 1):
            raise ValidationError("scenario input confidence must be null or between 0 and 1")
        if ("source_locator" in record or category in ("primary", "scholarly-secondary")):
            if not has_text(record.get("source_locator")):
                raise ValidationError("historical scenario input requires a source locator")
        identity = (record["input_id"], record["version"])
        if unique and identity in seen:
            raise ValidationError("duplicate scenario input provenance")
        seen.add(identity)

        values = value_fields & record.keys()
        if values or numeric_fields & record.keys():
            if not all(has_text(record.get(field)) for field in numeric_fields):
                raise ValidationError("incomplete numerical scenario input provenance")
            if record["basis"] not in ("observed", "inferred", "scenario-override"):
                raise ValidationError("invalid numerical scenario input basis")
            try:
                start, end = (date.fromisoformat(record[field]) for field in ("valid_from", "valid_to"))
                if (start.isoformat(), end.isoformat()) != (record["valid_from"], record["valid_to"]):
                    raise ValueError
            except ValueError as error:
                raise ValidationError("invalid scenario input validity dates") from error
            if end < start:
                raise ValidationError("invalid scenario input validity range")
            if values == {"value"} and (record["value"] is None or is_number(record["value"])):
                continue
            if (values != {"lower", "upper"} or not all(is_number(record[key]) for key in values)
                    or record["lower"] > record["upper"]):
                raise ValidationError("invalid numerical scenario input value or bounds")
    return deepcopy(records)


def _merge_scenario_provenance(*groups: list[dict]) -> list[dict]:
    """Merge validated records by identity using full canonical equality."""
    by_identity = {}
    for group in groups:
        for record in group:
            identity = (record["input_id"], record["version"])
            if identity in by_identity:
                if _canonical_json(by_identity[identity]) != _canonical_json(record):
                    raise ValidationError(f"scenario input provenance conflicts for {identity!r}")
            else:
                by_identity[identity] = record
    return [by_identity[identity] for identity in sorted(by_identity)]


def _edge_disruption_schedule(records: list[dict], edges: tuple[Edge, ...]) -> list[dict]:
    required = {"source", "target", "capacity", "provenance"}
    allowed = required | {"start_tick", "end_tick"}
    if type(records) is not list:
        raise ValidationError("edge disruptions must be a list")
    routes = {(edge.source, edge.target): edge.daily_capacity for edge in edges}
    for record in records:
        if type(record) is not dict or not required <= record.keys() <= allowed:
            raise ValidationError("invalid edge disruption fields")
        source, target = record["source"], record["target"]
        if type(source) is not str or type(target) is not str or (source, target) not in routes:
            raise ValidationError("disruption requires an existing directed edge")
        capacity = record["capacity"]
        nominal = routes[source, target]
        if type(nominal) is not int or type(capacity) is not int or not 0 <= capacity <= nominal:
            raise ValidationError("invalid disruption capacity")
        start = record.get("start_tick", 0)
        if type(start) is not int or start < 0:
            raise ValidationError("invalid disruption start tick")
        if "end_tick" in record:
            end = record["end_tick"]
            if type(end) is not int or end <= start:
                raise ValidationError("invalid disruption end tick")
    _scenario_provenance([record["provenance"] for record in records])
    return sorted(deepcopy(records), key=lambda record: (
        record["provenance"]["input_id"], record["provenance"]["version"],
    ))


class _RecordedRandom(Random):
    """Use Python distributions while recording their state-changing primitives."""

    def __init__(self, seed: int, record: Callable):
        self.generator = Random(seed)
        self.record = record

    def random(self):
        value = self.generator.random()
        self.record("random", [])
        return value

    def getrandbits(self, k):
        k = operator.index(k)
        value = self.generator.getrandbits(k)
        self.record("getrandbits", [k])
        return value

    def gauss(self, mu=0.0, sigma=1.0):
        # The cached variate depends only on the underlying standard draw.
        value = self.generator.gauss()
        self.record("gauss", [])
        return mu + value * sigma


class RandomStream:
    """A locked draw interface with read-only access to generator state."""

    _methods = frozenset({
        "random", "getrandbits", "randbytes", "randrange", "randint", "choice",
        "choices", "shuffle", "sample", "uniform", "triangular", "betavariate",
        "expovariate", "gammavariate", "gauss", "lognormvariate", "normalvariate",
        "vonmisesvariate", "paretovariate", "weibullvariate", "binomialvariate",
    })

    def __init__(self, simulation: Simulation, name: str):
        self._simulation = simulation
        self._name = name

    def getstate(self) -> tuple:
        with self._simulation._lock:
            return self._simulation._random_streams[self._name].generator.getstate()

    def __getattr__(self, name: str):
        if name not in self._methods:
            raise AttributeError(name)
        simulation = self._simulation
        method = getattr(simulation._random_streams[self._name], name)

        def draw(*args, **kwargs):
            with simulation._lock:
                return method(*args, **kwargs)

        return draw


class Simulation:
    def __init__(self, state: State, *, seed: int = 0, schedule: SubmodelSchedule | None = None,
                 transitions: Mapping[Submodel, CounterTransition] | None = None,
                 counters: Mapping[str, int] | None = None, daily_demand: list[dict] | None = None,
                 edge_disruptions: list[dict] | None = None,
                 daily_supply_production: list[dict] | None = None):
        if type(seed) is not int:
            raise ValidationError("simulation seed must be an integer")
        self._state = deepcopy(state)
        if schedule is not None:
            if self._state.scheduler is not None:
                raise ValidationError("state already has a scheduler configuration")
            self._state.scheduler = SchedulerState.configure(
                schedule, {} if transitions is None else transitions, {} if counters is None else counters,
            )
        elif transitions is not None or counters is not None:
            raise ValidationError("transitions and counters require a schedule")
        # States assembled by older callers can supply pending orders without
        # supplying a sequence counter.
        self._state.next_sequence = max(
            self._state.next_sequence,
            max((seq + 1 for _, seq, _ in self._state.pending_orders), default=0),
        )
        self._state.verify()
        rates = _scenario_provenance([] if daily_demand is None else daily_demand)
        formations = set()
        for rate in rates:
            formation_id = rate.get("entity_id")
            amount = rate.get("value")
            if formation_id not in self._state.formations or formation_id in formations:
                raise ValidationError("daily demand requires one rate per configured formation")
            if (rate.get("unit") != "abstract-supply-units/day"
                    or type(amount) is not int or amount < 0):
                raise ValidationError("daily demand requires a nonnegative integer in abstract-supply-units/day")
            formations.add(formation_id)
        self._daily_demand = sorted(rates, key=lambda rate: rate["entity_id"])
        self._edge_disruptions = _edge_disruption_schedule(
            [] if edge_disruptions is None else edge_disruptions, self._state.edges,
        )
        production = _scenario_provenance(
            [] if daily_supply_production is None else daily_supply_production,
        )
        locations = set(self._state.stocks)
        locations.update(formation.location for formation in self._state.formations.values())
        locations.update(node for edge in self._state.edges for node in (edge.source, edge.target))
        producer_locations = set()
        for rate in production:
            location = rate.get("entity_id")
            amount = rate.get("value")
            if location not in locations or location in producer_locations:
                raise ValidationError("supply production requires one rate per configured location")
            if (rate.get("unit") != "abstract-supply-units/day"
                    or type(amount) is not int or amount < 0):
                raise ValidationError("supply production requires a nonnegative integer in abstract-supply-units/day")
            producer_locations.add(location)
        self._daily_supply_production = sorted(production, key=lambda rate: rate["entity_id"])
        self._configured_provenance = _merge_scenario_provenance(
            self._daily_demand, self._daily_supply_production,
            [record["provenance"] for record in self._edge_disruptions],
        )
        for edge in self._state.edges:
            if self._remaining_supply_capacity(self._state, edge) < 0:
                raise ValidationError("daily capacity usage exceeds disruption cap")
        self._seed = seed
        self._random_streams: dict[str, _RecordedRandom] = {}
        self._rng_operations: list[list] = []
        self._lock = RLock()
        self._initial_checkpoint_digest = self.digest()

    @property
    def state(self) -> State:
        """Return a detached snapshot of the last committed world state."""
        with self._lock:
            return deepcopy(self._state)

    @contextmanager
    def _transition(self) -> Iterator[State]:
        with self._lock:
            current = self._state
            draft = replace(
                current, formations=current.formations.copy(), stocks=current.stocks.copy(),
                pending_orders=current.pending_orders.copy(), in_transit=current.in_transit.copy(),
                movements=current.movements.copy(), events=current.events.copy(),
                used_capacity=current.used_capacity.copy(),
                routed_shipments=current.routed_shipments.copy(),
            )
            yield draft
            draft.verify()
            new_events = draft.events[len(current.events):]
            consumed = sum(
                event.outputs["consumed"]
                for event in new_events
                if event.kind in ("supply_consumption_resolved", "daily_supply_demand_resolved")
            )
            produced = sum(event.outputs["produced"] for event in new_events
                           if event.kind == "supply_produced")
            if draft.total_supply() + consumed != current.total_supply() + produced:
                raise InvariantError("supply not conserved")
            if sum(f.troops for f in draft.formations.values()) != sum(
                    f.troops for f in current.formations.values()):
                raise InvariantError("troops not conserved")
            self._state = draft

    def random_stream(self, name: str) -> RandomStream:
        """Return a simulation-local stream that serializes draws and checkpoints."""
        if type(name) is not str or not name:
            raise ValidationError("random stream name must be a non-empty string")
        with self._lock:
            if name not in self._random_streams:
                stream_key = json.dumps([self._seed, name], ensure_ascii=True).encode("ascii")
                stream_seed = int.from_bytes(hashlib.sha256(stream_key).digest(), "big")
                self._random_streams[name] = _RecordedRandom(
                    stream_seed, lambda operation, args: self._record_rng_operation(name, operation, args)
                )
                self._record_rng_operation(name, "initialize", [])
            return RandomStream(self, name)

    def _record_rng_operation(self, name: str, operation: str, args: list) -> None:
        _, words, cached = self._random_streams[name].generator.getstate()
        self._rng_operations.append([name, operation, args, words[-1], cached])

    def _replay_rng(self, operations: list) -> None:
        for name, operation, args, _, _ in operations:
            if operation == "initialize" and args == [] and name not in self._random_streams:
                self.random_stream(name)
                continue
            if name not in self._random_streams:
                raise ValidationError("RNG operation requires an initialized stream")
            stream = self.random_stream(name)
            if operation == "random" and args == []:
                stream.random()
            elif operation == "gauss" and args == []:
                stream.gauss()
            elif (operation == "getrandbits" and type(args) is list and len(args) == 1
                  and type(args[0]) is int and 0 <= args[0] <= 2**31 - 1):
                # Full-word chunks preserve the final state and bound allocation.
                remaining = args[0]
                generator = self._random_streams[name].generator
                while remaining:
                    chunk = min(remaining, 4096)
                    generator.getrandbits(chunk)
                    remaining -= chunk
                self._record_rng_operation(name, operation, args)
            else:
                raise ValidationError("invalid RNG operation")
        if _canonical_json(self._rng_operations) != _canonical_json(operations):
            raise ValidationError("replayed RNG history does not match ledger")

    def checkpoint(self) -> dict:
        """Return a detached JSON-compatible simulation snapshot."""
        with self._lock:
            streams = {}
            for name, stream in self._random_streams.items():
                version, words, cached = stream.generator.getstate()
                streams[name] = [version, list(words), cached]
            snapshot = {
                "schema_version": CHECKPOINT_VERSION if self._state.scheduler is not None else 1,
                "state": self._state._record(),
                "rng": {
                    "algorithm": "python-mt19937",
                    "seed": self._seed,
                    "streams": streams,
                },
            }

            if self._daily_demand:
                snapshot["daily_demand"] = {
                    "version": DAILY_DEMAND_VERSION, "rates": deepcopy(self._daily_demand),
                }
            if self._edge_disruptions:
                snapshot["edge_disruptions"] = {
                    "version": EDGE_DISRUPTION_VERSION, "rule_id": EDGE_DISRUPTION_RULE,
                    "records": deepcopy(self._edge_disruptions),
                }
            if self._daily_supply_production:
                snapshot["daily_supply_production"] = {
                    "version": SUPPLY_PRODUCTION_VERSION, "rule_id": SUPPLY_PRODUCTION_RULE,
                    "rates": deepcopy(self._daily_supply_production),
                }
            return snapshot

    def digest(self) -> str:
        """Hash the versioned world, scheduler, event history and RNG state."""
        return _digest(self.checkpoint())

    @classmethod
    def from_checkpoint(cls, checkpoint: dict) -> Simulation:
        """Resume from a versioned checkpoint produced by this kernel."""
        try:
            version = checkpoint["schema_version"]
            if type(version) is not int or version not in (1, CHECKPOINT_VERSION):
                raise ValidationError("unsupported checkpoint version")
            world = checkpoint["state"]
            shipments = []
            if "multi_hop_supply" in world:
                routed = world["multi_hop_supply"]
                if type(routed["version"]) is not int or routed["version"] != MULTI_HOP_VERSION:
                    raise ValidationError("unsupported multi-hop supply version")
                shipments = [
                    RoutedShipment(**{**record, "nodes": tuple(record["nodes"])})
                    for record in routed["shipments"]
                ]
            rng = checkpoint["rng"]
            if rng["algorithm"] != "python-mt19937":
                raise ValidationError("unsupported RNG algorithm")
            state = State(
                scheduler=SchedulerState.from_record(world["scheduler"]) if version == CHECKPOINT_VERSION else None,
                tick=world["tick"], stocks=dict(world["stocks"]),
                formations={key: Formation(**value) for key, value in world["formations"].items()},
                edges=tuple(Edge(**edge) for edge in world["edges"]),
                pending_orders=[(tick, seq, Action(**action))
                                for tick, seq, action in world["pending_orders"]],
                in_transit=[Delivery(**delivery) for delivery in world["in_transit"]],
                movements=[Movement(**movement) for movement in world["movements"]],
                events=[Event(**event) for event in world["events"]],
                next_sequence=world["next_sequence"],
                used_capacity={(source, target): used for source, target, used in world["used_capacity"]},
                routed_shipments=shipments,
            )
            rates = None
            if "daily_demand" in checkpoint:
                demand = checkpoint["daily_demand"]
                if type(demand["version"]) is not int or demand["version"] != DAILY_DEMAND_VERSION:
                    raise ValidationError("unsupported daily demand version")
                rates = demand["rates"]
            disruptions = None
            if "edge_disruptions" in checkpoint:
                schedule = checkpoint["edge_disruptions"]
                if (type(schedule["version"]) is not int
                        or schedule["version"] != EDGE_DISRUPTION_VERSION
                        or schedule["rule_id"] != EDGE_DISRUPTION_RULE):
                    raise ValidationError("unsupported edge disruption rule or version")
                disruptions = schedule["records"]
            production = None
            if "daily_supply_production" in checkpoint:
                config = checkpoint["daily_supply_production"]
                if (type(config["version"]) is not int
                        or config["version"] != SUPPLY_PRODUCTION_VERSION
                        or config["rule_id"] != SUPPLY_PRODUCTION_RULE):
                    raise ValidationError("unsupported supply production rule or version")
                production = config["rates"]
            sim = cls(state, seed=rng["seed"], daily_demand=rates, edge_disruptions=disruptions,
                      daily_supply_production=production)
            for name, record in rng["streams"].items():
                sim.random_stream(name)
                sim._random_streams[name].generator.setstate(_rng_state(record))
            sim._rng_operations.clear()
            if _canonical_json(sim.checkpoint()) != _canonical_json(checkpoint):
                raise ValidationError("noncanonical checkpoint contents")
            sim._initial_checkpoint_digest = _digest(checkpoint)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, InvariantError) as error:
            raise ValidationError(f"invalid checkpoint: {error}") from error
        return sim

    def _ledger(self, run_id: str, scenario_id: str, scenario_inputs: list[dict], *,
                version: int = LEDGER_VERSION) -> dict:
        for label, identifier in (("run_id", run_id), ("scenario_id", scenario_id)):
            if not isinstance(identifier, str) or not identifier.strip():
                raise ValidationError(f"{label} must be a non-empty string")
        with self._lock:
            checkpoint = self.checkpoint()
            rng_operations = deepcopy(sorted(self._rng_operations, key=lambda entry: entry[0]))
        legacy = version == LEGACY_LEDGER_VERSION
        supplied = _scenario_provenance(scenario_inputs, unique=legacy)
        inputs = _merge_scenario_provenance(self._configured_provenance, supplied)
        if legacy:
            # V3 preserved the supplied order and filled only missing rates.
            # Still check all configured identities, including disruptions.
            identities = {(record["input_id"], record["version"]) for record in supplied}
            inputs = supplied + [
                rate for rate in self._daily_demand + self._daily_supply_production
                if (rate["input_id"], rate["version"]) not in identities
            ]
        state = checkpoint["state"]
        payload = {
            "schema_version": version,
            "initial_checkpoint_digest": self._initial_checkpoint_digest,
            "run_id": run_id,
            "scenario_id": scenario_id,
            "scenario_provenance_version": PROVENANCE_VERSION,
            "scenario_inputs": inputs,
            "tick": state["tick"],
            "simulation_digest": _digest(checkpoint),
            "checkpoint": checkpoint,
            "rng_operations": rng_operations,
            "events": [
                {"run_id": run_id, "sequence": sequence, "event_type": event["kind"],
                 **{key: value for key, value in event.items() if key != "kind"}}
                for sequence, event in enumerate(state["events"])
            ],
        }
        return {**payload, "ledger_digest": _digest(payload)}

    def write_ledger(self, destination: TextIO, *, run_id: str, scenario_id: str,
                     scenario_inputs: list[dict] | None = None) -> str:
        """Export the ledger and return its digest for independent retention."""
        payload = self._ledger(run_id, scenario_id, [] if scenario_inputs is None else scenario_inputs)
        destination.write(json.dumps(payload, sort_keys=True, indent=2, allow_nan=False) + "\n")
        return payload["ledger_digest"]

    def save_ledger(self, destination: Path, *, run_id: str, scenario_id: str,
                    scenario_inputs: list[dict] | None = None) -> str:
        """Atomically publish a complete ledger and return its digest."""
        destination = Path(destination)
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                    delete=False) as file:
                temporary = Path(file.name)
                digest = self.write_ledger(file, run_id=run_id, scenario_id=scenario_id,
                                           scenario_inputs=scenario_inputs)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, destination)
            if os.name == "posix":
                directory_fd = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return digest

    @classmethod
    def replay_ledger(cls, initial_checkpoint: dict, ledger: dict, *,
                      expected_ledger_digest: str | None = None) -> Simulation:
        """Verify and replay a ledger, optionally against an independently trusted digest."""
        try:
            version = ledger["schema_version"]
            if type(version) is not int or version not in (LEGACY_LEDGER_VERSION, LEDGER_VERSION):
                raise ValidationError("unsupported ledger version")
            if (type(ledger.get("scenario_provenance_version")) is not int
                    or ledger["scenario_provenance_version"] != PROVENANCE_VERSION):
                raise ValidationError("unsupported scenario input provenance version")
            payload = {key: value for key, value in ledger.items() if key != "ledger_digest"}
            digest = _digest(payload)
            if digest != ledger["ledger_digest"]:
                raise ValidationError("ledger checksum mismatch")
            if expected_ledger_digest is not None and digest != expected_ledger_digest:
                raise ValidationError("ledger does not match trusted digest")
            replay = cls.from_checkpoint(initial_checkpoint)
            if replay._initial_checkpoint_digest != ledger["initial_checkpoint_digest"]:
                raise ValidationError("initial checkpoint digest does not match ledger")
            final = cls.from_checkpoint(ledger["checkpoint"])
            final._initial_checkpoint_digest = replay._initial_checkpoint_digest
            metadata = (ledger["run_id"], ledger["scenario_id"], ledger["scenario_inputs"])
            final._rng_operations = ledger["rng_operations"]
            if _canonical_json(final._ledger(*metadata, version=version)) != _canonical_json(ledger):
                raise ValidationError("ledger does not match final checkpoint")
            if replay._seed != final._seed or replay._state.tick > final._state.tick:
                raise ValidationError("initial checkpoint seed or tick does not match ledger")
            replay._replay_rng(ledger["rng_operations"])
            if _canonical_json(replay.checkpoint()["rng"]) != _canonical_json(ledger["checkpoint"]["rng"]):
                raise ValidationError("replayed RNG state does not match ledger")
            history = final._state.events
            prefix = replay._state.events
            if history[:len(prefix)] != prefix:
                raise ValidationError("initial checkpoint history does not match ledger")
            suffix = history[len(prefix):]
            production = {}
            for event in suffix:
                if event.kind == "supply_produced" and not event.inputs.get(
                    "proposal_id", BUILTIN_PRODUCTION_PREFIX
                ).startswith(BUILTIN_PRODUCTION_PREFIX):
                    production.setdefault(event.tick, []).append(SupplyProductionProposal(**event.inputs))

            def advance_replay():
                proposals = production.pop(replay._state.tick + 1, [])
                if proposals:
                    replay.advance_with_supply_production(Submodel.INDUSTRY, tuple(proposals))
                else:
                    replay.advance()

            for event in suffix:
                if event.kind not in ("order_queued", "supply_dispatched",
                                      "supply_consumption_resolved", "multi_hop_dispatched"):
                    continue
                if not replay._state.tick <= event.tick <= final._state.tick:
                    raise ValidationError("invalid ledger command tick")
                while replay._state.tick < event.tick:
                    advance_replay()
                if event.kind == "order_queued":
                    replay.submit(Action(**event.inputs))
                elif event.kind == "supply_consumption_resolved":
                    replay.consume_supply(SupplyConsumptionRequest(**event.inputs))
                elif event.kind == "multi_hop_dispatched":
                    replay.submit_multi_hop_supply(MultiHopSupplyProposal(
                        **{**event.inputs, "nodes": tuple(event.inputs["nodes"])},
                    ))
                else:
                    replay.move_supply(**event.inputs)
            while replay._state.tick < final._state.tick:
                advance_replay()
            if replay.digest() != final.digest():
                raise ValidationError("replayed state or events do not match ledger")
        except (AttributeError, KeyError, TypeError, ValueError, InvariantError) as error:
            raise ValidationError(f"invalid replay: {error}") from error
        return replay

    def observe(self, actor: str) -> dict:
        """Return owner-only observations, without stocks or topology."""
        with self._lock:
            state = self._state
            movements = {movement.formation_id: movement for movement in state.movements}
            formations = {}
            for key, formation in sorted(state.formations.items()):
                if formation.owner == actor:
                    movement = movements.get(key)
                    formations[key] = {
                        "location": formation.location, "troops": formation.troops,
                        "movement": {"destination": movement.destination,
                                     "arrival_tick": movement.arrival_tick} if movement else None,
                    }
            return {"tick": state.tick, "formations": formations}

    def policy_observation(self, actor: str) -> bytes:
        """Serialize the only world data to send to an isolated policy host."""
        return _canonical_json({"schema_version": POLICY_VERSION, "actor_id": actor,
                                "observation": self.observe(actor)})

    def submit_policy_proposal(
        self, actor: str, proposal: bytes, *, observed_tick: int | None = None
    ) -> None:
        """Validate untrusted JSON bytes. The trusted transport supplies actor."""
        if type(proposal) is not bytes or len(proposal) > MAX_PROPOSAL_BYTES:
            raise ValidationError("policy proposal must be at most 4096 JSON bytes")
        try:
            response = json.loads(proposal.decode("utf-8"), object_pairs_hook=_unique_fields)
        except (UnicodeError, ValueError, RecursionError) as error:
            raise ValidationError("invalid policy proposal JSON") from error
        if (type(response) is not dict or set(response) != {"schema_version", "tick", "action"}
                or type(response["schema_version"]) is not int
                or response["schema_version"] != POLICY_VERSION
                or type(response["tick"]) is not int):
            raise ValidationError("invalid policy proposal envelope")
        action = response["action"]
        with self._lock:
            if (response["tick"] != self._state.tick
                    or (observed_tick is not None and response["tick"] != observed_tick)):
                raise ValidationError("stale policy proposal")
            if action is None:
                return
            if (type(action) is not dict or
                    set(action) != {"formation_id", "destination", "kind", "dispatch_delay"}):
                raise ValidationError("invalid policy action fields")
            self.submit(Action(actor=actor, **action))

    def submit_policy_order(
        self, actor: str, decide: Callable[[dict], Action | None]
    ) -> None:
        """Run trusted Python with host privileges and a detached observation."""
        order = decide(self.observe(actor))
        if order is None:
            return
        if type(order) is not Action:
            raise ValidationError("policy must return an Action or None")
        if order.actor != actor:
            raise AuthorityError("policy cannot issue orders as another actor")
        self.submit(order)

    def submit(self, order: Action) -> None:
        if type(order) is not Action:
            raise ValidationError("expected an Action")
        with self._transition() as state:
            unit = state.formations.get(order.formation_id)
            if unit is None or unit.owner != order.actor:
                raise AuthorityError("actor cannot command this formation")
            if any(m.formation_id == order.formation_id for m in state.movements):
                raise ValidationError("formation already in transit")
            if not any((edge.source, edge.target) == (unit.location, order.destination)
                       for edge in state.edges):
                raise ValidationError("no direct movement edge")
            due = state.tick + order.dispatch_delay
            sequence = state.next_sequence
            state.pending_orders.append((due, sequence, order))
            state.next_sequence += 1
            state.events.append(Event(state.tick, "order_queued", order.actor, asdict(order),
                                      {"order_sequence": sequence, "execution_tick": due},
                                      "command.dispatch.v1"))

    @staticmethod
    def _supply_edge(state: State, source: str, destination: str) -> Edge:
        for edge in state.edges:
            if (edge.source, edge.target) == (source, destination):
                return edge
        raise ValidationError("no supply route")

    def _remaining_supply_capacity(self, state: State, edge: Edge) -> int:
        route = (edge.source, edge.target)
        capacity = edge.daily_capacity
        for record in self._edge_disruptions:
            if ((record["source"], record["target"]) == route
                    and record.get("start_tick", 0) <= state.tick
                    and ("end_tick" not in record or state.tick < record["end_tick"])):
                capacity = min(capacity, record["capacity"])
        return capacity - state.used_capacity.get(route, 0)

    def observe_supply(self, source: str, destination: str) -> SupplyObservation:
        """Read one route's dispatch inputs for a trusted logistics planner."""
        with self._lock:
            state = self._state
            edge = self._supply_edge(state, source, destination)
            return SupplyObservation(
                state.tick, source, destination, state.stocks.get(source, 0),
                self._remaining_supply_capacity(state, edge),
                edge.days,
            )

    def observe_supply_route(self, nodes: tuple[str, ...]) -> MultiHopSupplyObservation:
        """Read a fixed route in one committed snapshot for trusted planning."""
        _validate_route_nodes(nodes)
        with self._lock:
            hops = tuple(self.observe_supply(source, target)
                         for source, target in zip(nodes, nodes[1:]))
            return MultiHopSupplyObservation(self._state.tick, hops[0].available_stock, hops)

    def submit_multi_hop_supply(self, proposal: MultiHopSupplyProposal) -> None:
        """Dispatch a whole shipment, charging capacity only on the first edge."""
        if type(proposal) is not MultiHopSupplyProposal:
            raise ValidationError("expected a MultiHopSupplyProposal")
        with self._transition() as state:
            if proposal.observed_tick != state.tick:
                raise ValidationError("supply proposal tick does not match current tick")
            edges = tuple(self._supply_edge(state, source, target)
                          for source, target in zip(proposal.nodes, proposal.nodes[1:]))
            amount = proposal.amount
            if any(type(edge.days) is not int or type(edge.daily_capacity) is not int for edge in edges):
                raise ValidationError("multi-hop edges require integer travel days and capacity")
            if any(amount > edge.daily_capacity for edge in edges):
                raise ValidationError("shipment exceeds full daily capacity on its route")
            first = edges[0]
            if state.stocks.get(first.source, 0) < amount:
                raise ValidationError("insufficient stock")
            route = (first.source, first.target)
            used = state.used_capacity.get(route, 0)
            if amount > self._remaining_supply_capacity(state, first):
                raise ValidationError("route capacity exceeded")
            shipment = RoutedShipment(proposal.nodes, amount, len(state.events), 1, state.tick + first.days)
            state.stocks[first.source] -= amount
            state.used_capacity[route] = used + amount
            state.routed_shipments.append(shipment)
            state.events.append(Event(
                state.tick, "multi_hop_dispatched", None,
                {"observed_tick": proposal.observed_tick, "nodes": list(proposal.nodes), "amount": amount},
                {"arrival_tick": shipment.arrival_tick, "dispatch_sequence": shipment.dispatch_sequence},
                "logistics.multi_hop.dispatch.v1",
            ))

    def submit_supply(self, proposal: SupplyProposal) -> None:
        """Check the observation tick, then validate live stock and route capacity.

        Earlier dispatches in the same tick may change both limits.
        """
        if type(proposal) is not SupplyProposal:
            raise ValidationError("expected a SupplyProposal")
        with self._lock:
            if proposal.observed_tick != self._state.tick:
                raise ValidationError("supply proposal tick does not match current tick")
            self.move_supply(proposal.source, proposal.destination, proposal.amount)

    def move_supply(self, source: str, destination: str, amount: int) -> None:
        """Dispatch supply over one directed edge, obeying daily capacity."""
        if type(amount) is not int or amount <= 0:
            raise ValidationError("transfer must be a positive integer")
        with self._transition() as state:
            edge = self._supply_edge(state, source, destination)
            if state.stocks.get(source, 0) < amount:
                raise ValidationError("insufficient stock")
            route = (source, destination)
            used = state.used_capacity.get(route, 0)
            if amount > self._remaining_supply_capacity(state, edge):
                raise ValidationError("route capacity exceeded")
            sequence = len(state.events)
            delivery = Delivery(source, destination, amount, state.tick + edge.days, sequence)
            state.stocks[source] -= amount
            state.in_transit.append(delivery)
            state.used_capacity[route] = used + amount
            state.events.append(Event(
                state.tick, "supply_dispatched", None,
                {"source": source, "destination": destination, "amount": amount},
                {"arrival_tick": delivery.arrival_tick, "dispatch_sequence": sequence},
                "logistics.dispatch.v1",
            ))

    def consume_supply(self, request: SupplyConsumptionRequest) -> SupplyConsumptionResult:
        """Resolve an all-or-nothing consumption request from trusted code."""
        if type(request) is not SupplyConsumptionRequest:
            raise ValidationError("expected a SupplyConsumptionRequest")
        with self._transition() as state:
            if request.observed_tick != state.tick:
                raise ValidationError("consumption request tick does not match current tick")
            formation = state.formations.get(request.formation_id)
            if formation is None:
                raise ValidationError("unknown formation")
            if formation.owner != request.actor:
                raise AuthorityError("actor does not own formation")
            if any(m.formation_id == formation.id for m in state.movements):
                raise ValidationError("formation is in transit")

            result = self._consume_at(state, formation.location, request.amount)
            state.events.append(Event(
                state.tick, "supply_consumption_resolved", request.actor,
                asdict(request), asdict(result), "logistics.consumption.v1",
            ))
        return result

    @staticmethod
    def _consume_at(state: State, location: str, amount: int) -> SupplyConsumptionResult:
        available = state.stocks.get(location, 0)
        if available < amount:
            return SupplyConsumptionResult("shortage", location, available, 0)
        state.stocks[location] -= amount
        return SupplyConsumptionResult("consumed", location, available, amount)

    def _resolve_supply_production(
        self, state: State, proposals: tuple[SupplyProductionProposal, ...],
    ) -> None:
        rates = {rate["entity_id"]: rate for rate in self._daily_supply_production}
        if not rates and not proposals:
            return
        used_ids = {event.inputs.get("proposal_id") for event in state.events
                    if event.kind == "supply_produced"}
        by_location = {}
        for proposal in proposals:
            if type(proposal) is not SupplyProductionProposal:
                raise ValidationError("expected a typed supply production proposal")
            if proposal.proposal_id.startswith(BUILTIN_PRODUCTION_PREFIX):
                raise ValidationError("reserved production proposal ID")
            if proposal.location in by_location:
                raise ValidationError("duplicate production location for tick")
            by_location[proposal.location] = proposal
        for rate in self._daily_supply_production:
            location = rate["entity_id"]
            if location not in by_location:
                by_location[location] = SupplyProductionProposal(
                    f"{BUILTIN_PRODUCTION_PREFIX}{state.tick}:{location}", state.tick - 1,
                    state.tick, Submodel.INDUSTRY.value, location, rate["value"],
                    rate["input_id"], rate["version"], rate["source_id"],
                )
        for location, proposal in sorted(by_location.items()):
            if proposal.producer != Submodel.INDUSTRY.value:
                raise AuthorityError("production proposal producer does not match industry")
            if proposal.observed_tick != state.tick - 1 or proposal.tick != state.tick:
                raise ValidationError("stale or future production proposal")
            if proposal.proposal_id in used_ids:
                raise ValidationError("duplicate production proposal ID")
            rate = rates.get(location)
            if rate is None or (
                proposal.input_id, proposal.input_version, proposal.source_id
            ) != (rate["input_id"], rate["version"], rate["source_id"]):
                raise ValidationError("production proposal does not match configured provenance")
            if proposal.amount > rate["value"]:
                raise ValidationError("production amount exceeds configured daily rate")
            used_ids.add(proposal.proposal_id)
            if proposal.amount:
                state.stocks[proposal.location] = state.stocks.get(proposal.location, 0) + proposal.amount
            state.events.append(Event(
                proposal.tick, "supply_produced", Submodel.INDUSTRY.value,
                asdict(proposal), {"produced": proposal.amount}, SUPPLY_PRODUCTION_RULE,
            ))

    def _resolve_daily_demand(self, state: State) -> None:
        moving = {movement.formation_id for movement in state.movements}
        for rate in self._daily_demand:
            formation_id = rate["entity_id"]
            amount = rate["value"]
            if amount == 0 or formation_id in moving:
                continue
            formation = state.formations[formation_id]
            result = self._consume_at(state, formation.location, amount)
            state.events.append(Event(
                state.tick, "daily_supply_demand_resolved", formation.owner,
                {"formation_id": formation_id, "amount": amount, "input_id": rate["input_id"],
                 "input_version": rate["version"], "source_id": rate["source_id"]},
                asdict(result), DAILY_DEMAND_RULE,
            ))

    def advance(self) -> None:
        """Advance a day and atomically commit the kernel and scheduled updates."""
        self._advance(())

    def advance_with_supply_production(
        self, producer: Submodel, proposals: tuple[SupplyProductionProposal, ...],
    ) -> None:
        """Advance with an industry batch. The trusted host supplies the producer."""
        if producer is not Submodel.INDUSTRY:
            raise AuthorityError("only the trusted industry submodel may submit production")
        if type(proposals) is not tuple:
            raise ValidationError("production batch must be a tuple")
        self._advance(proposals)

    def _advance(self, proposals: tuple[SupplyProductionProposal, ...]) -> None:
        with self._transition() as state:
            state.tick += 1
            state.used_capacity.clear()
            self._deliver_supply(state)
            self._progress_routed_shipments(state)
            self._arrive_formations(state)
            self._execute_orders(state)
            self._resolve_supply_production(state, proposals)
            self._resolve_daily_demand(state)
            if state.scheduler is not None:
                self._advance_submodels(state)

    @staticmethod
    def _advance_submodels(state: State) -> None:
        scheduler = state.scheduler
        tick = state.tick
        due = scheduler.schedule.due(tick)
        rules = dict(scheduler.transitions)
        counters = dict(scheduler.counters)

        # Observation. Each due module gets its configured counter and mature inbox.
        delivered = sorted(
            (message for message in scheduler.pending
             if message.recipient in due and message.effective_tick <= tick),
            key=lambda message: (message.effective_tick, message.sequence),
        )
        inboxes = {module: [] for module in due}
        for message in delivered:
            inboxes[message.recipient].append(message)
        observations = {module: counters[rules[module].counter] for module in due}

        # Proposal. A configured source contributes its latest delivered observation.
        proposals = {}
        for module in due:
            rule = rules[module]
            increments = 0
            observed = 0
            for message in inboxes[module]:
                if message.kind is MessageKind.FUTURE_INCREMENT:
                    increments += message.value
                elif message.sender is rule.observation_source:
                    observed = message.value
            proposals[module] = observations[module] + rule.increment + increments + observed

        # Validation. Conflicting writes are rejected as a group, regardless of order.
        writers = Counter(rules[module].counter for module in due)
        rejected = {}
        for module, value in proposals.items():
            if writers[rules[module].counter] > 1:
                rejected[module] = "conflicting_write"
            elif value < 0:
                raise ValidationError(f"{module.value} proposed a negative counter")

        # Commit to the tick draft. Rejections consume the inbox but send no messages.
        consumed = {message.sequence for message in delivered}
        pending = [message for message in scheduler.pending if message.sequence not in consumed]
        outgoing = []
        sequence = scheduler.next_sequence
        for module, value in proposals.items():
            if module in rejected:
                continue
            rule = rules[module]
            counters[rule.counter] = value
            for request in rule.outbox:
                message = DelayedMessage(
                    module, request.recipient, tick, tick + request.delay, sequence, request.kind,
                    observations[module] if request.kind is MessageKind.OBSERVATION else request.increment,
                )
                sequence += 1
                outgoing.append(message)
        state.scheduler = replace(scheduler, counters=tuple(sorted(counters.items())),
                                  pending=tuple(pending + outgoing), next_sequence=sequence)

        # Event emission. The enclosing transaction publishes the draft and ledger together.
        for message in delivered:
            state.events.append(Event(tick, "message_delivered", message.recipient.value,
                                      asdict(message), {}, "scheduler.delivery.v1"))
        for module, value in proposals.items():
            counter = rules[module].counter
            inputs = {"counter": counter, "previous_value": observations[module]}
            if module in rejected:
                state.events.append(Event(tick, "submodel_rejected", module.value, inputs,
                                          {"reason": rejected[module]}, "scheduler.conflict.v1"))
            else:
                state.events.append(Event(tick, "submodel_committed", module.value, inputs,
                                          {"value": value}, "scheduler.counter.v1"))
        for message in outgoing:
            state.events.append(Event(tick, "message_dispatched", message.sender.value, {},
                                      asdict(message), "scheduler.dispatch.v1"))

    @staticmethod
    def _deliver_supply(state: State) -> None:
        pending = []
        for delivery in state.in_transit:
            if delivery.arrival_tick > state.tick:
                pending.append(delivery)
                continue
            stock = state.stocks.get(delivery.destination, 0) + delivery.amount
            state.stocks[delivery.destination] = stock
            state.events.append(Event(state.tick, "supply_arrived", None, asdict(delivery),
                                      {"destination_stock": stock}, "logistics.arrival.v1"))
        state.in_transit = pending

    def _progress_routed_shipments(self, state: State) -> None:
        pending = []
        for shipment in sorted(state.routed_shipments, key=lambda item: item.dispatch_sequence):
            arrival = shipment.arrival_tick
            if arrival is not None and arrival > state.tick:
                pending.append(shipment)
                continue
            inputs = {"dispatch_sequence": shipment.dispatch_sequence, "amount": shipment.amount}
            index = shipment.next_node
            if arrival is not None:
                node = shipment.nodes[index]
                if index == len(shipment.nodes) - 1:
                    stock = state.stocks.get(node, 0) + shipment.amount
                    state.stocks[node] = stock
                    state.events.append(Event(
                        state.tick, "multi_hop_delivered", None, inputs,
                        {"location": node, "destination_stock": stock}, "logistics.multi_hop.delivery.v1",
                    ))
                    continue
                state.events.append(Event(
                    state.tick, "multi_hop_arrived", None, inputs, {"location": node},
                    "logistics.multi_hop.arrival.v1",
                ))
                index += 1
            route = (shipment.nodes[index - 1], shipment.nodes[index])
            edge = self._supply_edge(state, *route)
            used = state.used_capacity.get(route, 0)
            hop = {"source": edge.source, "destination": edge.target}
            remaining = self._remaining_supply_capacity(state, edge)
            if shipment.amount > remaining:
                pending.append(replace(shipment, next_node=index, arrival_tick=None))
                state.events.append(Event(
                    state.tick, "multi_hop_waited", None, inputs,
                    {**hop, "remaining_capacity": remaining}, "logistics.multi_hop.wait.v1",
                ))
                continue
            arrival = state.tick + edge.days
            state.used_capacity[route] = used + shipment.amount
            pending.append(replace(shipment, next_node=index, arrival_tick=arrival))
            state.events.append(Event(
                state.tick, "multi_hop_entered", None, inputs,
                {**hop, "arrival_tick": arrival}, "logistics.multi_hop.entry.v1",
            ))
        state.routed_shipments = pending

    @staticmethod
    def _arrive_formations(state: State) -> None:
        pending = []
        for movement in state.movements:
            if movement.arrival_tick > state.tick:
                pending.append(movement)
                continue
            unit = state.formations[movement.formation_id]
            state.formations[unit.id] = replace(unit, location=movement.destination)
            state.events.append(Event(state.tick, "movement_arrived", None, asdict(movement),
                                      {"location": movement.destination}, "movement.arrival.v1"))
        state.movements = pending

    @staticmethod
    def _execute_orders(state: State) -> None:
        due, pending = [], []
        for entry in state.pending_orders:
            (due if entry[0] <= state.tick else pending).append(entry)
        state.pending_orders = pending
        if not due:
            return
        edges = {(e.source, e.target): e for e in state.edges}
        moving = {movement.formation_id for movement in state.movements}
        for tick, sequence, action in sorted(due, key=lambda entry: (entry[0], entry[1])):
            unit = state.formations.get(action.formation_id)
            edge = edges.get((unit.location, action.destination)) if unit else None
            inputs = {**asdict(action), "order_sequence": sequence, "execution_tick": tick}
            reason = None
            if unit is None or unit.owner != action.actor:
                reason = "no_authority"
            elif unit.id in moving:
                reason = "already_in_transit"
            elif edge is None:
                reason = "no_route"
            if reason:
                state.events.append(Event(state.tick, "order_rejected", action.actor, inputs,
                                          {"reason": reason}, "command.validate.v1"))
                continue
            movement = Movement(unit.id, unit.location, action.destination,
                                state.tick + edge.days, sequence)
            state.movements.append(movement)
            moving.add(unit.id)
            state.events.append(Event(state.tick, "movement_started", action.actor, inputs,
                                      asdict(movement), "movement.start.v1"))
