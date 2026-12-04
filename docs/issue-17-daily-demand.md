# Issue #17 daily formation demand v1

The logistics kernel owns the `logistics.daily_demand.v1` rule and resolves
it inside the daily transaction. Pass `daily_demand` to `Simulation` as a
list of numerical scenario-input provenance records. Each record identifies
one existing formation with `entity_id`, uses `abstract-supply-units/day`,
and supplies a fixed nonnegative integer `value`. Each formation can have
one rate. The provenance contract requires an input ID and version, source,
class, confidence, method, basis, and validity dates. Primary and scholarly
sources also require a locator. Validity dates describe the source input.
V1 applies the selected rates for the whole run because the kernel has no
tick-to-calendar mapping. The caller selects inputs appropriate to the scenario.

Tick zero is the initial state. Each advance resets route usage, credits
due supply arrivals, completes due formation movements, and executes due
movement orders. Daily demand then resolves for stationary formations in
ascending formation ID order, before scheduled counter submodels run.
Arriving formations can consume at their destination that day. Formations
departing or still in transit, explicit zero rates, and absent rates produce
no demand event. Each eligible formation consumes its full amount or consumes
zero on shortage. A shortage leaves the remaining stock available to later
formations. Partial rationing requires a separate rule.

Dispatch and explicit consumption on a committed tick see the stock left
after its daily phase. These trusted requests retain submission-order priority
within that tick. Earlier-tick dispatches can deliver stock for later demand.
The tick lock prevents mid-phase submissions. A dispatch racing an advance
can affect which stock reaches that advance, while the priority among
eligible formations within the advance always follows formation ID.
Player policy proposals retain their existing movement-only interface.

Each resolution emits `daily_supply_demand_resolved` with the formation,
owner, requested amount, amount consumed, prior available stock, location,
outcome, source ID, input ID and version, and rule ID. Trusted code can
read these outcomes from the committed event history in `Simulation.state`.
Player policy observations expose neither the events nor stock levels.
The same conservation check covers both kinds of consumption, and a failed
tick rolls back arrivals, stock changes, and events together.

A versioned optional `daily_demand` record in the checkpoint persists the
rates and provenance. Checkpoints without demand retain their original
format. Ledger export includes the configured rate records and rejects
conflicting provenance with the same input ID and version. Replay recomputes
daily outcomes by advancing from the original or resumed checkpoint.

## Scope and evidence

Tests use hand-authored synthetic values for demand, stock, transit, capacity,
and troop counts. Rate provenance points to `tests/test_daily_demand.py`.
This verifies software behavior. Historical rate selection and calibration,
real troop rations, morale and combat attrition, stockpile ownership,
rationing, multi-hop routing, weather, and disruptions remain separate work.
The shortage event is the only downstream signal in this slice. No module
changes formation behavior in response to it.
