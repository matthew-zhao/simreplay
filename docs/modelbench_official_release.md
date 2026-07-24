# ModelBench independent witnesses and official releases

SimReplay has two related controls that solve different problems:

- **Independent snapshot witnesses** make a source capture hard to rewrite after the fact. A
  witness operated under a different administrative account re-fetches the source, binds the
  bytes and timestamp to a one-use request, and signs the checkpoint. The release bridge accepts
  a prospective anchor only after a quorum from at least two distinct operators agrees.
- **Official-score eligibility** is the final, stricter release gate. It checks that the
  leaderboard and reserve are sealed and disjoint, the anchor evidence is prospective, all
  required artifacts are committed, an authorized release attestor signed the exact release, the
  verifier and trust roots were pinned outside the release bundle, and nothing collides with an
  earlier official release.

Witnesses answer “was this source captured independently before the cutoff?” Eligibility answers
“is this entire sealed evaluator release authorized to produce an official score?” Passing either
check alone is insufficient.

See [snapshot witnesses](snapshot_witnesses.md) for deployment and capture-bridge operation.

## Audit command

`modelbench-official-audit` produces a machine-readable, fail-closed eligibility report. It exits
with status `0` only when no blocker remains and status `3` when the release is ineligible.

```bash
simreplay modelbench-official-audit \
  --leaderboard-manifest /release/leaderboard.json \
  --reserve-manifest /release/reserve.json \
  --release-evidence /release/evidence.json \
  --prior-release-history /trusted/history.json \
  --expected-prior-release-history-sha256 "$EXPECTED_HISTORY_SHA256" \
  --attestation /release/attestation.json \
  --trust-policy /trusted/release-trust-policy.json \
  --expected-trust-policy-sha256 "$EXPECTED_TRUST_POLICY_SHA256" \
  --expected-eligibility-policy-sha256 "$EXPECTED_ELIGIBILITY_POLICY_SHA256" \
  --public-key release-attestor-1=/trusted/release-attestor-1.pem \
  --openssl /trusted/bin/openssl \
  --expected-openssl-sha256 "$EXPECTED_OPENSSL_SHA256" \
  --evaluated-at 2030-01-01T12:00:00Z
```

The command rejects symlinked inputs, non-regular files, oversized inputs, malformed schemas,
unrecognized signers, invalid signatures, unpinned roots, and release/history collisions. The
printed commitments make it possible to archive exactly what was audited. It also prints the local
eligibility-policy digest so a release administrator can review the corresponding source and
digest-pinned evaluator image, publish that value through the independent configuration channel,
and only then use it as the expected pin.

The expected history, trust-policy, eligibility-policy, and OpenSSL hashes are **out-of-band
pins**. Production must
obtain them from an immutable channel controlled separately from the release bundle—for example,
a protected evaluator configuration or transparency log. Copying hashes from the same release
directory into the command line proves nothing: an attacker who replaced the release could replace
those hashes too.

## Genesis and append-only release history

The first official release uses an explicit empty genesis registry:

```json
{
  "schema_version": "simreplay.modelbench-official-release-history.v0.1",
  "registry_id": "simreplay-official-releases",
  "sequence": 0,
  "previous_history_sha256": null,
  "releases": []
}
```

Its canonical SHA-256 is published and pinned out of band before release review. After each
accepted release, the operator appends a public collision record and publishes the new history
root. That record inventories release and receipt IDs, suite commitments, episode IDs, generator
family fingerprints, clinical manifests, private-bank and private-evaluation commitments, and
HMAC key identifiers. The next release is audited against the newly pinned cumulative history.

Never create a fresh genesis registry after official scoring has started. Resetting or truncating
history would let an operator replay an old episode family, private bank, suite secret, or signed
receipt while presenting it as new.

Signed witness nonces prevent substitution within one request, but cross-release replay also
requires durable operational state. Witness brokers and the release controller must persist a
consumption ledger across processes, restarts, and releases. At minimum it records
`(witness_id, request_id, nonce, checkpoint_sha256)` and rejects any reuse. The pinned release
history is the release-level backstop; it does not replace that broker/controller ledger.

## Trust boundaries

The official path assumes the following separation:

- Participant workers and their model/harness outputs are untrusted. They cannot read private
  banks, evaluator secrets, provider credentials, or withheld episode results.
- Witness brokers are controlled by independent operators with distinct accounts and signing
  keys. Deploying two copies under one administrator is redundancy, not independent witnessing.
- The capture/release controller may request and assemble evidence, but it cannot satisfy its own
  witness quorum and cannot choose the production trust roots at audit time.
- The authorized release attestor is a trusted human-and-service boundary. It reviews the
  underlying artifacts, signs their exact commitments, and is accepted only under the separately
  pinned trust policy.
- The official evaluator/scorer is a separate authenticated service. Its provider gateway owns
  external model credentials and its sealed runtime owns the private suite material.
- The audit verifier trusts only the out-of-band release-history root, trust-policy root, attestor
  public key, eligibility-policy root, and exact OpenSSL executable digest supplied by production
  configuration. It must itself run from a read-only, digest-pinned evaluator image; hashing an
  OpenSSL binary does not pin the surrounding Python verifier.

Several artifact fields in release evidence are currently **opaque digest assertions**, not typed
or independently recomputed attestations. This includes items such as engine/runtime attestations,
provider-gateway deployment evidence, leak scans, statistical and replication policies, rank and
power reports, reserve-disjointness review, and output-withholding enforcement. The audit binds
those digests to the release and checks the manifest fields it can verify, but an authorized
release attestor must inspect the underlying artifacts out of band before signing. Typed verifier
support for these artifacts remains future work.

## Current status and blockers

The repository now contains release-readiness machinery, not an official leaderboard deployment.
As of this implementation:

- There are **zero prospectively captured Tier-A anchors** admitted under the witness policy. The
  50 current historical anchors—8 manually normalized and 42 provisional registry-scale
  surrogates—are useful development fixtures but cannot be retroactively made pre-cutoff captures.
- No sealed 1,000-episode leaderboard or disjoint 250-episode reserve has been generated and
  accepted.
- No production official evaluator/scorer, authenticated submission path, credential-holding
  provider gateway, or withholding service is operating.
- Independent witness service deployment still requires at least two genuinely separate
  operators, accounts, durable ledgers, keys, and externally published trust roots. Repository
  templates alone do not create that independence.

Consequently, raw local manifests, self-issued receipts, Pydantic objects, local Docker runs, or a
locally chosen set of “out-of-band” hashes never mint an official score. Even an eligibility report
with no blockers means only that the signed release satisfies the configured release gates. An
official score exists only when the authorized production evaluator runs that accepted sealed
release and emits its authenticated scoring record.
