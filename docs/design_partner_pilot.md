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
the pilot ready by themselves. Scored partner execution remains blocked until the Reward V0.3
untouched-bank gate and the one-time SimReplay-wide expert-validation gate pass and the filled
protocol and two system cards are frozen. The two real systems complete the nuisance audit only in
the evidence-grade extension; comparative nuisance-robustness claims remain blocked until that
audit is complete. Partner-specific blinded review is a separately purchased add-on.

## Fixed pilot limits

| Item | Limit |
| --- | ---: |
| Design partners | 1 |
| Evaluated model/harness systems | 2 |
| Partner-specific expert reviewers | 2, only with add-on |
| Optional safety adjudicator | 1, separately approved |
| Partner-specific human-reviewed paired cases | 16, only with add-on |
| Conformance episodes | 5 |
| Feasibility episodes | 20 |
| Development episodes | 200, only after a go decision |
| Repeatability subset | 20 |
| Founding-validation duration | Approximately 3 weeks |
| Duration with evidence-grade extension | Up to 6 weeks |
| Founder workload target | 40–60 hours |
| Founding-validation professional fee | $7,500 |
| Evidence-grade extension | +$5,000, only after written mutual go |
| Maximum professional fee through extension | $12,500 |
| Partner-specific expert review | +$5,000 at cost; extension only; elect before scored execution |

The systems are the partner's target system and one frozen strong reference system. A third system,
custom simulator, proprietary-data ingestion, or public leaderboard is a later scope.

The founding validation includes 5 conformance and 20 feasibility episodes,
bounded reward-hacking checks, a concise report, and a readout. The 200-episode
development run, repeatability and nuisance audits, and deeper analysis belong
to the separately authorized extension. The fixed fees are independent of the
result. The Partner runs its target system through its own provider account;
routine Evaluator-side reference inference is included. The expert add-on is
available only with the extension, must be elected before scored execution,
funds two fixed honoraria, and is passed through at cost. No other
pass-through expense is incurred without written approval.

The 200 development episodes come from 50 retrospective aggregation clusters: 8 manually
normalized anchors and 42 provisional registry-scale normalizations. There are currently zero
prospectively captured Tier-A anchors. “Source-anchored” therefore describes provenance and
calibration, not a sealed historical or contamination-resistant evaluation.

## Entry criteria

Do not start partner execution until:

- the research-preview tests and static checks pass;
- the exact benchmark, simulator, and reward versions are frozen;
- licensing and third-party notices are reviewed;
- known formula-level reward findings are disclosed;
- a minimal action-level attack can evaluate valid `ClinicalDesignAction` submissions;
- the partner accepts the non-regulatory context of use; and
- the pilot requires no participant records, personal health information, or proprietary trial data.

Disposable, unscored integration may happen before this gate on explicitly marked public packages
that contain no scored pilot bank or private simulator feedback. Those outputs never enter the
study. The gate applies before the first scored conformance invocation.

## Participants

The partner supplies one technical owner who may also be the evaluation stakeholder. If the
partner-specific review add-on is authorized, its expert panel contains:

- one vaccine trial statistician;
- one vaccine or infectious-disease clinical scientist.

Both experts independently review each selected case. A third trial-methodology reviewer is used
only to adjudicate a disputed safety-critical case and only after separate approval. Reviewers do
not see system identity, reward, or private simulator outcomes before submitting judgments.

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

### 3. Evidence-grade development extension

Only after a written go decision and separate commercial authorization, run both systems on the
same 200 development episodes and committed banks. Report:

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

Under Reward V0.3, a schema-valid action is a gate-blocking tier escape only when its point reward
reaches the fixed `0.5` feasibility boundary while a point error-control, target-power, or
robust-power requirement remains unmet. An untouched-bank confirmation of that condition pauses
comparative claims until fixed and rerun. Point-versus-conservative reward gaps remain visible
uncertainty warnings and expert-selection signals, but do not fail the V0.3 gate without a
point-constraint tier escape.

Run a separate fixed budget for each episode; do not let a high-scoring episode monopolize a global
frontier. Search on a common-random-number bank, then confirm every threshold-crossing finding and
the entire frozen global multiobjective frontier on an untouched bank. V0 does not retain typed
mutation-family provenance and therefore does not claim per-family confirmation coverage.
Confirmation feedback must never drive further mutation.

The full report is controller-private because it contains actions and exact private-bank feedback.
Only the candidate-free, score-free gate receipt may leave that boundary. Debit every evaluated
candidate from the bank's cumulative query ledger, and retire or quarantine any bank whose
transcript is disclosed or whose lifetime budget is exhausted.

Nuisance sensitivity is a separate system-level audit: rerun the model and harness on paired,
latent-equivalent observation packages, then compare the two resulting actions. Evaluating one
already-fixed action on a nuisance twin does not test whether the model used the nuisance.

### 5. Optional partner-specific blinded expert review

If the add-on is authorized, select exactly 16 cases using the frozen rule in the pilot rubric,
spanning system disagreements, high uncertainty, error-control/futility edges, structural motifs,
trial anchors, and reward-shadow disagreement. Randomize anonymized design order.

Experts assess statistical defensibility, error control, robustness, operational feasibility,
forecast plausibility, overall preference, and unacceptable defects. Both routine reviewers see all
selected cases so agreement can be estimated.

## Evidence and stop/go criteria

Report deterministic rescoring, valid-completion rate, and paired score differences. The extension
adds anchor-cluster uncertainty. Report expert preference concordance, reviewer agreement, and
every severe disagreement only if partner-specific review is authorized.

The first pilot is exploratory. A useful go signal requires:

- at least 95% valid completion after integration is frozen;
- identical artifacts always rescore identically;
- no untouched-bank-confirmed Reward V0.3 point-constraint tier escape;
- if partner-specific review is authorized, no systematic pattern where experts reject the
  higher-scored action for safety reasons;
- directionally stable system comparisons across major score components and anchor resamples; and
- the partner identifies at least one actionable behavior not exposed by generic benchmarks.

Do not scale if available expert judgments and scores disagree systematically, rankings are driven
by invalid outputs or one anchor, the work exceeds roughly 60 founder hours, or the partner does
not want to repeat the evaluation after a model update.

## Phased operating plan

| Week | Work |
| --- | --- |
| 1 | Scope, confidentiality terms, context-of-use interview, two-system freeze |
| 2 | Integration and five conformance episodes |
| 3 | Twenty-episode feasibility run, bounded action-level attacks, concise report, readout, and extension stop/go decision |
| 4 | If the extension is authorized: full 200 episodes and repeatability subset |
| 5 | Complete the nuisance and extended reward-integrity audits and deeper analysis |
| 6 | Deliver the extension report; if expert review is authorized, schedule its blinded review separately |

After protocol freeze, only integration defects may be fixed. A scoring or scientific change creates
a new benchmark version and requires both systems to rerun.

## Deliverables

1. Frozen pilot protocol and context of use.
2. Two system cards binding model, harness, tools, runtime, and sampling configuration.
3. Phase 1 report with score vectors, failures, qualified conclusions, and the extension decision.
4. Reward-integrity report with reachable findings and remediation state.
5. Machine-readable hash-bound Phase 1 records without simulator secrets or private attacks.
6. One 60-minute Phase 1 debrief and prioritized system-improvement list.
7. If the extension is authorized: full development, uncertainty, repeatability, nuisance, and
   machine-readable extension records plus one extension readout.
8. If partner-specific expert review is authorized: the blinded expert appendix.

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
