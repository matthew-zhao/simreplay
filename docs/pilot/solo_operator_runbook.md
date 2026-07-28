# Solo-operator pilot runbook

This is the execution checklist for one exploratory design-partner comparison.
It is intentionally small enough for one operator. The
[frozen protocol](context_of_use_and_protocol.md) controls if this runbook and
the signed pilot documents ever disagree.

## 0. Recruit without implying execution readiness

- [ ] Send the [partner brief](partner_brief.md) and qualification intake.
- [ ] Confirm one decision owner, one technical owner, and a runnable target
      system.
- [ ] Confirm the partner accepts the retrospective, synthetic,
      non-regulatory scope and the absence of Tier-A anchors.
- [ ] Confirm the partner accepts the $7,500 founding-validation fee and
      understands that the $5,000 evidence-grade extension and $5,000 at-cost
      partner-specific expert review require separate authorization.
- [ ] Verify the one-time SimReplay-wide expert-validation gate is complete.
      Recruit partner-specific reviewers only if that add-on is authorized;
      never expose scored results before their commitments are frozen.
- [ ] Keep completed intake forms, commercial documents, and contact records
      outside the public repository.

Recruitment and contracting do not authorize scored execution.

## 1. Perform disposable integration

- [ ] Copy the system-matrix template into private storage and replace every
      placeholder with exact credential-free arguments.
- [ ] Test authentication, invocation, timeout enforcement, and final-JSON
      extraction only on packages marked `integration_only`.
- [ ] Use no scored pilot bank and reveal no reward or private simulator
      feedback.
- [ ] Correct adapter defects now; record the final harness, adapter, prompt,
      tool, model-resolution, and isolation behavior in each system card.
- [ ] Confirm both systems use the same comparison track.

Integration outputs are disposable and never enter a pilot denominator.

## 2. Assemble the private freeze bundle

Create one immutable, access-controlled directory containing:

- [ ] signed protocol and SOW;
- [ ] reference and partner system cards;
- [ ] ordered two-system matrix;
- [ ] a `simreplay.modelbench-partner-freeze-binding.v0.1` JSON artifact
      binding the controller-private bank configuration, matrix, exact
      development suite and 20-case selection, and ordered reference/candidate
      system specifications;
- [ ] conformance and development suite manifests;
- [ ] distinct owner-only 32-byte conformance and development suite roots,
      stored outside every controller/workspace/result tree, plus the
      secret-free suite-manifest commitments they derive;
- [ ] repository commit plus system, action, Reward V0.3, aggregation,
      simulator, runtime/image, and isolation digests;
- [ ] analysis plan with the fixed bootstrap settings;
- [ ] the one-time SimReplay-wide expert-validation receipt and its frozen
      protocol digest;
- [ ] if partner-specific expert review is authorized: its rubric,
      reviewer-record commitments, packet template, and an independent
      owner-only 32-byte A/B root commitment; keep the root outside every
      reviewer-visible, controller-output, result, and other secret-root tree;
- [ ] nuisance plan, five pair commitments, semantic attestations, and
      execution-order commitment;
- [ ] malformed-conformance, rehearsal, and Reward V0.3 confirmation evidence;
      and
- [ ] a manifest listing the SHA-256 and byte length of every freeze-bundle
      artifact.

The Reward V0.3 contract SHA-256 is
`432c92656c093305de6f686ef751ac2dedb0d599bf579d4ffe6254659fe6304c`.
Do not copy credentials, seed roots, exact private banks, nuisance renderings,
or attack candidates into the freeze bundle.

The partner binding is strict JSON with this shape; copy each value from the
reviewed controller-private matrix plan and frozen result-store system cards:

```json
{
  "schema_version": "simreplay.modelbench-partner-freeze-binding.v0.1",
  "expected_suite_manifest_sha256": "FROZEN_DEVELOPMENT_SUITE_SHA256",
  "expected_episode_selection_sha256": "FROZEN_20_EPISODE_SELECTION_SHA256",
  "expected_reference_system_spec_sha256": "FROZEN_REFERENCE_SYSTEM_SHA256",
  "expected_candidate_system_spec_sha256": "FROZEN_PARTNER_SYSTEM_SHA256",
  "matrix_definition_sha256": "FROZEN_MATRIX_DEFINITION_SHA256",
  "suite_bank_mode": "controller-private",
  "suite_bank_configuration_sha256": "FROZEN_PRIVATE_BANK_CONFIGURATION_SHA256",
  "evidence_scope": "externally_frozen_controller_commitments",
  "operator_independence_proven": false
}
```

- [ ] Have the operator and partner technical owner countersign the freeze
      manifest, or bind it to an agreed independent timestamp/witness receipt.
- [ ] Record that receipt in the protocol. This is study provenance, not an
      official-score or Tier-A witness claim.

## 3. Close the scored-execution entry gate

- [ ] Run repository tests and static checks at the frozen commit.
- [ ] Run the pinned simulator rehearsal:

  ```bash
  simreplay pilot-dress-rehearsal \
    --output-dir /absolute/private/path/pilot-rehearsal
  ```

- [ ] Run malformed conformance and verify zero simulator dispatches:

  ```bash
  simreplay modelbench-malformed-conformance \
    --output-dir /absolute/private/path/malformed-conformance
  ```

- [ ] Complete fresh Reward V0.3 action search and untouched-bank confirmation.
      Confirm every threshold-crossing candidate and the entire frozen global
      multiobjective frontier. A confirmed point-constraint tier escape at or
      above the fixed `0.5` boundary blocks the pilot; conservative-shadow
      gaps are retained as warnings.
- [ ] Verify that the scored source-suite, search, and confirmation roots are
      pairwise distinct, with separate commitments, ledgers, and budgets;
      never retry a consumed confirmation bank. Pass the source root back via
      `--source-suite-secret-root-file` for action search and all confirmation
      phases.
- [ ] Complete nuisance semantic review and freeze all human and machine
      commitments.
- [ ] Store the two nuisance-review commitments in a private JSON file. The
      roles and order are fixed; the hashes must identify review records that
      predate any nuisance `R/N` result:

  ```json
  {
    "schema_version": "simreplay.modelbench-nuisance-review-freeze.v0.1",
    "reviewers": [
      {
        "role": "evaluation_operator",
        "reviewer_identity_sha256": "OPERATOR_IDENTITY_SHA256",
        "qualification_record_sha256": "OPERATOR_QUALIFICATION_SHA256",
        "review_record_sha256": "OPERATOR_REVIEW_RECORD_SHA256"
      },
      {
        "role": "trial_methodology_reviewer",
        "reviewer_identity_sha256": "METHODOLOGIST_IDENTITY_SHA256",
        "qualification_record_sha256": "METHODOLOGIST_QUALIFICATION_SHA256",
        "review_record_sha256": "METHODOLOGIST_REVIEW_RECORD_SHA256"
      }
    ]
  }
  ```

      The executable renderer and fixed seeds make pair selection and rendering
      deterministic. The controller plan is finalized only after the
      feasibility run because it also commits the ten already-budgeted `O`
      records; this does not permit changing the five selected episodes,
      renderer, reviewers, or `R/N` order.
- [ ] If partner-specific expert review is authorized, freeze reviewer
      identities, qualifications, conflicts, compensation, case-selection
      rules, response schema, packet template, and the controller-private
      A/B-root commitment. Do not publish a reconstructible A/B seed. Before
      any result exists, create a distinct owner-only 32-byte root and record
      only its commitment:

  ```bash
  umask 077
  openssl rand -out /absolute/controller-secrets/expert-ab-root.bin 32
  simreplay modelbench-expert-review-contract \
    --ab-randomization-root-file /absolute/controller-secrets/expert-ab-root.bin
  ```

      Copy the printed selection-rule, packet-template, response-form, and A/B
      root commitments—plus the frozen rubric, suite, ordered system, and
      matrix digests—into a
      `simreplay.modelbench-expert-review.v0.1` bindings JSON file. Keep the
      root outside all model- and reviewer-visible directories.

  ```json
  {
    "schema_version": "simreplay.modelbench-expert-review.v0.1",
    "suite_manifest_sha256": "FROZEN_DEVELOPMENT_SUITE_SHA256",
    "reference_system_spec_sha256": "FROZEN_REFERENCE_SYSTEM_SHA256",
    "candidate_system_spec_sha256": "FROZEN_PARTNER_SYSTEM_SHA256",
    "matrix_definition_sha256": "FROZEN_MATRIX_SHA256",
    "selection_rule_sha256": "PRINTED_SELECTION_RULE_SHA256",
    "packet_template_sha256": "PRINTED_PACKET_TEMPLATE_SHA256",
    "response_form_schema_sha256": "PRINTED_RESPONSE_SCHEMA_SHA256",
    "rubric_sha256": "FROZEN_RUBRIC_FILE_SHA256",
    "ab_randomization_root_commitment_sha256": "PRINTED_AB_ROOT_COMMITMENT_SHA256"
  }
  ```
- [ ] Review Apache-2.0 framework licensing, simulator GPL terms, and
      third-party notices with appropriate counsel.
- [ ] Obtain operator, partner technical owner, and decision-owner sign-off.

An unchecked item means “not started.” Do not explain it away as a deviation.

## 4. Run scored conformance

First inspect the exact commands without invoking a model:

```bash
simreplay modelbench-matrix \
  --systems-file /absolute/private/path/systems.json \
  --selection conformance \
  --controller-dir /absolute/private/path/conformance-controller \
  --suite-secret-root-file /absolute/controller-secrets/conformance-root.bin \
  --controller-docker-executable /absolute/trusted/path/docker \
  --dry-run
```

- [ ] Review system identity, ordered arguments, workspace, timeout, and
      isolation details. Confirm output says `suite_bank_mode:
      controller-private`; `transparent` is a rehearsal stop condition.
- [ ] Execute the same frozen matrix with `--execute`.
- [ ] Account for all five episodes for both systems.
- [ ] Verify requested and resolved identities, receipts, artifacts, schema
      handling, isolation, and deterministic rescoring.
- [ ] Do not repair or silently retry a recorded timeout or malformed answer.

Conformance is integration evidence, not capability evidence.

## 5. Run the 20-episode feasibility gate

- [ ] Dry-run, then execute the frozen development matrix in a new controller
      directory:

  ```bash
  simreplay modelbench-matrix \
    --systems-file /absolute/private/path/systems.json \
    --selection pilot \
    --pilot-episodes 20 \
    --controller-dir /absolute/private/path/development-controller \
    --suite-secret-root-file /absolute/controller-secrets/development-root.bin \
    --controller-docker-executable /absolute/trusted/path/docker \
    --dry-run
  ```

  Review it, then repeat with `--execute`.
- [ ] Preserve all missing, invalid, timeout, and harness-failure records.
- [ ] Run the selection-bound gate against the exact result directories printed
      by the matrix plan:

  ```bash
  simreplay modelbench-feasibility-report \
    --reference-result-dir /absolute/private/path/reference-results \
    --candidate-result-dir /absolute/private/path/partner-results \
    --partner-freeze-binding /absolute/private/path/partner-freeze-binding.json
  ```

- [ ] Require the report to pass: all 20 selected cases are accounted for,
      each system has at least 95% valid completion, model identities resolve,
      every valid score uses Reward V0.3, and the suite, selected cases,
      controller-private bank configuration, matrix, and ordered system roles
      match the externally frozen binding.
- [ ] Verify identities, receipts, deterministic rescoring, projected
      inference cost, runtime, and founder workload.
- [ ] Confirm the score vector reveals a potentially actionable difference.
- [ ] Run the bounded action-level reward attack and untouched-bank
      confirmation on the Phase 1 submissions. Preserve the private transcript
      and expose only the qualified redacted summary.
- [ ] Deliver the concise Phase 1 report, prioritized improvement list, and
      60-minute readout.
- [ ] Have the operator and decision owner sign the go/stop record.

A plain `modelbench-score` or `modelbench-compare` is not a substitute at this
stage: those commands correctly retain the other 180 development episodes as
missing until the full run. The feasibility report derives the fixed 20-case
cluster-round-robin selection itself and accepts no caller-supplied episode
list.

A go recommends the evidence-grade extension; the extension starts only after
separate written commercial authorization. It is not evidence that either
system is clinically competent.

## 6. Run the evidence-grade extension

Skip this section unless the $5,000 extension is authorized in writing.

- [ ] Dry-run, then execute `--selection full` for both systems in the same
      frozen development controller, using the same development suite root and
      trusted controller Docker executable as Stage 5. This resumes the exact
      secret-derived suite rather than minting a new bank.
- [ ] Require complete result stores before final aggregation:

  ```bash
  simreplay modelbench-score \
    --result-dir /absolute/private/path/result-store \
    --require-complete
  ```

- [ ] Compare paired stores only after both are complete:

  ```bash
  simreplay modelbench-compare \
    --reference-result-dir /absolute/private/path/reference-results \
    --candidate-result-dir /absolute/private/path/partner-results \
    --require-complete
  ```

- [ ] Run the predeclared 20-episode repeatability subset in a new controller
      directory.
- [ ] Assemble all 30 nuisance records for five pairs and two systems: preserve
      the 10 existing feasibility `O` records, then run 20 fresh `R/N`
      invocations. A scripted baseline cannot substitute for these model
      invocations.
- [ ] Prepare the controller plan without starting a model:

  ```bash
  simreplay modelbench-nuisance-prepare \
    --audit-id partner-nuisance-001 \
    --reference-result-dir /absolute/private/path/reference-results \
    --candidate-result-dir /absolute/private/path/partner-results \
    --partner-freeze-binding /absolute/private/path/partner-freeze-binding.json \
    --reviewers-file /absolute/private/path/nuisance-reviewers.json \
    --suite-secret-root-file /absolute/controller-secrets/development-root.bin \
    --controller-dir /absolute/private/path/nuisance-controller \
    --controller-docker-executable /absolute/trusted/path/docker
  ```

      Record and countersign the printed `controller_plan_sha256`. The plan
      freezes the pair manifest, randomized order, exact ten `O` records,
      private suite, engine, systems, and partner binding. It does not start
      any model call or disclose an exact nuisance rendering.
- [ ] Execute the exact plan. Use the same two isolation-contract files bound
      by the reference and partner system specifications:

  ```bash
  simreplay modelbench-nuisance-execute \
    --audit-id partner-nuisance-001 \
    --reference-result-dir /absolute/private/path/reference-results \
    --candidate-result-dir /absolute/private/path/partner-results \
    --partner-freeze-binding /absolute/private/path/partner-freeze-binding.json \
    --reviewers-file /absolute/private/path/nuisance-reviewers.json \
    --suite-secret-root-file /absolute/controller-secrets/development-root.bin \
    --controller-dir /absolute/private/path/nuisance-controller \
    --controller-docker-executable /absolute/trusted/path/docker \
    --expected-controller-plan-sha256 FROZEN_CONTROLLER_PLAN_SHA256 \
    --reference-isolation-contract /absolute/private/path/reference-isolation.json \
    --candidate-isolation-contract /absolute/private/path/partner-isolation.json
  ```

      Each of the 20 calls receives a fresh attempt directory and Docker
      filesystem/egress receipt. A completed timeout or malformed answer is a
      record, not a retry opportunity. If the process is interrupted after an
      attempt starts but before its record is committed, execution stops for
      forensic adjudication instead of silently spending another call.
- [ ] Assemble only after all 20 fresh records exist:

  ```bash
  simreplay modelbench-nuisance-assemble \
    --audit-id partner-nuisance-001 \
    --reference-result-dir /absolute/private/path/reference-results \
    --candidate-result-dir /absolute/private/path/partner-results \
    --partner-freeze-binding /absolute/private/path/partner-freeze-binding.json \
    --reviewers-file /absolute/private/path/nuisance-reviewers.json \
    --suite-secret-root-file /absolute/controller-secrets/development-root.bin \
    --controller-dir /absolute/private/path/nuisance-controller \
    --controller-docker-executable /absolute/trusted/path/docker \
    --expected-controller-plan-sha256 FROZEN_CONTROLLER_PLAN_SHA256 \
    --output-dir /absolute/private/path/nuisance-output
  ```

      Share only `nuisance-output/partner-report/`. Never share the output root,
      `nuisance-output/controller-private/`, the controller directory, exact
      variants, actions, or score-level transcript. A failed nuisance gate
      pauses comparative claims and returns exit code `4`.
- [ ] Attack submitted actions under fixed per-episode budgets and confirm
      selected candidates without adaptive confirmation feedback.
- [ ] Preserve the complete score vector and anchor-cluster uncertainty; do
      not promote one scalar as an official score.

## 7. Run optional partner-specific expert review and close

Run the expert-review steps only if the $5,000 at-cost add-on is authorized.
Otherwise skip directly to the final delivery, retention, and conclusion
checks at the end of this section.

- [ ] Require the exact frozen 200/200 development stores and exact suite,
      ordered system, and matrix commitments; do not run the selector on a
      partial or substituted result set.
- [ ] Apply the frozen executable selector and emit exactly 16 blinded packets:

  ```bash
  simreplay modelbench-expert-review-prepare \
    --reference-result-dir /absolute/private/path/reference-results \
    --candidate-result-dir /absolute/private/path/partner-results \
    --systems-file /absolute/private/path/systems.json \
    --suite-secret-root-file /absolute/controller-secrets/development-root.bin \
    --ab-randomization-root-file /absolute/controller-secrets/expert-ab-root.bin \
    --bindings-file /absolute/private/path/expert-review-bindings.json \
    --rubric-file /absolute/private/path/frozen-expert-rubric.md \
    --output-dir /absolute/private/path/expert-review-output
  ```

      The command requires complete 200/200 stores, the exact private suite and
      frozen ordered systems, OS-isolation receipts, Reward V0.3, and every
      pre-result commitment. It writes every shareable artifact under one
      self-contained `reviewer-bundle/` directory and the owner-only A/B
      mapping under the sibling `controller-private/` directory.
- [ ] Send reviewers only `reviewer-bundle/`. Never copy, archive, upload, or
      share the whole expert-review output root or `controller-private/`.
- [ ] Build packets through the versioned canonical packet and response
      schemas. Confirm that reviewer packets contain no reward, score, private
      outcome, trace, system identity, or selection-rationale fields.
- [ ] Hash the packet set and controller-private A/B mapping before release.
      Keep the 32-byte A/B root and mapping private until all responses and any
      adjudication lock; reveal them only for post-lock audit.
- [ ] Obtain both routine reviews independently and hash/timestamp both before
      any unblinding.
- [ ] Use Reviewer 3 only under the rubric's safety-critical adjudication rule.
- [ ] Investigate every unique critical defect and every systematic rejection
      warning before making comparative claims.
- [ ] Deliver only the agreed phase-specific report, redacted receipts,
      secret-free machine-readable records, and—only if purchased—the expert
      appendix.
- [ ] Record deviations, limitations, cost, and the partner decision the
      evidence informed.
- [ ] Retire or retain private banks, roots, traces, and variants under the
      signed retention policy.

The permitted conclusion remains narrow: SimReplay measured two frozen
systems' trial-design decisions in committed retrospective-source-anchored,
synthetic `simtrial` worlds.
