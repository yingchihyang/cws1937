# Issue #15 formation supply consumption

The simulation kernel owns stock balances in `State.stocks` and shipments
in `State.in_transit`. Trusted callers submit
`SupplyConsumptionRequest(observed_tick, actor, formation_id, amount)`
via `Simulation.consume_supply`. The amount is a positive integer in
abstract indivisible supply units. The request tick must equal the current
tick, the actor must own the formation, and the formation must be stationary.
The kernel resolves the stockpile from the formation's current location.
Formation ownership is the scope of this check. Stockpiles have no separate
ownership or access model. Policy proposals still expose only movement
orders and policy observations contain no stock balances.

Dispatch and consumption use the same lock and draw from the same live
stockpile. Within a tick, the order in which the kernel processes requests
determines which stock each sees. Given the same submission order, the
outcomes are deterministic. Concurrent callers requiring repeatable
priority must serialize submissions before calling the kernel. A shipment
becomes available for consumption after its arrival transaction commits.

`SupplyConsumptionResult` contains the location, available stock before
resolution, consumed quantity, and status. A request with sufficient stock
consumes the full amount. A shortage consumes zero and leaves stock,
capacity, and shipments intact. Missing stock entries count as zero
available. Both outcomes append an event. Invalid requests raise and leave
the checkpoint intact.

The `supply_consumption_resolved` event captures the request, actor, tick,
result, and rule ID `logistics.consumption.v1`. Every transaction reconciles
opening stock plus in-flight supply against closing stock plus in-flight
supply and quantities consumed in its new events. `State.total_supply()`
continues to measure the stock and shipments physically in the model.
Checkpoints carry consumption history in their existing event list. Replay
runs requests in ledger order, recomputes their outcomes and arrivals, and
checks the resulting digest. Earlier checkpoints and ledgers remain
readable by the updated kernel.

Tests use hand-authored abstract fixture values for stock, demand, capacity,
and travel time. The ledger records the fixture as assumed and names the
test file as provenance. The tests verify software behavior. Historical
rates and shortage outcomes remain uncalibrated.

## Remaining scope

- Standalone location demand, consumption in transit, and independent
  stockpile access or rationing rules.
- Multi-hop routing and disruptions.
- Scheduled demand and shortage effects across military and other modules.
- Source-linked scenario parameters and historical validation.
