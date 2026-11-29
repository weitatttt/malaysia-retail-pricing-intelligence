# Pilot identity audit — acceptance and next gate

The purpose is to determine whether a small, credible external-competitor benchmark is feasible. Petaling and Petaling Jaya are distinct PriceCatcher district labels. Do not combine them or claim verified trade areas. Start with supermarkets and a single historical snapshot. The 17 observed outlets in the two markets are candidates, not 17 independent competitors.

## Current module
- Export all observed pilot outlet codes, source names and addresses, observed date ranges, item counts and peer coverage. No inferred chain labels.
- Export exact item-code descriptions and units and market-level coverage. Shortlist at most 30 codes with at least three dates with eligible observations (≥3 other outlets) in each market. Sort by the weaker market's eligible date count, then combined eligible observation count. This prioritizes audit practicality rather than consumer importance or observed price differences. It does not establish individual outlet persistence.
- Verify source hashes, prior reconciliation, fixture cases (separate markets/formats, singleton item, self-exclusion), market totals against previous outputs, and outlet/item rollups. Do not use previous output if a fresh run fails.
- Output: `outputs/discovery/identity_audit_candidates.json`. No raw records exported.

## Next review (not implemented)
- For each premise code, verify branch identity and chain affiliation against official retailer location pages and other credible sources. Capture URLs, access dates, evidence and uncertainty, distinguish current affiliation from historical affiliation; unresolved outlets remain unknown. Do not infer an independent competitor from a different spelling or a different branch. If historical proof is missing, explicitly label snapshot-based affiliation or exclude from certified comparisons.
- Review source product specifications, brand, packaging, grade and quantity. Flag generic descriptions and ambiguous variants; exact code is necessary but insufficient. A review of metadata is not proof of physical equivalence. Keep all product codes separate. Prefer specific branded/package descriptions where available; do not call these KVIs.
- External peer feasibility: exclude target chain and unknown affiliations; measure distinct eligible outlets AND chains; evaluate concentration and minimum coverage before choosing thresholds. Separate outlet-only from verified-chain coverage. If evidence is too sparse, retain honest outlet-level prototype with limitations rather than fabricate chain labels or expand geography to force coverage.
- No price changes, forecasting, anomaly flags or commercial effectiveness claims in this phase.
