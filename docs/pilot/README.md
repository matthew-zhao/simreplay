# SimReplay design-partner pilot kit

This directory contains the operating templates for one exploratory, six-week
design-partner pilot. It turns the protocol in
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
6. Freeze the [expert rubric](expert_review_rubric.md) and recruit two reviewers
   before scored results exist.
7. Freeze the [model-level nuisance-pair audit](nuisance_pair_audit.md).
8. Run 5 conformance episodes, then 20 feasibility episodes. Run the 200-episode
   development evaluation only after a written go decision.
9. Select 12–16 paired cases using the frozen expert-case selection rule, run
   review and adjudication, and deliver the private report.

## Start gate

Recruiting and contracting may proceed while technical readiness work finishes,
but partner execution must not start until all boxes are checked:

- [ ] Repository tests and static checks pass at the frozen commit.
- [ ] Exact benchmark, suite, simulator image, reward, and system definitions
      are frozen and hashed.
- [ ] The pinned-`simtrial` end-to-end dry run passes.
- [ ] Malformed-input conformance dispatch fails safely.
- [ ] Every selected action red-team finding is evaluated once on an untouched
      bank and the resulting gate passes. A reproduced finding leaves this box
      unchecked and pauses comparative claims.
- [ ] The nuisance-pair protocol and variants are frozen.
- [ ] The expert protocol, reviewers, case-selection rule, and adjudication rule
      are frozen.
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

The action workflow uses `clinical-action-redteam`, followed by the explicit
`clinical-action-confirmation-prepare` and
`clinical-action-confirmation-execute` phases. Preparation requires the exact
private search-run digest, the owner-only 32-byte search root used to
reconstruct that run, a second distinct owner-only 32-byte confirmation root,
and a caller-supplied external witness-artifact digest. Execution uses both
roots to verify the search bank and derive the independent release-candidate
bank, burns that bank before the first simulator query, and prints only the
redacted receipt. An interrupted bank is never retried.

The nuisance audit has a controller-private API for five pairs, two systems,
and `O/R/N` records. It intentionally does not masquerade scripted baselines as
a model-level pass: the final receipt requires 30 records from fresh
invocations of the two frozen systems.

## Fixed pilot envelope

| Item | Fixed limit |
| --- | ---: |
| Design partners | 1 |
| Systems | 2: partner target and frozen reference |
| Conformance episodes | 5 |
| Feasibility episodes | 20 |
| Development episodes | 200, only after go |
| Repeatability subset | 20 |
| Blinded expert pairs | 12–16 |
| Routine reviewers | 2 |
| Optional adjudicator | 1 |
| Duration | 6 weeks |
| Founder workload target | 40–60 hours |

Anything beyond this table is a future statement of work. In particular, do
not add a third system, custom simulator, proprietary-data integration, public
leaderboard, official score, or regulatory package to the first pilot.

## Artifact handling

Keep the following controller-private:

- private simulation banks and seed material;
- exact nuisance variants until the study is retired;
- full action-level attack candidates, scores, transcripts, and query ledgers;
- raw credentials, provider tokens, and production configuration; and
- unredacted model traces that may reveal secrets.

The partner may receive the agreed evaluation report, its own submitted
artifacts, redacted integrity receipts, and the blinded expert appendix. Public
disclosure of the partner, systems, or results requires separate written
approval. Do not commit filled intake forms, system cards, expert responses, or
the live prospect tracker to this public repository.
