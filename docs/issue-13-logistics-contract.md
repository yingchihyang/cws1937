# Issue #13 one-hop logistics dispatch

The trusted logistics planner can call `Simulation.observe_supply(source, destination)`
for a typed snapshot of one directed route. It carries the current tick,
dispatchable stock, remaining daily capacity, and travel days. Stock and
capacity use the kernel's abstract indivisible supply units. A source
without a stock entry has no dispatchable inventory in the kernel.

The planner submits a `SupplyProposal(observed_tick, source, destination, amount)`
with a positive integer amount. The kernel owns inventory, daily route
usage, in-transit supply, and arrival updates. It checks the tick and
validates live stock and capacity under the simulation lock. This is
optimistic tick-based validation. Within one tick, dispatches compete in
successful submission order. A proposal formed from an earlier snapshot
in the current tick succeeds only if both current source inventory and
remaining capacity on its directed edge cover the requested amount.
All outgoing edges from a source draw from the same inventory.
Rejection leaves inventory, route usage, the shipment queue, and the ledger
intact. Arrival credits the destination after the route's travel time.
The observation is for trusted engine-side logistics planning and carries
no actor-level authority or visibility grant.

The existing `logistics.dispatch.v1` event records the committed transfer
and its arrival tick. Typed submissions share the physical transaction
with `move_supply`, so checkpoint and ledger replay use the same event
and state formats.

`tests/test_logistics_contract.py` uses hand-authored abstract inventory,
capacity, and latency values selected to exercise boundary conditions.
The replay ledger labels the fixture as assumed and identifies the test
file as its source. Tests exercise delayed arrival, conservation, live
capacity conflicts, shared-source contention, acceptance from earlier
same-tick observations, stale ticks, rejected transactions, checkpoint
resume with a shipment in flight, and ledger and checkpoint parity with
`move_supply`, including replay from the starting checkpoint.

## Remaining acceptance gaps

- Logistics consumption, shortages, multi-hop routing, and link disruptions
  still need contracts.
- Political, industry, economy, population, and diplomacy contracts,
  shared-field ownership, cross-module ordering, and rollback across domain
  proposals still need definition and tests.
- Versioned domain messages, recipient visibility, provenance propagation,
  and consistency across cadences still need implementation.
- Checkpoint and replay validation across interacting domain modules and
  source-linked historical validation remain open.
