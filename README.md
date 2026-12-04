# CWS1937 — China War Simulation, 1936–1945

An open, reproducible research platform for studying the Second Sino-Japanese War and historically constrained counterfactuals.

**Status:** M0 — specification and evidence framework. No validated historical simulation exists yet.

## Mission
Investigate how geography, military forces, logistics, fragmented political authority, industry, population, and international intervention shaped the war. Compare plausible decisions without claiming a single optimized outcome is historical truth.

## Ground rules
- Historical facts, estimates, assumptions, and hypothetical scenario changes are labeled separately.
- Never let an AI decision agent directly overwrite world state or calculate combat outcomes.
- Preserve uncertainty, partial knowledge, latency, political bargaining, and noncompliance.
- Calibrate on selected historical observations, then validate on held-out events.
- An accurate historical replay is **not** by itself evidence that counterfactual predictions are correct.
- Research outputs must carry dataset/engine version, parameter set, random seed, and provenance.

## Initial scope
- Timeline: 1936-01-01 to 1945-09-02 (starting 1936 allows prewar mobilization).
- Geographic focus: China, Manchuria, and relevant neighboring areas; external powers as agents.
- Proposed resolutions, **not finalized**: daily operations; monthly politics/economy; province/county and transport-node graph; division-level land formations.
- First vertical slice: a constrained North China 1937 scenario, with transparent uncertainty and tests.

## Documents
- [Execution Roadmap (R1/R2 and gated milestones)](docs/ROADMAP.md)
- [HAS — high-level architecture](docs/HAS.md)
- [MAS — model architecture](docs/MAS.md)
- [Historical sources & provenance](docs/historical-sources.md)
- [Verification and validation plan](docs/verification-plan.md)

## Development stages
M0: specifications and provenance → M1: deterministic engine and logistics → M2: sourced 1937 replay → M3: political/economic agents → M4: integrated 1937–45 → M5: counterfactual ensembles and dashboard.

## Research and ethical framing
This is a historical research and education project, not a reconstruction that can identify the uniquely correct decisions of historical actors. Model outputs shall communicate uncertainty, human consequences, and limits of evidence.

## License
CWS1937 source code and original project documentation are licensed under the [Apache License 2.0](LICENSE). Third-party historical datasets, maps, archival records, images, and other imported materials retain their own licenses or usage restrictions; their inclusion must be reviewed separately. See [Historical Sources and Provenance](docs/historical-sources.md).
