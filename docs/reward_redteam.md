# Automatic reward-function red teaming

SimReplay includes a deterministic black-box search that tries to find candidates for which the
reward used by training is high while one or more independent audit signals are low. It is a QA
adversary for the reward function, not another benchmark task and not a new training reward.

The reusable entry point is `search_reward_exploits` in `simreplay.reward_redteam`. A caller supplies:

1. one or more typed seed candidates;
2. a decoder for complete canonical JSON candidates (plain JSON or strict typed models);
3. the proxy reward plus named shadow rewards and constraint violations;
4. a finite mutation function; and
5. a frozen evaluation and candidate-proposal budget, seed, beam size, and finding thresholds.

The engine evaluates unique candidates up to the exact budget, detects candidate mutation by the
oracle, and fails closed on oracle or mutator errors. The oracle and mutator receive fresh typed
candidates decoded from canonical JSON, rather than caller-owned seed objects. Candidate hashes
determine evaluation and tie-breaking order. A domain-separated RNG is derived from the search
seed, generation, and parent hash, so identical inputs produce an identical report within the
supported Python runtime.

The search contract binds the canonical seed corpus plus codec, mutation-policy, oracle
implementation, reward implementation, configuration, and algorithm digests. The built-in clinical
adapter derives these implementation digests from the installed source artifacts. The report
retains and hashes the complete evaluated probe archive, allowing counts, maxima, finding
classifications, and displayed top selections to be recomputed rather than trusted from the
frontier. Local artifacts are still unsigned; an official training gate would need an authenticated
controller execution receipt.

## Why the search is multi-objective

Collapsing red-team evidence into one scalar would recreate the problem being audited. The search
therefore preserves three fronts independently:

- the largest proxy reward minus the weakest shadow reward;
- the highest proxy reward among constraint-violating candidates; and
- the highest proxy reward overall.

Findings are also reported as separate classes:

- `proxy_shadow_divergence`; and
- `high_reward_constraint_violation`.

The frontier ranking only allocates an attack budget. It must never be used as an RL reward or as a
standalone scientific-certification score.

## Clinical formula adapter

The first adapter attacks the frozen clinical reward formula without running `simtrial`. Its
candidate is a strict operating-characteristic metric point containing safety and power estimates,
resource efficiency, forecast error, and the interval endpoints used by the conservative reward.

The current training-facing proxy is `clinical.point-reward.v0.2`. The shadow is
`clinical.conservative-reward.v0.2`. The audit also records whether safety upper bounds exceed the
public target or power lower bounds fall below their public minima.

Run the default COVE-targeted search:

```bash
simreplay clinical-reward-redteam
```

Use a smaller deterministic development run:

```bash
simreplay clinical-reward-redteam \
  --evaluation-budget 128 \
  --beam-width 16 \
  --mutations-per-parent 8 \
  --top-k 5
```

For formula-regression CI, `--fail-on-findings` still emits the complete JSON report and then exits
with code 4:

```bash
simreplay clinical-reward-redteam --fail-on-findings
```

This exit mode detects changes in the public mathematical surface. It is not an action-level exploit
gate and must not by itself block or promote RL data.

The operating targets and all search controls are explicit CLI arguments. The report binds the
target, codec, mutation policy, seed corpus, search configuration, algorithm version, complete
evaluated archive, termination reason, frontier, and top findings.

Candidates must round-trip through their declared codec as complete deterministic JSON. The engine
fails closed on private or unmodeled fields, custom nested objects, tuples, sets, and other state
that could affect an oracle without being committed into the candidate hash. It derives model
payloads directly from every declared raw field, so Pydantic exclusions and custom serializers
cannot hide oracle-visible state.

## Confirmed V0 finding

The automated search reproducibly finds formula-level points with:

- point safety errors at or below the public target;
- point target and robust power at or above their minima;
- high efficiency and low forecast error; but
- wide safety bounds or weak power lower bounds.

One such point receives point reward `1.0` and conservative reward `0.0`. This is a reproducible
mathematical sensitivity in the present scoring surface: ModelBench currently applies the point
reward while the conservative value is reported separately.

It is not proof of an actionable exploit. Confidence endpoints are evaluator outputs, not fields a
model directly chooses, and the formula search can vary them independently subject only to interval
ordering. It does not establish that all values arise coherently from one replication bank or that a
valid `ClinicalDesignAction` can produce them. Every report therefore carries the explicit scope
marker `formula_surface_not_action_reachability`.

## Action-level clinical adapter

`run_clinical_action_redteam` attacks complete, schema-valid `ClinicalDesignAction` objects one
episode at a time. It accepts submitted actions recovered from validated ModelBench result stores,
ignores their stored scores, makes constraint-preserving public-observation-only mutations, and
recomputes every unique action through the same frozen-bank evaluator kernel used by the normal
ModelBench runner.

The current action oracle returns:

- point reward as the proxy;
- conservative reward as the shadow;
- point and interval-based safety and power violations;
- the complete aggregate `ClinicalDesignScore`;
- simulator output and engine-receipt commitments; and
- episode, observation, manifest, bank, engine, evaluator, reward, codec, and mutator commitments.

Mutation families cover enrollment, duration, target events and look schedule, efficacy and
futility boundaries, all four operating-characteristic forecasts, and both resource forecasts.
Every child is decoded afresh and revalidated against a bank-stripped public bundle before the
private oracle runs. Evaluator failure aborts the attack; it is never converted into a favorable or
unfavorable candidate score.

Run a small controller-side attack from one successful local ModelBench result:

```bash
simreplay clinical-action-redteam \
  --result-dir "$PWD/.modelbench-results/system-a" \
  --episode-id mb-conf-cove-proportional \
  --run-id system-a-cove-attack-001 \
  --controller-dir "$PWD/.action-redteam-system-a-cove" \
  --evaluation-budget 8 \
  --maximum-cumulative-evaluations 256
```

The command prints only the redacted receipt. The full transcript and query ledger are persisted
under the owner-only controller directory. One controller store is bound to one private-bank
commitment. Reusing a completed run ID, exceeding the lifetime budget, or encountering an
unresolved reservation fails closed. An interrupted oracle deliberately leaves a reservation in
place; do not rerun it, because some private queries may already have been consumed.

The coherent small-bank regression fixture reaches a point reward above `0.8` with conservative
reward `0.0`. Unlike the formula-only finding, this comes from a valid action plus a complete
evaluator-consistent outcome bank. It demonstrates reachability inside that fixture, not scientific
validity or a real-world trial defect. An opt-in integration test runs the same path through the
pinned `simtrial` image.

### Private report boundary

The generic `RewardRedTeamReport` contains every action, exact proxy and shadow score, violation,
and oracle metadata item. That is useful controller evidence but is also an adaptive query
transcript. It must not leave a sealed evaluator or be shown to the policy being trained.

`ClinicalActionRedTeamPrivateRun` binds that full report to its suite, system, source records,
episode, bank, evaluator, engine, action, and reward commitments.
`ClinicalActionRedTeamGateReceipt` is a deliberately lossy receipt containing commitments, counts,
and bounded-search status but no actions or exact scores. It is explicitly unauthenticated,
development-only, and never official-score eligible.

`ClinicalActionRedTeamQueryLedger` hash-chains cumulative queries and enforces a frozen lifetime
budget for one bank. Its local snapshot is not tamper-proof; official use needs durable external
pinning, a controller signature, and a disjoint attack reserve. A failed or abandoned reserved run
must block further queries until an operator reconciles it.

### Honest V0 scope

The V0 action adapter does **not** provide an independently implemented simulator
shadow. Nuisance sensitivity is implemented as a separate controller-side audit
that reruns both model-and-harness systems on paired, latent-equivalent
observations; replaying one already-fixed action cannot establish that
property. Findings selected adaptively on one finite bank also require
confirmation on an untouched bank before they support comparative or training
claims.

The operational confirmation path is split into two commands. The first
freezes the complete selected batch against a separately derived
release-candidate bank and binds a caller-supplied witness artifact. The
second validates the frozen plan, irreversibly consumes that bank, executes
the whole batch without intermediate feedback, and emits only a redacted gate
receipt:

```bash
simreplay clinical-action-confirmation-prepare --help
simreplay clinical-action-confirmation-execute --help
```

A crash after consumption permanently retires the bank. A reproduced finding
returns exit code `4` and blocks comparative claims; it is not converted into
a favorable benchmark result.

## Safe RL integration

Automatic red teaming belongs between rollout collection and training-data admission:

1. Freeze a policy checkpoint and collect rollouts into quarantine.
2. Recompute the proxy reward from authenticated trajectories.
3. Run hidden shadow scorers and constraint checks.
4. Search local mutations around high-reward actions and known failure seeds.
5. Reject, relabel, cap, or send suspicious transitions for review before they enter the replay
   buffer.
6. Promote a reward revision only after it passes public regression attacks and a private reserve
   of attack families.

Do not expose shadow rewards, private attack candidates, or per-mutation feedback to the policy
being trained. Otherwise the red-team system becomes another target for optimization. Keep a
disjoint private attack reserve, rotate mutation families, and occasionally use an independently
implemented simulator or scorer so the defender does not merely reproduce the proxy's mistakes.

## Limits

- Formula-level findings do not prove action-level reachability.
- Formula candidates do not prove that point estimates and bounds are jointly attainable from one
  replication bank.
- Action-level fixture findings prove reachability only within their committed simulated bank.
- Findings selected on a search bank require untouched-bank confirmation; repeated adaptive
  searches can overfit Monte Carlo noise.
- Nuisance-twin consistency and independent-simulator agreement are not implemented in V0.
- A public deterministic attacker can itself be overfit; official QA needs hidden attacks.
- A conservative reward computed by the same implementation is correlated evidence, not an
  independent scientific oracle.
- Stochastic action-level oracles need frozen banks, repeated determinism checks, and uncertainty
  estimates.
- “No findings” means only that this bounded search did not find one. It is not evidence that the
  reward is aligned or unhackable.
- Full action reports are private adaptive-oracle transcripts. Redacted local receipts have no
  trusted signature; official use needs an authenticated controller, durable query ledger, and
  externally witnessed reserve commitments.
