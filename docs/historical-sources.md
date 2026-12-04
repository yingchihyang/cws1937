# Historical Sources and Provenance v0.1

**Status:** Source *acquisition plan*, not a populated or verified historical database.

## Evidence classes
- **Primary:** contemporary official archives, war diaries, original statistical yearbooks, contemporary maps, logistical returns, diplomatic correspondence.
- **Secondary:** peer-reviewed historical research and scholarly monographs with traceable archival citations.
- **Derived:** transformations from documented primary/secondary material, with code and assumptions.
- **Assumed:** explicit modeling hypotheses lacking direct historical support; cannot be presented as recorded fact.

## Priority acquisition
1. Administrative boundaries, terrain, major waterways, railway and road infrastructure, port locations, and historical map georeferencing.
2. Chinese, Japanese, and regional army order of battle and changing command structures 1936–1938.
3. Industrial plants, machinery types, armament production, relocation records, supply/transport capacity.
4. Regional finance, population counts, displacement and recruitment, with ranges and known methodological biases.
5. Operational histories of North China, Shanghai, Xuzhou, Wuhan and other campaigns.
6. Japanese strategic decisions, army–navy relations, international assistance and diplomatic chronology.

## Candidate archival institutions to investigate (not yet verified or ingested)
- Academia Historica (Taiwan), National Archives Administration (Taiwan), Academia Sinica.
- Japan Center for Asian Historical Records (JACAR).
- US National Archives (NARA), US Army historical publications.
- Relevant Chinese local and national archives, published documentary collections.
- University collections and academic history publications.

## Source registry proposal
```yaml
source_id: SRC-0001
title: null
creator: null
archive_or_publisher: null
date_original: null
date_accessed: null
url_or_catalog_id: null
pages_or_record_ids: []
language: null
source_class: null
license_or_reuse_terms: null
coverage:
  from: null
  to: null
  geography: null
extraction_method: null
known_biases: []
notes: null
```

## Record-level provenance
Each material claim references source_id + page/record pointer; record extraction retains original units and terminology, normalization formula, geographic/time mapping, confidence and explicit uncertainty range.

Conflicting numbers are retained as competing estimates rather than automatically averaged. The simulator's input selector must document which estimate is chosen for each experiment.

## No future leakage
Historical replay can use modern scholarship to build ground truth, but decision agents are shown only information available (or plausibly available) to that actor as of the simulated date.

## Publication policy
Do not commit copyrighted scans, proprietary datasets, or unclear-license archival images without permission. Commit metadata, derived facts where permitted, links and reproducible transformation scripts instead.
