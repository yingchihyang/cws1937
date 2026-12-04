# CWS1937 — Execution Roadmap v0.1

**Updated:** 2026-12-04  
**Project:** a source-grounded, reproducible research simulator for the 1936–1945 Second Sino-Japanese War.  
**Status:** M0 specification drafted; early M1 prototype and CI exist; **no historically calibrated simulation yet**.

## Definition of "complete"

Completion means **Research Release R1**, not a claim that the model proves what "would have happened." Release R1 must:

1. Run a source-linked, bounded 1937 North China historical baseline with published parameter uncertainty.
2. Model independent regional political/command behavior, formations and movement, military logistics and supply, terrain, limited industrial replenishment, and civilians at a defensible granularity.
3. Produce reproducible paired counterfactuals of forward defense versus defensible withdrawal and at least one separate supply/command sensitivity experiment.
4. Support pluggable **evidence**, **structural**, **agent**, **scenario**, and **reporting** profiles, with provenance and a manifest diff.
5. Provide an inspectable map/timeline plus machine-readable uncertainty summaries and documented limitations.
6. Pass unit/property/integration tests, conservation checks, held-out historical checks and validation review. All results remain conditional on modeling assumptions.

A broad 1936–1945 integrated simulation is **R2**, not a prerequisite for the scientifically bounded R1.

## Non-negotiable quality gates

- No generated historical statistics without verifiable sourcing; assumed test fixtures must be labeled as assumptions.
- No instantaneous teleportation of armies, resources, information, or factories.
- No all-knowing agents; policies see only actor-specific observations.
- Civilian and fiscal outcomes reported separately from battlefield outcomes; no leader ranking objective.
- A reporting-lens change does **not** change state, events or numerical outcomes.
- CI green is software verification, **not** historical validity.
- Never close an issue without comparing acceptance criteria against code, tests, and source evidence.

## Ordered work packages (dependency and acceptance driven)

| Gate | Package | Depends on | Completion evidence | Blocking owner input? |
|---|---|---|---|---|
| G0 | Configuration & provenance contracts | #1, #2, #7, #8 | Frozen versioned state/profile schemas, fixtures, published test policy | No; provisional choices documented |
| G1 | Reproducible kernel | G0, #4 | Identical replay hashes; deterministic scheduling; delayed orders; no illegal mutation | No |
| G2 | Map/physical movement | G1, #5, #6 | Grounded graph; movement transit, edge capacity, terrain/weather, no teleport tests | No |
| G3 | Logistics & unit losses | G2, #5, #6 | Conservation, stockpiles/consumption/interdiction, formation attrition; stress/property tests | No |
| G4 | 1937 evidence baseline | G0, #2, #3 | Source registry, provenance for OOB/rail/territory, uncertainty, withheld observations | External archival access may be needed |
| G5 | Actor autonomy | G1, G4, #6 | Agent beliefs, jurisdiction, compliance and refusal; policies independently tested | No |
| G6 | Industrial/civilian/economic slice | G3, G4 | Minimal supply replenishment, fiscal/production bounds, civilian displacement ledger | No |
| G7 | Historical calibration & validation | G3–G6 | Pre-registered calibration/held-out checks, error bars, diagnostics, failures published | Historical evidence quality may block |
| G8 | Profile comparison engine | #8, G7 | Paired experiments, provenance diff, seeded ensembles, parameter sensitivities | No |
| G9 | Web dashboard & R1 report | G8 | Reproducible map, timelines, configuration viewer, uncertainty report, documentation | No |

### R2 extension (after R1)
Extend baseline to 1936 prewar mobilization and then 1938–1945 multi-theater developments, international actors, expanded industrial/fiscal dynamics and scenario sweeps. Revalidate each new theater/period separately. This is a staged research program, not a date-guaranteed deliverable.

## Work rules for every development session
1. Inspect latest main, open issues, CI status and existing evidence. Avoid relying on old conversational status.
2. Select the highest-priority **unblocked** item, preferring completion of one tested vertical slice over expanding superficial breadth.
3. Implement a bounded change with tests and provenance; use pull requests/review where practical, and never bypass repository protections.
4. Run CI and inspect failures; label whether a test is synthetic software verification or historical validation.
5. Update the linked GitHub issue with implementation paths, test results, limitations, and remaining acceptance checks.
6. Update this roadmap when dependency status materially changes. Close issues only when their actual acceptance criteria pass.
7. Do not silently substitute guessed historical values when access to sources is missing; mark blocked and continue independent work.

## Initial next-action queue
- **P0:** Correct troop movement to have physical edge transit and explicit arrival, not just order-delivery latency (known defect documented in M1 prototype).
- **P0:** Finish strict versioned profile schema and scenario manifest, including separation of reporting from simulation.
- **P0:** Implement property-based invariant tests and structured event ledger/run snapshots.
- **P1:** Start source registry with actual bibliographic/archival record locators for North China 1937, no unsupported estimates.
- **P1:** Build source-linked geography/transport graph and validate travel units.
- **P1:** Pre-register 1937 observation set, calibration split and held-out comparisons.

## User decisions and escalation policy
Default to Apache-2.0 for original code/docs (already selected), nonpartisan evidence-based historiography profiles, Python-first engine, bounded 1937 North China R1, open formats, and no fabricated numeric claims.

Ask the project owner **only** for:
- credentials, paid/closed archival materials, or special third-party rights unavailable to the repository;
- an irreversible or consequential external action (e.g. funding, publishing personal/private material, deleting data);
- genuine choice among materially incompatible research scopes once evidence demonstrates the conflict.

Otherwise, choose an explicitly provisional default, document it, implement and test.

## Execution mechanism
This document and GitHub Issues are a persistent plan, **not a background worker**. GitHub Actions can run CI on commits, but cannot independently invent/implement new research tasks. Ongoing agent development requires a new interactive session or a separately configured recurring automation with sufficient permissions.

## Release reporting
Each milestone report states: (a) verified changes with commits/issues, (b) test status, (c) validated vs hypothetical elements, (d) blockers and next gated work.
