# Historiographical Profiles — Architecture Proposal v0.1

**Status:** M0 specification proposal, not historical validation. Profiles express testable evidence choices and structural assumptions, **not claims that named scholars endorse particular parameter values**.

## Motivation
Researchers disagree about mobilization, central government authority, military strategy, the significance of guerrilla warfare, Japanese decision-making, fiscal breakdown, civilian costs, and foreign aid. A reproducible simulation must expose these disagreements rather than bake one national narrative into engine code.

## Essential separation
1. **Evidence bundle:** which source-linked estimates populate initial conditions and observed facts (including uncertainties and conflicts).
2. **Structural model:** which causal mechanisms or equations are activated, with explicit versioned identifiers.
3. **Agent behavior:** bounded decision rules and observation models for historical actors. Agents have no access to omniscient state.
4. **Interpretation/reporting lens:** presentation emphasis, metrics, and narrative; **must never alter transitions or initial conditions**.

An interpretive label (e.g. 'Nationalist', 'Communist', 'Japanese') must never directly modify combat strength or loyalty. Avoid mapping scholars to unsubstantiated fixed bonuses.

## Non-exclusive research lenses to consider
| Lens | Questions for the engine | Example research traditions |
|---|---|---|
| Nationalist military-strategy history | forward defense vs attrition; command hierarchy; plans vs improvisation | campaigns and Chiang's military decisions |
| CCP rural mobilization and guerrilla war | base-area support, recruitment, political legitimacy, guerrilla constraints | social and political history of Communist forces |
| State capacity and political economy | tax capacity, inflation, incomplete central control, regional autonomy | wartime state formation and economic history |
| Japanese institutional and operational history | army/navy/cabinet divergence, escalation, decisive-battle assumptions | Japanese military archives and scholarship |
| International and global-war history | foreign assistance, diplomacy, embargoes, transport | transnational WWII studies |
| Civilian and occupation social history | displacement, occupied communities, collaboration/resistance, relief | social history and memory studies |

These are analytical axes, not six mutually exclusive worldviews.

## Proposed experiment bundle
A run is fully defined by
`engine_version + evidence_bundle_id + model_bundle_id + agent_bundle_id + scenario_delta_id + rng_seed + reporting_lens_id`.

The reporting lens must be excluded from world-state and event-log hashes; changing it may change the plots and prose but never the simulated history.

## Profile principles
- Version and schema-validate all profiles before loading; reject unknown keys and undocumented model versions.
- Every quantitative override has a unit, temporal/geographic scope, citations/record pointers, and an uncertainty/selection rule.
- Keep fact records immutable; a scenario delta is a separate, explicitly hypothetical overlay.
- Do not silently average conflicting evidence. Preserve alternatives and run ensembles.
- Named historiographical viewpoints are thematic grouping metadata, never assertions of consensus.
- Compare one difference at a time (paired experiments with common random numbers), then multifactor ensembles; avoid cherry-picking metrics.
- Store uncertainty provenance and parameter identifiability warnings.
- Historical state, agent beliefs, historical claims, and modern retrospective assessments are separate domains.

## Proposed initial profile architecture
- `profiles/evidence/*.json`: source selectors, estimation policies, ambiguity bounds.
- `profiles/models/*.json`: model IDs and mechanism switches (no arbitrary bonuses).
- `profiles/agents/*.json`: actor-limited decision-policy assumptions.
- `profiles/reporting/*.json`: weighting *only for reporting*, no result mutation.
- `profiles/scenarios/*.json`: counterfactual intervention deltas.
- `schemas/profile.schema.json`: strict metadata validation for these descriptors.

The initial example profiles contain **no calibrated historical parameters**. They serve as format proposals.

## Literature leads (verify exact records and arguments before making data mappings)
- Rana Mitter, *Forgotten Ally* (2013); Mitter's historiography essays, including *Changed by War*.
- Hans van de Ven, *China at War* (2017); Peattie, Drea & van de Ven (eds), *The Battle for China*.
- Parks M. Coble, *China's “New Remembering” of the Anti-Japanese War of Resistance* (2007).
- Cambridge *Modern Asian Studies* special issue, *China in World War II, 1937–1945: Experience, Memory, and Legacy* (2011).
- Japanese National Institute for Defense Studies research on 1937–38 military strategy.
- Academia Sinica scholarship on 1939 Nationalist counteroffensives.

## Example comparison questions
1. Under identical physical constraints, how much does regional command noncompliance alter the feasibility of an early Yellow River withdrawal?
2. Under competing documentary estimates for 1937 equipment and transport, do operational outcomes remain robust?
3. Does modeling Japanese inter-service disagreements alter the sensitivity of prolonged-war outcomes?
4. When scoring military success and civilian welfare separately, how do trade-offs change?

## Acceptance tests
- Strict profile schema validation rejects unknown `kind`, `id`, duplicate IDs, and missing evidence provenance for numerical overrides.
- Reporting lens changes cannot modify output state digest.
- Known seed + same profile snapshot reproduces identical events.
- Paired runs and uncertainty sweeps identify precisely which assumptions differ.
- No AI-generated historical numeric estimate is marked primary or secondary evidence without an inspectable citation.
