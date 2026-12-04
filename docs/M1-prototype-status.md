# M1 Kernel Prototype — Implementation Status

## Implemented
- Typed formation, supply edge, stockpile, order, delivery and event objects (stdlib dataclasses).
- Deterministic daily scheduler and audit log.
- Owner-only formation observations and validation of command authority at submission and execution.
- `submit_policy_order(actor, decide)` passes a detached observation to a trusted Python policy. The policy returns one `Action` or `None` to abstain. The kernel checks the action's actor against the caller's actor and applies the standard order validation and delay.
- Delayed order dispatch and directed supply transfer with per-edge daily capacity.
- Explicit formation transit after order delivery, with location updated on arrival.
- Supply-in-transit accounting, no-shortage-overdraft and total supply conservation.
- State hashing and focused unit tests; GitHub Actions pytest workflow.
- Named random streams scoped to a simulation. `Simulation(state, seed=42).random_stream("policy")` returns the same advancing generator on repeated lookup. The seed and stream name deterministically initialize each generator, so draws in one stream leave the others independent. The default seed is zero. These are software settings and the current transitions do not draw from the streams.

## Explicit non-capabilities
- Not yet a validated 1937 military or economic simulation; all sample numbers are invented test fixtures.
- Formation travel uses configured edge latency. Formation capacity, simultaneous traffic arbitration, en-route effects, and historically sourced travel parameters remain open.
- No randomized obedience or hidden-information belief update beyond own-unit observation.
- No combat, losses, terrain modifiers, factories, population, AI, international events, historical scenario data or calibrated parameters.
- There is no time-dependent blocking of logistics routes, no competing shipments between multiple edge records, and no supply consumption model.
- Concurrent movement capacity and stockpile demand scheduling must be defined before scenario use.

## Running tests
```bash
python -m pip install -e ".[dev]"
python -m pytest -q
```

## Event ledger export

Pass an open text file to `simulation.write_ledger(file, run_id=..., scenario_id=...)`.
Version 1 of the JSON export records the caller's identifiers, simulation tick,
state digest, seed, initialized stream names, and ordered events. Event details
retain the prototype's positional values. Use a scenario identifier that
resolves to the original inputs and their provenance. The export adds no
historical estimates or source attributions.

## Remaining acceptance work for Issue #4

- Version the world-state and action/event schemas and implement immutable snapshots or transaction boundaries. The trusted callback API limits the data passed to a policy and validates proposals. Enforcing the acceptance criterion against direct mutation still requires isolation from authoritative state, which Python callers can access through `Simulation.state` or a captured reference.
- Define cross-module resolution and independent update cadences. Existing tests cover delayed orders, edge transit, authority at submission, and competing orders in the daily loop.
- Extend the ledger to the MAS event fields for actor, inputs, outputs, source or rule, and per-event RNG stream. Persist the scenario manifest with input versions, source references, and uncertainty. Mid-run restoration also needs world snapshots, stream positions, and scheduler bookkeeping.
- Verify identical event and state hashes for seeded runs restored from the same input snapshot once persistence and stochastic transitions exist. Current replay and stream tests are synthetic software verification. The state digest currently covers the world state and event history, excluding generator state.

Source-linked geography, invariant property tests, and pre-registration of the 1937 baseline remain follow-on roadmap work.

See GitHub issues #1–#7.
