# SimReplay

> **Research preview:** SimReplay is transparent development infrastructure. It has zero
> official-score-eligible tasks and is not for clinical or regulatory decision-making. See the
> [benchmark card](BENCHMARK_CARD.md).

SimReplay is a simulator-backed benchmark and reinforcement-learning environment for vaccine R&D
decisions. It is deliberately separate from VaxReplay:

- **VaxReplay** evaluates decisions against frozen real-world evidence and later real outcomes.
- **SimReplay** evaluates counterfactual policies inside explicit, versioned simulation models.

A SimReplay score is therefore a claim about performance under simulator assumptions. It is never
promoted to Tier A real-world evidence, and it is not evidence that a system can develop a safe or
effective vaccine.

## Founding design-partner pilot

SimReplay is accepting one founding design partner for a phased, synthetic-only comparison of a
frozen partner model-and-harness system with a frozen reference system:

| Stage | Scope | Fee |
| --- | --- | ---: |
| Fit screen | 20-minute call and public demo; no custom analysis | **Free** |
| Founding validation | Integration, system freeze, 5 conformance episodes, 20 feasibility episodes, bounded reward-hacking checks, concise report, and readout | **$7,500** |
| Evidence-grade extension | Adds the 200-episode development comparison, repeatability and nuisance audits, and deeper analysis | **+$5,000** |
| Partner-specific expert review | With the extension, add two independent reviewers on the frozen paired-case protocol | **+$5,000 at cost** |

The extension and expert review are separately authorized; the founding validation does not
silently expand into them. Expert review is available only with the extension and must be elected
before scored execution so its selection rule cannot be tailored to results. The maximum
professional fee through the evidence-grade extension is **$12,500**, excluding the optional
at-cost expert review. The offer is exploratory and non-regulatory, and no fee purchases a
favorable result or public endorsement.

See the [one-page partner brief](docs/pilot/partner_brief.md) and
[pilot kit](docs/pilot/README.md), or contact
[Matthew Zhao](mailto:matthew.x.zhao@berkeley.edu?subject=SimReplay%20founding%20design-partner%20pilot).

The first integrations target:

1. `simtrial` for clinical-trial simulation and trial-design decisions.
2. C-ImmSim for antigen/immune-response simulations.

The repository distinguishes real engine execution from remote execution and fixture replay. A
fixture can test parsing and benchmark plumbing, but it cannot mint new scientific labels or be
reported as a simulator run.

## Current implementation

- A version-checked `simtrial` 1.0.2 development container adapter that generates a complete latent
  time-to-event trial, exposes only the committed interim cut, and records content hashes for the
  engine, runtime, request, input, stdout, stderr, and normalized output.
- Transparent COVE and HVTN-702-protocol-calibrated clinical-design cohorts. A model proposes
  enrollment, duration, event looks, decision boundaries, and operating-characteristic forecasts;
  fixed private banks cover null, no-benefit, target, delayed, waning, incidence, dropout, and
  enrollment worlds. HVTN 702 is explicitly a simplified Cox futility surrogate, not a faithful
  reconstruction of its historical stopping rule.
- Deterministic, independently retryable clinical-bank shards with exact merge-then-score
  aggregation. The larger development profiles contain 7,000 COVE replications in 55 shards or
  6,500 HVTN 702 replications in 51 shards at the default 128-replication shard size.
- One-sided Monte Carlo uncertainty bounds, conservative rewards, and tri-state statistical
  certification. Tiny smoke banks remain permanently ineligible for certification.
- A deterministic, budget-bounded reward red-team engine with content-hash deduplication and
  separate proxy-shadow and high-reward-constraint attack fronts. The formula adapter probes the
  mathematical surface; the action adapter mutates complete submitted trial designs and recomputes
  each one through the shared frozen-bank evaluator. Full action transcripts remain controller
  private, with a redacted local receipt and cumulative query-ledger contract for QA.
- A strict C-ImmSim output parser with synthetic grammar fixtures plus a human-operated external
  capture/receipt boundary. No C-ImmSim execution is claimed, and captured reports are never
  reward-eligible; a real adapter remains gated on a licensed executable or explicit permission.
- An unscored, 50-task open-set C-ImmSim interface bank backed by a content-addressed UniProt spike
  FASTA. A model nominates arbitrary residue intervals and forecasts response channels; no candidate
  menu is supplied. These are interface-stress variants, not 50 independent biological claims.
- Engine-neutral episode, observation, action, private-world commitment, deterministic seed, reward,
  and one-shot environment contracts.
- A conformance-only synthetic portfolio task that tests visible-information and clairvoyant
  baselines without presenting its output as vaccine biology.
- ModelBench V1: a model-in-the-loop clinical-design benchmark with shell-free Codex, Claude Code,
  and Cursor adapters; exactly 5 conformance episodes and 200 transparent development episodes
  built from 50 retrospective vaccine-trial anchors, 5 structural motifs, and 5 public calibrations,
  with 54,400 bank-kind-budgeted development replications. The primary comparison is harness plus
  model, with a separate fixed-runner model-only contract. Scores macro-average historical-anchor
  clusters after family aggregation and use anchor-cluster uncertainty rather than pretending all
  200 families are independent.
  Reward V0.3 uses a constraint-first `0.5` boundary: a design must meet every point-estimate error,
  target-power, and robust-power requirement before efficiency or forecast accuracy can improve its
  score. Resource use remains equally weighted across null, harm, target, and robustness bank kinds.
  The confidence-bound conservative score is retained as shadow/audit evidence; on small
  development banks it raises uncertainty warnings rather than replacing the point-target gate.
  Exact V0.2 artifacts remain readable and are validated with their original formula, while new
  suites write V0.3.
  Append-only, suite-and-system-bound local result stores support resume, complete-suite scoring,
  and paired system comparison; five transparent deterministic baselines probe reward behavior
  without reading private banks. The planned sealed release is at least 1,000 episodes across at
  least 30 scientific anchors plus a disjoint 250-episode reserve; neither sealed set exists yet,
  and all local ModelBench scores are non-official.
  See [the anchor-intake contract](docs/modelbench_anchor_intake.md) for the contact-free
  ClinicalTrials.gov catalog, pre-cutoff source witnessing, normalization gates, and honest
  shortfall accounting.
- An optional OS-enforced ModelBench worker path with read-only Docker filesystem mounts, an
  isolated no-gateway network, an exact-host TLS CONNECT broker, and persisted isolation receipts.
  External snapshot witnesses independently re-fetch prospective source checkpoints and require a
  signed quorum from at least two distinct operators before the release bridge accepts them.
- A fail-closed official-release audit binds sealed suites, prospective anchor evidence, authorized
  release signatures, out-of-band verifier/trust pins, and append-only cross-release history. See
  [the official-release guide](docs/modelbench_official_release.md). The current repository remains
  ineligible: it has zero prospective Tier-A anchors, no sealed 1,000/250 suites, and no official
  scorer.

The clinical task reports operating characteristics such as power, Type I error, expected sample
size, false advancement, robustness, and forecast calibration rather than rewarding a single lucky
trajectory. It is protocol-calibrated synthetic data, not reconstructed trial participants.

Locally built engine images are explicitly `unverified_dev`; they execute real code but cannot mint
official benchmark labels until a release builder verifies and allowlists an image attestation.

## Task inventory

Here, a **task** means one distinct model-visible prompt/action/evaluator episode. Simulation
replications, execution shards, parser fixtures, deterministic baselines, and larger versions of the
same private bank are not counted as additional tasks.

| Track | Implemented tasks | Breakdown | Current scoring status |
| --- | ---: | --- | --- |
| `simtrial` | **207** | 2 standalone transparent clinical-design episodes (COVE and HVTN 702), 5 ModelBench conformance episodes, and 200 ModelBench development episodes | All are runnable; conformance is plumbing-only, and every score remains non-official |
| C-ImmSim | **50** | 50 open-set antigen/epitope nomination and immune-response forecasting interface-stress tasks | Interface-only and unscored because verified simulator labels are unavailable |
| **Total** | **257** | 202 substantive clinical-development episodes, 5 conformance episodes, and 50 unscored interface-stress tasks | **0 official-score-eligible tasks** |

The 7,000-replication COVE bank and 6,500-replication HVTN 702 bank are higher-precision versions
of the same two standalone tasks, not 13,500 separate tasks. Likewise, the planned 1,000-episode
sealed leaderboard and 250-episode reserve are release targets and are not included because they
have not been constructed.

## Design principles

- Commit the exact engine, adapter, runtime, configuration, cohort rule, and seed-root commitment.
- Derive independent random streams by name rather than tool-call order.
- Keep observations, latent world state, simulator outcomes, and reward computation separate.
- Report an information-constrained oracle as the fair baseline and an omniscient oracle only as a
  ceiling.
- Publish a score vector; use a frozen scalar reward only for RL training.
- Evaluate on private parameters and held-out simulator families, not merely unseen seeds.
- Never combine SimReplay and real VaxReplay scores into one leaderboard number.

## Development

SimReplay requires Python 3.12 or newer. The simtrial container path additionally requires Docker;
native execution requires R and an explicitly supported simtrial version. C-ImmSim requirements are
kept adapter-specific because executable and service availability differ.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.lock
python -m pip install --no-deps -e .
pytest
ruff check .
ty check src/simreplay
```

Inspect local engine capabilities without running a simulation:

```bash
simreplay doctor
```

Build the pinned simulation image and run the end-to-end smoke test:

```bash
docker build \
  -t simreplay-simtrial:1.0.2-r4.5.1-v0.1 \
  -f engines/simtrial/Dockerfile .

SIMREPLAY_RUN_ENGINE_TESTS=1 pytest tests/test_simtrial_integration.py
python scripts/smoke_test.py
simreplay clinical-design-smoke --replications-per-scenario 4
simreplay clinical-design-smoke \
  --episode hvtn702 \
  --replications-per-scenario 4 \
  --sharded \
  --shard-size 16 \
  --workers 2
simreplay clinical-bank-plan \
  --episode hvtn702 \
  --profile large-development \
  --shard-size 128
simreplay clinical-bank-run \
  --episode hvtn702 \
  --profile large-development \
  --shard-size 128 \
  --workers 16
simreplay clinical-reward-redteam --evaluation-budget 128
simreplay clinical-action-redteam \
  --result-dir "$PWD/.modelbench-results/example" \
  --episode-id mb-dev-cove-proportional-00 \
  --run-id example-action-attack-001 \
  --controller-dir "$PWD/.action-redteam-example" \
  --search-secret-root-file "$PWD/.secrets/action-search-root.bin"
simreplay cimmsim-open-set-show
simreplay modelbench-suite-show --tier conformance
simreplay modelbench-suite-show --tier development
simreplay modelbench-release-blueprint
simreplay modelbench-results-show --result-dir "$PWD/.modelbench-results/example"
simreplay modelbench-score --result-dir "$PWD/.modelbench-results/example" --require-complete
```

The smoke report distinguishes three things: a real container-backed `simtrial` execution, a
parser-only synthetic C-ImmSim fixture, and a conformance-only reward/environment check.

See [the architecture](docs/architecture.md), [clinical-design V0](docs/clinical_design_v0.md),
[clinical sharding](docs/clinical_sharding.md), [simtrial scope](docs/simtrial.md),
[automatic reward-function red teaming](docs/reward_redteam.md),
[ModelBench V1](docs/modelbench_v1.md),
[the benchmark card](BENCHMARK_CARD.md),
[licensing and the commercial boundary](LICENSING.md),
[the two-system research-preview study](docs/research_preview_study.md),
[the solo design-partner pilot](docs/design_partner_pilot.md),
[ModelBench worker isolation](docs/modelbench_isolation.md),
[external snapshot witnesses](docs/snapshot_witnesses.md),
[C-ImmSim status](docs/cimmsim.md),
[the manual C-ImmSim capture boundary](docs/cimmsim_manual_capture.md), and
[the threat model](docs/threat_model.md).
