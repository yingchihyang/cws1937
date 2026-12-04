# Issue #10 schedule planning

The periodic planner in `cws1937.scheduler` takes an explicit cadence for
each enabled submodel. A cadence is an interval and a first execution tick.
Tick zero is the initial state. Each enabled submodel is due on its first
execution tick and at integer multiples of its interval thereafter. An
omitted submodel is disabled. There are no default rates. A reconstructed
planner given the same configuration and absolute tick returns the same
plan regardless of which ticks the caller has queried.

Coincident updates are listed in provisional order: logistics, political,
industry, economy, population, diplomacy. This is a stable planning order
independent of input mapping order. The tests use openly synthetic schedules
to verify cadence independence, coincident ordering and the due sequence
after reconstructing a planner mid-run. The schedules carry no historical
calibration or claims about how often these processes operated.

## Remaining acceptance criteria

- Specify and integrate execution phases in the live scheduler, including
  when submodels read state, when changes commit, and how competing proposals
  are resolved. Connect due slots to real transitions for all six submodels.
- Define typed delayed observation and future-tick event contracts, with
  delivery, visibility and ordering rules.
- Persist scheduler configuration and pending cross-module messages in
  checkpoints, then verify actual checkpoint resume and ledger replay with
  mixed cadences, coincident updates and pending deliveries.
- Continue to use labeled synthetic fixtures for software verification.
  Any future historical calibration requires source-linked evidence and
  explicit uncertainty.
