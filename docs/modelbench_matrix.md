# ModelBench matrix controller

`simreplay modelbench-matrix` schedules either publicly reconstructible local
runs or controller-private pilot runs. It does not change the scientific
runner: every missing system/episode pair is still executed by one shell-free
`simreplay modelbench-run` subprocess.

The controller adds four operational properties:

- each attempt receives a new, empty workspace;
- episodes are sequential within one system result store, while different systems may run concurrently;
- validated result stores are the resume checkpoint, so completed episodes are never deliberately rerun;
- a bounded JSONL controller receipt and bounded stdout/stderr logs record every attempt.

Neither mode makes a score official or sealed.

## Frozen system file

The systems file is strict JSON. `modelbench_run_arguments` is an ordered tuple that is passed through exactly, including
model aliases and reasoning effort. The controller owns `--tier`, `--episode`, `--workspace`, `--result-dir`,
`--image`, all `--expected-*` bindings, and the suite-root option, so those options are forbidden in a system
declaration.

```json
{
  "schema_version": "simreplay.modelbench-matrix-definition.v0.1",
  "matrix_id": "modelbench-v1-pilot",
  "systems": [
    {
      "system_id": "codex-example-model-high",
      "modelbench_run_arguments": [
        "--harness", "codex",
        "--model", "example-model-immutable-id",
        "--system-id", "codex-example-model-high",
        "--reasoning-effort", "high",
        "--maximum-turns", "32",
        "--timeout-seconds", "900"
      ]
    }
  ]
}
```

The compact example above is suitable only for transparent rehearsal. In a
controller-private matrix, each system's argument list must also contain
`--harness-version` and an absolute `--isolation-contract` path (plus only the
credential environment-variable names declared by that contract).

Do not put API keys, access tokens, cookies, passwords, or other credential values in this file. Authentication must come
from the operator's external harness login or, with a Docker isolation contract, a `--worker-env` **name** whose value is
supplied to the controller process at runtime. The schema accepts environment-variable names, never their values. The
definition hash and argument hash appear in every controller run so configuration drift is visible. The exact ordered
argument hash also namespaces the result store. Changing an executable, isolation contract path, worker-environment name,
reasoning setting, or any other declared argument starts a distinct resume scope rather than adopting records produced
under the old declaration.
The JSONL receipts also bind a versioned episode-selection hash, including the exact pilot episode IDs.

## Bank modes

With no suite-root option, the matrix is `transparent`: its exact simulator
banks can be reconstructed from the public repository and episode IDs. Use
that mode only for disposable integration and public research-preview
rehearsal.

Supplying `--suite-secret-root-file` selects `controller-private`. The root
must be a non-symlink, current-user-owned file with mode `0600` containing
exactly 32 raw bytes. Every episode receives domain-separated private bank and
seed material. The suite manifest commits to the derived worlds; neither the
root bytes nor a digest of them is persisted. The same root and frozen inputs
reproduce the same suite and resume scope. Changing the root changes the suite
manifest and cannot mix with the earlier result store.

Controller-private mode fails closed unless:

- every system declares an absolute `--isolation-contract` and a frozen
  `--harness-version`;
- the system declaration contains no host `--executable` or
  `--docker-executable`;
- the operator supplies `--controller-docker-executable`, which the controller
  resolves, hashes, and passes to children by exact path;
- the root is outside the controller, result, workspace, and public-package
  trees; and
- every child reproduces the controller-frozen suite, isolation-contract, and
  Docker-executable SHA-256 before model execution.

The participant harness is not invoked on the host for `--version` in this
mode. Its declared version, container entrypoint, immutable worker image, and
isolation contract are bound instead. The model worker receives only the
generated public package and a dedicated output mount; it receives neither the
secret-root path nor its bytes. The trusted controller child does receive the
absolute root path as one argv element, without a shell.

Generate and protect a different root for each frozen scored suite:

```sh
umask 077
openssl rand -out /absolute/controller-secrets/modelbench-development-root.bin 32
chmod 600 /absolute/controller-secrets/modelbench-development-root.bin
```

Keep that directory outside every matrix controller. The search and untouched
confirmation roots used by reward red-teaming must also be distinct from this
source-suite root and from one another.

## Selections

- `conformance`: all 5 conformance episodes.
- `pilot`: a configurable subset of the 200-episode development suite. Selection round-robins over scientific clusters
  before taking another episode from the same cluster; the default is 20 episodes.
- `full`: all 200 development episodes.

Run the read-only plan first. It inspects existing result stores but creates no files and starts no models:

```sh
simreplay modelbench-matrix \
  --systems-file /absolute/path/systems.json \
  --selection conformance \
  --controller-dir /absolute/path/modelbench-controller \
  --max-parallel-systems 2 \
  --dry-run
```

That command is explicitly transparent. A scored design-partner plan must use
the private form:

```sh
simreplay modelbench-matrix \
  --systems-file /absolute/private/path/systems.json \
  --selection conformance \
  --controller-dir /absolute/private/path/conformance-controller \
  --suite-secret-root-file /absolute/controller-secrets/conformance-root.bin \
  --controller-docker-executable /absolute/trusted/path/docker \
  --max-parallel-systems 2 \
  --dry-run
```

After reviewing the exact commands, estimate provider cost separately from the selected model's
current pricing and the declared run count. The controller does not contain a pricing table. Then
repeat the command with the mutually exclusive `--execute` authorization. For a pilot:

```sh
simreplay modelbench-matrix \
  --systems-file /absolute/path/systems.json \
  --selection pilot \
  --pilot-episodes 20 \
  --controller-dir /absolute/path/modelbench-controller \
  --suite-secret-root-file /absolute/controller-secrets/development-root.bin \
  --controller-docker-executable /absolute/trusted/path/docker \
  --max-parallel-systems 2 \
  --execute
```

The controller directory contains:

```text
results/<suite-id>.<suite-sha256>/<system-id>.<system-arguments-sha256>/
                                                                append-only ModelBench result store
runs/<controller-run-id>/events.jsonl
runs/<controller-run-id>/logs/<system-id>/
runs/<controller-run-id>/workspaces/<system-id>/
```

A nonzero `modelbench-run` subprocess is a controller failure, not a synthetic benchmark score. The controller stops that
system, allows other systems to finish, and exits incomplete. Fix the configuration and repeat the same command; the next
plan revalidates each frozen result store and schedules only selected episode IDs without records. By contrast, a model
timeout, malformed answer, or harness failure that `modelbench-run` successfully records is a real penalized episode and
is not retried.

The result-store path includes the complete ordered system-argument hash. Changing any frozen
argument—including executable, isolation contract, worker environment names, evaluator shard size,
or worker count—selects a new store instead of silently resuming records from an older
configuration.

The local controller still trusts its own Python process, Docker CLI and
daemon, host administrator, and any process able to act as the controller
user. The current Docker boundary also exposes provider credentials to the
isolated worker. Controller-private therefore means “not publicly
reconstructible by the model worker,” not official leaderboard secrecy or a
malicious-host guarantee.
