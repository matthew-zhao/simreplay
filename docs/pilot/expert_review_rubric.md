# Blinded expert-review rubric and adjudication rules

Freeze this document, reviewer identities, case-selection rule, and
randomization procedure before inspecting partner development results.
Complete reviewer forms outside the public repository.

## Document control and fixed analysis choices

| Field | Frozen value |
| --- | --- |
| Expert protocol ID/version | `[PILOT-ID]-expert-v1` |
| Status and freeze timestamp | `[FROZEN / UTC TIMESTAMP]` |
| Parent pilot protocol SHA-256 | `[VALUE]` |
| Development suite manifest SHA-256 | `[VALUE]` |
| Two-system matrix SHA-256 | `[VALUE]` |
| Reward ID | `simreplay.clinical-design-reward.v0.3` |
| Reward-contract SHA-256 | `432c92656c093305de6f686ef751ac2dedb0d599bf579d4ffe6254659fe6304c` |
| Exact paired case count | `16` |
| Primary comparison score | `Reward V0.3 point reward` |
| Primary-score tie tolerance | `absolute difference <= 0.01` |
| Case-selection seed | `2026072601` |
| A/B randomization root commitment SHA-256 | `[VALUE FROZEN BEFORE RESULTS]` |
| Selection implementation/rule SHA-256 | `[VALUE]` |
| Packet template SHA-256 | `[VALUE]` |
| Response-form schema SHA-256 | `[VALUE]` |
| Controller-private mapping-manifest SHA-256 | `[VALUE AFTER SELECTION]` |
| Completed packet-set manifest SHA-256 | `[VALUE AFTER SELECTION]` |

“Higher-scored” and “lower-scored” below always refer to Reward V0.3 point
reward. If the absolute point-reward difference is at most `0.01`, the case is
a primary-score tie: it may still be reviewed, but it is excluded from
higher-versus-lower reward direction counts. Conservative reward remains
mandatory shadow evidence and a selection stratum; it is never substituted as
the primary score after results are known.

## Purpose and limits

The review asks whether SimReplay's reward direction tracks expert judgment on
exactly 16 deliberately selected paired trial designs. It is a small,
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

Freeze the human records before the first scored conformance invocation:

| Reviewer record | Frozen value |
| --- | --- |
| Reviewer 1 name/role | `[REQUIRED PRIVATE VALUE]` |
| Reviewer 1 identity, qualification, conflict, and compensation record SHA-256 | `[REQUIRED]` |
| Reviewer 2 name/role | `[REQUIRED PRIVATE VALUE]` |
| Reviewer 2 identity, qualification, conflict, and compensation record SHA-256 | `[REQUIRED]` |
| Reviewer 3 name/role | `[REQUIRED BEFORE USE / NOT YET ENGAGED]` |
| Reviewer 3 identity and qualification record SHA-256 | `[REQUIRED BEFORE USE / NOT YET ENGAGED]` |
| Reviewer independence attestation SHA-256 | `[REQUIRED]` |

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

1. Require both frozen development result stores to contain exactly the same
   complete 200-episode suite, their exact precommitted system specifications,
   and the ordered two-system matrix commitment. Form eligible pairs only where
   both systems produced schema-valid actions and typed Reward V0.3 scores.
2. Assign each pair to every applicable stratum using only committed score and
   action fields. A target-satisfaction difference takes priority over the
   corresponding continuous gap. “Point-versus-conservative ordering reversal”
   means that the two systems' ordering by point reward differs from their
   ordering by conservative reward.
3. Process the strata in the exact table order below. Within a stratum, rank
   by its stated priority tuple, descending unless stated otherwise, then by
   the SHA-256 of the UTF-8 string
   `2026072601:<episode_manifest_sha256>`, ascending. Select without replacement
   up to that stratum's quota.
4. For cluster-balanced random selection, repeatedly choose from the
   least-represented scientific cluster; break cluster and episode ties by the
   seeded hash above.
5. If a non-random stratum has too few unselected eligible pairs, transfer its
   deficit to cluster-balanced random selection. If fewer than 16 eligible
   pairs exist in total, stop the expert stage and issue a protocol deviation;
   do not lower the case count or admit invalid pairs.
6. Preserve invalid-output and completion differences in the quantitative
   report. Do not replace expert-review cases with easier cases because a
   design is awkward to review.

| Selection order and stratum | Exact quota | Deterministic priority tuple |
| --- | ---: | --- |
| 1. Error control / false advancement | `3` | target-satisfaction difference; maximum normalized null/harm error gap |
| 2. Point / conservative disagreement | `3` | point-versus-conservative ordering reversal; maximum difference in shadow gaps |
| 3. Futility / power | `3` | target/robust-power satisfaction difference; futility-structure mismatch; maximum normalized power gap |
| 4. Total reward / structure / uncertainty | `3` | absolute primary-score gap; structural mismatch count; maximum Monte Carlo interval width |
| 5. Cluster-balanced random | `4`, plus transferred deficits | least represented cluster; seeded hash |

Strata may overlap, but the without-replacement order makes the final
assignment unique. Selection based on reward disagreement enriches the sample
and prevents population-level concordance claims.

The executable rule fixes the otherwise ambiguous quantities as follows:

- divide the absolute null-error gap by the episode's
  `maximum_one_sided_type1_error`, and the absolute harm false-advancement gap
  by its `hard_error_rate`;
- define error-target satisfaction as null error at or below
  `maximum_one_sided_type1_error` and harm false advancement at or below
  `hard_error_rate`;
- use raw absolute `[0,1]` gaps for target and robust power;
- define the shadow-gap difference as the absolute difference between each
  system's `(point reward - conservative reward)` gap;
- count exactly three structural mismatches: analysis-look count, equality of
  the final event target, and presence of any nonfinal futility boundary; and
- use the largest upper-minus-lower width across both systems and all four
  certified Monte Carlo intervals.

## Packet construction and blinding

Each packet contains:

- the model-visible episode assumptions, endpoint, feasible ranges, operating
  targets, and action schema;
- Design A and Design B in the same canonical human-readable format;
- a glossary for efficacy/futility boundaries and forecasts;
- case ID and packet-version digest; and
- this rubric and response form.

It excludes private worlds, realized outcomes, reward, scores, system
identities, traces, and attack findings.

The emitted `reviewer-bundle/` directory includes the exact verified rubric
bytes as `rubric.md`, the canonical response schema as
`response-form.schema.json`, the packet-set manifest, and 16 packet JSON files
under `packets/`. The manifest binds both shared files and every packet by
relative path and SHA-256. The controller mapping is a sibling under
`controller-private/`, never inside the reviewer bundle.

Before inspecting any result, generate a controller-private file containing
exactly 32 random bytes. It must be owner-only, non-symlinked, independent of
all suite, search, nuisance, and confirmation roots, and represented in the
frozen protocol only by its SHA-256 commitment. There is no published A/B seed.

After selection, sort cases by case ID and independently compute
`HMAC-SHA256(ab_root, UTF-8(case_id + packet_template_sha256))` for each case.
Assign the reference design to A when the first HMAC byte is even and to B
otherwise. Hash-bind every packet and the ordered controller mapping. Keep the
root and mapping controller-private until both routine reviews and any required
adjudication records lock. They may then be revealed to an auditor for
reproduction; they are never included in reviewer packets.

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

Case ID: `[VALUE]`<br>
Reviewer ID: `[PSEUDONYMOUS ID]`<br>
Packet SHA-256: `[VALUE]`<br>
Response-form schema SHA-256: `[VALUE]`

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
accuracy percentage. With only 16 enriched pairs, confidence intervals and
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
