# Architecture

SimReplay keeps four concerns separate:

```text
private world and counterfactual bank
            |
            v
external engine adapter ----> immutable run receipt and raw output hashes
            |
            v
observation model ----------> model-visible, leakage-scanned observation
            |
            v
typed action transcript ----> trusted task scorer ----> score vector
```

External adapters produce typed outcomes; they do not define reward. This prevents an engine
upgrade from silently changing benchmark policy. Every run binds the exact source artifact,
runtime image, adapter, scenario, configuration, seed scope, stdout, stderr, and normalized output.
Official releases must also bind the exact Python runtime and dependency lock because schema JSON,
validation behavior, canonical float rendering, and therefore commitments can change across
dependency versions.

## Execution modes

- `native`: a fingerprinted local executable actually ran.
- `container`: a content-addressed container actually ran with network and privilege removed.
- `remote`: an externally hosted engine ran and a capture receipt was retained.
- `fixture_replay`: previously recorded bytes were parsed; the engine did not run now.

Fixture replay is useful for parser and contract tests but is ineligible to mint new simulator
labels. A fixture receipt must bind the original engine-run receipt. Hand-authored grammar fixtures
are marked `engine_output: false` and cannot bind such a receipt.

## Randomness

Private seed roots are at least 256 bits. HMAC-derived streams are addressed by semantic scope, such
as `cohort/episode/outcomes` or `cohort/episode/rendering`; consuming one stream cannot shift another.
Official evaluations publish only a root commitment until the cohort is retired.

For sequential tasks, the engine pre-generates the complete potential trajectory or counterfactual
bank. Actions reveal committed observations and never advance a shared mutable RNG.

## Oracle access profiles

- `information_constrained`: the fair comparator; same observations and action budget as the agent.
- `latent_state`: knows realized parameters but not future random outcomes; diagnostic only.
- `clairvoyant`: knows realized counterfactual outcomes; ceiling and smoke test only.

SimReplay never reports an unqualified “oracle” score.
