# Issue #10 scheduler

Pass a `SubmodelSchedule`, a `CounterTransition` per enabled submodel,
and initial counters to `Simulation`. Tick zero is the initial state.
A module is due at its configured first tick and every interval thereafter.
Omitted modules are disabled. The scheduler has no default rates.

Each of the six slots can run a configured transition that updates an
abstract nonnegative integer counter and optionally sends messages.
These rules exercise the live transaction path with synthetic fixtures.
Module-specific domain equations and historical calibration remain outside
this scheduler slice.

## Daily execution

The kernel stages its existing physical supply and formation arrivals and
due orders on the tick draft. The scheduled phase operates on its own
counters and inboxes within the same transaction.

1. **Observation.** Each due module sees its configured counter as it stood
   before any scheduled writes, and only its own eligible inbox.
2. **Proposal.** Each module proposes a new value from that snapshot, its
   configured increment, and its eligible messages. A rule can designate a
   source and add the last observation from that source in delivery order.
3. **Validation.** If multiple proposals target the same counter, reject all
   those proposals. There is no priority based on module order. A remaining
   proposal with a negative resulting value fails the tick.
4. **Commit.** Stage accepted writes, consume delivered messages, and enqueue
   messages from accepted proposals. A conflict rejection consumes that
   module's eligible inbox and sends nothing. An exception aborts the whole
   tick, including physical arrivals, inbox consumption, and sequence changes.
5. **Event emission.** Stage delivery events in delivery order, outcomes in
   planner order, and dispatch events in dispatch sequence order. The
   transaction publishes state and events together after invariant checks.

The provisional planner order is logistics, political, industry, economy,
population, diplomacy. It determines iteration and ledger order.

## Delayed messages

Every message has a sender, one enabled recipient, dispatch tick, effective
tick, sequence, and typed payload. An `observation` carries the sender's
pre-commit counter value. A `future_increment` carries a signed integer
for the recipient's next eligible proposal. Both require a positive delay
and another enabled module as recipient. The effective tick is the dispatch
tick plus that delay. A message becomes visible only on the recipient's
first due tick at or after its effective tick.

Delivery order is ascending effective tick, then dispatch sequence.
The scheduler assigns sequences in planner order and each rule's configured
outbox order. Future increments are summed for the proposal. Observations
are available only in the delivery tick's inbox. The ledger records dispatch
and delivery for audit. Actor policy observations do not expose that ledger.

## Checkpoints and replay

Scheduled runs use checkpoint version 2 with a versioned scheduler record
containing cadences, rules, counters, pending messages, and the next dispatch
sequence. Unscheduled runs retain checkpoint version 1. Restore validates
the version, module IDs, uniqueness, configuration, and message timing.
Ledger replay runs scheduled transitions again from the supplied checkpoint
and verifies the final simulation digest. The tests compare uninterrupted
and resumed runs across mixed cadences, coincident updates, and messages
already in flight.
