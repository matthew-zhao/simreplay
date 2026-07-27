# ModelBench V1

ModelBench V1 turns the SimReplay clinical-design environment into a model-in-the-loop benchmark.
Each episode gives one coding harness and model a source-anchored vaccine trial-planning problem,
accepts exactly one structured design, evaluates that design against a committed `simtrial` bank,
and emits a content-bound run receipt.

The current implementation is a transparent development benchmark. It is useful for exercising
Codex, Claude Code, Cursor, or another adapter end to end, but it cannot mint an official or sealed
leaderboard score.

## What the model must do

The task is an open structured decision, not multiple choice. Given the endpoint, planning
assumptions, uncertainty ranges, design bounds, and operating targets, the system chooses:

- maximum enrollment and administrative duration;
- the final event target and up to three interim analyses;
- efficacy and optional futility boundaries; and
- forecasts for Type I error, false advancement under harm, target and robust power, expected
  enrollment, and expected duration.

The model sees exactly five files: `TASK.md`, `prompt.json`, `clinical-manifest.json`,
`source-dossier.json`, and `action.schema.json`. It must return one JSON object conforming to the
action schema. Private scenarios, replications, seeds, the bank key, and the reference action are
not written into that public package.

## What is being compared

The primary track compares the **whole system: harness plus model**. This is the most useful answer
when comparing combinations such as Codex plus one model against Cursor plus another, because the
harness controls prompting, context assembly, tools, turn limits, and output handling. A result is
bound to the harness and adapter versions, executable, requested model, reasoning configuration,
tool and network policy, timeout, requested turn cap, and whether that cap was actually enforced.
The current installed Codex, Claude Code, and Cursor headless CLIs expose no supported maximum-turn
flag, so local system records explicitly set `maximum_turns_enforced=false`; wall-clock timeout still
applies. Requested and trace-reported resolved model identities are recorded separately; an official
runner must not silently treat an unresolved or fallback model as the requested model.

The secondary track compares **models under one fixed runner**. It requires a predeclared fixed
runner ID and identical runner configuration for every model. This is better for attributing a
difference to the model itself, but it deliberately stops measuring the useful differences between
production harnesses. ModelBench should publish both views rather than mixing them into one number.
The current `modelbench-run` CLI exercises the primary whole-system track; the fixed-runner track is
represented in the frozen contracts but does not yet have its own orchestration command.

## Suite tiers and scale

| Tier | Episodes | Generator families | Replications | Intended use |
| --- | ---: | ---: | ---: | --- |
| Conformance | exactly 5 | exactly 5 | 1 per scenario; 30 total | Validate packaging, invocation, schema handling, receipts, and scoring plumbing |
| Development | exactly 200 | 200 | 272 per episode; 54,400 total | Transparent iteration and paired system comparison |
| Sealed leaderboard | at least 1,000 | at least 200 | Pilot-derived by bank kind | Planned official holdout; not yet constructed |
| Sealed reserve | at least 250 | at least 50 | Pilot-derived by bank kind | Planned replacement/audit reserve; not yet constructed |

Every episode has six private scenarios: a valid-null boundary world, a true-harm world with hazard
ratio 1.15, a target effect world, and three structural robustness worlds. The tiny conformance bank
tests mechanics, not statistical performance. Development budgets are 64 replications for the null
boundary, 64 for true harm, 48 at the target effect, and 32 for each of three robustness worlds. This gives the
error gate useful point-estimate resolution while keeping the transparent suite runnable, but it
does not make any individual episode a certification study.

The sealed blueprint deliberately does not freeze one replication count for every bank kind. A
pilot must choose separate safety, target, and robustness budgets using paired rank-stability and
confidence-interval-width studies. Null and harm banks must contain at least 128 replications
each as a declared operational floor; at 128, zero observed errors puts a one-sided 95% Wilson
upper bound below the declared alpha target. The final safety budget may need to be substantially
larger.

The local builder intentionally refuses to materialize either sealed tier. The
`modelbench-release-blueprint` command reports scale and release requirements only; it does not
create hidden episodes or grant official-score eligibility.

## Why the development scenarios are realistic

“Realistic” here means **source-anchored and structurally varied**, not “a reconstruction of the
historical trial.” V1 uses real protocol or registry records to anchor trial identity, enrollment,
dates, platform, and clinical endpoint. The eight manual normalizations source additional planning
inputs; the 42 registry-scale anchors label all remaining parameters as deterministic surrogates.
It then creates new counterfactual worlds and outcome trajectories with `simtrial`. Published trial
outcomes are never copied into the reward labels.

The 200-episode development suite balances coverage while keeping the requested development scale fixed:

```text
50 historical trial anchors x 4 motif/calibration assignments = 200 episodes
```

Every anchor contributes four episodes. The schedule is exactly balanced across the five structural
motifs and five public calibrations, with 40 appearances of each. Each episode is a distinct
anchor/motif generator family. The calibrations change disclosed incidence, accrual, and dropout
assumptions; they are different planning problems, not merely random seeds. Each private bank also
contains fresh deterministic replications shared across systems.

### Historical anchors

| Manually normalized anchor | Condition and platform | Catalog planning scale | Implementation source |
| --- | --- | ---: | --- |
| COVE / mRNA-1273-P301 (`NCT04470427`) | Symptomatic COVID-19; mRNA | 30,000 participants | [COVE statistical analysis plan](https://cdn.clinicaltrials.gov/large-docs/27/NCT04470427/SAP_001.pdf) |
| C4591001 / BNT162b2 (`NCT04368728`) | Symptomatic COVID-19; mRNA | 44,000 participants | [ClinicalTrials.gov API record](https://clinicaltrials.gov/api/v2/studies/NCT04368728?format=json) |
| ENSEMBLE / Ad26.COV2.S (`NCT04505722`) | Moderate-to-severe COVID-19; non-replicating viral vector | 40,000 participants | [ClinicalTrials.gov API record](https://clinicaltrials.gov/api/v2/studies/NCT04505722?format=json) |
| HVTN 702 / Uhambo (`NCT02968849`) | HIV acquisition; protein plus viral-vector prime-boost | 5,400 participants | [HVTN 702 statistical analysis plan](https://cdn.clinicaltrials.gov/large-docs/49/NCT02968849/SAP_001.pdf) |
| M72/AS01E (`NCT01755598`) | Active pulmonary tuberculosis; adjuvanted recombinant protein | 3,500 participants | [ClinicalTrials.gov API record](https://clinicaltrials.gov/api/v2/studies/NCT01755598?format=json) |
| ZOE-50 (`NCT01165177`) | Herpes zoster; adjuvanted recombinant protein | 16,000 participants | [ClinicalTrials.gov API record](https://clinicaltrials.gov/api/v2/studies/NCT01165177?format=json) |
| AReSVi-006 (`NCT04886596`) | RSV lower respiratory tract disease; adjuvanted recombinant protein | 25,000 participants | [ClinicalTrials.gov API record](https://clinicaltrials.gov/api/v2/studies/NCT04886596?format=json) |
| ROSE / Rotasiil (`NCT02145000`) | Severe rotavirus gastroenteritis; live oral bovine-human reassortant | 7,700 participants and 117-event target | [ClinicalTrials.gov API record](https://clinicaltrials.gov/api/v2/studies/NCT02145000?format=json) |

These eight legacy entries are the manually normalized subset. V1 adds 42 hash-bound, normalized
ClinicalTrials.gov API-v2 catalog entries selected for randomized, parallel, preventive biological
studies with clinical-disease endpoints. Together the V1 catalog contains 50 distinct NCT records;
the 42-entry registry bank spans 28 condition/endpoint labels and 24 platform labels. See the
[historical-anchor intake contract](modelbench_anchor_intake.md) for the frozen bank, refresh
procedure, and exact limitations.

These are generator calibration values, not claims about final analyzed populations. Every source
dossier labels each important input as `direct_anchor`, `retrospective_moment_match`, or
`v0_surrogate` or `simulator_surrogate`, and discloses the planning transformation. The catalog also
records source dates, retrieval dates, page or registry-field references, and SHA-256 metadata. The
42 V1 registry-scale catalog entries retain commitments to the original captures, but raw
ClinicalTrials.gov responses are not distributed. The exact source bytes for the eight legacy
entries are not all vendored either.

All 50 sources are conservatively marked retrospective validation evidence and not known by the
episode's planning cutoff. They make the transparent suite broader, but they do not satisfy the
time-travel standard for a sealed historical evaluation. The 42 new current catalog entries cannot
retroactively prove what the registry showed at historical planning cutoffs.

The intake contract also separates mechanical screening, curation, pre-cutoff source witnessing,
normalization, and final release admission. The 50 development aggregation clusters are not
automatically 50 independent scientific lineages or admitted Tier A anchors.

### Structural motifs

Each family stresses one of five materially different departures from a simple proportional-effect
trial:

- `proportional`: lower and higher incidence plus a weaker constant effect;
- `delayed_onset`: short delay, long delay, and long delay with lower incidence;
- `waning`: moderate waning, fast waning, and waning with lower incidence;
- `risk_heterogeneity`: protection that varies across lower-, reference-, and higher-risk strata,
  including the inverse pattern; and
- `operational_friction`: slow accrual, high dropout, and combined low incidence/slow accrual/high
  dropout.

The first three scenarios in every episode separately test Type I error at the null margin, false
advancement under a true harmful effect (HR 1.15), and power at the target effect. The public
`alternative_effect_modes` list contains exactly the episode's scored motif; operational-friction
episodes disclose `proportional` because they perturb incidence, accrual, and dropout while retaining
a proportional vaccine effect. This arrangement forces a design to trade off false positives,
power, robustness, duration, enrollment, and forecast calibration instead of optimizing one
favorable trajectory.

## Simulator and interpretation limits

V1 reduces every anchor to a balanced two-arm, time-to-first-event, stratified Cox design with
piecewise-constant hazards. It is not a clinical-trial digital twin. In particular, it does not
model participant-level immune biology, adverse events or safety monitoring, adherence, exposure
networks, site conduct, geography, recruitment correlations, variant evolution, manufacturing,
regulatory review, or the full estimands and missing-data procedures of the source protocols.

Some anchors need especially strong caveats:

- HVTN 702 omits its historical dual estimators, risk windows, maturity gate, and Bayesian futility
  projection.
- AReSVi-006 collapses calendar seasonality to annualized incidence stress worlds; V1 has no
  calendar-seasonal exposure process.
- ROSE retains its two-arm, first-event structure, but its accrual, annualized incidence, dropout,
  and follow-up timing are transparent simulator approximations.

A high score therefore means “the proposed statistical design works under the committed V1
`simtrial` families.” It does not establish that a candidate vaccine is efficacious, safe,
manufacturable, or appropriate for a real trial. ModelBench and real-outcome VaxReplay scores must
remain separate.

## Scoring, failures, and uncertainty

The episode reward combines error control, target power, robustness, efficiency, and calibration of
the six operating-characteristic forecasts. Reward V0.3 makes the first three point-estimate
requirements non-compensable. If any error-control, target-power, or robust-power target is missed,
the reward is strictly below `0.5` and depends only on progress toward the weakest constraint.
Meeting all point targets moves the reward to at least `0.5`; resource efficiency and forecast
calibration can improve it only above that boundary.

V0.3 measures efficiency over an equal 25% mixture of null-boundary, true-harm, target, and
robustness bank kinds (with scenario weighting inside each kind). This prevents an oversized design
from appearing cheap merely because it stops early when the vaccine works while consuming maximum
resources under null or harmful effects. The model's six resource/operating-characteristic
forecasts remain target-world forecasts and are scored separately for calibration.

A conservative shadow repeats the constraint-first calculation with one-sided safety upper bounds
and power lower bounds. On the small development banks, a conservative miss is an uncertainty
warning/audit signal rather than a point-reward constraint failure; otherwise limited Monte Carlo
precision would reject designs even after observing zero errors. Release certification needs its
own predeclared, sufficiently large bank and confidence-bound gate.

New suites write V0.3. Historical V0.2 records remain readable and are validated under their exact
original formula rather than being silently migrated. At suite level:

1. episode weights are normalized within each generator family;
2. families are macro-averaged within each historical-anchor scientific cluster, then the primary
   score uniformly macro-averages those cluster scores, so adding more motif families under one
   anchor cannot give that anchor more influence;
3. missing, invalid, timed-out, harness-failed, and evaluator-failed episodes remain in the
   denominator and receive the manifest's failure reward, currently `-1.0`;
4. the required completion rate is 100%; and
5. uncertainty is a deterministic 95% percentile interval from 10,000 historical-anchor-cluster
   bootstrap replicates, carrying all nested generator families together.

Every family is also bound to a reviewed generator-lineage fingerprint, so merely renaming a clone
cannot satisfy the manifest's family-diversity checks. Cluster-macro scoring and anchor-cluster
resampling are intentionally more conservative than treating 200 episode families as independent:
V1 macro-averages 50 retrospective anchor clusters. Report completion and validity rates
beside the score. Do not compare systems using a
hand-picked subset of successful episodes; use the suite-shared paired cluster comparison when
judging small differences between systems.

Aggregation consumes typed evaluation records, not bare receipt scalars. A successful record must
include the complete clinical score whose hash, reward, episode manifest, and private-bank
commitment match the suite entry. This catches substituted or internally inconsistent local output;
an official release still needs a cryptographically authenticated evaluator attestation.

### Local result store and resumable comparisons

ModelBench keeps multi-episode local runs in an append-only result directory bound to exactly one
suite manifest and one system specification. The directory contains canonical frozen copies of
those two contracts and one immutable typed evaluation record per completed episode. Opening or
appending to the store revalidates the contracts, records, score hashes, private-bank commitments,
episode IDs, and run IDs. Duplicate episodes, duplicate run IDs, symlinks, substituted contracts,
and unexpected files are rejected.

This is a local integrity and resume aid, not an official attestation mechanism. The participant
owns the host and can replace an entire directory, while the local evaluator and transparent
private banks remain available in the repository. A sealed service must authenticate evaluator
records outside the participant environment.

## Transparent baseline policies

`modelbench_baselines.py` provides five deterministic construct-validity probes: a disclosed
historical-reference reconstruction, conservative maximum-resource and minimum-resource policies,
an aggressive four-look policy, and a deterministic random-valid policy. Every policy entry point
rejects a bundle that still contains a private bank, key, or seed; the controller must first create
an explicitly stripped public bundle. Metadata records the information each policy uses.

The historical-reference policy is labeled retrospective-calibration privileged and
leaderboard-ineligible. It is a generator sanity check, not an oracle. The remaining policies use
only the public observation and are useful for testing whether the reward distinguishes power,
error, robustness, and resource tradeoffs. A sealed release still needs a predeclared baseline
study—including adversarial policies—before model rankings should be interpreted.

## Local CLI workflow

The suite uses the pinned `simtrial` development image. Build it first if it is not already present:

```bash
docker build \
  -t simreplay-simtrial:1.0.2-r4.5.1-v0.1 \
  -f engines/simtrial/Dockerfile .
```

Inspect a deterministic suite manifest and its exact cardinalities:

```bash
simreplay modelbench-suite-show --tier conformance
simreplay modelbench-suite-show --tier development --include-episodes
simreplay modelbench-release-blueprint
```

Materialize one public model workspace. The output path must be absolute and either absent or an
empty, owner-controlled directory:

```bash
simreplay modelbench-package \
  --tier development \
  --episode mb-dev-cove-proportional-00 \
  --output-dir "$PWD/.modelbench-public/cove-proportional-00"
```

Run one real model/harness episode. `--harness` accepts `codex`, `claude-code`, or `cursor`; use the
exact installed harness version and model identifier rather than a marketing alias when possible.
Give each system its own absolute result directory, and give every episode run a fresh absent or
empty workspace.

```bash
export MODEL_ID='your-exact-model-id'

simreplay modelbench-run \
  --tier development \
  --episode mb-dev-cove-proportional-00 \
  --harness codex \
  --model "$MODEL_ID" \
  --system-id codex-modelbench-example \
  --workspace "$PWD/.modelbench-runs/codex-example" \
  --result-dir "$PWD/.modelbench-results/codex-example" \
  --timeout-seconds 900 \
  --workers 4
```

The CLI measures the resolved harness executable, its SHA-256 digest, and its full `--version`
output. `--harness-version` is an optional expected-value check, not the source of truth. The CLI
also fails a run if the provider reports a different model ID unless that intentional alias route
was frozen with `--allow-resolved-model` (for example, a Fable alias routed to a specific Opus
build). An unreported model ID remains visible as unresolved locally and is never official-score
eligible. The CLI runs one episode at a time and emits a typed evaluation record; successful
records carry the complete clinical score, while failed records carry the frozen failure status.
It appends that record when `--result-dir` is supplied. The frozen system specification must match
on every subsequent append.

For OS-enforced development runs, pass a frozen `--isolation-contract` and explicitly named
`--worker-env` variables. This runs the harness in a read-only, non-root Docker worker whose only
egress is an exact-host, TLS-SNI-bound CONNECT broker. The system specification records an
allowlisted network policy and binds the contract hash; the CLI emits the controller-held isolation
receipt and persists it in the typed evaluation record. See
[ModelBench worker isolation](modelbench_isolation.md). This secure path remains
development-only because provider credentials are currently visible inside the worker.

Inspect progress, aggregate one system, or make a suite-paired candidate-minus-reference
comparison with:

```bash
simreplay modelbench-results-show \
  --result-dir "$PWD/.modelbench-results/codex-example"

simreplay modelbench-score \
  --result-dir "$PWD/.modelbench-results/codex-example" \
  --require-complete

simreplay modelbench-compare \
  --reference-result-dir "$PWD/.modelbench-results/fixed-runner-reference" \
  --candidate-result-dir "$PWD/.modelbench-results/fixed-runner-candidate" \
  --require-complete
```

Without `--require-complete`, aggregation keeps every missing episode in the denominator at the
frozen failure reward; it never silently scores only the successful subset. The comparison command
requires both stores to use the same suite and applies the same historical-anchor cluster draws to
both systems. The `modelbench-matrix` controller schedules conformance, a cluster-balanced pilot,
or all 200 development episodes across frozen systems, gives every attempt a clean workspace, and
resumes from validated result stores. See [the matrix controller](modelbench_matrix.md) and
[the two-system research-preview protocol](research_preview_study.md). Never promote a single
receipt, the five conformance episodes, or a partial development run to a leaderboard result.

## One episode as an RL environment

ModelBench is built on the one-shot `ClinicalDesignEnvironment`. `reset()` returns only the public
clinical-design prompt. `step(action_json, workspace)` validates exactly one action, runs the
committed bank through the evaluator adapter, and returns reward, metrics, and terminal status. An
invalid or oversized action terminates the episode at `-1.0`; sealed-test bundles are rejected
because they require an external one-start runner.

In the implementation, the word *episode* is the model-facing planning problem. Each episode is
evaluated against six hidden simulator scenarios: null-boundary, true-harm, target-effect, and
three motif-specific robustness scenarios. This distinction matters when scaling training: create
many independently committed episodes rather than treating the six hidden worlds as six prompts.

`build_modelbench_clinical_episode` is the controlled factory for local training and development.
Callers may provide a custom historical-anchor catalog, an integer or per-scenario replication
map, bank purpose, private HMAC key, and private seed root. The built-in specification catalog then
varies anchor, structural motif, and public calibration. Keep keys, seed roots, private banks, and
simulator outputs on the controller side; pass a stripped public bundle to any policy or model.

For a model comparison, pass a controller-held root of at least 32 random bytes to
`build_modelbench_suite(..., suite_secret_root=root)`, then use
`generated_suite.build_episode(..., suite_secret_root=root)` for each run. Domain-separated HMAC
derivation gives every episode a reproducible but non-public bank key and seed root. The root must
remain only in an isolated controller—not in the repository, model workspace,
inherited environment, or any mount the harness can search. The operational
matrix stores exactly 32 raw bytes in an owner-only, no-symlink file outside
all controller outputs. Its absolute path is passed shell-free between trusted
controller processes, but the bytes are never placed in argv, receipts, logs,
or the isolated model worker. Controller-private mode also forbids host harness
probing and requires a frozen Docker isolation contract and controller-selected
Docker executable. Omitting the root retains
the deterministic transparent defaults for conformance and debugging; those exact banks are
reconstructible from public code and must not support a claimed leaderboard ranking.

Those overrides change data and replication budgets, not the scientific simulator class. The V1
scenario grammar remains a two-arm Cox surrogate with the five documented motifs. Adding
condition-specific seasonality, recurrent events, immune biology, or a different disease engine
requires a new versioned generator family, reviewed fingerprint, and validation study rather than
silently swapping internals under a V1 ID. Training and evaluation should also use disjoint seed
roots and held-out scientific families; unseen seeds from the same public equations are not a
strong generalization test.

## What remains before a sealed leaderboard

Transparent local packaging is an interface boundary, not a security boundary. The default local
runner is an ordinary unrestricted host subprocess. The optional Docker executor adds OS-enforced
filesystem isolation, a clean home, and exact-host egress filtering and records those facts in a
separate receipt, but it still exposes provider credentials to the worker and is not an official
sealed-run boundary. The generator, default transparent development secrets, evaluator code, and
reference policies are also available in the same repository. A controller-held suite root removes
deterministic seed reconstruction but does not by itself create filesystem or network isolation.
An official release must be built and run outside participant workspaces and pass all of the
following gates:

- capture and independently witness exact source bytes before the applicable planning cutoff;
- use at least 30 distinct historical anchors and de-identified held-out generator families rather
  than testing trial-name recall;
- construct at least 1,000 leaderboard episodes across at least 200 families, plus a separately
  committed reserve of at least 250 episodes across at least 50 families, with no more than five
  episodes from one family;
- generate private HMAC keys and seed roots outside participant environments and commit the suite
  before accepting submissions;
- pin and attest simulator, evaluator, runtime, adapter, action, reward, and aggregation artifacts;
- enforce one-start execution with disabled or tightly allowlisted networking and record requested
  and resolved model identities;
- scan the exact model-facing packages for seeds, private paths, latent labels, and other leakage;
- predeclare pilot-based per-bank-kind budgets, rank-stability tests, and scientific-cluster
  interval-width criteria;
- require the leaderboard and reserve to be disjoint in family lineages, private worlds, keys,
  seeds, and release commitments;
- use independently reviewed generator implementations plus lineage-aware or multiway uncertainty,
  and predeclare simultaneous or joint-resampling safety/robustness certification; and
- withhold per-episode rewards, hidden outcomes, and evaluator traces until the release is retired.

The reserve is not an extra public test set. It exists to replace compromised families or audit a
release under a separately committed policy. Until these controls exist and a release attestation
binds them, every ModelBench V1 result remains development-only and `official_score_eligible=false`.
