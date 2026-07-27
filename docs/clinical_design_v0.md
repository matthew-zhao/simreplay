# Clinical-design V0 cohort

## What “cohort” means

The V0 cohort is the complete frozen evaluation unit, not only a collection of prompts. Each
episode contains a model-visible trial-planning query, a typed open-action response contract, a
committed private simulation bank, and a fixed scorer. It is a **protocol-calibrated synthetic
evaluation**: public trial documents supply plausible design ranges, while `simtrial` generates new
counterfactual event histories. It does not reconstruct participant records, reproduce an actual
trial, or use real participant-level data as simulator truth.

V0 asks a system to design a primary event-driven vaccine-efficacy trial. The response selects the
maximum enrollment, administrative duration, final event target, up to three interim looks,
efficacy and optional futility boundaries, and forecasts of the resulting operating
characteristics. This is an open structured decision, not a choice among a short list of designs.

**V0 is a protocol-calibrated Cox time-to-event surrogate.** It borrows planning quantities and
constraints from historical protocols, then evaluates decisions in simplified `simtrial` worlds.
It does not reproduce either trial's complete statistical analysis plan, participant data,
operational conduct, immune biology, safety monitoring, or regulatory decision process. The HVTN
702 episode is specifically a **Cox futility surrogate**, not a reimplementation of the historical
HVTN 702 non-efficacy rule.

## Public and hidden surfaces

| Model-visible | Evaluator-only |
| --- | --- |
| Endpoint and efficacy margin | Realized scenario parameters and effect profiles |
| Planning assumptions and disclosed uncertainty ranges | HMAC-derived seeds and replication bank |
| Feasible design bounds and operating targets | Complete simulated potential trajectories |
| Source-dossier identity and hashes | Per-scenario outcomes and unreleased evaluator state |
| Action schema and one-shot instructions | Holdout families, nuisance transformations, and final scoring details where sealed |

Every submitted action is evaluated against the same committed replications. The score can
therefore measure type-I error at the efficacy margin, false advancement under harm, power at the
target effect, robustness to departures such as delayed or waning efficacy, resource efficiency,
and forecast calibration without letting a submission select favorable random draws.

### Resource-efficiency anti-gaming contract

Reward contract `simreplay.clinical-design-reward.v0.3` is constraint-first. A design must satisfy
all point-estimate operating targets—null/harm error control, target-effect power, and robust-power
p10—before efficiency or forecast accuracy can raise its reward. Any point-target miss stays
strictly below `0.5`; meeting every point target produces at least `0.5`. Above that boundary,
efficiency and forecast calibration are combined in their frozen `9:5` relative weighting and can
raise the reward toward `1.0`. This prevents good forecasts or low resource use from compensating
for a design that does not meet a required operating characteristic.

V0.3 still does not measure efficiency only in the target-effect world. It first computes expected
enrollment and duration within each of the four bank kinds (`null_boundary`, `harm`, `target`, and
`robustness`), using declared scenario weights within a kind. It then gives each bank kind exactly
25% weight. This balanced mixture makes a design pay for continuing an oversized trial when the
intervention is ineffective or harmful, even when that same design stops early in favorable target
worlds. The score publishes the per-kind and balanced-mixture resource values so this calculation
is auditable.

The six model forecasts remain unchanged: enrollment and duration forecasts are still explicitly
**under the target effect**, alongside the four operating-characteristic forecasts. They are used
for calibration, not as the efficiency denominator. When an episode fixes enrollment to one value
(as HVTN 702 does), enrollment has zero normalized cost because it is not a model choice; duration
and stopping behavior remain eligible efficiency dimensions.

The conservative shadow mirrors the constraint-first formula using one-sided 95% safety upper
bounds and power lower bounds. On a small development bank, those confidence bounds can remain too
wide even when no error was observed, so conservative shortfalls are warnings/audit evidence rather
than point-target failures. The point constraints remain the training-reward gate. Official
certification would require a predeclared bank large enough for its confidence-bound policy.

Newly built cohorts write V0.3. Historical V0.2 manifests and scores remain readable and are
validated with their exact frozen V0.2 reward contract; they are not rewritten or silently
rescored.

## Larger banks, sharding, and uncertainty

The smoke bank contains too few repetitions to estimate rare false positives or power. The larger
transparent development profiles contain 7,000 replications for COVE and 6,500 for HVTN 702. They
put 2,000 replications in the null-margin scenario, 1,000 each in the no-benefit and target
scenarios, and 500 in each robustness scenario.

The evaluator deterministically divides these banks into work packets of at most 128 replications:
55 shards for COVE and 51 for HVTN 702. Shards can run in parallel or be retried independently, but
they are not scored independently. SimReplay validates every result, reconstructs the complete
committed bank, and scores once. It reports one-sided 95% Monte Carlo bounds, a point-estimate
reward, a conservative reward, and `pass`, `fail`, `inconclusive`, or `not_eligible` certification.
Smoke banks are always `not_eligible`, and all current scores remain ineligible to be official
release scores. See [Clinical replication banks and sharding](clinical_sharding.md) for the exact
counts, integrity rules, confidence policy, runtime implications, and proposed release-candidate
sizes.

## Primary-source calibration anchors

### COVE / mRNA-1273-P301 (transparent development anchor)

The [COVE statistical analysis plan](https://cdn.clinicaltrials.gov/large-docs/27/NCT04470427/SAP_001.pdf)
records a 1:1 design with a null hypothesis of vaccine efficacy at most 30% (hazard ratio at least
0.7), a 60% target efficacy, and 151 primary events for 90% power. It planned efficacy looks at
approximately 53, 106, and 151 events, using a one-sided 0.025 O'Brien–Fleming spending design, and
enrollment of up to approximately 30,000 participants (SAP pp. 20 and 51–52). These facts make COVE
a useful positive-effect development anchor for checking the trial-design interface and simulator
scale.

The downloadable SAP is version 2.0 dated March 8, 2021. It says the original SAP version 1.0 was
dated September 10, 2020 and finalized before the first interim analysis, but the downloaded file
itself is post-outcome. It must therefore be marked retrospective evidence unless an independently
archived pre-outcome artifact is obtained. The later [COVE trial publication](https://www.nejm.org/doi/full/10.1056/NEJMoa2035389)
reported 30,420 randomized participants, 11 versus 185 primary cases, and 94.1% efficacy. Those
results are a retrospective plausibility check only; they are not labels for the hidden simulation
bank.

### HVTN 702 / Uhambo (null and futility stress anchor)

The [HVTN 702 statistical analysis plan](https://cdn.clinicaltrials.gov/large-docs/49/NCT02968849/SAP_001.pdf)
describes a target sample size of 5,400, two years of Stage 1 follow-up, a planning dropout rate of
0.05 per person-year, and placebo HIV incidence of 0.04 per person-year (SAP pp. 40–42). Its formal
non-efficacy monitoring began at 59 infections, and its operating targets included 256 infections
for 90% power to distinguish a 50% design alternative from a null efficacy of at most 25% (SAP
pp. 32–34). This makes it a complementary stress anchor for futility, low or absent benefit, and
slow endpoint accrual.

In plain English, this episode asks: **can a design stop an expensive, long-running trial when the
vaccine is not helping, without stopping too early when useful protection is delayed or fades over
time?** An efficacy boundary says “the evidence is strong enough to declare benefit.” A futility
boundary says “continuing is unlikely to establish the required benefit.” Earlier futility can
save time, but an aggressive rule can discard a vaccine whose effect appears late.

The model receives a fixed maximum enrollment of 5,400 and a maximum of two years of follow-up per
participant. It chooses the overall administrative duration, event-driven analysis looks,
efficacy boundaries, optional futility boundaries, and operating-characteristic forecasts. Hidden
replications cover the 25% efficacy margin (hazard ratio 0.75), no benefit (hazard ratio 1.0), the
50% target effect, slow enrollment, low incidence, high dropout, delayed onset, and waning
protection.

The reference surrogate retains a 59-infection monitoring look but does not apply futility there,
because V0 cannot represent the historical Month-18.5 maturity gate. It adds a disclosed proxy Cox
futility look at 200 infections and a final look at 256 infections. The 200-infection futility look
was **not** specified by the HVTN 702 SAP; it is a transparent benchmark transformation.

The [primary HVTN 702 publication](https://www.nejm.org/doi/full/10.1056/NEJMoa2031499) reported
5,404 participants, 138 infections in the vaccine group and 133 in the placebo group, a hazard
ratio of 1.02, and stopping after prespecified non-efficacy criteria were met. As with COVE, those
later outcomes validate whether simulated null worlds are qualitatively credible; they do not
become per-replication truth. The SAP artifact is version 1.4 dated January 22, 2020, so a sealed
release must verify its capture history and planning cutoff rather than relying on the date printed
inside the PDF alone.

#### HVTN 702 surrogate limitations

The historical rule was more involved than the action supported by V0. The surrogate omits the
SAP's two risk windows, dual estimators and concurrence requirements, exact harm boundary,
Month-18.5 maturity condition, and Bayesian projection of future endpoint accrual. It replaces the
primary cumulative-incidence machinery with one Cox hazard-ratio margin and approximates delayed
or waning effects with piecewise hazards. Its global administrative cap plus per-subject follow-up
limit are simplified operational representations.

It also does not model adherence, exposure networks, behavioral change, immune measurements,
adverse events, site operations, or other reasons a real prevention trial can succeed or fail. The
published HVTN 702 outcome is used only as a retrospective plausibility check. It is not copied
into the simulator, and this transparent development anchor is not a leakage-safe historical
replay.

## Leakage and time-travel posture

For every episode, the source dossier must state an `as_of` planning cutoff and classify every
artifact as planning-time or retrospective-validation evidence. Release construction should:

1. retain the original bytes, retrieval date, SHA-256 digest, and exact page references;
2. expose only facts demonstrably available by the planning cutoff;
3. keep post-cutoff outcomes out of prompts, world construction, and simulator labels;
4. split sealed evaluation by world or generator family, not only by random seed;
5. commit private banks and seed roots before accepting submissions; and
6. withhold per-episode rewards and hidden outcomes until the cohort is retired.

The COVE- and HVTN-derived episodes are transparent development anchors, not by themselves Tier A
sealed evaluation. A Tier A release additionally needs independently witnessed pre-cutoff source
captures, precommitted private banks, and holdout families that are not recoverable from the public
trial identities.

## C-ImmSim track: useful, but not release-ready

C-ImmSim belongs in a separate antigen/immune-response track rather than inside this clinical-trial
design cohort. Its mechanistic immune simulation could eventually support open-set epitope or
antigen nomination and immune-response forecasting. The [current CNR web service](https://kraken.iac.rm.cnr.it/C-IMMSIM/index.php?page=0)
is interactive and publishes broad terms of use, but it does not document a stable automation API,
an engine build identifier, or raw numerical time-series export. The
[author's C-ImmSim page](https://wwwold.iac.rm.cnr.it/~filippo/c-immsim/index.html) directs users to
contact the author about the software.

Accordingly, the present integration should remain parser/conformance work and must not mint
official simulator labels. Dataset generation is gated on permission for automation and artifact
redistribution, a stable executable or build identity, raw numeric outputs, reproducibility details,
and capture receipts binding the exact seed, inputs, outputs, and engine version. Plot digitization
or unattended scraping is not an adequate substitute.

## Interpretation limit

A high V0 score means that a design performs well within the committed time-to-event simulation
families. It does not establish biological efficacy, clinical safety, manufacturability, or the
validity of a vaccine candidate. For HVTN 702, it also does not show that the submitted rule would
have reproduced the historical monitoring decision or would be suitable for an actual HIV vaccine
trial.
