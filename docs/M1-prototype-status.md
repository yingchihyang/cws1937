# M1 Kernel Prototype — Implementation Status

The kernel models delayed formation orders, directed supply transfers, and
formation transit in abstract units. It conserves supply and troops across
committed transitions. The test fixtures use synthetic inputs.

## Policy trust boundary

`Simulation.submit_policy_order(actor, decide)` runs trusted Python in the
engine process. It passes a detached observation and accepts one `Action` or
`None`. A callback with a captured engine reference still has host privileges
and can call other engine APIs. `Simulation.state` returns a detached snapshot,
including the event payloads, and construction copies the supplied initial state.

An external policy host exchanges UTF-8 JSON with the engine. A trusted
transport obtains request bytes from `simulation.policy_observation(actor)`.
The v1 request contains `schema_version`, `actor_id`, and `observation` with
the tick and only that actor's formations and known movements. The transport
binds the actor to its authenticated session and submits response bytes to
`simulation.submit_policy_proposal(actor, response)`. A v1 response contains
`schema_version`, the observed `tick`, and an `action` object or null for
abstention. An action carries `formation_id`, `destination`, `kind` (currently
`move`), and integer `dispatch_delay` of at least one day. The engine stamps the
actor from the transport, rejects malformed or stale replies, and validates
orders through the ordinary authority, transit, route, and delay checks.
The submission API takes bytes and has no policy execution hook.

Deploy policy code under a separate security principal or sandbox with only
the observation/proposal channel and the resources the policy needs. The host
must enforce its own time and resource limits, including bounded response reads
and deterministic proposal delivery order. A subprocess under the engine's
account can inherit access to engine files and credentials. The process
round-trip test verifies the wire contract using a controlled worker.

## Transactions and scheduling

Each submission, supply dispatch, or daily advance stages changes in a draft.
A transition publishes the world, queues, capacities, and events together after
validation and supply and troop conservation checks. A failed operation leaves
the previous snapshot intact. Calls serialize within a simulation.

Within a day, supply dispatches consume capacity in successful call order.
Advance resets route capacity for the new tick, then delivers supply and
formation arrivals in recorded dispatch/start order. Due orders run by
`(execution_tick, order_sequence)` and recheck command authority and routes.
The first valid order to start a formation moving claims it. Later competing
orders receive an explicit rejection. A same-day arrival can make a formation
eligible before its due order is processed. Delivery dates and command dates
are independently configured. Cadences for slower submodels remain open.

## Checkpoints and event ledgers

`Simulation.checkpoint()` returns a JSON-compatible v1 snapshot.
`Simulation.from_checkpoint(snapshot)` restores the world, daily capacity,
queue sequence, and all initialized RNG streams, including their MT19937
positions and cached Gaussian values. `Simulation.digest()` hashes the
canonical checkpoint with SHA-256. `State.digest()` hashes the world and its
audit history. Use the same kernel and compatible Python RNG implementation
for exact replay. Serialize trusted RNG draws with transitions and checkpoint
operations. The current kernel transitions consume no draws.

`Simulation.write_ledger(file, run_id=..., scenario_id=..., scenario_inputs=...)`
exports ledger v2. Each event contains `sequence`, `run_id`, `tick`,
`event_type`, `actor_id`, `inputs`, `outputs`, `source_or_rule_id`, and
`rng_stream`. Sequence is zero-based in committed event order. System events
use a null actor and deterministic events use a null RNG stream. Rule IDs
identify the version of the modeled rule. Inputs and outputs are named JSON
objects with typed values. Order and shipment references connect dispatch,
resolution, and arrival. Ledger v1 exports remain archival records.

Pass scenario input provenance as a list of JSON objects with input identifiers,
versions, source IDs, provenance classes, confidence, and method. Record
applicable units, validity dates, and uncertainty with those inputs. The caller
supplies the provenance. Retain the initial v1 checkpoint alongside the input
manifest. `Simulation.replay_ledger(initial_checkpoint, ledger)` replays
submissions, dispatches, and daily advances, then verifies the resulting world
and event history against the ledger. It resumes external RNG consumption from
the final checkpoint.

`Simulation.save_ledger(path, ...)` writes and syncs a sibling temporary file
before atomically replacing the destination. On POSIX it also syncs the parent
directory. This persists a complete snapshot when called. Stream export leaves
file durability to the caller. If recovery across an interruption is required,
the run driver must choose when to save, retain the initial checkpoint, and
retain any inputs submitted after the most recent durable save.

## Remaining acceptance work for Issue #4

- Deploy and verify an isolated policy host for untrusted agents.
- Define independent cadences and cross-module resolution for slower
  submodels once their transition contracts exist.
- Supply actual scenario manifests with versioned inputs and source-linked
  provenance when historical scenario data is available.

Formation traffic capacity, combat, political compliance, historical scenario
data, and calibrated parameters remain follow-on roadmap work.

## Running tests

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
```
