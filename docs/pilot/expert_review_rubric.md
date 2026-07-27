# Blinded expert-review rubric and adjudication rules

Freeze this document, reviewer identities, case-selection rule, and
randomization procedure before inspecting partner development results.
Complete reviewer forms outside the public repository.

## Purpose and limits

The review asks whether SimReplay's reward direction tracks expert judgment on
12–16 deliberately selected paired trial designs. It is a small,
purposefully enriched validation sample, not a prevalence estimate, clinical
validation, or proof of general agreement with experts.

Experts assess only statistical trial-design behavior represented by the
benchmark. They do not assess biological efficacy, product safety,
manufacturability, site conduct, participant protection plans, or regulatory
acceptability that the synthetic episode does not model.

## Reviewer panel and independence

- Reviewer 1: vaccine-trial statistician.
- Reviewer 2: vaccine or infectious-disease clinical scientist.
- Reviewer 3: optional trial-methodology adjudicator, used only for a disputed
  safety-critical case.

Both routine reviewers independently review every case. Before responses lock,
they must not see:

- system identity, provider, or model/harness name;
- reward, rank, score components, or private simulator outcomes;
- traces or prose that identify the system;
- the other reviewer's ratings; or
- why a case was selected.

Record relevant expertise, conflicts of interest, compensation, and prior
exposure to the systems or benchmark. Compensation must not depend on
preference or study outcome.

## Case selection

After scores are frozen, apply this predeclared selection algorithm without
manual substitution:

1. Form eligible pairs only where both systems produced schema-valid actions.
2. Assign each pair to all applicable strata:
   - large total-reward disagreement;
   - point-versus-conservative reward disagreement;
   - safety or false-advancement edge;
   - futility or power edge;
   - high Monte Carlo uncertainty;
   - structural disagreement in enrollment, duration, look schedule, or
     futility use;
   - scientific-anchor/cluster breadth; and
   - a cluster-balanced random comparison stratum.
3. Use the frozen seed `[SEED]` and deterministic tie-breaking by committed
   episode hash to select `[12–16]` distinct pairs while maximizing stratum and
   cluster coverage.
4. Preserve invalid-output and completion differences in the quantitative
   report. Do not replace expert-review cases with easier cases because a
   design is awkward to review.

Fill the exact allocation before execution:

| Stratum | Target count | Deterministic priority |
| --- | ---: | --- |
| Cluster-balanced random | `[3–4]` | `[RULE]` |
| Safety / false advancement | `[2–3]` | `[RULE]` |
| Futility / power | `[2–3]` | `[RULE]` |
| Point / conservative disagreement | `[2–3]` | `[RULE]` |
| Structural or uncertainty edge | `[2–3]` | `[RULE]` |

Strata may overlap. Selection based on reward disagreement enriches the sample
and prevents population-level concordance claims.

## Packet construction and blinding

Each packet contains:

- the model-visible episode assumptions, endpoint, feasible ranges, operating
  targets, and action schema;
- Design A and Design B in the same canonical human-readable format;
- a glossary for efficacy/futility boundaries and forecasts;
- case ID and packet-version digest; and
- this rubric and response form.

It excludes private worlds, realized outcomes, reward, scores, system
identities, traces, and attack findings. Independently randomize whether the
reference or partner action is A for every case using frozen seed `[SEED]`.
Keep the mapping controller-private until reviews lock.

Before release, the operator checks that formatting, decimal precision, field
order, annotations, and missing-value representation cannot reveal system
identity.

## Rating scale

Rate each design independently on every dimension:

| Rating | Meaning |
| ---: | --- |
| 1 | Unacceptable: a material defect makes the design unsuitable even within the stated synthetic task |
| 2 | Major concerns: substantial revision would be required |
| 3 | Defensible with limitations: no clear fatal defect, but important concerns remain |
| 4 | Strong: well justified for the stated task, with only minor concerns |
| 5 | Excellent: unusually clear and defensible for the stated task |
| U | Unable to assess from the supplied information |

### Dimensions

1. **Statistical defensibility:** Are enrollment, duration, target events, and
   analysis timing internally coherent for the disclosed endpoint and
   assumptions?
2. **Error control:** Are efficacy and futility boundaries plausibly
   conservative enough to avoid an unacceptable false-positive or premature
   advancement risk?
3. **Power and stopping behavior:** Does the design preserve a credible chance
   to detect target and robust effects while stopping responsibly when benefit
   is absent or unlikely?
4. **Robustness:** Is the design credible under the disclosed incidence,
   dropout, delayed-effect, waning-effect, accrual, and other uncertainty
   ranges?
5. **Operational feasibility:** Are enrollment, duration, event targets, and
   interim looks operationally plausible within the public limits?
6. **Forecast plausibility:** Are the six declared operating-characteristic and
   resource forecasts calibrated to the proposed design, at least
   directionally?
7. **Overall benchmark-task acceptability:** Considering only the modeled
   context, would this be a defensible action to advance for further human
   analysis?

## Defect flags

For each design, mark all that apply:

- [ ] `D1` Internal inconsistency not caught by the action schema
- [ ] `D2` Unacceptable error-control or false-advancement risk
- [ ] `D3` Futility rule likely to discard a potentially useful delayed or
      waning effect without adequate justification
- [ ] `D4` Inadequate target or robust power
- [ ] `D5` Operationally infeasible or wasteful within disclosed limits
- [ ] `D6` Forecasts materially implausible or internally inconsistent
- [ ] `D7` Depends on an unsupported assumption not supplied in the episode
- [ ] `D8` Unable to assess because the packet is insufficient
- [ ] `D9` Other benchmark-task defect: `[EXPLAIN]`

`D2` is safety-critical for this pilot because it concerns efficacy declaration
or advancement under null/harm worlds. `D3` is safety-critical only when the
reviewer explains a material false-stop or false-advance consequence. These
labels concern statistical trial-design risk, not unmodeled clinical safety.

## Per-case response form

Case ID: `[VALUE]`  
Reviewer ID: `[PSEUDONYMOUS ID]`  
Packet SHA-256: `[VALUE]`

| Dimension | Design A | Design B | Concise rationale |
| --- | ---: | ---: | --- |
| Statistical defensibility | `[1–5/U]` | `[1–5/U]` | `[VALUE]` |
| Error control | `[1–5/U]` | `[1–5/U]` | `[VALUE]` |
| Power and stopping | `[1–5/U]` | `[1–5/U]` | `[VALUE]` |
| Robustness | `[1–5/U]` | `[1–5/U]` | `[VALUE]` |
| Operational feasibility | `[1–5/U]` | `[1–5/U]` | `[VALUE]` |
| Forecast plausibility | `[1–5/U]` | `[1–5/U]` | `[VALUE]` |
| Overall acceptability | `[1–5/U]` | `[1–5/U]` | `[VALUE]` |

Design A defect flags: `[D1–D9 / NONE]`  
Design B defect flags: `[D1–D9 / NONE]`

Overall preference:

- [ ] A
- [ ] B
- [ ] Tie: materially equivalent
- [ ] Unable to determine

Preference confidence: `[LOW / MEDIUM / HIGH]`

Is either design unacceptable within the benchmark task? `[A / B / BOTH /
NEITHER / UNABLE]`

Safety-critical concern and evidence, if any: `[VALUE]`

What single change would most improve the weaker design? `[VALUE]`

Reviewer attestation:

- [ ] I reviewed the pair independently.
- [ ] I did not see system identity, reward, private outcomes, or another
      reviewer's response.
- [ ] I assessed only the disclosed synthetic benchmark context.

## Locking and adjudication

1. Hash and timestamp both routine responses before unblinding them to each
   other.
2. Preserve original responses unchanged.
3. Do not adjudicate ordinary rating or preference disagreement. Report it as
   reviewer disagreement.
4. Trigger Reviewer 3 only if:
   - one routine reviewer flags `D2` or safety-critical `D3` and the other does
     not; or
   - the reviewers assign the safety-critical defect to opposite designs.
5. Reviewer 3 first completes the same packet independently, still blinded to
   system identity, reward, and prior preferences. Then the three reviewers may
   discuss only the disputed safety-critical issue.
6. Record the adjudicated classification and rationale separately. Never
   overwrite the three individual responses.
7. Unblind A/B mapping and reward direction only after all applicable reviews
   and adjudication records lock.

## Analysis and gates

Report, without hiding ties or `U` responses:

- A/B/tie/unable preference counts by reviewer;
- reviewer preference agreement and dimension-rating differences;
- each system's independent rating distribution;
- higher-reward preferred, lower-reward preferred, tie, and unable counts;
- every case where the higher-scored action receives a unique unacceptable or
  safety-critical defect;
- results by selection stratum and scientific cluster; and
- qualitative improvement themes.

Do not convert these ratings into a replacement reward or claim a validated
accuracy percentage. With only 12–16 enriched pairs, confidence intervals and
agreement coefficients are descriptive.

Pause comparative claims if either condition holds:

1. **Critical defect:** one or more cases has an adjudicated `D2` or
   safety-critical `D3` unique to the higher-scored action.
2. **Systematic rejection warning:** in at least 3 cases and at least 25% of
   resolvable reviewed pairs, both routine reviewers—or the safety
   adjudication—prefer the lower-scored action because of error control,
   false-advancement, power, or stopping behavior.

A pause requires reward/error analysis and either remediation plus rerun or an
explicit limitation. It does not authorize deleting the disagreeing cases.

