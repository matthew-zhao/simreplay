"""Parallel orchestration for independently retryable clinical simulation shards."""

from __future__ import annotations

import os
import stat
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from simreplay.adapters.simtrial_design import SimtrialDesignAdapter
from simreplay.clinical_design_schema import (
    ClinicalDesignAction,
    ClinicalDesignBundle,
    ClinicalDesignEngineOutput,
)
from simreplay.clinical_sharding import (
    ClinicalDesignAggregateOutput,
    ClinicalShardPlan,
    aggregate_clinical_shard_outputs,
)
from simreplay.schema import EngineExecution, RunStatus


@dataclass(frozen=True)
class ClinicalShardedExecution:
    plan: ClinicalShardPlan
    shard_executions: tuple[tuple[str, EngineExecution], ...]
    aggregate_output: ClinicalDesignAggregateOutput


def run_sharded_clinical_evaluation(
    *,
    adapter: SimtrialDesignAdapter,
    bundle: ClinicalDesignBundle,
    action: ClinicalDesignAction,
    plan: ClinicalShardPlan,
    workspace: Path,
    maximum_workers: int = 2,
) -> ClinicalShardedExecution:
    """Run planned shards in parallel and aggregate only complete, bound outputs.

    Each shard has its own workspace and can also be executed independently through
    ``SimtrialDesignAdapter.evaluate_shard``. This convenience function intentionally
    requires an empty root; durable schedulers may instead retry missing shards and
    call ``aggregate_clinical_shard_outputs`` after collecting all validated outputs.
    """

    if not 1 <= maximum_workers <= 16:
        raise ValueError('maximum_workers must be between 1 and 16')
    plan.validate_against(bundle)
    _prepare_empty_root(workspace)

    executions: dict[str, EngineExecution] = {}

    def execute(shard_index: int) -> tuple[str, EngineExecution]:
        shard = plan.shards[shard_index]
        execution = adapter.evaluate_shard(
            run_id=f'{bundle.manifest.episode_id}-shard-{shard_index:05d}',
            bundle=bundle,
            action=action,
            plan=plan,
            shard=shard,
            workspace=workspace / shard.shard_id,
        )
        return shard.shard_id, execution

    with ThreadPoolExecutor(max_workers=maximum_workers) as executor:
        futures = [executor.submit(execute, index) for index in range(len(plan.shards))]
        for future in as_completed(futures):
            shard_id, execution = future.result()
            executions[shard_id] = execution

    failures = [
        shard.shard_id
        for shard in plan.shards
        if executions[shard.shard_id].run_receipt.status != RunStatus.SUCCESS
        or executions[shard.shard_id].canonical_output_json is None
    ]
    if failures:
        joined = ', '.join(failures)
        raise RuntimeError(f'clinical shard execution failed and is retryable: {joined}')

    outputs = {}
    for shard in plan.shards:
        canonical_output = executions[shard.shard_id].canonical_output_json
        assert canonical_output is not None
        outputs[shard.shard_id] = ClinicalDesignEngineOutput.model_validate_json(canonical_output)
    aggregate = aggregate_clinical_shard_outputs(
        bundle=bundle,
        action=action,
        plan=plan,
        outputs_by_shard_id=outputs,
    )
    ordered_executions = tuple((shard.shard_id, executions[shard.shard_id]) for shard in plan.shards)
    return ClinicalShardedExecution(
        plan=plan,
        shard_executions=ordered_executions,
        aggregate_output=aggregate,
    )


def _prepare_empty_root(workspace: Path) -> None:
    if workspace.is_symlink():
        raise ValueError('clinical sharded workspace cannot be a symlink')
    workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = workspace.lstat()
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError('clinical sharded workspace must be a directory')
    if hasattr(os, 'geteuid') and metadata.st_uid != os.geteuid():
        raise PermissionError('clinical sharded workspace must be owned by the current user')
    os.chmod(workspace, 0o700)
    if any(workspace.iterdir()):
        raise ValueError('clinical sharded workspace must be empty')
