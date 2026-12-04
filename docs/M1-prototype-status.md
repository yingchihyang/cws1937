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

For untrusted code, configure a dedicated Linux worker through
`cws1937.policy_host.IsolatedPolicyHost(simulation, actor, rootfs, command)`.
The trusted run driver chooses the actor, root filesystem and command.
`host.run()` launches one Bubblewrap process per observation, with separate
user, PID, network and IPC namespaces, dropped capabilities, a cleared
environment and a dedicated read-only root filesystem. The worker receives
the actor-specific observation on stdin and returns at most 4096 bytes on
stdout. The host checks both the request tick and the current simulation tick
before submission. Launch errors, timeouts, excess output and nonzero exit
status abort submission.

Deployment requires a trusted Bubblewrap binary, namespace support and a
curated runtime directory containing the worker and its dependencies. Use a
dedicated Linux service and apply CPU, memory and process quotas at deployment.
The trusted driver controls proposal delivery order. The JSON endpoints and
trusted Python callbacks can also be used independently of this host.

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
for exact replay. Named streams serialize each complete distribution call
with transitions, checkpoints and ledger snapshots using the simulation lock.
Stream handles expose draws and read-only state inspection. The current kernel
transitions consume no draws.

`Simulation.write_ledger(file, run_id=..., scenario_id=..., scenario_inputs=...)`
exports ledger v3. Each event contains `sequence`, `run_id`, `tick`,
`event_type`, `actor_id`, `inputs`, `outputs`, `source_or_rule_id`, and
`rng_stream`. Sequence is zero-based in committed event order. System events
use a null actor and deterministic events use a null RNG stream. Rule IDs
identify the version of the modeled rule. Inputs and outputs are named JSON
objects with typed values. Order and shipment references connect dispatch,
resolution, and arrival. Ledger v1 and v2 exports remain archival records.

Scenario inputs follow [provenance schema v1](../schemas/scenario-input-provenance.schema.json).
Primary and scholarly-secondary records include a source locator. Numerical
records include the entity, unit, validity dates, basis and either a value
(including null for unknown) or ordered bounds. Confidence is null or a
number in [0, 1].

Export automatically includes configured daily demand, Industry production
and edge disruption provenance. Optional caller inputs join that list in
`(input_id, version)` order. Equal full canonical records collapse to one
entry and conflicting records raise a validation error. See the
[provenance and recovery contract](issue-25-cross-domain-contract.md#event-provenance-and-recovery-contract)
for replay compatibility and trust limits.

The ledger records each stream's initialization and state-changing primitives,
including the resulting MT19937 cursor and Gaussian cache. Operations are
ordered within each stream. Independent streams and deterministic world
transitions can be replayed separately. Retain the checkpoint from the start
of the run or the checkpoint used to resume it. Restoring a checkpoint starts
a new RNG journal anchored at that snapshot. Replay re-executes the recorded
operations and compares the cursor and cache after every entry and the full
RNG state at the end. It independently verifies the world and event history.
The journal covers RNG primitives and their arguments. Application-level
distribution arguments and returned draw values are outside its scope.

The ledger includes `initial_checkpoint_digest`, the SHA-256 digest of the
checkpoint at construction or restore. Replay requires the supplied starting
checkpoint to match it. The `ledger_digest` is SHA-256 over every ledger field
except itself, including the initial checkpoint digest, events, provenance and
RNG arguments. Both hashes use ASCII JSON with sorted keys, compact
separators, escaped non-ASCII characters, and finite numbers.
`simulation_digest` continues to identify the final checkpoint.

The embedded checksum detects edits such as changing `getrandbits(15)` to
`getrandbits(16)` even though both consume one MT19937 word. A writer who
rewrites the checksum can make that edited ledger reproducible. For
authenticity, retain the digest returned by `write_ledger` or `save_ledger` in
an independently trusted store, or sign it and verify the signature before
use. Pass that digest as `expected_ledger_digest` to `replay_ledger`. A digest
read from the ledger under review provides only a consistency check. The
external trust depends on who produced and retained the digest.

`Simulation.save_ledger(path, ...)` writes and syncs a sibling temporary file
before atomically replacing the destination. On POSIX it also syncs the parent
directory. This persists a complete snapshot when called. Stream export leaves
file durability to the caller. If recovery across an interruption is required,
the run driver must choose when to save, retain the initial checkpoint, and
retain any inputs submitted after the most recent durable save.

## Remaining acceptance work for Issue #4

- Verify the policy host in its production Linux deployment.
- Define independent cadences and cross-module resolution for slower
  submodels once their transition contracts exist.
- Supply actual scenario manifests with versioned inputs and source-linked
  provenance when historical scenario data is available.

Formation traffic capacity, combat, political compliance, historical scenario
data, and calibrated parameters remain follow-on roadmap work.

## Running tests

```bash
python -m pip install -e ".[dev]"
python -m pytest -q -rs
```

Run the deployment gate on `pkrocky09a` with `/usr/bin/bwrap`, a C compiler
and static libc, using the service account and its deployment restrictions.

```bash
CWS1937_BWRAP_SMOKE=1 python -m pytest -q -rs tests/test_policy_host_deployment.py
```

The smoke test uses the real policy host and a minimal root filesystem. The
worker checks separate user, PID, network, IPC and mount namespaces, a
read-only root, and the absence of a host-only file before returning an
actor-scoped proposal. General CI explicitly reports the test as skipped.
With the gate enabled, build, launch and isolation failures fail pytest.
In the managed command sandbox on `pkrocky09a`, Bubblewrap failed to create
its loopback netlink socket. Deployment verification remains open.
