# ModelBench worker isolation

ModelBench has two local execution paths. The default path remains an unrestricted host subprocess
for quick development. Supplying `--isolation-contract` selects the Docker-enforced path and binds
that exact contract into the frozen system specification.

## Enforced boundary

For each run, the isolated executor creates a fresh Linux worker container with:

- an immutable worker image ID, read-only root filesystem, non-root numeric UID/GID, all Linux
  capabilities dropped, `no-new-privileges`, Docker's built-in seccomp profile, and PID, CPU,
  memory, file-descriptor, and core-dump limits;
- the public episode package as a recursively read-only private-propagation bind mount;
- one separate, initially empty output bind mount and no other host mounts;
- clean in-memory `/tmp` and `HOME` filesystems;
- one Docker `--internal` bridge in `gateway_mode_ipv4=isolated`, with no host bridge address or
  worker default route and IPv6 explicitly disabled; and
- external DNS disabled inside the worker.

The only network peer is a separately pinned, dual-homed CONNECT broker. The broker permits only
predeclared exact lowercase DNS names on port 443, resolves them once, rejects any non-global or
mixed DNS response, and requires the first TLS ClientHello SNI to equal the CONNECT host. It rejects
wildcards, suffix rules, IP literals, alternate ports, plain HTTP, and CONNECT/SNI mismatches.

Before starting the worker, the controller inspects the Docker server, images, network, broker, and
worker and fails closed if their effective configuration differs from the contract. It bounds
stdout/stderr and the submission, force-removes all per-run containers and networks, and emits a
controller-held `DockerIsolationExecutionReceipt` only after clean teardown.

## Build and freeze the broker

Build the repository broker, then record its immutable local image ID:

```bash
docker build \
  --tag simreplay-modelbench-egress:v0.1 \
  --file engines/modelbench-egress/Dockerfile \
  .

docker image inspect simreplay-modelbench-egress:v0.1 --format '{{.Id}}'
docker image inspect YOUR_WORKER_IMAGE --format '{{.Id}}'
```

The worker image must already contain the selected harness and all runtime dependencies. The
contract's `container_executable` is forced as the container entrypoint; the host executable path
from the harness plan is never executed in the container. Both image fields accept only immutable
`sha256:...` IDs, and execution uses `--pull=never`.

A minimal contract is:

```json
{
  "schema_version": "simreplay.modelbench-isolation.v0.1",
  "worker_image": "sha256:REPLACE_WITH_64_HEX_DIGEST",
  "broker_image": "sha256:REPLACE_WITH_64_HEX_DIGEST",
  "container_executable": "/usr/local/bin/codex",
  "allowed_connect_hosts": ["REPLACE_WITH_EXACT_PROVIDER_HOST"],
  "worker_environment_names": ["OPENAI_API_KEY"]
}
```

Run one episode with explicitly named credential variables. Values are inherited by the trusted
Docker client without being placed on its command line. The names supplied with `--worker-env`
must exactly equal the sorted `worker_environment_names` frozen in the contract:

```bash
simreplay modelbench-run \
  --tier conformance \
  --episode mb-conf-cove-proportional \
  --harness codex \
  --model "$MODEL_ID" \
  --system-id isolated-codex-example \
  --workspace "$PWD/.modelbench-runs/isolated-codex-example" \
  --isolation-contract "$PWD/isolation-contract.json" \
  --worker-env OPENAI_API_KEY
```

The emitted system specification records `network_policy=allowlisted`, binds the isolation-contract
hash as its environment artifact, and includes the execution receipt in both CLI output and the
typed evaluation record written to a result store. The run receipt hashes that boundary receipt;
validation rejects a missing, substituted, wrong-run, or wrong-contract receipt. Without an
isolation contract the system continues to record `network_policy=unrestricted`.

## What this does not yet prove

This is a strong transparent-development boundary, not an official sealed-run attestation. Provider
credentials are still visible to the untrusted harness process, so the contract deliberately fixes
`credential_boundary=worker_visible_credentials` and `official_score_eligible=false`. An official
runner needs a credential-terminating provider gateway, evaluator authentication of the isolation
receipt, and an evaluator-controlled Docker daemon or stronger VM/microVM boundary. Anyone who can
access the Docker socket or daemon is inside the trust boundary. The controller itself must run
under a non-root UID and GID; the contract rejects a root controller rather than launching a root
worker for bind-mount convenience.

Exact allowlists are harness/provider-specific. They must be measured and frozen before the run;
adding broad domains to make a harness work defeats the intended policy. The CONNECT broker is also
a security-critical parser: it is read-only, non-root, capability-free, and secret-free, but a
production release should independently audit and attest its image.

Because the broker deliberately does not terminate provider TLS, it can bind destination DNS/IP,
CONNECT authority, and visible TLS SNI but cannot inspect the encrypted HTTP request or rule out a
provider/CDN that intentionally routes a different HTTP authority behind matching SNI. Official
execution therefore needs a credential-terminating layer-7 provider gateway with an API-method
policy, not just this CONNECT boundary.
