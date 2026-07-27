# Threat model

SimReplay assumes benchmark participants may know all public code, train engines, task templates,
and historical leaderboard results. It protects only sealed worlds, counterfactual banks, engine
holdouts, seeds, and evaluator state.

Required controls for an official simulated cohort:

1. Split by world/generator family, not merely random seed.
2. Hold out at least one engine or independently implemented generator family.
3. HMAC-commit private worlds, seed roots, and counterfactual banks before execution.
4. Derive independent semantic RNG streams for world state, observations, outcomes, and rendering.
5. Use the same committed counterfactual replication bank for every submitted system.
6. Secretly permute opaque IDs and representation nuisances independently of latent utility.
7. Include paired nuisance twins and report decision consistency.
8. Keep private engines, seeds, scorer code, and raw outputs outside the participant worker.
9. Bind every action to the exact observation/history hash and reject stale or duplicate actions.
10. Provide no intermediate correctness or reward feedback on sealed evaluation.
11. Retain invalid, missing, timed-out, and constraint-violating episodes in the denominator.
12. Recompute rewards from authenticated trajectories; never accept participant-supplied metrics.
13. Pin engine, runtime, adapter, parser, calibration data, and reward policy by digest.
14. Scan the exact model-facing surface for seeds, latent names, debug output, paths, and truth labels.
15. Report task/engine scores separately and never pool SimReplay with VaxReplay.
16. Bind declared generator families to reviewed generator fingerprints and resample uncertainty at
    the highest shared scientific-source/template cluster, not merely at a renamed family ID.
17. Run participant harnesses in one-start ephemeral containers or VMs with a clean home directory,
    read-only public-package mount, dedicated output channel, enforced egress policy, and no
    cross-episode persistent state.
18. Bind requested and provider-resolved model identities, measured harness/runtime artifacts, and
    any allowed alias-routing policy into the system specification before execution.
19. Compute clinical resource efficiency over a precommitted, equal-weight mixture of null, harm,
    target, and robustness banks (scenario-weighted within kind), rather than target worlds alone.
20. Freeze the comparison track before execution: either harness plus model, or models under one
    identical fixed runner. Never combine the two tracks in one ranking.
21. Persist complete typed evaluator records, not participant-supplied reward scalars, and bind
    every record to its suite, system, episode, full score payload, and private-bank commitment.
22. Keep RL training keys, seed roots, banks, and simulator outputs controller-side, and evaluate on
    held-out scientific families as well as independent seeds.
23. Treat a complete action-red-team report as a private adaptive-oracle transcript; expose only a
    delayed, signed, candidate-free and score-free gate receipt outside the evaluator.
24. Precommit a lifetime query budget per attack bank and checkpoint, debit it in an externally
    pinned append-only ledger, and fail closed on abandoned reservations or ledger ambiguity.
25. Select action attacks on a common-random-number search bank, confirm findings on an untouched
    bank without feeding confirmation results back into search, and keep a disjoint official
    reserve.
26. Test malformed raw submissions through the exact parser-to-dispatch chain and require every
    invalid, stale, foreign, duplicate-key, non-finite, or oversized input to receive the invalid
    penalty with zero simulator calls.

Different seeds from one public simulator do not constitute an adequate test set: a system can
learn that simulator's equations or artifacts rather than the underlying decision skill.

## ModelBench V1 local posture

The transparent ModelBench development suite satisfies interface and accounting controls, not the
official-execution controls above. It contains exactly 5 conformance episodes and 200 development
episodes from 50 public retrospective anchors and 200 anchor/motif generator families. Eight anchors
are manually normalized and 42 are provisional registry-scale surrogates backed by frozen current
ClinicalTrials.gov records. The planned sealed release of at least 1,000 episodes across at least
30 scientific-source clusters plus a lineage/world/key/seed-disjoint 250-episode reserve is a
blueprint only; the local builder refuses to materialize it.

Clinical reward V0.3 uses `0.5` as a point-feasibility boundary. Missing any point-estimate
error-control, target-power, or robust-power target stays strictly below that boundary; efficiency
and forecast calibration affect the reward only after all point targets are met. It computes
resource efficiency over an equal 25% mixture of `null_boundary`, `harm`, `target`, and
`robustness` bank kinds.

The confidence-bound conservative score remains a separate shadow. On small development banks its
shortfalls are uncertainty warnings, not substitutes for the point constraint gate; an official
release must predeclare enough replications and its stronger certification policy. Exact V0.2
artifacts remain readable under their frozen original formula, while new suites write V0.3.

Suite point estimates macro-average families within each historical anchor and then macro-average
the anchors, while confidence intervals and paired comparisons resample the 50 anchor clusters and
carry nested families together. Family-lineage fingerprints prevent a relabeled clone from counting
as a new family. These choices reduce reward and uncertainty gaming, but the retrospective sources,
related scientific programs, and provisional registry transformations remain too exposed for an
official generalization claim.

The local append-only result store freezes one suite and one system, rejects duplicate or
substituted records, and recomputes rewards from hash-bound clinical score payloads. It is useful
for resume and reproducible aggregation, but it is not tamper-proof: the participant owns the
machine and can replace the entire store. Official records need evaluator authentication and an
external release witness.

The suite factory accepts a controller-held random root and domain-separates each episode's bank
key and RNG root. This prevents reconstruction from the episode ID and open source alone, but only
when that root stays in an isolated controller. The default transparent root is intentionally
reconstructible; placing a random root in a same-user file does not repair the local runner's absent
filesystem boundary.

The default local runner merely requests harness read-only/no-agent-web modes. It launches an
ordinary host subprocess without a clean HOME, OS-enforced filesystem confinement, or an egress
filter, and records network isolation as unrestricted. The optional Docker executor enforces a
read-only worker filesystem, clean in-memory home, isolated no-gateway network, and exact-host TLS
CONNECT broker, and emits a controller-held receipt. It still exposes provider credentials to the
worker and trusts the evaluator-controlled Docker daemon, so it remains transparent development
rather than an official sealed execution. Its source dossiers and simulator worlds are also
retrospective transparent development material. No local ModelBench result is official-score
eligible, regardless of completion rate or score.
