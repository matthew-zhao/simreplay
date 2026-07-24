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

## Moving from formula search to action-level attacks

The generic engine is designed so the next adapter can mutate a real `ClinicalDesignAction`, run it
against frozen private banks, and return:

- point reward as the proxy;
- conservative reward;
- nuisance-twin consistency;
- held-out-family or independent-simulator utility;
- hard action and statistical-certification violations; and
- trace-integrity or forbidden-information audit outcomes.

That adapter is what can demonstrate reachability. It should run controller-side, with fixed seeds
and private worlds, and should retain the complete action, observation hash, simulator receipts,
score vector, and trace—not only the scalar reward.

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
- A public deterministic attacker can itself be overfit; official QA needs hidden attacks.
- A conservative reward computed by the same implementation is correlated evidence, not an
  independent scientific oracle.
- Stochastic action-level oracles need frozen banks, repeated determinism checks, and uncertainty
  estimates.
- “No findings” means only that this bounded search did not find one. It is not evidence that the
  reward is aligned or unhackable.
- Local reports contain a complete hash-bound archive but no trusted signature; official use needs
  an authenticated controller receipt.
