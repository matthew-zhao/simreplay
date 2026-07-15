# simtrial integration

SimReplay pins Merck `simtrial` 1.0.2 and its CRAN source tarball SHA-256:

```text
db3e3c5f582bbc019e4a8c02b40932547d4232de7ed8d3ca73c0b037b4c6b706
```

The adapter invokes the GPL-3 R package through a subprocess; it does not copy simtrial source into
the Python package. The container build verifies the tarball before installation. Official cohorts
must retain and bind the resulting image digest and dependency inventory, since rebuilding the
Dockerfile against mutable CRAN dependencies is not itself bit-reproducible.

The bundled adapter currently marks every locally built or operator-supplied image as
`unverified_dev`, even when the container really executes and passes the package-version and runner
checksum gates. Such runs are suitable for development and conformance tests but cannot mint an
official SimReplay label. A release builder must register an attested image digest together with an
SBOM, installed-package tree hash, adapter hash, and source-artifact evidence; arbitrary images
must remain ineligible.

Each run requires an empty, private workspace and retains the canonical request, exact engine
input, raw stdout/stderr, normalized output, and run receipt. These artifacts include sealed seeds,
true effects, and complete latent trajectories; never mount that workspace into a participant
container or publish it before the cohort is retired.

The adapter uses [`sim_pw_surv()`](https://merck.github.io/simtrial/reference/sim_pw_surv.html) to
generate the complete subject-level trajectory once. It then creates the visible interim view with
[`cut_data_by_date()`](https://merck.github.io/simtrial/reference/cut_data_by_date.html) and analyzes
it with [`wlr()`](https://merck.github.io/simtrial/reference/wlr.html). The seed, true hazard rates,
hazard ratios, and complete trajectories remain private.

The subject-row development adapter caps one exported trajectory at 10,000 subjects so every
schema-valid input fits its tested memory, timeout, and 64 MiB per-stream output envelope. The
clinical-design batch adapter separately supports COVE-scale maximum trajectories up to 100,000
subjects because it returns only aggregate replication outcomes; subject rows remain private inside
the container and are never serialized to the host output.

Zero dropout is represented as `dropout_time: null` in the latent record, not as a non-finite JSON
number. An interim look with no enrollment, a missing arm, no events, or an analysis failure remains
a successful simulator run with `analysis_status: insufficient_information` and a typed reason;
these difficult states must not be filtered out of a cohort.

## Sign convention

In simtrial 1.0.2, weighted-logrank `z = -estimate / se`; positive Z favors the experimental arm.
Some older documentation states the opposite convention. The bundled R adapter runs a known-benefit
regression on every invocation and computes the one-sided benefit p-value explicitly as
`pnorm(-z)`.

The R interface accepts only a 31-bit seed. SimReplay's generic semantic stream IDs retain the full
256-bit HMAC output; the clinical cohort builder deterministically allocates and collision-checks
unique R seeds across the frozen bank. The adapter deliberately has no misleading
`replicate_index` field: changing a replicate identifier without changing its allocated engine seed
would only duplicate a run.

## Current scientific scope

The engine provides time-to-event operating characteristics. It does not model antigen biology,
immunogenicity, reactogenicity, correlates of protection, or pandemic transmission. Those must not
be inferred from a high simtrial score.

Run the local smoke check after building the image:

```bash
docker build \
  -t simreplay-simtrial:1.0.2-r4.5.1-v0.1 \
  -f engines/simtrial/Dockerfile .

SIMREPLAY_RUN_ENGINE_TESTS=1 pytest tests/test_simtrial_integration.py
simreplay simtrial-smoke --scenario examples/simtrial/delayed_effect.json
simreplay clinical-design-smoke --replications-per-scenario 4
```
