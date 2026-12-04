"""Small, deterministic and auditable M1 kernel.

All quantities are *abstract integer units*, not inferred historical figures.
An action is queued for delivery on a later tick; the engine checks the issuing
actor's authority against the recipient formation when it executes the order.

There is deliberately NO combat formula, economic model, or political obedience
probability yet. Independent troop compliance is a research problem, not a random
number chosen for game balance.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from typing import Literal, TextIO
import hashlib
import json
from random import Random

OrderKind = Literal["move", "transfer"]
EventKind = Literal["order_queued", "order_rejected", "order_executed", "movement_started", "movement_arrived", "delivery"]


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
        if (not self.actor or not self.formation_id or not self.destination
                or self.kind != "move" or self.dispatch_delay < 1):
            raise ValidationError("unsupported or invalid action")


@dataclass(frozen=True)
class Delivery:
    source: str
    destination: str
    amount: int
    arrival_tick: int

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

    def __post_init__(self):
        if not self.formation_id or not self.source or not self.destination or self.source == self.destination or self.arrival_tick < 1:
            raise ValidationError("invalid movement")


@dataclass(frozen=True)
class Event:
    tick: int
    kind: EventKind
    details: tuple[str, ...]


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

    def verify(self) -> None:
        if self.tick < 0 or any(v < 0 for v in self.stocks.values()):
            raise InvariantError("negative tick or stock")
        if any(f.troops < 0 for f in self.formations.values()):
            raise InvariantError("negative troop count")
        if any(d.amount < 0 or d.arrival_tick <= self.tick for d in self.in_transit):
            raise InvariantError("invalid in-transit stock")
        if any(m.arrival_tick <= self.tick or m.formation_id not in self.formations for m in self.movements):
            raise InvariantError("invalid formation movement")
        if len({m.formation_id for m in self.movements}) != len(self.movements):
            raise InvariantError("duplicate formation movement")
        if any(t <= self.tick for t, _, _ in self.pending_orders):
            raise InvariantError("overdue pending order")

    def total_supply(self) -> int:
        return sum(self.stocks.values()) + sum(d.amount for d in self.in_transit)

    def digest(self) -> str:
        """Stable hash of state and audit log for reproducibility checks."""
        payload = {
            "tick": self.tick,
            "formations": [(k, vars(v)) for k, v in sorted(self.formations.items())],
            "stocks": sorted(self.stocks.items()),
            "edges": [vars(e) for e in self.edges],
            "pending": [(t, seq, vars(a)) for t, seq, a in self.pending_orders],
            "deliveries": [vars(d) for d in self.in_transit],
            "movements": [vars(m) for m in self.movements],
            "events": [vars(e) for e in self.events],
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


class Simulation:
    def __init__(self, state: State, *, seed: int = 0):
        state.verify()
        if type(seed) is not int:
            raise ValidationError("simulation seed must be an integer")
        self.state = state
        self._seed = seed
        self._random_streams: dict[str, Random] = {}
        self._next_sequence = max((seq for _, seq, _ in state.pending_orders), default=-1) + 1
        self._used_capacity: dict[tuple[int, str, str], int] = {}

    def random_stream(self, name: str) -> Random:
        """Return the simulation-local generator for a stable module or policy name."""
        if not isinstance(name, str) or not name:
            raise ValidationError("random stream name must be a non-empty string")
        if name not in self._random_streams:
            stream_key = json.dumps([self._seed, name], ensure_ascii=True).encode("ascii")
            stream_seed = int.from_bytes(hashlib.sha256(stream_key).digest(), "big")
            self._random_streams[name] = Random(stream_seed)
        return self._random_streams[name]

    def write_ledger(self, destination: TextIO, *, run_id: str, scenario_id: str) -> None:
        """Write the ordered event history and run metadata as versioned JSON."""
        for label, identifier in (("run_id", run_id), ("scenario_id", scenario_id)):
            if not isinstance(identifier, str) or not identifier.strip():
                raise ValidationError(f"{label} must be a non-empty string")
        payload = {
            "schema_version": 1,
            "run_id": run_id,
            "scenario_id": scenario_id,
            "seed": self._seed,
            "rng_streams": sorted(self._random_streams),
            "tick": self.state.tick,
            "state_digest": self.state.digest(),
            "events": [asdict(event) for event in self.state.events],
        }
        json.dump(payload, destination, sort_keys=True, indent=2)
        destination.write("\n")

    def observe(self, actor: str) -> dict:
        """Least-privilege observation: only an actor's own formations.

        Stocks and edges are intentionally omitted until visibility rules are
        specified. Future intelligence-sharing must be explicit, not implicit.
        """
        return {
            "tick": self.state.tick,
            "formations": {
                k: {"location": v.location, "troops": v.troops,
                    "movement": next(({"destination": m.destination, "arrival_tick": m.arrival_tick}
                                      for m in self.state.movements if m.formation_id == k), None)}
                for k, v in sorted(self.state.formations.items()) if v.owner == actor
            },
        }

    def submit_policy_order(
        self, actor: str, decide: Callable[[dict], Action | None]
    ) -> None:
        """Ask a trusted policy for one order using a detached actor observation."""
        order = decide(self.observe(actor))
        if order is None:
            return
        if not isinstance(order, Action):
            raise ValidationError("policy must return an Action or None")
        if order.actor != actor:
            raise AuthorityError("policy cannot issue orders as another actor")
        self.submit(order)

    def submit(self, order: Action) -> None:
        # Validate against current authority as well as against authority on
        # execution (ownership could change meanwhile).
        unit = self.state.formations.get(order.formation_id)
        if unit is None or unit.owner != order.actor:
            raise AuthorityError("actor cannot command this formation")
        if any(m.formation_id == order.formation_id for m in self.state.movements):
            raise ValidationError("formation already in transit")
        if not any(e.source == unit.location and e.target == order.destination
                   for e in self.state.edges):
            raise ValidationError("no direct movement edge")
        arrival = self.state.tick + order.dispatch_delay
        self.state.pending_orders.append((arrival, self._next_sequence, order))
        self._next_sequence += 1
        self.state.events.append(Event(self.state.tick, "order_queued",
                                       (order.actor, order.formation_id, str(arrival))))
        self.state.verify()

    def move_supply(self, source: str, destination: str, amount: int) -> None:
        """Dispatch supply over one directed edge, obeying tick capacity.

        Supply cannot be transshipped until it arrives. No source produces
        supply automatically and no supply is removed except by this transfer.
        """
        if amount <= 0:
            raise ValidationError("transfer must be positive")
        edge = next((e for e in self.state.edges
                     if e.source == source and e.target == destination), None)
        if edge is None:
            raise ValidationError("no supply route")
        if self.state.stocks.get(source, 0) < amount:
            raise ValidationError("insufficient stock")
        key = (self.state.tick, source, destination)
        used = self._used_capacity.get(key, 0)
        if used + amount > edge.daily_capacity:
            raise ValidationError("route capacity exceeded")
        before = self.state.total_supply()
        self.state.stocks[source] -= amount
        self.state.in_transit.append(
            Delivery(source, destination, amount, self.state.tick + edge.days)
        )
        self._used_capacity[key] = used + amount
        self.state.events.append(Event(self.state.tick, "delivery",
                                       ("dispatched", source, destination, str(amount))))
        if self.state.total_supply() != before:
            raise InvariantError("supply not conserved")
        self.state.verify()

    def advance(self) -> None:
        """Advance one discrete day, commit delivered stocks and orders."""
        before = self.state.total_supply()
        self.state.tick += 1
        arrived = [d for d in self.state.in_transit if d.arrival_tick <= self.state.tick]
        self.state.in_transit = [d for d in self.state.in_transit
                                 if d.arrival_tick > self.state.tick]
        for d in arrived:
            self.state.stocks[d.destination] = self.state.stocks.get(d.destination, 0) + d.amount
            self.state.events.append(Event(self.state.tick, "delivery",
                                           ("arrived", d.source, d.destination, str(d.amount))))

        # Resolve arrivals before processing newly delivered orders.
        arrivals = [m for m in self.state.movements if m.arrival_tick <= self.state.tick]
        self.state.movements = [m for m in self.state.movements if m.arrival_tick > self.state.tick]
        for m in arrivals:
            unit = self.state.formations[m.formation_id]
            self.state.formations[unit.id] = replace(unit, location=m.destination)
            self.state.events.append(Event(self.state.tick, "movement_arrived",
                                           (unit.id, m.source, m.destination)))

        due = sorted((x for x in self.state.pending_orders if x[0] <= self.state.tick),
                     key=lambda x: (x[0], x[1]))
        self.state.pending_orders = [x for x in self.state.pending_orders
                                     if x[0] > self.state.tick]
        for _, _, a in due:
            unit = self.state.formations.get(a.formation_id)
            if unit is None or unit.owner != a.actor:
                self.state.events.append(Event(self.state.tick, "order_rejected",
                                               (a.actor, a.formation_id, "no_authority")))
                continue
            if any(m.formation_id == unit.id for m in self.state.movements):
                self.state.events.append(Event(self.state.tick, "order_rejected",
                                               (a.actor, a.formation_id, "already_in_transit")))
                continue
            edge = next((e for e in self.state.edges if e.source == unit.location
                         and e.target == a.destination), None)
            if edge is None:
                self.state.events.append(Event(self.state.tick, "order_rejected",
                                               (a.actor, a.formation_id, "no_route")))
                continue
            # Edge.days is the physical travel time after the delayed order arrives.
            # During movement the formation remains at its last reported origin
            # and is marked in transit; it is not operationally at the destination.
            self.state.movements.append(Movement(unit.id, unit.location,
                                                 a.destination, self.state.tick + edge.days))
            self.state.events.append(Event(self.state.tick, "movement_started",
                                           (a.actor, a.formation_id, unit.location,
                                            a.destination, str(self.state.tick + edge.days))))
        self.state.verify()
        if self.state.total_supply() != before:
            raise InvariantError("supply not conserved")
