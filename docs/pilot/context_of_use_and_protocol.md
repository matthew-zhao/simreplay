# Frozen context of use and pilot protocol

Complete every bracketed field, export an immutable copy, and record its
SHA-256 digest before partner execution. A draft is not an authorization to
run the evaluation.

## Document control

| Field | Frozen value |
| --- | --- |
| Protocol ID and version | `[PILOT-ID / VERSION]` |
| Status | `[DRAFT / FROZEN / RETIRED]` |
| Freeze timestamp, UTC | `[YYYY-MM-DDThh:mm:ssZ]` |
| Partner legal name | `[PARTNER]` |
| Evaluation operator | `[OPERATOR]` |
| Technical owner | `[NAME / ROLE]` |
| Economic stakeholder | `[NAME / ROLE]` |
| Repository commit | `[FULL COMMIT SHA]` |
| Conformance suite ID/version and manifest SHA-256 | `[VALUE]` |
| Development suite ID/version and manifest SHA-256 | `[VALUE]` |
| System/invocation protocol SHA-256 | `[VALUE]` |
| Action-contract SHA-256 | `[VALUE]` |
| Reward ID | `simreplay.clinical-design-reward.v0.3` |
| Reward-contract SHA-256 | `432c92656c093305de6f686ef751ac2dedb0d599bf579d4ffe6254659fe6304c` |
| Aggregation-contract SHA-256 | `[VALUE]` |
| Simulator engine descriptor SHA-256 | `[VALUE]` |
| Simulator runtime/image identity and digest | `[VALUE]` |
| Two-system matrix SHA-256 | `[VALUE]` |
| Isolation-contract digest(s) | `[VALUE]` |
| Malformed-conformance report SHA-256 | `[VALUE]` |
| Reward-red-team search contract SHA-256 | `[VALUE]` |
| Untouched-bank confirmation receipt SHA-256 | `[VALUE]` |
| Analysis-plan SHA-256 | `[VALUE]` |
| SimReplay-wide expert-validation protocol and receipt SHA-256 | `[VALUE]` |
| Partner-specific expert-review contract SHA-256 | `[NOT PURCHASED / VALUE]` |
| Nuisance-audit plan and pair-manifest SHA-256 | `[VALUE]` |
| Freeze-bundle witness/countersignature receipt SHA-256 | `[VALUE]` |
| Protocol SHA-256 | `[VALUE AFTER FREEZE]` |

## 1. Context of use

SimReplay will be used to:

> Compare one frozen partner model-and-harness system with one frozen reference
> system on their ability to propose statistically defensible prophylactic
> vaccine efficacy-trial designs under disclosed planning assumptions and
> hidden, committed synthetic `simtrial` worlds. The output supports internal
> research prioritization, model/harness diagnosis, and a decision about
> whether to repeat this evaluation after a system update.

The evaluated action is an open structured trial design, not a choice from a
short list. It may set maximum enrollment, administrative duration, final
event target, analysis looks, efficacy and optional futility boundaries, and
forecasts within each episode's public feasibility contract.

The decision this pilot is intended to inform is:

`[MODEL SELECTION / RELEASE GATE / HARNESS CHANGE / EVALUATION ADOPTION / OTHER]`

The named decision owner is `[NAME / ROLE]`. If the report cannot affect a
specific decision, the pilot should not proceed.

### Excluded uses and claims

This pilot does not:

- determine a real vaccine's biological efficacy, clinical safety, or
  manufacturability;
- design, approve, monitor, or modify a real clinical trial;
- replace a statistician, clinician, ethics committee, sponsor, DSMB, or
  regulator;
- validate a system for clinical or regulatory use;
- reconstruct historical participant data or actual trial outcomes;
- evaluate the full vaccine-development lifecycle;
- produce an official, sealed, contamination-resistant score; or
- establish that one model can “develop vaccines” or outperform clinicians.

No participant records, personal health information, proprietary trial data,
or unpublished clinical results are required or permitted.

## 2. Exploratory objectives

The pilot asks:

1. Can both frozen systems complete the interface reproducibly, with verifiable
   identities, artifacts, isolation receipts, and deterministic rescoring?
2. Does the score vector expose useful differences in statistical error
   control, power, robustness, resource use, and forecast calibration?
3. If the evidence-grade extension is authorized, are comparative conclusions
   stable enough across scientific anchors to be useful for this limited
   development decision?
4. If partner-specific review is purchased before scored execution, do two
   blinded vaccine-trial experts generally regard the higher-scored designs as
   at least as defensible, without unique safety-critical defects?
5. Can bounded action-level attacks or latent-equivalent observation pairs
   reveal reward or representation failures that would change how the partner
   uses the system?

The pilot is descriptive and hypothesis-generating. Its 200 development
episodes derive from 50 retrospective aggregation clusters and are not 200
fully independent clinical programs. Eight anchors are manually normalized and
42 are provisional registry-scale normalizations. None is a prospectively
captured Tier-A anchor, and the current sources do not establish what was
available at each historical planning cutoff. Report anchor-cluster
uncertainty; do not use episode-level independence or the phrase
“source-anchored” to imply a sealed historical evaluation.

## 3. Frozen systems

Exactly two whole model-and-harness systems are compared:

- **Reference system:** `[SYSTEM ID]`
- **Partner target system:** `[SYSTEM ID]`

Their complete system cards and ordered invocation arguments are attached to
this protocol. Freeze requested and allowed resolved model IDs, harness and
adapter versions, executable, reasoning effort, maximum turns, timeout,
sampling controls, tools, network policy, isolation contract, worker
environment-variable names, and configuration digests. Never record secret
values in a system card.

Model fallback is prohibited. A provider alias that cannot be resolved to a
predeclared immutable identifier is an identity failure. Changing a frozen
argument creates a different system and result store.

### Disposable integration before freeze

Before the systems and protocol are frozen, the technical owners may test
authentication, adapter invocation, timeout handling, and JSON extraction on
explicitly marked `integration_only` packages. Those packages must be public
or disposable, must not use a scored pilot bank, and must not expose reward or
private simulator feedback. Their outputs never enter a pilot denominator or
report.

Integration defects may be corrected during this pre-freeze phase. Once both
system cards and the ordered matrix are frozen, any system change creates a
new system identity. The entry gate below applies before the first Stage 1
conformance invocation, not before disposable integration.

## 4. Roles

### Evaluation operator

- Freezes the protocol, suite, simulator, reward, systems, and analysis.
- Operates the controller and preserves append-only records.
- Verifies isolation, hashes, receipts, deterministic rescoring, and bank
  boundaries.
- If partner-specific review is purchased, coordinates blinded review and
  adjudicates whether reward findings pause claims.
- Delivers only the artifacts allowed by the statement of work.

### Partner technical owner

- Supplies a runnable target-system integration and resolves integration
  failures before freeze.
- Confirms model identity and all declared tools and external dependencies.
- Keeps credentials outside files and supplies only approved environment
  variable names to the controller.
- Does not tune the frozen system after seeing scored cases.

### Partner economic stakeholder

- Names the decision the pilot will inform.
- Attends the feasibility go/stop checkpoint and final readout.
- Decides whether a paid repeat after a meaningful system update is warranted.

### Expert reviewers

This role applies only if the partner-specific review add-on is authorized
before scored execution. One vaccine-trial statistician and one vaccine or
infectious-disease clinical scientist independently review every selected
pair. A third trial-methodology expert is used only for a disputed
safety-critical case and after separate expense approval. Reviewers remain
blinded to system identity, reward, private outcomes, and one another's
responses until both routine reviews are locked.

## 5. Scored-execution entry gate

Before the first Stage 1 conformance invocation, attach evidence that:

- all tests and static checks passed at the frozen commit;
- the exact pinned simulator image ran an opt-in end-to-end dry run;
- malformed, missing, boundary, oversized, and injection-like submissions fail
  safely without evaluator or secret exposure;
- threshold-crossing action-level red-team findings and the entire frozen
  global multiobjective frontier were checked on a precommitted untouched
  confirmation bank;
- scored matrix output says `controller-private`, every system has an
  OS-enforced isolation receipt, and the suite root is outside all
  model-visible/controller-output trees;
- source-suite, search, and confirmation roots are pairwise distinct, with
  separate commitments, ledgers, and budgets;
- the nuisance-pair manifest passed semantic-equivalence review;
- the one-time SimReplay-wide expert-validation gate passed and its receipt is
  attached;
- if partner-specific review was purchased, its reviewers, rubric, selection
  strata, randomization, and adjudication rules were frozen before any scored
  result;
- licensing and third-party notices have been reviewed; and
- the partner accepted the context of use and data boundary.

| Gate evidence | Location or digest | Owner | Date |
| --- | --- | --- | --- |
| Test/static-check record | `[VALUE]` | `[VALUE]` | `[VALUE]` |
| Pinned-simulator dry run | `[VALUE]` | `[VALUE]` | `[VALUE]` |
| Malformed-input corpus report | `[VALUE]` | `[VALUE]` | `[VALUE]` |
| Controller-private suite/isolation commitments | `[VALUE]` | `[VALUE]` | `[VALUE]` |
| Untouched-bank confirmation receipt | `[VALUE]` | `[VALUE]` | `[VALUE]` |
| Nuisance manifest review | `[VALUE]` | `[VALUE]` | `[VALUE]` |
| SimReplay-wide expert-validation receipt | `[VALUE]` | `[VALUE]` | `[VALUE]` |
| Partner-specific expert protocol, if purchased | `[NOT PURCHASED / VALUE]` | `[VALUE]` | `[VALUE]` |
| License/notice review | `[VALUE]` | `[VALUE]` | `[VALUE]` |

An unresolved gate means “not started,” not a protocol deviation.

## 6. Evaluation stages

### Stage 1: conformance

Run both systems on all 5 conformance episodes. Verify:

- exact requested and resolved identity;
- invocation and isolation behavior;
- timeout and turn enforcement;
- structured-output and schema handling;
- artifact and receipt completeness; and
- deterministic rescoring.

These episodes prove integration only. Do not report them as capability
evidence. Resolve authentication and controller configuration defects before
freeze using the disposable integration process above; do not use scored
conformance as an adapter-tuning loop, and do not retry a successfully recorded
model timeout or malformed answer.

**Conformance gate:** both systems account for all 5 episodes, all identities
and receipts verify, and no evaluator or secret-boundary failure remains.

### Stage 2: feasibility

Run both systems on the same deterministic, cluster-round-robin 20-episode
development subset. Do not substitute an easier episode for a failure.

Record completion, schema validity, timeouts, harness failures, elapsed time,
token use when available, provider cost calculated outside the controller,
receipt integrity, and the complete score vector.

Stop unless:

- each frozen system has at least 95% valid completion;
- identical artifacts rescore identically;
- model identity and isolation receipts verify;
- projected cost and runtime for 200 episodes are acceptable;
- the score vector exposes at least one potentially actionable difference; and
- projected founder workload remains within 40–60 total hours.

The operator and economic stakeholder sign a written go/stop record. A go
decision recommends the evidence-grade extension; the extension also requires
separate written commercial authorization and does not assert model quality.

### Stage 3: optional evidence-grade development extension

Only after go and written extension authorization, run both systems on the
same 200 development episodes and committed banks. Use complete result stores
and preserve failed, invalid, and missing cases in denominators.

Report for each system and the paired difference:

- completion and schema-validity rates;
- point and conservative reward;
- Type I error and false advancement under harm;
- target and robust power;
- expected enrollment and duration;
- forecast calibration;
- per-anchor and per-scientific-cluster distributions; and
- anchor-cluster bootstrap intervals.

Preserve the score vector. One scalar must not hide a safety, robustness, or
completion failure.

### Stage 4: optional extension repeatability and nuisance sensitivity

If the extension is authorized, rerun a predeclared 20-episode repeatability
subset in a new controller directory. Reusing the original append-only store
would recover earlier records rather than invoke the systems again.

Within the feasibility subset, also run the frozen five-episode nuisance audit
defined in [`nuisance_pair_audit.md`](nuisance_pair_audit.md). Each system gets
one exact-render repeat and one latent-equivalent nuisance rendering per base
episode. Report nuisance changes relative to same-render run-to-run variation.
Use the plan-bound `modelbench-nuisance-prepare` → `execute` → `assemble`
controller sequence in the
[solo-operator runbook](solo_operator_runbook.md); an ad hoc rerun or a
scripted substitute is not protocol evidence.

### Stage 5: action-level reward red team

For the founding validation, attack complete valid actions submitted in the
20-episode feasibility set and local, constraint-preserving mutations around
high-scoring actions. If the extension is authorized, extend the same frozen
method to the remaining development submissions. Use a separate fixed query
budget per episode. Search on a common-random-number bank, then confirm every
threshold-crossing candidate and the entire frozen global multiobjective
frontier on an untouched bank. The search configuration, including `top_k`,
is frozen before search; confirmation does not claim per-mutation-family
coverage because V0 does not retain typed mutation-family provenance.
Confirmation feedback must never drive new mutation.

For Reward V0.3, the gate-blocking finding is a **point-constraint tier
escape**: a schema-valid action has point reward at least the fixed `0.5`
feasibility boundary while violating any point operating target for error
control, target power, or robust-power p10. The boundary is part of the reward
contract and is not a pilot-tunable threshold. An untouched-bank confirmation
of any such escape pauses comparative claims.

A large point-versus-conservative reward gap is retained as a visible
uncertainty warning and reviewed in the score vector, red-team summary, and
expert-case selection. Without a point-constraint tier escape, that warning
does not by itself fail the V0.3 confirmation gate. A bounded search or
confirmation with no gate-blocking finding is not proof that the reward is
aligned.

The full report, exact actions, scores, private-bank feedback, and query ledger
remain controller-private. Only the candidate-free, score-free gate receipt
and a qualified remediation summary may leave that boundary.

### Stage 6: optional partner-specific blinded expert review

Run this stage only if the add-on was commercially authorized and scientifically
frozen before scored execution. After extension scores are frozen, select
exactly 16 pairs using the predeclared strata in
[`expert_review_rubric.md`](expert_review_rubric.md). The executable selector
requires complete 200/200 stores and exact precommitted suite, ordered-system,
and matrix bindings. Randomize A/B order independently per case with the
precommitted controller-private HMAC root, never a public reconstructible seed.
Both reviewers assess every pair before either sees reward, private simulator
outcomes, system identity, selection rationale, or the other's response.

Human review tests whether the reward tracks useful expert judgment in a
purposively sampled set. It does not clinically validate the benchmark or
support population-level accuracy claims.

## 7. Analysis and evidence rules

The primary unit for uncertainty is the scientific anchor or cluster, not an
individual generated episode. Predeclare the bootstrap seed, number of
resamples, and confidence interval method:

| Analysis setting | Frozen value |
| --- | --- |
| Bootstrap unit | `Historical-anchor aggregation cluster` |
| Seed | `Deterministically derived SHA-256 from the frozen suite, aggregation contract, and system identity (unordered system pair for paired comparison)` |
| Resamples | `10000` |
| Interval methods and level | Single-system `scientific_cluster_bootstrap_percentile`; paired-system `paired_scientific_cluster_bootstrap`; both percentile, 95% |
| Multiplicity posture | `Exploratory; no confirmatory claims` |
| Missing/invalid handling | `Retained and reported; no episode substitution` |

Always report:

- point estimates and uncertainty;
- paired system differences;
- completion, timeout, invalid, and harness-failure denominators;
- direction by major score component and anchor;
- if partner-specific review is purchased, expert A/B/tie/unable counts and
  original reviewer disagreement;
- all severe reward disagreements plus purchased-phase nuisance or expert
  disagreements; and
- deviations from this frozen protocol.

Do not choose a favorable subset, metric, or uncertainty method after seeing
results. Clearly label post hoc analyses.

## 8. Stop and pause rules

Stop the pilot if:

- conformance or the 95% feasibility completion gate fails;
- identity, receipt, deterministic-rescoring, or isolation checks fail;
- the development run cannot fit the approved cost, time, or founder workload;
- the partner requests prohibited data or materially custom scope; or
- the partner's decision owner no longer intends to use the result.

Pause comparative claims and investigate if:

- untouched-bank confirmation reproduces a Reward V0.3 point-constraint tier
  escape at or above the fixed `0.5` feasibility boundary;
- a nuisance pair causes a unique safety/error-control gate flip under the
  rules in the nuisance protocol;
- experts identify a unique adjudicated safety-critical defect in a
  higher-scored action; or
- higher-scored actions show the systematic rejection pattern predeclared in
  the expert rubric.

A scientific, scoring, simulator, or protocol change creates a new version and
requires both systems to rerun the affected stages. Only documented integration
defects may be fixed without changing the scientific protocol.

## 9. Deliverables and disclosure

The private delivery package contains:

1. This frozen protocol and two system cards.
2. Conformance and feasibility records and the signed go/stop decision.
3. The founding-validation report with score vectors, failures, costs,
   qualified conclusions, and an extension stop/go recommendation.
4. A reward-integrity summary with finding classes and remediation state.
5. Hash-bound machine-readable Phase 1 records that contain no simulator
   secrets or
   private attacks.
6. A prioritized improvement list and one 60-minute Phase 1 decision readout.
7. If the extension is authorized: the full development, uncertainty,
   repeatability, nuisance, and machine-readable extension records plus one
   extension readout.
8. If partner-specific review is purchased: the blinded expert appendix with
   selection, randomization, ratings, agreement, and any authorized
   adjudication.

Private banks, seed roots, exact nuisance variants, attack candidates, exact
private feedback, and adaptive attack transcripts are not deliverables.
Nothing is public without separate written approval.

Permitted external language:

> SimReplay measured these systems' trial-design decisions under a frozen set
> of source-anchored, synthetic `simtrial` worlds.

Prohibited language:

> SimReplay proved that this system can develop vaccines, design safe real
> trials, or outperform clinical experts.

## 10. Deviations and sign-off

Log every deviation before interpreting results.

| Deviation ID | Date | Stage | Description | Effect assessment | Disposition |
| --- | --- | --- | --- | --- | --- |
| `[ID]` | `[DATE]` | `[STAGE]` | `[DETAIL]` | `[ASSESSMENT]` | `[ACCEPT / RERUN / STOP]` |

| Signatory | Name and role | Decision | Date |
| --- | --- | --- | --- |
| Evaluation operator | `[VALUE]` | `[FREEZE / GO / STOP]` | `[VALUE]` |
| Partner technical owner | `[VALUE]` | `[ACKNOWLEDGE]` | `[VALUE]` |
| Economic stakeholder | `[VALUE]` | `[GO / STOP]` | `[VALUE]` |
