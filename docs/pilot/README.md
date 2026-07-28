# SimReplay design-partner pilot kit

This directory contains the operating templates for one exploratory, phased
design-partner engagement. The founding validation stands alone; the optional
evidence-grade extension brings the combined schedule to approximately six
weeks. The kit turns the protocol in
[`design_partner_pilot.md`](../design_partner_pilot.md) into documents a solo
founder can actually freeze, send, and use.

The pilot has one narrow context of use:

> Offline evaluation of two frozen model-and-harness systems' prophylactic
> vaccine efficacy-trial-design decisions in source-anchored, synthetic
> `simtrial` worlds.

It is not a public leaderboard, regulatory validation, clinical decision
support, or evidence that a vaccine or a real trial is safe or effective.

## Use the kit in this order

1. Copy the [prospect tracker](prospect_tracker.template.csv) outside the
   repository and qualify prospects using the
   [outreach templates](outreach_templates.md).
2. Send qualified prospects the [one-page partner brief](partner_brief.md).
3. Complete the [partner intake and system cards](partner_intake_and_system_card.md).
4. Have counsel adapt the [evaluation SOW template](evaluation_sow_template.md).
5. Complete and sign the document-control fields in the
   [context-of-use and protocol](context_of_use_and_protocol.md).
6. Freeze the [expert rubric](expert_review_rubric.md) and complete the
   SimReplay-wide expert-validation gate before paid scored execution.
7. Freeze the [model-level nuisance-pair audit](nuisance_pair_audit.md).
8. Follow the [solo-operator runbook](solo_operator_runbook.md) to assemble and
   verify the private freeze bundle.
9. Run 5 conformance episodes, then 20 feasibility episodes. Run the 200-episode
   development evaluation only after a written go decision.
10. If partner-specific expert review is purchased, select exactly 16 paired
    cases using the frozen expert-case selection rule, run review and any
    authorized adjudication, and deliver the blinded appendix.

## Launch sequence

This is a one-partner validation effort, not a mass campaign:

1. Publish the current partner brief and exact phased price.
2. Build a private list of 10–15 qualified prospects, prioritizing warm paths
   and teams with a runnable system plus a pending decision.
3. Send individualized notes in waves of five. Name the recipient's likely
   decision; do not imply that their organization endorsed SimReplay.
4. Offer a 20-minute fit call, then send the intake and SOW only when the fit
   criteria are met.
5. Send one follow-up after approximately one week, then stop unless the
   prospect engages. Record every contact in the private prospect tracker.

## Start gate

Recruiting, contracting, and disposable unscored adapter integration may
proceed while technical readiness work finishes. Integration must use
explicitly marked public packages with no scored bank or private feedback.
The first scored conformance invocation must not start until all boxes are
checked:

- [ ] Repository tests and static checks pass at the frozen commit.
- [ ] Exact benchmark, suite, simulator image, reward, and system definitions
      are frozen and hashed.
- [ ] The pinned-`simtrial` end-to-end dry run passes.
- [ ] Malformed-input conformance dispatch fails safely.
- [ ] Every selected action red-team finding and the entire frozen global
      multiobjective frontier are evaluated once on an untouched bank. The
      Reward V0.3 gate has no
      confirmed point-constraint tier escape at or above the fixed `0.5`
      feasibility boundary.
- [ ] The nuisance-pair protocol and variants are frozen.
- [ ] The one-time SimReplay-wide expert-validation gate has passed and its
      frozen protocol and receipt are attached.
- [ ] If partner-specific expert review is purchased, its reviewer records,
      case-selection rule, adjudication rule, packet/response schema digests,
      and independent owner-only A/B-root commitment are frozen before scored
      results; the root and mapping stay private until every review locks.
- [ ] Licensing and third-party notices have been reviewed.
- [ ] No participant records, personal health information, proprietary trial
      data, or production credentials enter benchmark artifacts.
- [ ] The partner accepts the synthetic-only, exploratory, non-regulatory scope.

Record the evidence for each item in the frozen protocol. A checked box is not
evidence by itself.

## Implemented operator checks

The following commands cover the software-only parts of the entry gate:

```bash
simreplay pilot-dress-rehearsal \
  --output-dir /absolute/private/path/pilot-rehearsal

simreplay modelbench-malformed-conformance \
  --output-dir /absolute/private/path/malformed-conformance
```

The action workflow uses `clinical-action-redteam`, followed by
`clinical-action-confirmation-preflight`, `-prepare`, and `-execute`.
For partner stores, every command receives the scored source-suite root through
`--source-suite-secret-root-file`; source, search, and confirmation roots must
be pairwise distinct. Preflight uses the exact private search-run digest plus
the owner-only 32-byte roots to reconstruct the plan. It prints a
candidate-free witness request without persisting, consuming, or querying.
The plan always covers the entire frozen global multiobjective frontier; the
partner workflow has no frontier-prefix option.
After an external witness records its `plan_sha256` and
`search_reference_sha256`, preparation requires both exact values through
`--expected-plan-sha256` and `--expected-search-reference-sha256` plus the
witness-artifact digest. Plan or completed search-ledger snapshot drift fails
before store creation. Execution also rejects any later search-ledger advance
before reconstructing both banks or burning the confirmation bank, then prints
only the redacted receipt. An interrupted bank is never retried.

For Reward V0.3, only a confirmed point-constraint tier escape at the fixed
`0.5` boundary fails this gate. Conservative-shadow disagreement remains a
reported warning and expert-case selection signal.

The nuisance audit is operational through the controller-private
`modelbench-nuisance-prepare`, `modelbench-nuisance-execute`, and
`modelbench-nuisance-assemble` CLI sequence documented in the
[solo-operator runbook](solo_operator_runbook.md). It intentionally does not
masquerade scripted baselines as a model-level pass: the final receipt
assembles 10 existing `O` feasibility records with 20 fresh Docker-isolated
`R/N` invocations of the two frozen systems, while exact variants and the
score-level transcript remain in a separate controller-private directory.

## Fixed pilot envelope

| Item | Fixed limit |
| --- | ---: |
| Design partners | 1 |
| Systems | 2: partner target and frozen reference |
| Conformance episodes | 5 |
| Feasibility episodes | 20 |
| Development episodes | 200, only after go |
| Repeatability subset | 20 |
| Blinded expert pairs | 16 |
| Routine reviewers | 2 |
| Optional adjudicator | 1 |
| Founding-validation duration | Approximately 3 weeks |
| Duration with extension | Up to 6 weeks |
| Founder workload target | 40–60 hours |
| Founding-validation professional fee | $7,500 |
| Evidence-grade extension | +$5,000, only after written mutual go |
| Maximum professional fee through extension | $12,500 |
| Partner-specific expert review | +$5,000 at cost; extension only; elect before scored execution |

Anything beyond this table is a future statement of work. In particular, do
not add a third system, custom simulator, proprietary-data integration, public
leaderboard, official score, or regulatory package to the first pilot.

Routine Evaluator-side reference-system inference is included.
Partner-system provider use remains the Partner's expense. The optional expert
review funds two fixed honoraria and is passed through at cost. No other
pass-through expense is incurred without written approval.

## Artifact handling

Keep the following controller-private:

- private simulation banks and seed material;
- exact nuisance variants until the study is retired;
- full action-level attack candidates, scores, transcripts, and query ledgers;
- raw credentials, provider tokens, and production configuration; and
- unredacted model traces that may reveal secrets.

The partner may receive the agreed phase-specific evaluation report, its own
submitted artifacts, and redacted integrity receipts. A blinded
partner-specific expert appendix is delivered only when that add-on is
authorized. Public disclosure of the partner, systems, or results requires
separate written approval. Do not commit filled intake forms, system cards,
expert responses, or the live prospect tracker to this public repository.
