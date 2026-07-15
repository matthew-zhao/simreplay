# ModelBench historical-anchor intake

ModelBench V0 has **eight transparent development anchors**, not eight hundred independent trials.
The 200 development episodes are the factorial expansion

```text
8 anchors x 5 simulator motifs x 5 disclosed calibration variants = 200 episodes
```

The motif and calibration variants improve stress coverage, but they share one scientific lineage
inside each anchor. Suite scoring therefore treats the effective historical cluster count as eight.

## Why the first catalog stopped at eight

The V0 anchors were manually authored in `modelbench_clinical.py`. Each one has a reviewed trial
identity, source hash and field locators, a planning cutoff, eleven normalized design inputs, a
provenance label for each transformation, and explicit simulator limitations. The current catalog
contains 41 tracked provenance entries: 19 are `direct_anchor`, 9 are retrospective moment matches,
and 13 are V0 simulator surrogates. All eight source records are conservatively marked retrospective,
and the exact registry bytes are not vendored in the repository.

Before this intake layer, SimReplay had no ClinicalTrials.gov discovery adapter and no state between
“an NCT ID looks interesting” and “a hand-written active anchor.” VaxReplay's ImmPort/ClinicalTrials.gov
feasibility inventory can identify linkable studies and supported pre-results history, but it does
not provide the event target, effect assumptions, incidence/hazard, dropout, accrual, follow-up,
simulator transformation, or independent reviews that a ModelBench clinical anchor needs. Counting
those records as anchors would only turn a literature-search result into an inflated scientific
sample size.

Eight is enough to exercise the development plumbing. It is not enough for an official leaderboard:
the release blueprint requires at least 30 distinct scientific anchors.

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

With no new inventory, the current transparent development count is 8 and its numerical shortfall
to 30 is 22. The stricter Tier A release-ready count is currently 0, because the eight post hoc V0
sources do not carry pre-cutoff external witness bindings. Feeding 30 unnormalized candidates into
the inventory does not change either admitted count.
