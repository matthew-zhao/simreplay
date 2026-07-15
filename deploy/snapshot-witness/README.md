# Independent snapshot-witness deployment

This directory is an operator-ready deployment template, not a hosted witness. A SimReplay release
needs at least two organizations to deploy it independently in different accounts or failure
domains, with different administrators and Ed25519 signing keys. Two instances run by the benchmark
owner do not constitute independent evidence.

## What the service does

The service exposes three endpoints:

- `GET /healthz` is an unauthenticated health check with no identity or secret data.
- `GET /v1/identity` requires bearer authentication and returns the public witness/operator IDs,
  public-key hash, permitted hosts, and immutable fetcher artifact hash.
- `POST /v1/witness` requires bearer authentication and its JSON body must be exactly one
  `SnapshotWitnessRequest`. The caller cannot submit observations, content digests, witness
  identities, or a fetcher digest.

For each accepted POST, the process derives the exact HTTPS hostname allowlist from the checkpoint's
committed redirect chains, rejects it unless it is a subset of the operator-configured permitted
hosts, independently re-fetches every source, and signs only an exact match. It permanently reserves
the request hash, request ID, and nonce in a SQLite volume before fetching, so retries and replays fail
closed even after a restart.

The broker also caps JSON bytes, source count, per-source bytes, aggregate committed bytes,
concurrency, per-I/O inactivity, and total fetch duration. Put a production reverse proxy in front
with its own absolute header/body deadlines and per-client rate limits; Python's built-in HTTP
server is intentionally a small authenticated application surface, not an Internet-facing edge.

Treat the replay volume as append-only security state: back it up, monitor it, and never restore an
older snapshot over a running witness. Rolling that database back would also roll back its memory of
used nonces.

## One operator's deployment

Generate a distinct key and token on the operator's own system. Do not send the private key to the
benchmark owner:

```bash
openssl genpkey -algorithm ED25519 -out witness-private.pem
openssl pkey -in witness-private.pem -pubout -out witness-public.pem
openssl rand -hex 32 > witness-bearer-token
chmod 0600 witness-private.pem witness-bearer-token
```

Build, scan, publish, and sign the image through the operator's normal supply-chain process. Pin the
base image by digest with `--build-arg PYTHON_IMAGE=python@sha256:...`. Deploy only a registry digest,
for example `registry.example/simreplay-witness@sha256:...`; do not deploy `latest` or another mutable
tag. Set `SIMREPLAY_WITNESS_FETCHER_ARTIFACT_SHA256` to the 64-character digest precommitted by the
release policy for this exact deployed artifact.

The Dockerfile intentionally has no default base image, so an operator must supply a digest:

```bash
docker build --build-arg PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:<base-image-digest> \
  -f deploy/snapshot-witness/Dockerfile -t registry.example/simreplay-witness:build .
```

Copy `env.example` outside the repository, replace every placeholder, and start the read-only,
non-root container:

```bash
docker compose --env-file /secure/operator-east/witness.env \
  -f deploy/snapshot-witness/compose.yaml up -d
```

The container has a read-only root filesystem, drops all Linux capabilities, enables
`no-new-privileges`, uses a size-limited `tmpfs`, and persists only the replay database. The Compose
example binds plain HTTP to loopback. Put an authenticated TLS reverse proxy, private tunnel, or
service mesh in front of it before a remote controller connects; bearer authentication does not
encrypt traffic.

The application blocks destinations outside the request-derived and operator-configured hostname
sets and rejects non-global DNS answers. The operator should additionally enforce the same egress
ceiling in its cloud firewall or workload network policy. Docker Compose alone cannot express a
portable DNS-name egress firewall.

For Kubernetes operators using Cilium, `cilium-egress-policy.yaml` is a deny-by-default,
kernel-enforced example. Edit its `toFQDNs` inventory to exactly match the precommitted operator
host ceiling, apply it to pods labeled `app.kubernetes.io/name=simreplay-snapshot-witness`, and
capture the applied policy, cluster identity, Cilium version, and workload/image digest in the
deployment attestation. Other platforms need an equivalent host/cloud egress control. This file is
a deployable policy template, not evidence that any external operator applied it.

Check identity and submit a short-lived request through the operator's TLS endpoint:

```bash
TOKEN="$(tr -d '\r\n' < /secure/operator-east/witness-bearer-token)"
curl --fail-with-body -H "Authorization: Bearer $TOKEN" \
  https://witness-east.example/v1/identity
curl --fail-with-body -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  --data-binary @witness-request.json \
  https://witness-east.example/v1/witness > witness-east-receipt.json
```

Do not put the bearer token directly in a shell command on a shared host, because process inspection
or shell history may expose it. The commands above are illustrative; production automation should
load it from a secret manager into an isolated process.

The repository cannot claim that this service is independently deployed. The release controller
must verify receipts from at least two precommitted, genuinely independent operators and retain the
deployment/image attestations that substantiate each signed fetcher digest.
