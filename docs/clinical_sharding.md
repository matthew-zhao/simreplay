# Clinical replication banks and sharding

## The short version

A replication is one synthetic run of a proposed trial. One run can be unusually lucky or
unlucky, so SimReplay repeats the trial thousands of times under several possible worlds. Those
repetitions form the replication bank used to estimate false-positive rates, power, robustness,
and resource use.

A shard is only an operational work packet. The large frozen bank is divided into packets of at
most 128 replications so packets can run in parallel and a failed packet can be retried. Sharding
does **not** create separate evaluations and does not change the statistical unit:

```text
one committed bank
        |
        v
deterministic 128-replication work packets
        |
        v
run and validate every packet
        |
        v
reconstruct the complete bank in canonical order
        |
        v
score exactly once
```

In particular, SimReplay never computes a score per shard and averages those scores. That would
be wrong when the last shard is smaller or when shards contain different mixes of scenarios.

## Terms

- A **scenario** specifies a possible data-generating world: for example, a vaccine at the null
  efficacy margin, no benefit, the target benefit, delayed protection, low incidence, or high
  dropout.
- A **replication** is one independently seeded simulated trial within a scenario.
- A **bank** is the complete, frozen set of scenarios and replications used for one episode.
- A **shard** is a bounded subset of that bank sent to one engine invocation.

The model submits one trial design. Every replication evaluates that same submitted design. The
replication seeds are derived and committed before evaluation, so changing the number of workers
or retrying a shard does not select more favorable random draws. Bundle validation re-derives each
semantic stream and its 31-bit R seed from the committed private root, including deterministic
collision handling, so a stored seed cannot be silently substituted.

## Larger development profiles

The tiny smoke bank answers only “does the machinery run?” It cannot reliably estimate a 2.5%
false-positive rate or distinguish, for example, 88% from 90% power. The larger transparent
development profiles allocate more replications to rare safety errors and fewer to each
robustness world:

| Episode and bank kind | Replications per scenario | Scenario count | Total replications |
| --- | ---: | ---: | ---: |
| COVE null margin | 2,000 | 1 | 2,000 |
| COVE no benefit / harm check | 1,000 | 1 | 1,000 |
| COVE target effect | 1,000 | 1 | 1,000 |
| COVE robustness | 500 | 6 | 3,000 |
| **COVE total** |  | **9** | **7,000** |
| HVTN 702 null margin | 2,000 | 1 | 2,000 |
| HVTN 702 no benefit / harm check | 1,000 | 1 | 1,000 |
| HVTN 702 target effect | 1,000 | 1 | 1,000 |
| HVTN 702 robustness | 500 | 5 | 2,500 |
| **HVTN 702 total** |  | **8** | **6,500** |

With a maximum of 128 replications per shard, COVE produces 55 shards and HVTN 702 produces 51.
The final shard may contain fewer than 128 replications. The current partitioner interleaves
scenarios in their frozen order before cutting contiguous shards, which spreads rather than
clusters the scenario workload.

At the observed development rate of roughly 0.24 seconds per replication, a full 128-replication
shard takes about 31 seconds of engine time. The COVE and HVTN profiles require approximately 28
and 26 serial CPU-minutes respectively. Parallel elapsed time is lower, but not perfectly linear
because container startup, available CPUs, and I/O add overhead. The bundled orchestrator permits
one to sixteen workers.

These counts are development-grade, not release-grade. A reasonable future release-candidate
profile is 20,000 replications per null-margin scenario, 5,000 per no-benefit/harm scenario, 5,000
per target scenario, and 2,500 per robustness scenario. That would be 45,000 replications (352
shards) for the current COVE episode and 42,500 replications (333 shards) for the current HVTN 702
episode. Those profiles are recommendations, not implemented official release banks.

## What each shard is bound to

The shard plan is deterministic and binds:

- the episode and full manifest hash;
- the commitment to the complete private bank;
- the partition strategy and maximum shard size; and
- the exact ordered replication IDs in every shard, including a digest of each ID list.

Each engine output echoes the hash of the payload containing the submitted action and that shard's
bank subset. Aggregation fails closed unless all planned shard IDs are present exactly once, each
output matches its expected payload, and the union covers every committed replication exactly
once. Duplicate, missing, foreign, or action-mismatched outcomes are rejected. Accepted outcomes
are restored to the original full-bank order, and the aggregate records hashes for the shard plan,
action, and every shard output.

The convenience runner uses a private empty workspace per shard and raises a retryable
infrastructure error if any shard fails. A durable scheduler can retain completed shard receipts,
retry only missing or failed shards, and invoke the same verified aggregator after it has the
complete set.

For transparent development runs, the complete bank can be executed with:

```bash
simreplay clinical-bank-run \
  --episode hvtn702 \
  --profile large-development \
  --shard-size 128 \
  --workers 16
```

This convenience command uses temporary shard workspaces and is intentionally not resumable. A
sealed or expensive production run should use a durable scheduler around the subset adapter and
verified aggregator rather than treating this command as a checkpointing system.

## Monte Carlo uncertainty

The simulated rates are estimates. If 25 of 1,000 null replications incorrectly declare efficacy,
the observed type-I error is 2.5%, but the underlying simulator probability is not known exactly.
SimReplay therefore reports a point estimate and one-sided 95% Wilson bounds for type-I error,
false advancement under no benefit or harm, target power, and robust power. Wilson bounds are
computed with the Python standard library and behave sensibly even when a small bank observes zero
errors or all successes.

The scorer reports two rewards:

- `reward` uses point estimates and is useful for diagnosing and comparing development runs.
- `conservative_reward` substitutes upper uncertainty bounds for safety errors and lower bounds
  for target and robust power. It therefore does not treat a lucky small sample as certain.

For robustness, the scorer first calculates a Wilson interval within every robustness scenario
and then takes the weighted lower tenth percentile of their endpoints. With the current equally
weighted COVE and HVTN profiles, the lower tenth percentile is effectively the worst scenario.

The certification result has four possible states:

- `not_eligible`: a smoke-only bank, regardless of its apparent results;
- `pass`: the safety upper bound is at most the 2.5% target plus 0.5 percentage points, the target
  power lower bound is at least the stated target minus 2 percentage points, and the robust-power
  lower bound is at least its target minus 3 percentage points;
- `fail`: the opposite bounds establish that at least one relaxed limit is violated; or
- `inconclusive`: the intervals overlap one or more limits.

The margins are practical certification tolerances, not permission to relabel the public
operating targets. They are separate from simulation uncertainty. A design at the exact target
will generally have an uncertainty interval extending to both sides of that target, even with a
large finite bank.

For scale, if the underlying rate is 2.5%, 2,000 replications give a one-sided 95% Wilson interval
of roughly 2.0% to 3.1%. If power is 90%, 1,000 replications give roughly 88.3% to 91.5%; if robust
power is 75%, 500 replications give roughly 71.7% to 78.0%. The larger development profiles can
detect large mistakes and may certify clear results, but borderline results will properly remain
inconclusive.

These are marginal Monte Carlo intervals, not family-wise guarantees across all scenarios and not
clinical confidence intervals from an actual trial. V0 also combines scenario intervals by their
declared weights; it does not yet apply a multiplicity correction. The score schema consequently
keeps `official_score_eligible` false. A sealed release must precommit its confidence policy,
release-sized counts, source captures, engine image, seed-root commitment, and submission policy
before it can mint an official leaderboard score.

## Reproducibility and leaderboard caution

Common frozen seeds make comparisons between systems less noisy: two submitted designs encounter
the same synthetic worlds. They do not prevent overfitting if a participant can submit repeatedly
and observe detailed feedback from the same private bank. A real release should cap submissions,
withhold scenario-level outcomes and per-episode diagnostics, and rotate or retire banks under a
precommitted release procedure.
