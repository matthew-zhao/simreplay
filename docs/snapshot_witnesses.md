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

## Deployed witness service

The deployment-ready broker is `python -m simreplay.snapshot_witness_service serve`; see
`deploy/snapshot-witness/` for its non-root, read-only Dockerfile and Compose example. Non-secret
configuration comes from `SIMREPLAY_WITNESS_*` environment variables. The bearer token and Ed25519
private key are read only from mounted files, and the service never returns or logs the token,
private-key bytes, or private-key path.

`GET /healthz` is an unauthenticated minimal health check. `GET /v1/identity` is authenticated and
returns only public commitments. `POST /v1/witness` is authenticated and accepts a raw
`SnapshotWitnessRequest`—not an envelope and not caller-authored observations or digests. The
service derives the exact source-host set from the request, requires that set to be a subset of the
operator's `SIMREPLAY_WITNESS_PERMITTED_HOSTS` ceiling, and passes that exact set into the existing
independent refetch function. Witness/operator identity, key, byte limits, and the immutable fetcher
artifact SHA-256 all come from operator configuration.

Every POST requires one bounded `Content-Length` JSON body; transfer encoding is rejected. Active
request threads have a configured hard bound. Before network access, a persistent SQLite volume
atomically reserves the request hash, request ID, and nonce. Completed, failed, duplicate, and
post-restart submissions cannot be signed again. The reservation is deliberately fail-closed: if a
client loses a response, the controller must create a fresh short-lived request and nonce.

Source count, per-source bytes, aggregate committed bytes, per-I/O timeout, and absolute total
fetch duration are also bounded. A production gateway must add absolute request-header/body
deadlines and rate limits. DNS resolution and the application server still depend on host-level
resource controls, so run each broker in a resource-limited workload rather than directly on an
unbounded public socket.

The included service speaks HTTP because TLS key management belongs to the independent operator.
The Compose example binds it to loopback; use an authenticated TLS gateway or private tunnel for
remote access, plus a cloud firewall/network policy that independently restricts egress to the
operator's permitted source hosts. A Cilium FQDN-egress example is included for Kubernetes; it is
effective only when an operator applies it to the correctly labeled workload and records that fact
in a signed deployment attestation.

## Standalone workflow

The controller and witness hosts use `scripts/snapshot_witness.py`. Output paths are created
exclusively; existing files are never overwritten.

First, retain the captured bytes and create a checkpoint JSON through the capture-to-release bridge.
The checkpoint's `planning_cutoff_at` must be in the future for a prospective Tier A timing claim.
The capture manifest records each retained file, URL/redirect chain, capture timestamp, status, and
normalized headers; the bridge re-hashes the actual files without following symlinks:

```bash
.venv/bin/python scripts/snapshot_witness.py build-checkpoint \
  --capture-manifest capture-manifest.json \
  --snapshot-root /sealed/capture/release-2026-001 \
  --output checkpoint.json
```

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

For a one-shot/manual conformance run on each external witness host, use the CLI below. Its
allowlist must exactly equal all hostnames in the checkpoint's committed redirect chains:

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
controller. The deployment template makes an independently operated broker practical, but this
repository does not deploy or administer any witness. Each operator must run a digest-pinned image
with OS-enforced outbound access limited to its permitted source hosts. The signed fetcher digest is
a claim that an operator's deployment attestation must substantiate, not something this Python
process can prove about itself. A release still requires a verified quorum from at least two truly
independent operators.

The witness timestamp is an assertion by each signed operator. A two-operator quorum makes unilateral
backdating harder but is not an RFC 3161 timestamp or public transparency-log inclusion proof. A
high-assurance release can attach those as an additional time-notarization layer.

Most importantly, a receipt issued now proves only that the named bytes were independently visible
now. It cannot establish that a mutable ClinicalTrials.gov, IEDB, ImmPort, or publication page had
the same bytes before an already-past planning cutoff. Existing historical anchors therefore remain
retrospective development material unless backed by independently timestamped archival bytes from
the relevant historical period. Prospective live captures can satisfy this protocol before their
future cutoff.
