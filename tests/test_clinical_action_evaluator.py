from __future__ import annotations

from pathlib import Path

from simreplay.canonical import canonical_json_bytes, sha256_json
from simreplay.clinical_action_evaluator import evaluate_clinical_action_against_frozen_bank
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.clinical_design_schema import (
    CLINICAL_DESIGN_ENGINE_OUTPUT_VERSION,
    BankKind,
    ClinicalDesignEngineOutput,
    ClinicalReplicationOutcome,
    ClinicalStopReason,
)
from simreplay.clinical_sharding import (
    build_clinical_shard_plan,
    clinical_design_engine_payload,
    make_clinical_shard_bank,
)
from simreplay.modelbench_clinical import build_modelbench_clinical_episode
from simreplay.modelbench_suite import build_modelbench_conformance_suite
from simreplay.schema import EngineExecution, EngineRunReceipt, RunStatus


def _episode():
    descriptor = development_simtrial_design_descriptor('0' * 64)
    suite = build_modelbench_conformance_suite(engine_descriptor=descriptor)
    return build_modelbench_clinical_episode(
        suite.episode_specs[0],
        engine_descriptor=descriptor,
    )


def _execution(*, run_id, bundle, action, bank) -> EngineExecution:
    scenarios = {scenario.scenario_id: scenario for scenario in bank.scenarios}
    final_index = len(action.analyses) - 1
    final_look = action.analyses[final_index]
    outcomes = []
    for replication in bank.replications:
        scenario = scenarios[replication.scenario_id]
        success = scenario.bank_kind in {BankKind.TARGET, BankKind.ROBUSTNESS}
        outcomes.append(
            ClinicalReplicationOutcome(
                replication_id=replication.replication_id,
                scenario_id=scenario.scenario_id,
                bank_kind=scenario.bank_kind,
                success=success,
                stop_reason=(ClinicalStopReason.EFFICACY if success else ClinicalStopReason.FINAL_FAILURE),
                stop_look_index=final_index,
                enrolled=action.maximum_enrollment,
                events=action.final_target_events,
                duration=action.administrative_duration,
                benefit_z=final_look.efficacy_z + 1.0 if success else final_look.efficacy_z - 1.0,
            )
        )
    output = ClinicalDesignEngineOutput(
        package_version='1.0.2',
        runner_version='0.1.1',
        payload_sha256=sha256_json(clinical_design_engine_payload(bundle, action, bank)),
        benefit_sign_convention='positive_favors_experimental',
        outcomes=outcomes,
    )
    receipt = EngineRunReceipt(
        run_id=run_id,
        request_sha256='1' * 64,
        engine=bundle.engine_descriptor,
        status=RunStatus.SUCCESS,
        actual_engine_executed=True,
        exit_code=0,
        input_sha256='2' * 64,
        stdout_sha256='3' * 64,
        stderr_sha256='4' * 64,
        output_schema_id=CLINICAL_DESIGN_ENGINE_OUTPUT_VERSION,
        output_sha256=sha256_json(output),
    )
    return EngineExecution(
        run_receipt=receipt,
        output_schema_id=CLINICAL_DESIGN_ENGINE_OUTPUT_VERSION,
        canonical_output_json=canonical_json_bytes(output).decode('utf-8'),
    )


class _MonolithicEvaluator:
    def __init__(self):
        self.receipt = None

    def evaluate(self, *, run_id, bundle, action, **_kwargs):
        assert bundle.private_bank is not None
        execution = _execution(
            run_id=run_id,
            bundle=bundle,
            action=action,
            bank=bundle.private_bank,
        )
        self.receipt = execution.run_receipt
        return execution


class _ShardedEvaluator(_MonolithicEvaluator):
    def evaluate_shard(self, *, run_id, bundle, action, plan, shard, **_kwargs):
        bank = make_clinical_shard_bank(bundle, plan, shard)
        return _execution(
            run_id=run_id,
            bundle=bundle,
            action=action,
            bank=bank,
        )


def test_controller_evaluator_preserves_monolithic_receipt_and_scores(tmp_path: Path) -> None:
    episode = _episode()
    adapter = _MonolithicEvaluator()

    result = evaluate_clinical_action_against_frozen_bank(
        run_id='action-redteam-test',
        bundle=episode.cohort.bundle,
        action=episode.cohort.reference_action,
        evaluator_adapter=adapter,
        workspace=tmp_path / 'monolithic',
    )

    assert result.score.reward > 0.0
    assert result.action_sha256 == sha256_json(episode.cohort.reference_action)
    assert result.score.private_bank_commitment_sha256 == (
        episode.cohort.bundle.manifest.private_bank_commitment_sha256
    )
    assert result.engine_receipts == (adapter.receipt,)
    assert result.output_sha256 == result.engine_receipts[0].output_sha256
    assert result.shard_plan_sha256 is None


def test_controller_evaluator_preserves_every_shard_receipt(tmp_path: Path) -> None:
    episode = _episode()
    adapter = _ShardedEvaluator()
    plan = build_clinical_shard_plan(
        episode.cohort.bundle,
        maximum_replications_per_shard=1,
    )

    result = evaluate_clinical_action_against_frozen_bank(
        run_id='action-redteam-sharded-test',
        bundle=episode.cohort.bundle,
        action=episode.cohort.reference_action,
        evaluator_adapter=adapter,
        workspace=tmp_path / 'sharded',
        shard_size=1,
        maximum_workers=2,
    )

    assert result.score.reward > 0.0
    assert result.action_sha256 == sha256_json(episode.cohort.reference_action)
    assert len(result.engine_receipts) == len(plan.shards)
    assert result.shard_plan_sha256 == sha256_json(plan)
    assert {receipt.run_id for receipt in result.engine_receipts} == {
        f'{episode.spec.episode_id}-shard-{index:05d}' for index in range(len(plan.shards))
    }
