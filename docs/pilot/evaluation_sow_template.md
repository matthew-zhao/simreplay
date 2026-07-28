# Lightweight evaluation statement of work — discussion template

> **Not legal advice.** This is a product-scoping template, not a complete
> contract. It has not been tailored to any jurisdiction or party. Have
> qualified counsel review and integrate it with the parties' master services
> agreement, confidentiality agreement, privacy/security terms, insurance,
> warranties, indemnities, liability limits, governing law, and signature
> requirements before use.

## 1. Parties and term

This Statement of Work (“SOW”) is between `[SIMREPLAY ENTITY / OPERATOR]`
(“Evaluator”) and `[PARTNER LEGAL NAME]` (“Partner”), effective `[DATE]`, under
`[MSA / NDA / OTHER AGREEMENT]`.

The evaluation begins after the readiness and system-freeze conditions below
are satisfied. The founding validation is expected to last approximately three
weeks; if the evidence-grade extension is authorized, the combined engagement
is expected to last up to six weeks. Partner-specific expert review has the
separately agreed schedule below. Target start: `[DATE]`. Target Phase 1
delivery: `[DATE]`. Target extension delivery, if authorized: `[DATE]`.

Before that start, the parties may perform disposable, unscored adapter
integration on explicitly marked public packages. Integration outputs are not
study results, do not use a scored pilot bank, and never enter an evaluation
denominator.

## 2. Purpose and context of use

Evaluator will conduct an exploratory, offline comparison of one frozen Partner
model-and-harness system and one frozen reference system on prophylactic
vaccine efficacy-trial-design decisions in source-anchored, synthetic
`simtrial` worlds.

The work is for research prioritization, system diagnosis, and Partner's
internal `[MODEL-SELECTION / RELEASE-GATE / HARNESS / EVALUATION-ADOPTION]`
decision. It is not clinical decision support, regulatory validation, a real
trial design, a vaccine safety or efficacy assessment, or an official public
benchmark score.

The 200 development episodes use 50 retrospective aggregation clusters: 8
manually normalized anchors and 42 provisional registry-scale normalizations.
There are zero prospectively captured Tier-A anchors. “Source-anchored” does
not mean historically sealed or contamination-resistant.

### Technical exhibit and order of precedence

The signed freeze bundle records the following controlling values:

| Technical binding | Frozen value |
| --- | --- |
| Pilot protocol ID/version and SHA-256 | `[VALUE]` |
| Repository commit | `[FULL COMMIT SHA]` |
| Conformance suite ID/version and manifest SHA-256 | `[VALUE]` |
| Development suite ID/version and manifest SHA-256 | `[VALUE]` |
| Reward ID | `simreplay.clinical-design-reward.v0.3` |
| Reward-contract SHA-256 | `432c92656c093305de6f686ef751ac2dedb0d599bf579d4ffe6254659fe6304c` |
| Action and aggregation contract SHA-256 values | `[VALUE]` |
| Simulator engine descriptor and runtime/image digests | `[VALUE]` |
| Two-system matrix and system-card SHA-256 values | `[VALUE]` |
| Isolation-contract digest(s) | `[VALUE]` |
| Analysis plan and nuisance plan SHA-256 values | `[VALUE]` |
| SimReplay-wide expert-validation protocol and receipt SHA-256 values | `[VALUE]` |
| Partner-specific expert selection rule, packet template, response schema, and private A/B-root commitment SHA-256 values | `[NOT PURCHASED / VALUE]` |
| Freeze-bundle witness/countersignature receipt SHA-256 | `[VALUE]` |

The SOW and governing agreement control commercial and legal terms. The
hash-bound protocol and technical exhibit control scientific, scoring, and
execution methods. Neither document silently overrides the other: a conflict
must be resolved in a signed amendment before scored execution. A change to a
technical binding creates a new protocol version and triggers the rerun rules
below.

## 3. Scope

### Included

**Phase 1 — founding validation**

1. Perform disposable, unscored adapter integration.
2. Freeze the context of use, protocol, two system cards, suite, simulator,
   reward, execution policy, and analysis plan.
3. Run both systems on 5 conformance episodes.
4. Run both systems on the same 20 feasibility episodes.
5. Run bounded, private action-level reward red-teaming and untouched-bank
   confirmation on the Phase 1 submissions under fixed budgets.
6. Deliver a concise private report, prioritized improvement list, one
   60-minute readout, and a documented extension stop/go recommendation.

**Phase 2 — evidence-grade extension, only after written mutual authorization**

1. Run both systems on 200 development episodes and a predeclared 20-episode
   repeatability subset.
2. Conduct the frozen five-pair system-level nuisance audit.
3. Extend the bounded reward-integrity analysis to the development
   submissions.
4. Deliver the full comparison and uncertainty report, machine-readable
   records, and one extension readout.

**Optional partner-specific expert review, available only with Phase 2**

1. Elect the add-on and freeze its scientific contract before any scored
   execution; payment and reviewer engagement remain contingent on Phase 2
   authorization.
2. Coordinate independent blinded review of exactly 16 paired cases by two
   experts under the frozen rubric.
3. Use one optional adjudicator only for a disputed safety-critical case and
   only after separate written expense approval.
4. Deliver the blinded expert-review appendix.

### Excluded

- A third evaluated system or more than one Partner.
- A custom simulator, benchmark task, reward, report, or integration.
- Participant records, PHI, proprietary trial data, or unpublished outcomes.
- Production deployment, continuous monitoring, hosted API, or SLA.
- A public leaderboard, official score, certification, regulatory package, or
  clinical-use recommendation.
- C-ImmSim execution, full vaccine-lifecycle evaluation, or proprietary
  clinical-data ingestion.
- Publication, use of Partner's name, or disclosure of results without a
  separate written approval.

An excluded item requires a separately priced written change order or later
SOW.

## 4. Responsibilities

### Evaluator

- Operate the frozen controller and synthetic evaluation.
- Preserve system, suite, bank, action, score, receipt, and analysis
  commitments.
- Apply the stop, pause, privacy, and change-control rules in the frozen
  protocol.
- If partner-specific expert review is authorized, coordinate the independent
  experts and maintain reviewer blindness.
- Keep private banks, seed material, exact attack actions and feedback,
  adaptive transcripts, and query ledgers within the controller boundary.
- Notify Partner of material protocol deviations and critical reward-integrity
  findings.

### Partner

- Provide one runnable target system, one technical owner, and one economic
  stakeholder.
- Complete the intake and system card accurately and disclose every tool,
  network dependency, fallback, and source of nondeterminism.
- Supply authentication through approved external mechanisms. Partner will not
  place secret values in system definitions, prompts, logs, or repository
  files.
- Resolve integration defects before system freeze and avoid tuning or changing
  the frozen system after scored outputs become available.
- Attend kickoff, the go/stop checkpoint, and the final readout.
- Provide no participant records, PHI, proprietary trial data, unpublished
  outcomes, malware, or data Partner lacks the right to provide.

## 5. Deliverables

1. Frozen context-of-use protocol and two system cards.
2. Phase 1 conformance and feasibility result records.
3. A concise Phase 1 report with completion, score vectors, paired
   differences, failures, qualified conclusions, and a written extension
   stop/go recommendation.
4. Reward-integrity summary with finding classes and remediation status.
5. Prioritized improvement list and one 60-minute Phase 1 readout.
6. If the extension is authorized: a full report with anchor-cluster
   uncertainty, development results, repeatability, nuisance sensitivity, and
   limitations, plus one extension readout.
7. Hash-bound machine-readable records for the purchased phase or phases that
   omit private simulator and attack
   material.
8. If partner-specific expert review is authorized: a blinded appendix with
   sampling, randomization, ratings, agreement, severe disagreements, and any
   authorized adjudication.

Draft delivery date: `[DATE]`. Partner may identify factual errors within
`[5]` business days. A request to change methodology, rerun a frozen system, or
add analysis is not a factual correction and requires mutual written approval.

## 6. Gates and early stop

Partner execution begins only after the frozen protocol's readiness gate is
met. “Partner execution” here means the first scored conformance invocation,
not disposable pre-freeze integration. The 200-episode stage proceeds only if
both systems pass conformance, achieve at least 95% valid completion on
feasibility, verify identities and receipts, fit the agreed cost/runtime, and
receive written go authorization.

For Reward V0.3, a critical reward exploit is an untouched-bank-confirmed,
schema-valid point-constraint tier escape: point reward at least the fixed
`0.5` feasibility boundary while a point error-control, target-power, or
robust-power requirement is unmet. Conservative-shadow gaps remain mandatory
warnings but are not independently gate-blocking. Evaluator may pause claims
or stop work for a confirmed tier escape, a safety-critical expert
disagreement when expert review is purchased, identity/receipt/isolation
failure, prohibited data, uncontrolled scope growth, or a projected founder
workload above 60 hours.

If the study stops after feasibility, Evaluator delivers the work completed
through the stop decision. Phase 2 and partner-specific expert review are not
implied and create no fee unless separately authorized.

If Evaluator stops either purchased phase before its draft-report delivery
because of a benchmark-integrity defect not caused by Partner, that phase's
final delivery installment is not invoiced. Partner withdrawal, breach, a
post-freeze system change, or prohibited data is handled under the governing
agreement.

## 7. Fees and expenses

Maximum fixed professional fee through the evidence-grade extension:
**$12,500**, independent of evaluation results.

| Phase or milestone | Fee | Due |
| --- | ---: | --- |
| Founding-validation kickoff | **$3,750** | At kickoff |
| Founding-validation delivery | **$3,750** | At Phase 1 draft-report delivery |
| Evidence-extension authorization | **$2,500** | Only after written mutual go authorization |
| Evidence-extension delivery | **$2,500** | At extension draft-report delivery |
| Optional partner-specific expert review | **$5,000 at cost** | Before reviewer engagement; only if Phase 2 proceeds |

Partner will invoke its target system through Partner-controlled provider
credentials and is responsible for those provider charges. Routine
Evaluator-side reference-system inference is included in the professional fee.
The expert-review add-on funds two fixed reviewer honoraria and is passed
through at cost; any unused amount is returned or credited. An optional
adjudicator, unusual provider expense, rerun, or any other pass-through item
requires Partner's written approval before it is incurred. There are no
automatic overages.

Fees do not purchase public endorsement, favorable results, benchmark secrets,
or the right to tune against private evaluation material.

## 8. Data, security, and confidential material

The pilot is synthetic-only. The parties will not transmit participant data,
PHI, proprietary trial data, or unpublished clinical outcomes.

Each party will keep credentials and secret values outside deliverables.
Evaluator will use the frozen execution and egress-isolation policy stated in
the protocol. `[SECURITY INCIDENT CONTACT / TIMELINE]`.

Private simulation banks, seed roots, exact nuisance variants, attack
candidates, exact private scores/feedback, adaptive attack transcripts, and
query ledgers are Evaluator confidential information and are not deliverables.
Partner system artifacts and unredacted traces are treated under the governing
confidentiality agreement.

Retention and deletion:

- Partner-supplied artifacts: `[PERIOD / PROCESS]`
- Raw traces: `[PERIOD / PROCESS]`
- Hash-bound study record: `[PERIOD / PROCESS]`
- Controller-private benchmark material: retained or retired under Evaluator's
  bank-integrity policy.

## 9. Intellectual property, results, and publicity

Subject to the governing agreement:

- Each party retains its pre-existing technology, data, documentation,
  trademarks, and know-how.
- Partner retains its submitted system configuration and artifacts.
- Evaluator retains SimReplay, benchmark and simulator materials, reward and
  red-team methods, private banks, attack transcripts, templates, improvements,
  and generalized or de-identified learnings.
- Partner may use its private report for the internal decision stated in this
  SOW, subject to the report's limitations.
- Neither party may identify the other, publish the comparison, quote the
  report, or use the other's marks without separate written approval.

Counsel should resolve ownership of any Partner-requested custom work before
that work begins.

## 10. Limitations and no reliance

The evaluation is exploratory and synthetic. Results may be sensitive to the
frozen simulator, source anchors, reward, sample, system configuration, and
model stochasticity. No result warrants or predicts clinical, biological,
regulatory, operational, or real-world performance.

The report must not be used to enroll participants, select a vaccine, set a
real trial boundary, make a safety or efficacy claim, support a regulatory
submission, or claim superiority to clinicians. The governing agreement
should state the applicable warranties, disclaimers, remedies, and liability
limits.

## 11. Change control and contacts

A change to a frozen system, suite, simulator, reward, scientific rule, or
analysis creates a new protocol version and may require both systems to rerun.
Only documented integration defects may be corrected before scored evaluation
without changing scientific scope.

| Role | Name | Email |
| --- | --- | --- |
| Evaluator lead | `[VALUE]` | `[VALUE]` |
| Partner technical owner | `[VALUE]` | `[VALUE]` |
| Partner economic stakeholder | `[VALUE]` | `[VALUE]` |
| Security contact | `[VALUE]` | `[VALUE]` |

## 12. Signatures

| Party | Authorized name and title | Signature | Date |
| --- | --- | --- | --- |
| Evaluator | `[VALUE]` | `[VALUE]` | `[VALUE]` |
| Partner | `[VALUE]` | `[VALUE]` | `[VALUE]` |
