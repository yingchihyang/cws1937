# G0 reproducible-run manifest v1

Scope: initial deterministic run identity for #7 and #8. This is a **software provenance format**, not an empirical historical model or an execution harness.

Use `cws1937.manifest.make_manifest` with: (1) the full 40-character lowercase Git commit SHA (obtained independently), (2) a signed 64-bit seed, (3) exact input bytes indexed by stable logical identifier, (4) validated v0.1 profile descriptors keyed by kind, and (5) the engine's initial `State.digest()`. After execution supply final `State.digest()` and the SHA-256 of a **defined canonical event-log serialization**; call `assert_replay_match()` for same-identity reruns.

The module makes no network or filesystem calls, and authenticates **neither** revision nor historical inputs. Callers must pin the source snapshot themselves. Raw byte changes are observable, including whitespace changes. Profile JSON uses sorted-key canonical encoding; profile descriptors are validated via the existing `profiles.py`. The reporting profile hash appears in the manifest but does not affect `simulation_id`: it must never be treated as an engine input. The manifest explicitly records software verification, historical calibration and historical validation as `not_run`, including for identical replay hashes.

## Boundaries and next integration phase

- Wire G0 to a bounded scenario/engine runner so the manifest records real execution, not caller-asserted digests. Agree on a canonical event-log serialization before comparing engine output across implementations.
- Add an immutable run-input snapshot, engine/config/schema version and executable build identity; audit any external plugins or dependencies affecting results. `revision` alone is not a trusted attestation.
- Add a negative-fixture suite for supply conservation, equipment/personnel/finance ledgers when those models exist; flag unavailable invariants instead of pretending they passed.
- Link two source-supported alternative assumptions with units, valid date/region, source locator, bounds and transformation. Current numerical overrides are **intentionally rejected**.
- Add a paired-run orchestrator and multi-seed ensemble with uncertainty separated into stochastic, parameter and structural effects, plus reporting-lens isolation tested against actual replay.
- Gate real historical claims on independent calibration and held-out validation; a reproducible toy model does not estimate historical victory probabilities.

## Example

```python
from cws1937 import State
from cws1937.manifest import make_manifest

initial = State(stocks={"depot": 10})
m = make_manifest(
    revision="a" * 40,  # illustrative only; replace with verified commit SHA
    seed=123,
    inputs={"scenario": b'{"name":"synthetic"}'},
    profiles={},
    initial_state_digest=initial.digest(),
)
assert m["validation"]["historical_validation"] == "not_run"
```

All example values are synthetic. Do not mark the issue complete until actual end-to-end replay, invariants, and evidence-backed profile checks are implemented.
