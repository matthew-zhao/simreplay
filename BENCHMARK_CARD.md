# SimReplay ModelBench V1 benchmark card

## Status

**Version:** v0.1 research preview  
**Official-score eligible:** No  
**Regulatory or clinical decision use:** No

ModelBench V1 is a transparent, simulator-backed development benchmark. It does not provide an
official, sealed, or regulatory score. Its current purpose is to test benchmark mechanics, compare
model-and-harness behavior during development, and support validation research.

## Measurement target

ModelBench evaluates a model-and-harness system's ability to propose a structured two-arm
prophylactic-vaccine efficacy-trial design under disclosed planning assumptions and uncertainty
ranges.

The primary track measures the complete system: model, harness, prompt assembly, tools, runtime
policy, and output decoding. A fixed-runner model-only contract exists, but does not yet have its own
orchestration command.

The model chooses:

- maximum enrollment and administrative duration;
- the final event target and up to three interim analyses;
- efficacy and optional futility boundaries; and
- forecasts for Type I error, false advancement under harm, target and robust power, expected
  enrollment, and expected duration.

It receives five public files and returns one schema-conforming JSON action. Private simulator
worlds, replication banks, roots, and reference actions are not included in the public task package.

## Current suites

| Tier | Episodes | Purpose |
| --- | ---: | --- |
| Conformance | 5 | Invocation, packaging, schema, receipt, and scoring plumbing |
| Development | 200 | Transparent iteration and paired system comparison |
| Sealed leaderboard | 0 | Planned; not constructed |
| Sealed reserve | 0 | Planned; not constructed |

The development suite contains:

- 50 retrospective trial anchors: 8 manually normalized and 42 provisional, contact-free
  ClinicalTrials.gov API-v2 catalog entries captured on 2026-07-15;
- 4 episodes per anchor;
- 5 structural motifs and 5 public calibrations, each appearing 40 times;
- 6 hidden simulation scenarios per episode; and
- 54,400 `simtrial` replications.

These are source-anchored, protocol-calibrated counterfactual planning problems—not reconstructions
of historical participant data or trial outcomes. The 50 anchors are aggregation clusters, not a
claim of 50 independent scientific lineages. Every current anchor is retrospective; zero are
prospectively captured Tier-A anchors.

The separate C-ImmSim bank contains 50 unscored interface-stress tasks. It has no verified simulator
labels and contributes no benchmark score.

## Scoring and uncertainty

Reward V0.3 is constraint-first. A point reward below `0.5` means the design missed at least one
point-estimate operating target: error control, target power, or structural robust power. Meeting
all three moves the design to at least `0.5`; only then can resource efficiency and forecast
calibration raise the reward toward `1.0`. Resource use is averaged equally across null, harm,
target, and robustness bank kinds.

The conservative shadow applies the same boundary to one-sided Monte Carlo safety upper bounds and
power lower bounds. Small development banks often cannot establish those bounds tightly even when
their observed point estimates meet the targets, so conservative misses are reported as
uncertainty warnings/audit evidence rather than point-reward constraint failures. A release
certification policy still needs a predeclared, adequately powered replication bank and may impose
stronger confidence-bound gates.

New suites write Reward V0.3. Historical V0.2 artifacts remain readable and are checked against the
exact V0.2 formula; they are not silently rescored as V0.3.

Invalid, missing, timed-out, harness-failed, and evaluator-failed episodes receive `-1.0` and remain
in the denominator. Complete-suite scoring requires 100% accounting.

Families are aggregated within historical-anchor clusters, and the headline score macro-averages
the 50 clusters. Uncertainty is a deterministic 95% percentile interval from 10,000
anchor-cluster bootstrap replicates. Reports should retain the score vector rather than present only
the scalar reward.

## Current validation evidence

The repository includes engineering tests and five deterministic construct-validity policies. It
does not yet include:

- committed multi-model benchmark results;
- an expert human baseline;
- a blinded external validation study;
- a completed rank-stability or replication-budget study;
- an independently implemented scientific simulator; or
- an official scorer or authenticated submission service.

The retrospective historical-reference policy is leaderboard-ineligible and is not an oracle.

Automatic action-level red teaming reproduced seven evaluator-consistent simulated designs that
scored `0.864`–`0.917` under Reward V0.2 despite robust-power p10 values of only `0.50`–`0.625`
against a required `0.75`. In plain English, V0.2 let efficiency, forecasts, and strong performance
in easier worlds hide failure in harder plausible worlds. This is a benchmark robustness failure
inside the committed simulator, not evidence that any real vaccine or trial caused harm.

The same audit observed zero benchmark error outcomes in 64 safety-bank replications—false efficacy
declarations under null or harmful effects, not clinical adverse events. Zero observations do not
prove the true error rate is zero: the one-sided 95% upper bound is about `4.06%`. Reward V0.3
closes the compensation path at the point-estimate layer while retaining confidence-bound
shortfalls as separate uncertainty evidence on small development banks.

## Intended uses

- Development and QA of model-and-harness clinical-design behavior.
- Research on structured decisions, simulator-backed evaluation, and reward-hacking defenses.
- Transparent comparison of complete systems with configuration-bound reporting.
- Small, explicitly non-official design-partner validation pilots only after every published entry
  gate—including action-level reward reachability testing—is implemented and reviewed.

## Out-of-scope uses

- Predicting whether a vaccine is efficacious, safe, or manufacturable.
- Selecting antigens, immune targets, vaccine platforms, or clinical candidates.
- Making real clinical, regulatory, manufacturing, procurement, or investment decisions.
- Claiming performance on real trial outcomes or the whole vaccine-development lifecycle.
- Producing an official public leaderboard score.
- Treating synthetic simulator performance as biological ground truth.

## Simulator limitations

ModelBench V1 reduces every anchor to a balanced two-arm, time-to-first-event, stratified Cox design
with piecewise-constant hazards. It does not model immune biology, adverse events or safety
monitoring, adherence, exposure networks, site conduct, geography, recruitment correlations,
variant evolution, manufacturing, regulatory review, or the complete estimands and missing-data
procedures of the source protocols.

A high score means only that a submitted design performed well under the committed V1 simulator
families.

## Contamination and release posture

The development suite, generator code, public reward, and transparent default roots are public and
reconstructible. Development scores must not be reported as contamination-resistant.

The planned official release requires prospectively witnessed sources, private suite material,
lineage-disjoint leaderboard and reserve sets, a production evaluator, authenticated receipts, and
external release controls. Those components do not currently exist.

## Reproduction

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.lock
python -m pip install --no-deps -e .

pytest -q
ruff check .
ruff format --check .
ty check src/simreplay

simreplay modelbench-suite-show --tier conformance
simreplay modelbench-suite-show --tier development
simreplay modelbench-release-blueprint
simreplay clinical-reward-redteam --evaluation-budget 128
```

The dependency file pins versions but not artifact hashes. The optional `simtrial` Docker build
also resolves transitive CRAN packages at build time. This preview therefore claims deterministic
evaluation contracts, not bit-reproducible builds.

## Reporting requirements

Any published result should include:

- benchmark and suite commitments;
- requested and resolved model identity;
- harness, adapter, runtime, and tool/network policy;
- timeout, turn policy, and sampling configuration;
- completion and validity rates;
- score vector, uncertainty, and paired-comparison method;
- runtime and cost; and
- the limitations in this card.

Do not report a ranking from a hand-selected subset of successful episodes.

## Further documentation

- [ModelBench V1](docs/modelbench_v1.md)
- [Threat model](docs/threat_model.md)
- [Official-release requirements](docs/modelbench_official_release.md)
- [Reward red teaming](docs/reward_redteam.md)
- [Licensing and commercial boundary](LICENSING.md)
- [Third-party notices](THIRD_PARTY_NOTICES.md)
