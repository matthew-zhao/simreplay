# ModelBench matrix controller

`simreplay modelbench-matrix` schedules transparent local ModelBench runs. It does not change the scientific runner:
every missing system/episode pair is still executed by one shell-free `simreplay modelbench-run` subprocess.

The controller adds four operational properties:

- each attempt receives a new, empty workspace;
- episodes are sequential within one system result store, while different systems may run concurrently;
- validated result stores are the resume checkpoint, so completed episodes are never deliberately rerun;
- a bounded JSONL controller receipt and bounded stdout/stderr logs record every attempt.

These are development runs. Neither this controller nor its receipts make a score official or sealed.

## Frozen system file

The systems file is strict JSON. `modelbench_run_arguments` is an ordered tuple that is passed through exactly, including
model aliases and reasoning effort. The controller owns `--tier`, `--episode`, `--workspace`, `--result-dir`, and
`--image`, so those options are forbidden in a system declaration.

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

Do not put API keys, access tokens, cookies, passwords, or other credential values in this file. Authentication must come
from the operator's external harness login or, with a Docker isolation contract, a `--worker-env` **name** whose value is
supplied to the controller process at runtime. The schema accepts environment-variable names, never their values. The
definition hash and argument hash appear in every controller run so configuration drift is visible. The exact ordered
argument hash also namespaces the result store. Changing an executable, isolation contract path, worker-environment name,
reasoning setting, or any other declared argument starts a distinct resume scope rather than adopting records produced
under the old declaration.
The JSONL receipts also bind a versioned episode-selection hash, including the exact pilot episode IDs.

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

After reviewing the exact commands, estimate provider cost separately from the selected model's
current pricing and the declared run count. The controller does not contain a pricing table. Then
repeat the command with the mutually exclusive `--execute` authorization. For a pilot:

```sh
simreplay modelbench-matrix \
  --systems-file /absolute/path/systems.json \
  --selection pilot \
  --pilot-episodes 20 \
  --controller-dir /absolute/path/modelbench-controller \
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
