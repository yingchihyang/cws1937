# Verification, Validation, and Uncertainty Plan v0.1

**Status:** Proposed requirements. Passing software tests is not proof of historical accuracy.

## 1. Verification (was the model implemented correctly?)
- Troops, equipment, inventories, food, fuel, cash and population reconcile for every tick, subject to explicit production, external inputs, consumption, losses and migration.
- No unit, shipment, order or facility can move instantly beyond documented travel or construction constraints.
- A disconnected supply graph delivers zero supply across the cut, except for explicitly modeled alternate routes.
- Orders outside an actor's authority do not automatically succeed.
- A fixed seed and input snapshot reproduce identical event logs and state hashes.
- No agent sees future events, hidden information, or authoritative world state unless explicitly permitted in a separately labeled omniscient diagnostic run.

## 2. Calibration vs validation
- Pre-register calibration targets and held-out observations before fitting.
- Avoid forcing a 1937 historical outcome by inserting scripted victory/retreat events.
- Compare observable outputs: operational tempo, territorial advance, supply limits, relative losses and fiscal pressures, with documented ranges.
- Repeat on held-out campaigns and time periods where data permits; compare alternative source interpretations.

## 3. Uncertainty analysis
- Separate measurement uncertainty, model structural uncertainty and stochastic scenario variation.
- Use bounded historically plausible parameter ranges; justify distributions and report sensitivity of conclusions.
- Expose non-identifiability: multiple parameter sets can fit the same observed campaign.
- Publish confidence/credible intervals only when their statistical interpretation is defensible.
- Report failure cases, not only favorable trials.

## 4. Counterfactual discipline
- Explicitly state which variables are changed and which historical constraints remain.
- Avoid using known post-1937 information in 1936 player decisions.
- Compare multiple policy options using consistent objectives and sensitivity ranges.
- Never interpret a win rate from an unvalidated model as an actual historical probability.

## 5. M0 gate / acceptance checklist
- [ ] Historical source registry and licensing protocol approved.
- [ ] Geography and temporal resolutions agreed upon.
- [ ] State schema, event schema, agent observation protocol approved.
- [ ] Test fixtures for flow and mass-balance invariants prepared.
- [ ] First calibration and held-out validation observations pre-registered.
- [ ] Uncertainty and sensitivity reporting template agreed upon.
