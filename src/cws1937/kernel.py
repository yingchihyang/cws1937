"""Small, deterministic and auditable M1 kernel.

All quantities are *abstract integer units*, not inferred historical figures.
An action is queued for delivery on a later tick; the engine checks the issuing
actor's authority against the recipient formation when it executes the order.

There is deliberately NO combat formula, economic model, or political obedience
probability yet. Independent troop compliance is a research problem, not a random
number chosen for game balance.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from typing import Literal, TextIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
import os
import hashlib
import json
from random import Random

OrderKind = Literal["move"]
CHECKPOINT_VERSION = 1
LEDGER_VERSION = 2
POLICY_VERSION = 1
MAX_PROPOSAL_BYTES = 4096
EventKind = Literal["order_queued", "order_rejected", "movement_started", "movement_arrived", "supply_dispatched", "supply_arrived"]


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
class Event:
    tick: int
    kind: EventKind
    actor_id: str | None
    inputs: dict[str, str | int | None]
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

    def total_supply(self) -> int:
        return sum(self.stocks.values()) + sum(d.amount for d in self.in_transit)

    def digest(self) -> str:
        """Stable hash of state and audit log for reproducibility checks."""
        return _digest(self._record())

    def _record(self) -> dict:
        return {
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


def _canonical_json(record: dict) -> bytes:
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


class Simulation:
    def __init__(self, state: State, *, seed: int = 0):
        if type(seed) is not int:
            raise ValidationError("simulation seed must be an integer")
        self._state = deepcopy(state)
        # States assembled by older callers can supply pending orders without
        # supplying a sequence counter.
        self._state.next_sequence = max(
            self._state.next_sequence,
            max((seq + 1 for _, seq, _ in self._state.pending_orders), default=0),
        )
        self._state.verify()
        self._seed = seed
        self._random_streams: dict[str, Random] = {}
        self._lock = RLock()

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
            )
            yield draft
            draft.verify()
            if draft.total_supply() != current.total_supply():
                raise InvariantError("supply not conserved")
            if sum(f.troops for f in draft.formations.values()) != sum(
                    f.troops for f in current.formations.values()):
                raise InvariantError("troops not conserved")
            self._state = draft

    def random_stream(self, name: str) -> Random:
        """Return a simulation-local generator for trusted, serialized callers."""
        if type(name) is not str or not name:
            raise ValidationError("random stream name must be a non-empty string")
        with self._lock:
            if name not in self._random_streams:
                stream_key = json.dumps([self._seed, name], ensure_ascii=True).encode("ascii")
                stream_seed = int.from_bytes(hashlib.sha256(stream_key).digest(), "big")
                self._random_streams[name] = Random(stream_seed)
            return self._random_streams[name]

    def checkpoint(self) -> dict:
        """Return a detached JSON-compatible simulation snapshot."""
        with self._lock:
            streams = {}
            for name, stream in self._random_streams.items():
                version, words, cached = stream.getstate()
                streams[name] = [version, list(words), cached]
            return {
                "schema_version": CHECKPOINT_VERSION,
                "state": self._state._record(),
                "rng": {
                    "algorithm": "python-mt19937",
                    "seed": self._seed,
                    "streams": streams,
                },
            }

    def digest(self) -> str:
        """Hash the versioned world, scheduler, event history and RNG state."""
        return _digest(self.checkpoint())

    @classmethod
    def from_checkpoint(cls, checkpoint: dict) -> Simulation:
        """Resume from a versioned checkpoint produced by this kernel."""
        try:
            if checkpoint["schema_version"] != CHECKPOINT_VERSION:
                raise ValidationError("unsupported checkpoint version")
            world = checkpoint["state"]
            rng = checkpoint["rng"]
            if rng["algorithm"] != "python-mt19937":
                raise ValidationError("unsupported RNG algorithm")
            state = State(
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
            )
            sim = cls(state, seed=rng["seed"])
            for name, record in rng["streams"].items():
                sim.random_stream(name).setstate(_rng_state(record))
            if _canonical_json(sim.checkpoint()) != _canonical_json(checkpoint):
                raise ValidationError("noncanonical checkpoint contents")
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, InvariantError) as error:
            raise ValidationError(f"invalid checkpoint: {error}") from error
        return sim

    def _ledger(self, run_id: str, scenario_id: str, scenario_inputs: list[dict] | None) -> dict:
        for label, identifier in (("run_id", run_id), ("scenario_id", scenario_id)):
            if not isinstance(identifier, str) or not identifier.strip():
                raise ValidationError(f"{label} must be a non-empty string")
        checkpoint = self.checkpoint()
        state = checkpoint["state"]
        return {
            "schema_version": LEDGER_VERSION,
            "run_id": run_id,
            "scenario_id": scenario_id,
            "scenario_inputs": deepcopy(scenario_inputs) if scenario_inputs is not None else [],
            "tick": state["tick"],
            "simulation_digest": _digest(checkpoint),
            "checkpoint": checkpoint,
            "events": [
                {"run_id": run_id, "sequence": sequence, "event_type": event["kind"],
                 **{key: value for key, value in event.items() if key != "kind"}}
                for sequence, event in enumerate(state["events"])
            ],
        }

    def write_ledger(self, destination: TextIO, *, run_id: str, scenario_id: str,
                     scenario_inputs: list[dict] | None = None) -> None:
        """Export a versioned JSON ledger to a caller-managed stream."""
        payload = self._ledger(run_id, scenario_id, scenario_inputs)
        destination.write(json.dumps(payload, sort_keys=True, indent=2, allow_nan=False) + "\n")

    def save_ledger(self, destination: Path, *, run_id: str, scenario_id: str,
                    scenario_inputs: list[dict] | None = None) -> None:
        """Atomically publish a complete ledger to a local filesystem path."""
        destination = Path(destination)
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                    delete=False) as file:
                temporary = Path(file.name)
                self.write_ledger(file, run_id=run_id, scenario_id=scenario_id,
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

    @classmethod
    def replay_ledger(cls, initial_checkpoint: dict, ledger: dict) -> Simulation:
        """Re-run M1 transitions from an input snapshot and verify the audit trail."""
        try:
            if ledger["schema_version"] != LEDGER_VERSION:
                raise ValidationError("unsupported ledger version")
            final = cls.from_checkpoint(ledger["checkpoint"])
            metadata = (ledger["run_id"], ledger["scenario_id"], ledger["scenario_inputs"])
            if _canonical_json(final._ledger(*metadata)) != _canonical_json(ledger):
                raise ValidationError("ledger does not match final checkpoint")
            replay = cls.from_checkpoint(initial_checkpoint)
            if replay._seed != final._seed or replay._state.tick > final._state.tick:
                raise ValidationError("initial checkpoint seed or tick does not match ledger")
            history = final._state.events
            prefix = replay._state.events
            if history[:len(prefix)] != prefix:
                raise ValidationError("initial checkpoint history does not match ledger")
            for event in history[len(prefix):]:
                if event.kind not in ("order_queued", "supply_dispatched"):
                    continue
                if not replay._state.tick <= event.tick <= final._state.tick:
                    raise ValidationError("invalid ledger command tick")
                while replay._state.tick < event.tick:
                    replay.advance()
                if event.kind == "order_queued":
                    replay.submit(Action(**event.inputs))
                else:
                    replay.move_supply(**event.inputs)
            while replay._state.tick < final._state.tick:
                replay.advance()
            if replay._state.digest() != final._state.digest():
                raise ValidationError("replayed state or events do not match ledger")
        except (AttributeError, KeyError, TypeError, ValueError, InvariantError) as error:
            raise ValidationError(f"invalid replay: {error}") from error
        # M1 transitions consume no draws. Resume trusted callers' streams
        # from their recorded positions after auditing the world transitions.
        return final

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

    def submit_policy_proposal(self, actor: str, proposal: bytes) -> None:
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
            if response["tick"] != self._state.tick:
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

    def move_supply(self, source: str, destination: str, amount: int) -> None:
        """Dispatch supply over one directed edge, obeying daily capacity."""
        if type(amount) is not int or amount <= 0:
            raise ValidationError("transfer must be a positive integer")
        with self._transition() as state:
            edge = next((e for e in state.edges if (e.source, e.target) == (source, destination)), None)
            if edge is None:
                raise ValidationError("no supply route")
            if state.stocks.get(source, 0) < amount:
                raise ValidationError("insufficient stock")
            route = (source, destination)
            used = state.used_capacity.get(route, 0)
            if used + amount > edge.daily_capacity:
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

    def advance(self) -> None:
        """Advance a day, resolving supply, formation arrivals, then due orders."""
        with self._transition() as state:
            state.tick += 1
            state.used_capacity.clear()
            self._deliver_supply(state)
            self._arrive_formations(state)
            self._execute_orders(state)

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
