# v0.1 research-preview release checklist

This checklist is intentionally scoped for a one-person research-preview release. It does not
attempt to satisfy the later official-score architecture.

## Scope and claims

- [ ] Name the release `v0.1.0-research-preview`.
- [ ] Describe ModelBench as a transparent development benchmark.
- [ ] State that every score is non-official.
- [ ] Make no efficacy, safety, clinical-validity, or regulatory claim.
- [ ] Do not claim that 50 retrospective anchors are 50 independent scientific lineages.
- [ ] Do not publish a model ranking without a complete, configuration-bound run and uncertainty.

## Legal and attribution

- [ ] Add the approved project `LICENSE`.
- [ ] Add matching license metadata to `pyproject.toml` and `CITATION.cff`.
- [ ] Review `THIRD_PARTY_NOTICES.md`.
- [ ] Verify UniProt attribution and ClinicalTrials.gov redistribution language.
- [ ] Do not distribute C-ImmSim software or genuine output.
- [ ] Do not distribute a built simulation image without an SBOM and license review.

## Quality gates

- [ ] `pytest -q`
- [ ] `ruff check .`
- [ ] `ruff format --check .`
- [ ] `ty check src/simreplay`
- [ ] `git diff --check`
- [ ] Build a wheel and install it into a clean temporary environment.
- [ ] Run `scripts/verify_release_wheel.py` and confirm no raw ClinicalTrials.gov records or
      contact/location fields are packaged.
- [ ] Run suite-cardinality and frozen-data-integrity commands from the installed wheel.
- [ ] Run the pinned-engine smoke workflow outside ordinary CI.
- [ ] Record the commit SHA, wheel SHA-256, engine digest, and smoke-report SHA-256.

## Documentation

- [ ] Ensure README counts match the generated manifests.
- [ ] Publish known limitations and the validation roadmap.
- [ ] Ensure no result store, credential, private root, sealed bank, or model workspace is included.

## Public code release

- [ ] Freeze one reviewed commit.
- [ ] Confirm CI passes on that commit.
- [ ] Generate source and wheel checksums.
- [ ] Publish release notes headed “Research Preview—Not for clinical decision-making.”
- [ ] Tag `v0.1.0-research-preview`.
- [ ] Open one public roadmap issue for known limitations and validation work.

The code release may explicitly contain no model-comparison result. Do not imply that the absence of
a result is validation.

## Additional gates before publishing a model comparison

- [ ] Freeze the two-system protocol and system definitions before execution.
- [ ] Complete all 200 development episodes for both systems with full failure accounting.
- [ ] Document runtime, cost, failures, score vectors, paired uncertainty, and known reward findings.
- [ ] Review `BENCHMARK_CARD.md` and the comparison report with a clinical-trial statistician.
- [ ] Complete the blinded expert-review subset described in `docs/design_partner_pilot.md`.
- [ ] Publish no leaderboard ordering from conformance, the 20-episode checkpoint, or selected
      successful cases.
