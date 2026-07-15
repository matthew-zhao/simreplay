# External snapshot witnesses

SimReplay's snapshot-witness protocol lets independent operators confirm that a release checkpoint
matched public HTTPS resources at a specific prospective time. It produces signed evidence for a
release builder; it does not turn a retrospective source into pre-cutoff evidence.

## What is committed and signed

The release controller first creates a `SnapshotCheckpoint` containing the exact source-byte hash
and length, requested and final URLs, the full redirect chain, HTTP status, capture window, and a
hash of all normalized response headers. A source may additionally name stable headers such as
`etag` or `content-type` whose exact values every witness must reproduce. Full response-header
hashes are retained and signed for audit, but are not required to match across fetches because
volatile headers such as `date`, `age`, and request IDs routinely differ.

The controller wraps that checkpoint in a random-nonce, short-deadline `SnapshotWitnessRequest`.
Each witness broker then:

1. independently performs every HTTPS GET itself; the issuance API has no caller-supplied digest or
   observation parameter;
2. requires an exact host allowlist equal to the checkpoint's redirect-chain hosts;
3. disables proxies, rejects credentials, fragments, non-443 ports, IP-literal destinations, and
   DNS answers that are not globally routable;
4. connects to a validated resolved IP while retaining the original hostname for TLS SNI,
   certificate validation, and the HTTP `Host` header, avoiding a DNS-precheck/re-resolution gap;
5. follows only the exact committed redirect chain and verifies content hash/length, final status,
   final URL, and stable required headers; and
6. signs a domain-separated canonical statement with Ed25519 only after every check passes.

The statement also binds the request hash, checkpoint hash, nonce, witness and operator IDs,
witness time, independently observed full-header hashes, and a predeclared fetcher artifact hash.
`public_key_sha256` is SHA-256 over canonical DER SubjectPublicKeyInfo, not PEM text.

The release controller verifies every supplied receipt, then requires a precommitted minimum number
of distinct witness IDs, public keys, and administrative operators. The default policy requires two
valid witnesses from two operators. Duplicate identities, untrusted keys, non-precommitted fetcher
artifacts, bad signatures, expired or replayed nonces, post-cutoff observations, partial source
coverage, and even one invalid supplied receipt fail closed. A successful
`SnapshotWitnessVerification` binds the checkpoint, request, policy, and receipt hashes and is the
artifact a release builder should include in its release attestation.

For ModelBench anchor intake, use `verify_and_build_source_witness_binding` with the original
request, signed receipts, policy, and public keys. It re-runs this quorum verification and only then
derives a binding after matching the frozen candidate's exact URL and byte hash in the checkpoint.

## Standalone workflow

The controller and witness hosts use `scripts/snapshot_witness.py`. Output paths are created
exclusively; existing files are never overwritten.

First, retain the captured bytes and create a checkpoint JSON through the capture-to-release bridge.
The checkpoint's `planning_cutoff_at` must be in the future for a prospective Tier A timing claim.
Then issue a short-lived request:

```bash
.venv/bin/python scripts/snapshot_witness.py issue-request \
  --checkpoint checkpoint.json \
  --request-id release-2026-001-witness-request \
  --valid-for-seconds 600 \
  --output witness-request.json
```

Before distributing requests, each independent operator should generate and secure a distinct
Ed25519 key. OpenSSL 3 is required; macOS `/usr/bin/openssl` is LibreSSL and does not support this
operation, so point SimReplay at a maintained OpenSSL 3 installation when needed:

```bash
export SIMREPLAY_OPENSSL=/opt/homebrew/bin/openssl
$SIMREPLAY_OPENSSL genpkey -algorithm ED25519 -out witness-private.pem
$SIMREPLAY_OPENSSL pkey -in witness-private.pem -pubout -out witness-public.pem
.venv/bin/python scripts/snapshot_witness.py key-id --public-key witness-public.pem
```

On each external witness host, run an independently deployed, digest-pinned broker. The allowlist
must exactly equal all hostnames in the checkpoint's committed redirect chains:

```bash
.venv/bin/python scripts/snapshot_witness.py witness \
  --request witness-request.json \
  --witness-id witness-east \
  --operator-id independent-operator-east \
  --private-key witness-private.pem \
  --public-key witness-public.pem \
  --fetcher-artifact-sha256 "$PINNED_FETCHER_ARTIFACT_SHA256" \
  --allow-host clinicaltrials.gov \
  --output witness-east-receipt.json
```

The controller must precommit `SnapshotWitnessQuorumPolicy` before accepting receipts. That policy
lists each witness ID, different operator ID, DER public-key hash, and accepted fetcher artifact
digest. Verify the returned quorum with the precommitted policy and public keys:

```bash
.venv/bin/python scripts/snapshot_witness.py verify \
  --request witness-request.json \
  --policy witness-policy.json \
  --receipt witness-east-receipt.json \
  --receipt witness-west-receipt.json \
  --public-key witness-east=witness-east-public.pem \
  --public-key witness-west=witness-west-public.pem \
  --output witness-quorum-verification.json
```

## Independence and limitations

Running two broker processes on the release controller is a conformance test, not external
independence. Release witnesses need separate administrators, signing keys, hosts/accounts, and
failure domains. Their private keys must never be mounted into the participant worker or release
controller. The broker should itself run in an attested immutable image with OS-enforced outbound
access limited to the committed source hosts; the signed fetcher digest is a claim that deployment
attestation must substantiate, not something this Python process can prove about itself.

The witness timestamp is an assertion by each signed operator. A two-operator quorum makes unilateral
backdating harder but is not an RFC 3161 timestamp or public transparency-log inclusion proof. A
high-assurance release can attach those as an additional time-notarization layer.

Most importantly, a receipt issued now proves only that the named bytes were independently visible
now. It cannot establish that a mutable ClinicalTrials.gov, IEDB, ImmPort, or publication page had
the same bytes before an already-past planning cutoff. Existing historical anchors therefore remain
retrospective development material unless backed by independently timestamped archival bytes from
the relevant historical period. Prospective live captures can satisfy this protocol before their
future cutoff.
