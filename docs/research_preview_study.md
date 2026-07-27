# Two-system research-preview study

This is the smallest reproducible ModelBench study worth publishing. It compares one partner
system with one frozen reference system; it is not a public leaderboard.

For a partner-operated version of this study, use the freeze, intake, nuisance-audit, and expert
templates in the [design-partner pilot kit](pilot/README.md).

## Freeze the systems

Copy
[`examples/modelbench/research_preview_systems.template.json`](../examples/modelbench/research_preview_systems.template.json)
outside the repository and replace both model placeholders with provider-resolved, immutable model
IDs. Change a harness only if needed; the supported values are `codex`, `claude-code`, and `cursor`.

Keep the following fixed for the entire study:

- model and harness versions;
- reasoning effort, turn policy, and timeout;
- executable and isolation contract, if used;
- benchmark commit, suite digest, simulator image, and reward version; and
- the system file itself.

Do not put credentials in the systems file. Record the file's SHA-256 digest in the study report.

Before planning, build or pull the exact pinned `simtrial` image and confirm `simreplay doctor`
reports it as available. The dry-run starts no model processes and creates no controller files, but
it still inspects the local image so the suite can bind its engine identity.

## Stage 1: five-episode conformance

First inspect the exact commands without creating files or invoking either model:

```bash
simreplay modelbench-matrix \
  --systems-file /absolute/path/systems.json \
  --selection conformance \
  --controller-dir /absolute/path/modelbench-controller \
  --max-parallel-systems 2 \
  --dry-run
```

Review the requested models, paths, and pending episode IDs. Estimate provider cost separately from
the providers' current pricing; the dry-run intentionally does not claim a cost estimate. Then run
the same command with `--execute`. Continue only if both systems account for all five episodes and
any identity, authentication, parsing, or timeout problem has been resolved.

Conformance proves integration, not model quality.

## Stage 2: twenty-episode feasibility run

Dry-run and then execute:

```bash
simreplay modelbench-matrix \
  --systems-file /absolute/path/systems.json \
  --selection pilot \
  --pilot-episodes 20 \
  --controller-dir /absolute/path/modelbench-controller \
  --max-parallel-systems 2 \
  --dry-run
```

The deterministic pilot selection round-robins across scientific clusters. Do not replace failed
or low-scoring episodes. Stop before the full study if either system has less than 95% valid
completion, model identity is unresolved, receipts cannot be deterministically rescored, or cost
and runtime make the 200-episode run impractical.

Use the result directories printed by the matrix plan to produce the fixed-selection gate:

```bash
simreplay modelbench-feasibility-report \
  --reference-result-dir /absolute/path/reference-result-store \
  --candidate-result-dir /absolute/path/partner-result-store \
  --allow-transparent-development
```

This command derives the exact 20 episode IDs and selection digest from the frozen development
suite. It reports missing and failed selected cases, Reward V0.3 identity checks, valid-case score
vectors, and paired candidate-minus-reference metric means. It is deliberately not a complete-suite
score. The explicit transparent-development waiver is appropriate only for this public research
preview: it does not satisfy the partner gate's OS-isolation requirement. The partner protocol must
omit that waiver. The ordinary scorer continues to assign the other 180 episodes their frozen
missing penalty until Stage 3 finishes.

## Stage 3: full 200-episode development run

Only after the feasibility checkpoint, dry-run and execute `--selection full`. The controller
reuses the validated result stores and schedules only missing system/episode pairs.

Use the exact result directories printed by the plan:

```bash
simreplay modelbench-score \
  --result-dir /absolute/path/reference-result-store \
  --require-complete

simreplay modelbench-score \
  --result-dir /absolute/path/partner-result-store \
  --require-complete

simreplay modelbench-compare \
  --reference-result-dir /absolute/path/reference-result-store \
  --candidate-result-dir /absolute/path/partner-result-store \
  --require-complete
```

`--require-complete` prevents a result from silently excluding hard, failed, or missing episodes.

For a predeclared repeatability subset, use a new controller directory. A validated result store is
an append-only resume checkpoint, so reusing the first controller directory would select the
original records instead of invoking either system independently.

## Minimum report

Publish one immutable study record containing:

- repository commit and benchmark, suite, simulator, reward, system-file, and result-store digests;
- requested and resolved model identity, harness version, runtime policy, and isolation policy;
- completion, schema-validity, timeout, and harness-failure rates;
- the full score vector and anchor-cluster uncertainty, not only scalar reward;
- paired system differences;
- elapsed time, token use when reported, and a separately calculated provider-cost estimate;
- every known reward-integrity finding; and
- the limitations from the benchmark card.

The first public artifact should be a technical report and machine-readable result bundle. Do not
build a leaderboard site until at least one independent partner has repeated the protocol.

## Optional human review

For the frozen solo-operated design-partner protocol, select exactly 16 paired cases after scores are frozen.
Two blinded experts review each case; a third reviewer is used only to adjudicate a disputed
safety-critical case. Human review validates whether the reward tracks useful expert judgment. It
does not turn the transparent development suite into an official or contamination-resistant eval.
