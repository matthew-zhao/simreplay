"""Controller-side execution of one clinical action against a frozen bank."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

from simreplay.adapters.simtrial_design import SimtrialDesignAdapter
from simreplay.canonical import sha256_json
from simreplay.clinical_design import ClinicalDesignEvaluator, validate_clinical_action
from simreplay.clinical_design_schema import (
    ClinicalDesignAction,
    ClinicalDesignBundle,
    ClinicalDesignEngineOutput,
    ClinicalDesignScore,
)
from simreplay.clinical_sharded_run import run_sharded_clinical_evaluation
from simreplay.clinical_sharding import build_clinical_shard_plan
from simreplay.schema import EngineExecution, EngineRunReceipt, RunStatus


class ClinicalEvaluationAdapter(Protocol):
    """Minimum simulator interface required for monolithic clinical evaluation."""

    def evaluate(
        self,
        *,
        run_id: str,
        bundle: ClinicalDesignBundle,
        action: ClinicalDesignAction,
        workspace: Path,
    ) -> EngineExecution: ...


@dataclass(frozen=True)
class ClinicalActionEvaluation:
    """A scored action plus receipt-bound evidence from its simulator execution."""

    action_sha256: str
    score: ClinicalDesignScore
    engine_receipts: tuple[EngineRunReceipt, ...]
    output_sha256: str
    shard_plan_sha256: str | None


def evaluate_clinical_action_against_frozen_bank(
    *,
    run_id: str,
    bundle: ClinicalDesignBundle,
    action: ClinicalDesignAction,
    evaluator_adapter: ClinicalEvaluationAdapter,
    workspace: Path,
    shard_size: int = 128,
    maximum_workers: int = 4,
) -> ClinicalActionEvaluation:
    """Execute and score one valid action against the bundle's complete private bank.

    This is the shared controller boundary for normal ModelBench evaluation and
    action-level reward red teaming. It preserves simulator receipts while
    keeping the private bank and raw outcomes inside the evaluator workspace.
    """

    if shard_size < 1 or not 1 <= maximum_workers <= 16:
        raise ValueError('positive shard size and one to sixteen workers are required')
    validate_clinical_action(bundle, action)
    bank = bundle.private_bank
    if bank is None:
        raise ValueError('ModelBench evaluator lost its private clinical bank')

    shard_plan_sha256: str | None = None
    if len(bank.replications) > shard_size:
        if not hasattr(evaluator_adapter, 'evaluate_shard'):
            raise ValueError('selected evaluator does not support required sharded execution')
        plan = build_clinical_shard_plan(
            bundle,
            maximum_replications_per_shard=shard_size,
        )
        execution = run_sharded_clinical_evaluation(
            adapter=cast(SimtrialDesignAdapter, evaluator_adapter),
            bundle=bundle,
            action=action,
            plan=plan,
            workspace=workspace,
            maximum_workers=maximum_workers,
        )
        output = execution.aggregate_output
        receipts = tuple(item.run_receipt for _shard_id, item in execution.shard_executions)
        shard_plan_sha256 = sha256_json(plan)
    else:
        engine_execution = evaluator_adapter.evaluate(
            run_id=f'{run_id}-simulator',
            bundle=bundle,
            action=action,
            workspace=workspace,
        )
        if engine_execution.run_receipt.status != RunStatus.SUCCESS or engine_execution.canonical_output_json is None:
            raise RuntimeError('clinical simulator execution failed and must be retried')
        output = ClinicalDesignEngineOutput.model_validate_json(engine_execution.canonical_output_json)
        receipts = (engine_execution.run_receipt,)

    score = ClinicalDesignEvaluator(bundle).score(action, output)
    return ClinicalActionEvaluation(
        action_sha256=sha256_json(action),
        score=score,
        engine_receipts=receipts,
        output_sha256=sha256_json(output),
        shard_plan_sha256=shard_plan_sha256,
    )
