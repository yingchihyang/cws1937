# Issue #19 fixed-route supply

The trusted kernel exposes `observe_supply_route(nodes)` and
`submit_multi_hop_supply(MultiHopSupplyProposal(observed_tick, nodes, amount))`.
The ordered tuple of at least three distinct node IDs identifies a sequence
of directed edges. The observation includes live origin stock and each edge's
capacity remaining on the observation tick and travel time. The proposal
requires a current tick and a positive integer amount. Player policy actions
and observations retain their movement contract.

V1 moves whole shipments. Dispatch rejects amounts above any edge's full
daily capacity because such shipments could never finish. It checks live
origin stock and debits only the first edge's remaining capacity. It makes
no downstream reservation. One-hop and routed dispatches share the same
daily edge counters and draw from the same origin stock.

Each advance resets capacity and processes one-hop arrivals followed by
multi-hop progression. Routed shipments are processed in ascending original
dispatch event sequence, including both newly arrived and previously staged
shipments. A shipment can enter its next edge on the tick it reaches the
intermediate node. If capacity is insufficient, it remains staged and
retries each tick. Waiting does not block a later shipment small enough to
fit. Staged and in-flight shipments both count toward total supply.
Only final arrival credits local stock. Supply progression completes before
formation movements, orders and daily demand. Trusted submissions after
the advance see stock and edge usage left by these phases.

The versioned optional `multi_hop_supply` state record stores active routes,
their original dispatch sequences, the next node index and the arrival tick.
A null arrival tick denotes staging at the preceding node. Dispatch,
intermediate arrival, entry, wait and final delivery use versioned logistics
rule IDs. Scenario input provenance uses existing ledger metadata. Replay
resubmits dispatches and independently recomputes progression during advance.
Runs without routed shipments or routed events keep their existing formats.
Routes require integer travel days and daily capacities.

The tests use hand-authored abstract amounts, capacities and latencies.
The ledger identifies the test file and labels its inputs assumed. This
slice verifies the software contract. Pathfinding, rerouting, disruptions
and historical calibration are outside its scope.

The local Python 3.12 suite verifies mixed one-hop and multi-hop replay,
deterministic contention, rollback, conservation, and policy isolation.
Hosted CI and review are pending. The opt-in Bubblewrap deployment smoke
test was skipped in the local run.
