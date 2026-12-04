# HAS v0.1 — High-Level Architecture Specification

**Status:** Draft / proposed architecture  
**Scope:** 1936-01-01 through 1945-09-02  
**Priority:** Evidence-backed research before game balance.

## 1. Research questions
1. What were the strategic military, political, economic, and humanitarian trade-offs of early defensive withdrawal versus forward defense?
2. What were the consequences and opportunity costs of the 1937 Shanghai campaign?
3. How did central–regional command relations constrain mobilization and troop reassignment?
4. How would altered prewar military industry, rail capacity, and factory relocation schedules affect sustained resistance?
5. How did domestic political bargaining and varying foreign aid shape possible outcomes?

These are *questions*, not pre-encoded conclusions.

## 2. System boundary
### Included
- Land warfare (initial priority), transport/supply, military manpower and equipment, attrition, territorial control.
- Independent political/military agents: Nationalist central government and regional forces, CCP, Japanese civilian/military institutions; foreign powers at suitable abstraction.
- Industrial capacity and bottlenecks, state finance, civil population, refugees, foreign aid, information asymmetry.
- Scenarios, historical replay, ensembles, calibration, validation, and source audit.

### Deferred
- Tactical fire-control, individual weapon ballistics, real-time battles.
- Full naval/air tactical combat (represent as explicit constraints and aggregate capabilities before detailed expansion).
- A universally accurate estimate of any counterfactual outcome.

## 3. Top-level entities and interfaces
1. **World State:** geography graph, transport links, formations, stockpiles, population, industrial sites, political relationships, diplomatic state.
2. **Agent Layer:** each actor sees a permission-limited, possibly delayed and noisy observation, and submits actions.
3. **Order Validator:** checks legality, resources, lead times, command jurisdiction and obedience; cannot silently enforce compliance.
4. **Simulation Kernel:** time advancement, movement, supply distribution, combat, production, casualties, fiscal and population flows.
5. **Evidence Layer:** sources, time ranges, spatial uncertainty, conflict resolution, quality annotations.
6. **Experiment Runner:** seeded runs, parameter sweeps, sensitivity analysis, calibration/validation splits.
7. **Presentation Layer:** replay maps, observation versus ground truth, KPI distributions, audit logs.

### State-transition contract
At time t: state S_t and agent-specific observations O_i,t → proposed orders A_i,t → legality, compliance and scheduling → transition F(S_t, actions, stochastic draws) → S_(t+1) and auditable event record. AI is prohibited from directly mutating S.

## 4. Invariants
- Mass balance of troops, equipment, fuel, food, and population, except for explicit external flows and losses.
- No instantaneous relocation, training, or industrial conversion.
- No globally omniscient actor observations.
- Temporal provenance: no using evidence from the future to inform an agent in a historical run.
- Actions must carry an actor and authority/command scope.
- Deterministic reproducibility under fixed versions, inputs, seed, and execution order.

## 5. Proposed model update rates (open design decisions)
- Operational actions: 1 day.
- Political/economic planning: 1 month or event-driven.
- Geography: graph of counties/cities, railways, rivers, ports, and front-line sectors; precise grid choice TBD.
- Unit of command: divisions and independent formations initially, with explicit support assets, quality and autonomy.

## 6. Required KPIs
Combat losses (disaggregated), civilian deaths/displacement with uncertainty, territory and population under effective control, equipment and supplies, industrial output/relocation, government fiscal health, transport utilization, agent compliance, international support, duration and continuity of resistance.

All metrics require documented measurement definitions and uncertainty.

## 7. Milestones and acceptance gates
- **M0 Spec:** approve boundaries, data dictionary, source registry, evidence rules, invariants, validation baseline.
- **M1 Kernel:** deterministic run + seeded stochastic runs, balances, no-teleport, command scope, clean APIs.
- **M2 1937:** historical initial conditions with source-backed data, baseline replay and held-out comparisons.
- **M3:** independent political agents, industrial and fiscal constraints.
- **M4:** extended war and external actors; uncertainty documented.
- **M5:** counterfactual experiment runner + distributions, sensitivities and human-readable caveats.

## 8. Open decisions
- Spatial abstraction: counties versus provinces/front sectors versus multi-resolution graph.
- Which 1937 campaigns have sufficient reliable data for first validation?
- What uncertainty distributions are defensible for poorly documented inventories and troop strengths?
- How to separately model de jure alignment, de facto command control, and logistical access?
- How to model military/civilian agency without hardcoding retrospective decisions?

## 9. Non-goals
No leader ranking. No proof that a playthrough is historically feasible. No fabricated precision in casualty estimates. No partisan or nationalistic victory function.
