# M1 Kernel Prototype — Implementation Status

## Implemented
- Typed formation, supply edge, stockpile, order, delivery and event objects (stdlib dataclasses).
- Deterministic daily scheduler and audit log.
- Owner-only formation observations and validation of command authority at submission and execution.
- Delayed order dispatch and directed supply transfer with per-edge daily capacity.
- Supply-in-transit accounting, no-shortage-overdraft and total supply conservation.
- State hashing and focused unit tests; GitHub Actions pytest workflow.

## Explicit non-capabilities
- Not yet a validated 1937 military or economic simulation; all sample numbers are invented test fixtures.
- Unit movement currently occurs upon order delivery, without edge travel time or unit movement capacity. This is intentionally flagged as an incomplete behavior; it **must be replaced** before realistic movement studies.
- No randomized obedience or hidden-information belief update beyond own-unit observation.
- No combat, losses, terrain modifiers, factories, population, AI, international events, historical scenario data or calibrated parameters.
- There is no time-dependent blocking of logistics routes, no competing shipments between multiple edge records, and no supply consumption model.
- Concurrent movement capacity and stockpile demand scheduling must be defined before scenario use.

## Running tests
```bash
python -m pip install -e ".[dev]"
python -m pytest -q
```

## Next acceptance gates
1. Add movement transit state and en-route vulnerability with geographically grounded edge travel.
2. Add immutable snapshots/transaction semantics and robust cross-module event scheduling.
3. Add source-linked geographic graph examples without invented 1937 parameters.
4. Implement invariant property tests and seeded stochastic streams.
5. Pre-register historical 1937 baseline for calibration vs validation.

See GitHub issues #1–#7.
