# Issue #25 architecture decision record

**Status:** Proposed contract for the current prototype. The phase order
below describes the implemented kernel and narrows the draft sequence in
[MAS §5](MAS.md#5-proposed-scheduling-sequence) for this slice.

## Ownership and authority

| State or record | Authoritative owner and write rule |
| --- | --- |
| Local supply stocks | The kernel owns location balances. Logistics dispatch debits origins, final deliveries credit destinations, Industry credits configured output, and Logistics demand or explicit consumption debits local stock. Every write goes through a kernel transaction. Stockpiles have no faction access model. |
| In-flight and staged supply | The kernel's one-hop and routed queues represent physical supply. Staged cargo stays in the routed queue and contributes to total supply. Only a final delivery credits stock. One-hop and routed supply entries share daily directed-edge usage. |
| Credited and consumed supply | The committed event history records production credits and actual consumption. A production proposal expresses an amount, and the kernel validates and credits it. Shortages consume zero. The balance check reconciles local and queued supply plus consumption against opening supply plus production. |
| Formation ownership and location | Initial scenario data sets the owner. The kernel checks that owner when accepting and executing a movement order. An active movement record represents transit while the formation's location field retains the origin. Arrival updates the location. There is no ownership transfer in this slice. |
| Shared writes | Physical stock writes are serialized by phase and by successful submission order between advances. Scheduled counter writers compute from the same pre-write counter snapshot. All same-counter proposals in a conflict are rejected, with eligible messages consumed and no outbox for rejected proposals. Counters have no authority over domain fields. |

The trusted host chooses configuration, can inspect world and logistics
snapshots, and sequences submissions. Supply dispatch and consumption are
trusted calls. Explicit consumption checks formation authority but uses
shared location stock. `advance_with_supply_production` accepts a host-supplied
Industry identity and verifies the typed proposals. It assumes process
access is controlled by the host. An external producer authentication
protocol remains open.

External policy JSON receives an actor-scoped observation and can submit
movement or abstain. The transport binds the actor to its authenticated
session. Stock, shipment and production APIs require host access. In-process
Python policy callbacks have host privileges. See the
[M1 policy boundary](M1-prototype-status.md#policy-trust-boundary).

## Tick phases

| Order | Phase | Visibility and simultaneous-event rule |
| --- | --- | --- |
| Before advance | Committed tick submission window | Orders, stock observations, dispatch and explicit consumption see the committed tick, including changes by earlier submissions. The host chooses their order. Tick zero has the same window and has yet to run daily phases. An explicit production batch accompanies the next advance and references the current and next ticks. |
| 1 | Increment tick and reset daily supply usage | Effective supply capacity is evaluated on each entry using the minimum active cap and nominal capacity, less usage. Windows are half-open. Closure and reopening have no separate event. |
| 2 | One-hop arrivals | Due shipments credit stock in queue order. A cap change affects new entry only. |
| 3 | Routed progression | Due or staged shipments run in original dispatch event order, enter the next edge when capacity permits, or wait. An earlier shipment that cannot fit leaves capacity available to later shipments. Staged cargo can retry on the reopening tick. |
| 4 | Formation arrivals | Due movements update location in movement queue order. Supply edge caps and usage apply only to supply. |
| 5 | Due movement orders | Execution sorts by due tick and order sequence, then rechecks ownership, transit and direct route from the current location. A formation can arrive and depart again that day. |
| 6 | Industry credits | Apply credits by location ID. The explicit batch replaces the built-in credit at each submitted location. Remaining configured rates supply built-in credits. |
| 7 | Logistics daily demand | Resolve positive configured demand for stationary formations in formation ID order. A formation that arrives and stays can consume same-tick stock, including production and deliveries. A departure skips demand. A shortage leaves stock for the next formation. |
| 8 | Scheduled counter submodels | Deliver eligible messages by effective tick and sequence. Observe, propose and validate counter changes, then stage outcomes and outgoing messages in scheduler order. Domain production and demand have their own daily cadence. |
| 9 | Validate and publish | Verify the draft and reconcile physical supply, produced and consumed quantities, and troop counts. Publish the entire draft together. The next submission window sees the resulting stock and capacity. |

The engine lock serializes submissions with advance. V1 leaves priority
among racing host calls to their actual serialization order. Repeatable
drivers must choose a stable call order. Future shared-field rules need to
define movement and freight contention, stock allocation among actors, and
whether a same-day arrival followed by departure should incur demand.
Current shortage events have no military effectiveness or behavior effects.

## Event, provenance and recovery contract

- Ledger schemas v3 and v4 number events by committed list position, starting at
  zero. Tick values are nondecreasing in kernel-generated history. Order
  and message sequences have their own counters. The routed dispatch
  reference uses the dispatch event's list position. Versioned rule IDs
  identify transitions. Production proposals also carry a schema version.
- Production uses one credit per configured location per day. Committed
  proposal IDs remain reserved in event history across checkpoints. A repeat
  is rejected even when retargeted to a later day. Failed ticks publish no
  IDs. This is duplicate rejection. The dispatch, consumption and movement
  interfaces have no general request ID deduplication.
- Checkpoints use v1 without a scheduler and v2 with one. Optional versioned
  records preserve demand, production and disruption configuration and
  routed shipments. Restore checks canonical round-trip and supported
  versions. Exact replay depends on compatible kernel rules and RNG
  behavior. There is no migration commitment for future rule changes.
- Replay requires the checkpoint matching the ledger's initial digest.
  A resumed export anchors to the resume checkpoint and retains its event
  prefix. Replay re-applies submitted commands and explicit production,
  regenerates automatic transitions, and compares final checkpoint digest
  including events. An independently retained ledger digest verifies that
  the export matches the original canonical payload.
  The embedded checksum provides consistency checking and producer
  authentication remains the host's responsibility.
- The kernel stages domain and scheduler changes together. An exception
  before publication preserves the previous checkpoint and event history.
  Current daily transitions use no RNG draws. External actions and
  persistence across crashes are outside tick rollback.
- The trusted scenario configuration owns daily demand, Industry production
  and edge disruption provenance. The kernel collects these records on
  construction and restore. Ledger export merges them with optional
  caller-supplied records. Records are keyed and sorted by
  `(input_id, version)`. Identical full canonical JSON records collapse to
  one entry. Different records sharing an identity raise a validation
  error. Domain configuration still enforces its own rate and schedule
  uniqueness rules.
- Demand and production events link to the input identity and source ID.
  Disruption provenance links to its edge and interval through the
  checkpoint's versioned schedule and rule ID. Shipment events record
  progression without attributing individual capacity decisions to
  particular windows. Caller-supplied records are trusted host metadata.
  Replay checks consistency with configured inputs and regenerated
  events. Authenticity requires an independently trusted checkpoint or
  ledger digest, and source credibility requires separate review.

## Verification and remaining acceptance

The [five-tick fixture](../tests/test_cross_domain_tick.py) uses assumed
abstract supply, synthetic topology, latencies, force sizes, rates, and
closure timing. It checks balance at each tick, two formations' shortages,
staged cargo during closure, reopening, rollback after tentative routing
and movement, coincident delivery and formation arrival, consumption,
and full event and checkpoint parity from initial and mid-run checkpoints.
Historical evidence is outside this fixture.

Scores describe this bounded review. **0** means absent, **1** means partial
prototype coverage, and **2** means exercised for the reviewed slice.

| Area | Score | Evidence or remaining acceptance |
| --- | --- | --- |
| Architecture and specification | 2 | Ownership and phase rules captured and exercised for the reviewed sequence. Host arbitration and future physical field conflicts remain unspecified. |
| Implementation of current interactions | 2 | The integrated scenario covers supply, movement, production, demand, scheduler counter order and rollback. Other timing and contention combinations remain in focused tests or future work. |
| Event provenance and recovery maturity | 1 | Automatic provenance closure, cross-domain conflicts, and replay from both checkpoint anchors are exercised. Legacy ledger migration, general request deduplication, and independent verification of the event prefix in a supplied resume checkpoint remain open. |
| External trust and military feedback | 0 | External producer authentication and military effects from supply shortages remain open. |
| Historical evidence and calibration | 0 | No source-linked historical rates, disruptions or outcomes tested here. Calibration and held-out validation remain open. |

### Ledger version compatibility

New exports use v4 and include the complete, identity-sorted provenance
list. Checkpoint and scenario provenance schema versions are unchanged.

Replay accepts v3 with its original input order and digest, including exports
that omit disruption provenance from the top-level list. V3 still requires
unique, well-formed top-level inputs and exact copies of all configured
demand and production rates. If a v3 input lists a configured disruption
identity, its full record must match the checkpoint. Both versions require
the matching initial or resume checkpoint, consistent provenance across
domains, and exact replay of the recorded events and final state.

V3 files with historical identity conflicts require explicit reconciliation
of the conflicting source records and a separate export. Preserve the
original ledger and digest for audit. V1 and v2 remain archival and require
their original reader or explicit migration. Invalid checksums, malformed
records, and replay mismatches are rejected. The test fixtures use assumed
records with unknown confidence and verify software behavior only.
