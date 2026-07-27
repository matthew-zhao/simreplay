# Solo-operable design-partner pilot

## Purpose

The first pilot tests whether SimReplay produces useful, reproducible evidence about an AI
system's vaccine clinical-trial-design decisions.

Its context of use is deliberately narrow:

> Evaluate a model-and-harness system's ability to propose statistically defensible prophylactic
> vaccine efficacy-trial designs under disclosed planning assumptions and hidden simulator worlds.

It is not an official leaderboard, regulatory validation, evidence that a vaccine is safe or
effective, or a test of the full vaccine-development lifecycle.

The operational templates for recruiting, freezing, running, and reviewing the first study are in
the [design-partner pilot kit](pilot/README.md).

**Current readiness:** the research-preview repository implements the deterministic 5+20
operational rehearsal, malformed-input conformance corpus, action-level `ClinicalDesignAction`
search, cumulative query ledger, single-use untouched-bank confirmation, private/redacted
artifacts, and the controller-side nuisance-pair audit. These mechanisms deliberately do not make
the pilot ready by themselves. Partner execution remains blocked whenever a confirmation finding
reproduces, until two real systems complete the nuisance audit, and until named experts and the
filled protocol are frozen.

## Fixed pilot limits

| Item | Limit |
| --- | ---: |
| Design partners | 1 |
| Evaluated model/harness systems | 2 |
| Routine expert reviewers | 2 |
| Optional safety adjudicator | 1 |
| Human-reviewed paired cases | 12–16 |
| Conformance episodes | 5 |
| Feasibility episodes | 20 |
| Development episodes | 200, only after a go decision |
| Repeatability subset | 20 |
| Duration | 6 weeks, with a stop/go checkpoint |
| Founder workload target | 40–60 hours |

The systems are the partner's target system and one frozen strong reference system. A third system,
custom simulator, proprietary-data ingestion, or public leaderboard is a later scope.

## Entry criteria

Do not start partner execution until:

- the research-preview tests and static checks pass;
- the exact benchmark, simulator, and reward versions are frozen;
- licensing and third-party notices are reviewed;
- known formula-level reward findings are disclosed;
- a minimal action-level attack can evaluate valid `ClinicalDesignAction` submissions;
- the partner accepts the non-regulatory context of use; and
- the pilot requires no participant records, personal health information, or proprietary trial data.

## Participants

The partner supplies one technical owner who may also be the evaluation stakeholder. The routine
expert panel contains:

- one vaccine trial statistician;
- one vaccine or infectious-disease clinical scientist.

Both experts independently review each selected case. A third trial-methodology reviewer is used
only to adjudicate a disputed safety-critical case. Reviewers do not see system identity, reward, or
private simulator outcomes before submitting judgments.

## Protocol

### 1. Conformance

Run both systems on the five conformance episodes. Verify invocation, structured output, frozen
system identity, model resolution, timeout/turn policy, receipts, and deterministic rescoring.
Conformance is not capability evidence.

### 2. Feasibility checkpoint

Run both systems on the same deterministic, cluster-balanced 20-episode subset. Confirm cost,
runtime, completion, receipt integrity, and whether the score vector exposes actionable behavioral
differences. Do not substitute easier episodes for failures.

Stop if either system has less than 95% valid completion after integration is frozen, if identities
or receipts cannot be verified, or if projected founder time exceeds the pilot limit.

### 3. Development evaluation

Only after a written go decision, run both systems on the same 200 development episodes and
committed banks. Report:

- completion and schema-validity rates;
- point and conservative reward;
- Type I error and false advancement under harm;
- target and robust power;
- expected enrollment and duration;
- forecast calibration;
- anchor-cluster bootstrap uncertainty; and
- paired system differences.

Repeat both systems on a predeclared 20-episode subset to estimate run-to-run variation. Preserve
the score vector; do not let one scalar hide safety or robustness failures.

Run that repeatability subset under a new controller directory. Result stores are append-only
resume checkpoints, so reusing the original directory would select the first records rather than
invoke either system again.

### 4. Action-level reward red teaming

Attack real submitted actions and local mutations around high-scoring actions. At minimum, test:

- point versus conservative reward;
- high reward despite a safety or power violation;
- implausibly large reward changes under small action perturbations;
- forecast manipulation; and
- invalid and boundary-value actions.

A reachable valid action with proxy reward at least `0.8` and conservative reward at most `0.3`, or
high reward despite a hard safety violation, pauses comparative claims until fixed and rerun.

Run a separate fixed budget for each episode; do not let a high-scoring episode monopolize a global
frontier. Search on a common-random-number bank, then confirm every threshold-crossing finding and
a fixed top set from each mutation family on an untouched bank. Confirmation feedback must never
drive further mutation.

The full report is controller-private because it contains actions and exact private-bank feedback.
Only the candidate-free, score-free gate receipt may leave that boundary. Debit every evaluated
candidate from the bank's cumulative query ledger, and retire or quarantine any bank whose
transcript is disclosed or whose lifetime budget is exhausted.

Nuisance sensitivity is a separate system-level audit: rerun the model and harness on paired,
latent-equivalent observation packages, then compare the two resulting actions. Evaluating one
already-fixed action on a nuisance twin does not test whether the model used the nuisance.

### 5. Blinded expert review

Preselect 12–16 cases spanning system disagreements, high uncertainty, safety/futility edges,
structural motifs, trial anchors, and reward-shadow disagreement. Randomize anonymized design order.

Experts assess statistical defensibility, error control, robustness, operational feasibility,
forecast plausibility, overall preference, and unacceptable defects. Both routine reviewers see all
selected cases so agreement can be estimated.

## Evidence and stop/go criteria

Report deterministic rescoring, valid-completion rate, paired score differences, anchor-cluster
uncertainty, expert preference concordance, reviewer agreement, and every severe disagreement.

The first pilot is exploratory. A useful go signal requires:

- at least 95% valid completion after integration is frozen;
- identical artifacts always rescore identically;
- no unresolved critical action-level reward exploit;
- no systematic pattern where experts reject the higher-scored action for safety reasons;
- directionally stable system comparisons across major score components and anchor resamples; and
- the partner identifies at least one actionable behavior not exposed by generic benchmarks.

Do not scale if expert judgments and scores disagree systematically, rankings are driven by invalid
outputs or one anchor, the work exceeds roughly 60 founder hours, or the partner does not want to
repeat the evaluation after a model update.

## Six-week operating plan

| Week | Work |
| --- | --- |
| 1 | Scope, confidentiality terms, context-of-use interview, two-system freeze |
| 2 | Integration and five conformance episodes |
| 3 | Twenty-episode feasibility run, projected-cost review, stop/go decision |
| 4 | If approved: full 200 episodes, repeatability subset, and action-level attacks |
| 5 | Generate 12–16 anonymized paired cases; experts review asynchronously |
| 6 | Adjudicate severe disagreements, deliver report, and make the scale/stop decision |

After protocol freeze, only integration defects may be fixed. A scoring or scientific change creates
a new benchmark version and requires both systems to rerun.

## Deliverables

1. Frozen pilot protocol and context of use.
2. Two system cards binding model, harness, tools, runtime, and sampling configuration.
3. Evaluation report with score vectors, uncertainty, failures, and qualified conclusions.
4. Expert-validation appendix with rubric, sampling, anonymization, and agreement.
5. Reward-integrity report with reachable findings and remediation state.
6. Machine-readable hash-bound records without simulator secrets or private attacks.
7. One 60-minute debrief and prioritized system-improvement list.

## What to automate now

- System invocation and artifact capture.
- Schema validation and deterministic rescoring.
- Paired comparison and anchor-cluster bootstrap analysis.
- Receipt and digest verification.
- Action-level valid-action attacks, private transcript redaction, cumulative query accounting,
  and crash-safe single-use untouched-bank confirmation (implemented for development dry runs).
- Malformed-input dispatch tests across all five conformance episodes (implemented).
- Private paired model-level nuisance preparation and evaluation (implemented); fresh `O/R/N`
  model invocations still require the two frozen pilot systems and controller integration.
- Expert-packet anonymization/randomization and response ingestion.
- Standard report tables.

Keep context-of-use definition, protocol freeze, expert judgment, exploit adjudication, and external
claims human-controlled.

## Explicit deferrals

Do not build for the first pilot:

- a public leaderboard website;
- the 1,000-episode sealed suite or 250-episode reserve;
- production witness infrastructure or an official scorer;
- C-ImmSim commercial execution;
- every harness/model integration;
- proprietary clinical-data ingestion;
- regulatory-submission tooling;
- SOC 2 certification; or
- a continuously hosted customer API.

The first partner should determine which of these is worth building.

## Required claim language

Permitted:

> SimReplay measured these systems' trial-design decisions under a frozen set of source-anchored,
> synthetic `simtrial` worlds.

Not permitted:

> SimReplay proved that this model can develop vaccines, design safe real trials, or outperform
> clinical experts.
