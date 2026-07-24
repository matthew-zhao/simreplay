# ModelBench V1 historical-anchor intake

ModelBench V1 has **50 transparent retrospective development anchors**:

- 8 manually normalized anchors retained from V0; and
- 42 provisional registry-scale anchors backed by a committed normalized catalog and hashes of
  separately retained full ClinicalTrials.gov API-v2 responses.

The development suite remains exactly 200 episodes:

```text
50 anchors x 4 balanced motif/calibration assignments per anchor = 200 episodes
```

Each motif and calibration appears exactly 40 times. Every development episode is its own generator
family, and suite scoring macro-averages the 50 anchor IDs. That aggregation unit is not a claim that
the 50 trials are independent clinical estimates: related platforms, pathogens, sponsors, and
development programs still require lineage adjudication before any sealed release.

## Why V0 stopped at eight

The V0 anchors were manually authored in `modelbench_clinical.py`. Each one has a reviewed trial
identity, source hash and field locators, a planning cutoff, eleven normalized design inputs, a
provenance label for each transformation, and explicit simulator limitations. The eight-entry V0
catalog contains 41 tracked provenance entries: 19 are `direct_anchor`, 9 are retrospective moment
matches, and 13 are V0 simulator surrogates. All eight source records are conservatively marked
retrospective, and the exact registry bytes for those legacy entries are not vendored in the repository.

Before this intake layer, SimReplay had no ClinicalTrials.gov discovery adapter and no state between
“an NCT ID looks interesting” and “a hand-written active anchor.” VaxReplay's ImmPort/ClinicalTrials.gov
feasibility inventory can identify linkable studies and supported pre-results history, but it does
not provide the event target, effect assumptions, incidence/hazard, dropout, accrual, follow-up,
simulator transformation, or independent reviews that a ModelBench clinical anchor needs. Counting
those raw records as admitted release anchors would only turn a literature-search result into an
inflated scientific sample size. V1 instead labels their deterministic transformations as
`registry_scale_surrogate` and uses them only for transparent development coverage.

Eight was enough to exercise the development plumbing. It was not enough for broad stress coverage
or useful anchor-cluster uncertainty estimates.

## What the 42 new anchors are—and are not

The V1 registry bank was captured from the authoritative ClinicalTrials.gov API v2 on
2026-07-15 UTC. The public repository distributes a contact-free normalized catalog for 42 distinct
NCT records. It binds each source URL, original response byte length and SHA-256, retrieval
timestamp, registry processing date, study identity, dates, enrollment, and one clinical-disease
primary endpoint. The selected records span 28 condition/endpoint labels and 24 vaccine platform
labels.

The exact 42-entry inventory and endpoint locators are machine-readable in
`src/simreplay/data/modelbench_v1_registry/catalog.json`. Raw API responses are deliberately not
committed or packaged: they contain unnecessary professional contact and site-location data, and
ClinicalTrials.gov discourages redistributing stale static copies. An operator who has reviewed the
source terms may keep the hash-bound responses in a non-repository cache and verify them with
`verify_registry_scale_anchor_snapshot_directory`.

The mechanical inclusion checks require a randomized, parallel, preventive interventional study,
at least two registry arms, at least one biological intervention, enrollment between 500 and
100,000, a clinical-disease primary outcome, and a primary-completion date no later than capture.
Forty records are completed and two are active-not-recruiting with primary follow-up complete. This
is **provisional development curation**, not an independent clinical/statistical review.

For these 42 anchors, only registry identity, enrollment, dates, intervention class, and the selected
endpoint come from the frozen record. The current registry enrollment count is used as a
retrospective planning-scale match; accrual and administrative duration are also transparent
retrospective transformations. Follow-up, incidence, dropout, effect assumptions, event target, and
power are deterministic simulator surrogates. The source dossier says so field by field. Published
trial results never become simulator labels. When CT.gov supplies only `YYYY` or `YYYY-MM`, the
adapter retains that source string and uses the first day of the period for deterministic date
arithmetic; it does not claim the synthetic day was reported by the registry.

The refresh command is intentionally separate from normal test execution. It requires an explicit
terms acknowledgement, refuses to place the raw cache inside the repository, and refuses to
overwrite either output unless `--replace` is explicit:

```bash
.venv/bin/python scripts/refresh_modelbench_v1_registry_anchors.py \
  --raw-cache-root /absolute/private/path/modelbench-v1-ctgov \
  --accept-clinicaltrials-gov-terms \
  --replace
```

A refresh writes only the contact-free catalog to the public source tree. Raw responses remain in
the operator-controlled cache and must not be committed or used for marketing. When `--replace`
is used, the prior cache is atomically moved to the backup path reported by the command; the script
does not recursively delete it. A refresh changes source commitments and must be reviewed as a
dataset change; it cannot improve the historical leakage tier of an existing trial.

## Intake states

`modelbench_anchor_intake.py` implements a non-minting pipeline:

```text
frozen CT.gov bytes + receipt
            |
            v
mechanical candidate screen
            |
            v
curator-confirmed vaccine/endpoint/transform eligibility
            |
            +---- exact source checkpoint witnessed by >=2 external witnesses
            |     no later than the planning cutoff
            v
two-reviewer normalization of every required design input
            |
            v
release-admission candidate (still not an admitted leaderboard anchor)
```

The source-witness event is deliberately before the planning cutoff. Curation and normalization may
happen later, but the normalization dossier must bind the already-verified source-witness receipt.
This prevents a later registry page or publication from being presented as contemporaneous planning
evidence.

The machine screen only checks fields the frozen API record can establish: interventional,
randomized, parallel, at least two arms, at least one biological intervention, at least 500 planned
participants, and at least one primary outcome. It cannot determine vaccine relevance, clinical
endpoint suitability, or whether the Cox time-to-first-event transformation is scientifically
defensible. Those require a content-bound curator decision.

Normalization requires a complete provenance inventory for enrollment, accrual, administrative
duration, maximum follow-up, control hazard, dropout, null and target effects, event target, target
power, and robust power. Clinical/statistical and source-provenance reviews must come from distinct
reviewers. A normalized draft is only a release-admission candidate when it also binds a pre-cutoff
source-witness quorum. The intake module always reports `admitted_release_anchor_count=0` and
`official_minting_enabled=false`; final admission belongs to a separate sealed-release review.

An external-witness binding is the output of a verifier, not proof merely because it is JSON. The
supported `verify_and_build_source_witness_binding` bridge accepts the signed receipts, trust
policy, public keys, and original witness request; re-verifies the quorum; requires a prospective
cutoff; matches the candidate's exact source URL and byte hash inside the checkpoint; and derives
the binding from that verification. The release operator must run this bridge outside the
participant workspace. Direct Pydantic construction remains available for serialization and test
fixtures, but must never be treated as external proof.

## Frozen inventory report

The report command does not fetch a live API. It accepts a frozen inventory plus a directory of raw
ClinicalTrials.gov API-v2 study responses. For every response it rejects path traversal and symlinks,
checks the byte count and SHA-256, verifies the exact NCT-specific HTTPS endpoint, parses a strict
boolean `hasResults`, and checks that the record's NCT ID matches its receipt.

```bash
simreplay modelbench-anchor-inventory \
  --inventory /sealed-input/anchor-intake.json \
  --snapshot-root /sealed-input/ctgov
```

Add `--include-entries` for local, record-level audit output. By default the report emits aggregate
candidate, screening, witness, normalization, active-development, and shortfall counts without
printing the candidate IDs.

The inventory schema stores:

- frozen snapshot receipts;
- optional curator decisions bound to candidate hashes;
- verified pre-cutoff source-witness bindings; and
- optional normalization dossiers bound to both curation and witness commitments.

The catalog rejects duplicate NCT IDs, orphaned reviews, changed candidate hashes, changed source
artifact hashes, an insufficient witness quorum, witnesses after the planning cutoff, normalization
without a source witness, and mismatched planning cutoffs.

## What “30 anchors” must mean

The target is at least 30 **independently reviewed and admitted scientific lineages**, not 30 API
records, 30 NCT aliases for related protocols, or 30 simulator variants. A useful expansion should
also predeclare pathogen, platform, endpoint, age, geography, and effect-structure coverage and
adjudicate related trials under one scientific cluster where their evidence is not independent.

The current transparent development count is 50, so its numerical shortfall to 30 is zero. That is
not the release-ready number. The stricter Tier A release-ready count remains 0: all 50 sources are
retrospective, and none carries a pre-cutoff external witness binding. The 42 current normalized
records cannot retroactively prove what ClinicalTrials.gov showed at their historical planning
cutoffs.
Feeding more unnormalized records into the inventory does not change the admitted Tier A count.
