# Issue #21 supply edge disruption v1

Trusted callers may pass `edge_disruptions` to `Simulation` as a list of
records. Each record has `source`, `target`, `capacity` (an integer cap
in abstract supply units per day), and `provenance` (a scenario source
record with input ID, version, source, provenance class, confidence and
method). Source locators follow the existing provenance rule. Input ID
and version pairs must be unique within the schedule. The directed edge
must exist and the cap must be between zero and its nominal capacity.
Optional integer `start_tick` and `end_tick` define a half-open interval.
An omitted start means tick zero. An omitted end means indefinite.
Explicit bounds must be nonnegative and the interval must be nonempty.

The `logistics.edge_disruption.v1` rule applies the minimum of the
nominal capacity and all active caps before subtracting current-tick usage.
Zero blocks entry. This applies to one-hop dispatch, first-hop dispatch
and intermediate entry, and to their trusted capacity observations.
Routed dispatch still checks nominal downstream feasibility. A shipment
already on any edge arrives at its original tick. A shipment waiting at
an intermediate node stays staged and retries in original dispatch sequence.
Only final arrival credits local stock. Daily demand keeps its existing
position in the tick and draws only from local stock.

The schedule is fixed trusted configuration. The optional, versioned
`edge_disruptions` checkpoint section preserves the schedule, rule ID and
its provenance. Ledger export automatically includes the schedule's
provenance in `scenario_inputs`. Ledger replay re-evaluates entry capacity
from the supplied starting checkpoint. Existing shipment events record entry, waiting and
arrival. Window boundaries do not emit separate events. Player policy
observations and actions retain their movement contract and expose no schedule.
The capacity rule covers supply shipments only.

Tests use hand-authored abstract nodes, capacities and ticks, with assumed
provenance pointing to the fixture. Historical network capacities, disruption
dates and calibration remain open.
