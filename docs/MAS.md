# MAS v0.1 — Model Architecture Specification

**Status:** Draft; modules below are contracts, not implementations.

## 1. Runtime architecture
- A versioned immutable-or-transactional world state advanced by a discrete time scheduler.
- Pure, unit-tested transitions where possible; stochastic decisions use explicitly seeded streams.
- Reusable sub-models driven from the same world-state ledger. No direct mutation across modules except through typed events/transactions.
- Optional LLM agents may propose decisions, but engine, sources and constraints determine results.

## 2. Modules
| ID | Module | Input | Output | Verification focus |
|---|---|---|---|---|
| M01 | Geography | Nodes, terrain, rivers, infrastructure | Travel routes, capacities, defenses | Connectivity, geospatial reference |
| M02 | Military | Formations, equipment, plans, terrain | Movement, combat, losses | Conservation, limits, replay |
| M03 | Logistics | Stores, consumption, routes, capacity | Delivered supply, shortages | Flow conservation, no instant supply |
| M04 | Political | Authority, loyalties, bargaining, beliefs | Compliance, policy implementation | Autonomous refusal, information limits |
| M05 | Industry | Plants, labor, machines, material | Production, repair, relocation | Bills of materials, lead times |
| M06 | Economy | Tax base, spending, money, trade | Budgets, inflation proxy, resources | Flow balances, explicit uncertainty |
| M07 | Population | Residents, migration, recruitment, losses | Demographics, refugees, labor | Population conservation |
| M08 | Diplomacy | Foreign policies, shipping, aid, treaties | Restrictions, supplies, access | Scenario-consistent external events |

## 3. Data contracts (draft)
All numerical records require:
- `entity_id`, `valid_from`, `valid_to`, `unit`, `value` or `lower/upper`.
- `source_id`, `provenance_class` (primary / scholarly-secondary / derived / assumed), `confidence`, and `method`.
- Explicit distinction between observed state, inferred latent state, and scenario override.
- Unknown values are null/uncertain, never silently zero.

Event log fields: `run_id`, `tick`, `actor_id`, `event_type`, `inputs`, `outputs`, `source_or_rule_id`, `rng_stream`.

## 4. Model semantics
### Command and compliance
Orders carry issuing authority, recipient unit, intended effect, dispatch time, arrival delay, cost, and political/operational obedience uncertainty. Orders cannot unconditionally transfer regional formations to central control.

### Supply
Route-constrained flow on a time-varying directed graph; bottlenecks include carrying capacity, interruption, weather, security, and priority. A location cannot consume supplies it never received.

### Military
Separate nominal strength, effective strength, organization/cohesion, fatigue, equipment, training, morale, terrain, firepower, and supply. No universal multiplicative formula is assumed until justified and tested.

### Industry
Represent facilities and conversion lead times, machinery imports, labor, inputs, transport, relocation downtime, and product categories. Avoid interchangeable abstract 'military factory' outputs.

#### Issue #23 daily supply production contract

The trusted scenario loader supplies `daily_supply_production` to
`Simulation` as numerical scenario input records. Each record identifies
one existing location through `entity_id`, provides a nonnegative integer
`value` in `abstract-supply-units/day`, and carries source provenance.
There is one rate per location. It is the built-in producer's fixed output
and the upper bound for a submitted credit. Validity dates describe the
source input. Scenario selection determines which rates apply to the run.

The trusted in-process host calls
`advance_with_supply_production(Submodel.INDUSTRY, proposals)` and supplies
the caller's identity independently of the payload. This interface assumes
that the host controls access to the simulation object. Player policy JSON
supports movement only. Each versioned `SupplyProductionProposal` carries a
proposal ID, observed tick, target tick (`tick`), producer, location, amount,
rule, and scenario input ID, version, and source ID. The kernel verifies
these against the current tick, host identity, and configured rate. An
explicit proposal supplies that location's entire credit for the day. The
built-in producer fills the remaining configured locations through the
same checks in location ID order and uses reserved `builtin:` IDs.

The kernel owns location inventories and commits each credit together with
its `supply_produced` event under `industry.supply_production.v1`. Its inputs
record the proposal and its outputs record the credited quantity. A batch
with duplicate locations, reused proposal IDs, or invalid proposals fails
the entire advance. A failed advance leaves its proposal IDs available for
retry. The first advance generates the first credit.
One-hop and routed supply progression, formation arrivals, and due orders
run first. Production then credits local stock before daily formation demand
and before scheduled counter updates. The production phase has its own daily
cadence and shares the entire tick transaction with these phases. Dispatch
after the advance sees the stock left by daily demand and uses normal route
limits.

For each transition, closing physical supply plus newly consumed supply must
equal opening physical supply plus committed production. Physical supply
includes local stock and all in-flight or staged shipments. The optional
versioned checkpoint configuration records the rates. Committed proposal
IDs are retained in the checkpoint's event history. Replay reconstructs
explicit batches from the ledger, validates them against the starting
checkpoint, regenerates built-in credits, and compares the resulting events
and state. An independently supplied ledger digest can also verify the
recorded batch against the original run. A resumed run produces only on
later advances.

External producer authentication and configurable industry cadence remain
open. A future industry
interface can propose typed input debits and output credits for the same
transaction. It must identify factory and product, raw material and labor
or manpower requirements, conversion lead times, factory and infrastructure
capacity, and loss or damage constraints. This slice uses fixed scenario
rates and leaves these constraints, stock ownership by faction, and
historical calibration for future work.

### Agent knowledge
Different actors access different observations with noise and delays. The simulator may maintain authoritative ground truth for validation, but no decision agent reads it directly.

## 5. Proposed scheduling sequence
1. Deliver delayed information and orders.
2. Collect decisions from agents or scripted policies.
3. Validate authority and available resources.
4. Resolve planned movements and logistics.
5. Resolve engagements and losses.
6. Resolve production, finance, and population flows on their own schedules.
7. Commit transactions; assert invariants.
8. Emit observations and run diagnostics.

Exact order and simultaneous-action conflict resolution require specification before implementation.

## 6. Engine interfaces (illustrative, not final API)
```python
observation = observe(state, actor_id, tick, observation_policy)
orders = policy.decide(observation, actor_config)
validated = validate_orders(state, actor_id, orders)
next_state, events = advance(state, validated, seed)
assert_invariants(state, next_state, events)
```

## 7. Verification gate
Unit tests for balance equations, boundary conditions, determinism, order refusal, delayed delivery, graph disconnection, production delay, and uncertainty encoding must pass before any claims about historical scenarios.
