# C-ImmSim integration status

The current C-ImmSim integration is deliberately non-executing: it contains parser fixtures and a
strict human-operated capture/import boundary, but no local or remote engine adapter.

The [official CNR service](https://kraken.iac.rm.cnr.it/C-IMMSIM/index.php?page=0) is live, accepts
explicit seeds, and exposes machine-readable B-cell, MHC-I, and MHC-II epitope tables. It does not
publish a documented API, stable engine build identifier, automation policy, or raw numerical
immune-cell/cytokine trajectories. Its population trajectories are currently rendered as plots.

The [author's page](https://wwwold.iac.rm.cnr.it/~filippo/c-immsim/index.html) asks users to contact
the author about source-code availability and collaboration. The web-service terms are not a clear
software license or bulk-automation/redistribution grant. Therefore SimReplay does not vendor a
binary, scrape the service in CI, or claim that a local C-ImmSim engine ran.

## Implemented now

- A fail-closed ASCII parser for current B-cell, MHC-I, and MHC-II table grammars.
- Exact decimal parsing for scores.
- Preservation of duplicate HLA slots rather than allele deduplication.
- Hash-bound fixture manifests that distinguish recorded output from hand-authored parser tests.
- A synthetic grammar fixture prominently marked `engine_output: false`.
- A `manual_external_capture` request, receipt, and local byte-verification contract that records
  opaque input hashes, the explicit seed, UI/terms snapshots, job ID, artifacts, timestamps, and a
  nullable engine build ID.
- Fail-closed labels: `unverified_remote_report`, `simulator_output`,
  `biological_ground_truth: false`, and `reward_eligible: false`.
- An open-set task schema using a frozen, hash-checked
  [UniProt P0DTC2 FASTA](https://rest.uniprot.org/uniprotkb/P0DTC2.fasta), distributed under
  CC BY 4.0 in both the source tree and wheel. The complete verified amino-acid sequence is embedded
  directly in the model-visible observation, so the task does not depend on a repository-relative
  path. The model may nominate arbitrary residue intervals with B-cell, MHC-I/CD8, or MHC-II/CD4
  response forecasts; the prompt contains no prefiltered candidate list.

The current parser rejects any manifest claiming `recorded_remote_capture`, even if it supplies a
plausible-looking receipt hash. That mode remains disabled until SimReplay can load and verify the
actual source receipt, engine/build identity, artifact hashes, and redistribution permission.
Manual captures may support parser and provenance development, but image digitization and reward
extraction are forbidden. See [the capture boundary](cimmsim_manual_capture.md).

Inspect the current interface-only query with:

```bash
simreplay cimmsim-open-set-show
```

It intentionally reports `simulator_labels_available: false` and `reward_eligible: false`. Once a
stable local build and raw numeric outputs exist, the same action surface can be connected to a
committed replication bank without changing nomination into a multiple-choice task.

## Required before dataset generation

Ask CNR for:

1. Permission and an acceptable rate for automated submissions.
2. Permission to redistribute `.out`, PDF, and image artifacts.
3. A stable engine/build identifier.
4. Raw numerical immune-response time series.
5. A local FASTA/PSSM executable or container and its license.
6. RNG/build reproducibility and output-retention guarantees.

Once those exist, add three separate capabilities: an operator-enabled remote capture client, a
recorded-fixture adapter whose receipt binds that capture, and a local executable adapter requiring
explicit license acknowledgement plus binary/data-bundle hashes.
