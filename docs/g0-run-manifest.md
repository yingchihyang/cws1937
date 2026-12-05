# G0/G1 reproducible-run manifest v1.1

Scope: initial deterministic run identity and bounded kernel replay for #7 and #8. This is a **software provenance format**, not an empirically validated historical model.

Use `cws1937.manifest.make_manifest` with: (1) the full 40-character lowercase Git commit SHA (obtained independently), (2) a signed 64-bit seed, (3) exact input bytes indexed by stable logical identifier, (4) validated v0.1 profile descriptors keyed by kind, and (5) the engine's initial `State.digest()`. After execution supply final engine `Simulation.digest()` and the SHA-256 of the canonically serialized event list; call `assert_replay_match()` for same-identity reruns. This comparison now rejects incomplete or internally inconsistent manifests via `verify_manifest()`.

The module makes no network or filesystem calls, and authenticates **neither** revision nor historical inputs. The input byte map is named `uninterpreted_attachments_sha256` and `execution_binding` is always `unverified`: it does NOT prove that these attachments were used to initialize the kernel. Callers must pin the source snapshot themselves. Raw byte changes are observable, including whitespace changes. Profile JSON uses sorted-key canonical encoding; profile descriptors are validated via the existing `profiles.py`. The reporting profile hash appears in the manifest but does not affect `simulation_id`: it must never be treated as an engine input. The manifest explicitly records software verification, historical calibration and historical validation as `not_run`, including for identical replay hashes.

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

## G1 bounded replay scope

`cws1937.replay.run_daily_replay` executes an actual `Simulation` with the supplied `State`, explicit seed, and a recorded 0–366-day advance plan. It does not interpret attached input data or numerical profile overrides. Pre-existing pending work inside the supplied State may be executed by the kernel on advancement; the initial engine checkpoint digest fingerprints this state. No new actions are submitted by this harness. `compare_daily_replays` executes the same configuration twice and checks resulting whole-engine checkpoint digest and canonical serialized event-log digest. Full validation and historical calibration remain `not_run`, even when the comparison passes.

`verify_manifest` checks exact schema fields, complete SHA-256 formats, internally consistent simulation identity, and a recomputed manifest checksum. These are **internal consistency checks** and do not authenticate the submitter or the Git revision. Use independently authenticated trusted inputs and process isolation before any provenance claim. Python/RNG runtime pinning, action transcript input, and evidence-backed scenario parsing remain unimplemented.

## Executed-plan binding (v1.1)

The G1 runner now supplies a separately validated `simulation_identity.execution_contract`: the actual `daily_advance_v1` day count, `event_dataclass_canonical_json_v1` serialization, Python implementation, Python major/minor/micro runtime version and kernel checkpoint schema version. These fields influence `simulation_id` and are checked by `verify_manifest()`. Uninterpreted file attachments remain explicitly unbound; version 1.0 manifests are rejected rather than silently reinterpreted. The pre-existing pending orders, shipments and scheduler within `State` are included via the initial `Simulation.digest()` checkpoint fingerprint, and can execute during advances. Same-identity replay comparisons now include this execution plan.

This is a **bounded real execution proof**, not an authenticated source-to-state parser or calibrated historical experiment. Independent source provenance, runtime attestation, action transcript input, complete scientific verification, and real-world validation remain future gates.
