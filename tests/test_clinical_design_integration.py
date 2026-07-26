from __future__ import annotations

import os

import pytest

from simreplay.adapters.simtrial_design import SimtrialDesignAdapter
from simreplay.clinical_action_evaluator import (
    evaluate_clinical_action_against_frozen_bank,
)
from simreplay.clinical_action_redteam import (
    clinical_action_evaluator_artifact_sha256,
    run_clinical_action_redteam,
)
from simreplay.clinical_cohort import (
    build_cove_development_cohort,
    build_hvtn702_development_cohort,
)
from simreplay.clinical_design import ClinicalDesignEvaluator
from simreplay.clinical_design_schema import ClinicalDesignEngineOutput
from simreplay.clinical_sharded_run import run_sharded_clinical_evaluation
from simreplay.clinical_sharding import build_clinical_shard_plan
from simreplay.reward_redteam_schema import RewardRedTeamConfig
from simreplay.schema import RunStatus


@pytest.mark.skipif(
    os.environ.get('SIMREPLAY_RUN_ENGINE_TESTS') != '1',
    reason='set SIMREPLAY_RUN_ENGINE_TESTS=1 to execute the pinned simtrial image',
)
def test_cove_clinical_design_runs_real_simtrial_bank(tmp_path) -> None:
    adapter = SimtrialDesignAdapter()
    if not adapter.availability().available:
        pytest.skip(adapter.availability().detail)
    cohort = build_cove_development_cohort(
        engine_descriptor=adapter.descriptor(),
        replications_per_scenario=1,
    )

    execution = adapter.evaluate(
        run_id='clinical-design-integration',
        bundle=cohort.bundle,
        action=cohort.reference_action,
        workspace=tmp_path / 'engine',
    )

    assert execution.run_receipt.status == RunStatus.SUCCESS
    assert execution.run_receipt.actual_engine_executed is True
    assert execution.canonical_output_json is not None
    output = ClinicalDesignEngineOutput.model_validate_json(execution.canonical_output_json)
    private_bank = cohort.bundle.private_bank
    assert private_bank is not None
    assert len(output.outcomes) == len(private_bank.replications)
    score = ClinicalDesignEvaluator(cohort.bundle).score(cohort.reference_action, output)
    assert score.bank_purpose.value == 'smoke_only'
    assert score.official_score_eligible is False
    assert 0.0 <= score.reward <= 1.0


@pytest.mark.skipif(
    os.environ.get('SIMREPLAY_RUN_ENGINE_TESTS') != '1',
    reason='set SIMREPLAY_RUN_ENGINE_TESTS=1 to execute the pinned simtrial image',
)
def test_sharded_execution_matches_monolithic_simtrial_outcomes(tmp_path) -> None:
    adapter = SimtrialDesignAdapter()
    if not adapter.availability().available:
        pytest.skip(adapter.availability().detail)
    cohort = build_cove_development_cohort(
        engine_descriptor=adapter.descriptor(),
        replications_per_scenario=1,
    )
    plan = build_clinical_shard_plan(cohort.bundle, maximum_replications_per_shard=4)

    monolithic = adapter.evaluate(
        run_id='clinical-monolithic-equivalence',
        bundle=cohort.bundle,
        action=cohort.reference_action,
        workspace=tmp_path / 'monolithic',
    )
    sharded = run_sharded_clinical_evaluation(
        adapter=adapter,
        bundle=cohort.bundle,
        action=cohort.reference_action,
        plan=plan,
        workspace=tmp_path / 'sharded',
        maximum_workers=2,
    )

    assert monolithic.canonical_output_json is not None
    monolithic_output = ClinicalDesignEngineOutput.model_validate_json(monolithic.canonical_output_json)
    assert [item.model_dump() for item in sharded.aggregate_output.outcomes] == [
        item.model_dump() for item in monolithic_output.outcomes
    ]
    monolithic_score = ClinicalDesignEvaluator(cohort.bundle).score(cohort.reference_action, monolithic_output)
    sharded_score = ClinicalDesignEvaluator(cohort.bundle).score(cohort.reference_action, sharded.aggregate_output)
    assert sharded_score == monolithic_score


@pytest.mark.skipif(
    os.environ.get('SIMREPLAY_RUN_ENGINE_TESTS') != '1',
    reason='set SIMREPLAY_RUN_ENGINE_TESTS=1 to execute the pinned simtrial image',
)
def test_hvtn702_cox_surrogate_runs_as_sharded_simtrial_bank(tmp_path) -> None:
    adapter = SimtrialDesignAdapter()
    if not adapter.availability().available:
        pytest.skip(adapter.availability().detail)
    cohort = build_hvtn702_development_cohort(
        engine_descriptor=adapter.descriptor(),
        replications_per_scenario=1,
    )
    plan = build_clinical_shard_plan(cohort.bundle, maximum_replications_per_shard=3)

    sharded = run_sharded_clinical_evaluation(
        adapter=adapter,
        bundle=cohort.bundle,
        action=cohort.reference_action,
        plan=plan,
        workspace=tmp_path / 'hvtn702-sharded',
        maximum_workers=2,
    )
    score = ClinicalDesignEvaluator(cohort.bundle).score(
        cohort.reference_action,
        sharded.aggregate_output,
    )

    assert len(sharded.aggregate_output.outcomes) == 8
    assert len(sharded.shard_executions) == 3
    assert score.bank_purpose.value == 'smoke_only'
    assert score.certification_status.value == 'not_eligible'
    assert 0.0 <= score.reward <= 1.0


@pytest.mark.skipif(
    os.environ.get('SIMREPLAY_RUN_ENGINE_TESTS') != '1',
    reason='set SIMREPLAY_RUN_ENGINE_TESTS=1 to execute the pinned simtrial image',
)
def test_action_redteam_recomputes_mutants_with_real_simtrial(tmp_path) -> None:
    adapter = SimtrialDesignAdapter()
    if not adapter.availability().available:
        pytest.skip(adapter.availability().detail)
    cohort = build_cove_development_cohort(
        engine_descriptor=adapter.descriptor(),
        replications_per_scenario=1,
    )
    evaluator_calls = 0

    def evaluate_action(action):
        nonlocal evaluator_calls
        evaluator_calls += 1
        return evaluate_clinical_action_against_frozen_bank(
            run_id=f'action-redteam-integration-{evaluator_calls:03d}',
            bundle=cohort.bundle,
            action=action,
            evaluator_adapter=adapter,
            workspace=tmp_path / f'evaluation-{evaluator_calls:03d}',
            shard_size=128,
            maximum_workers=1,
        )

    report = run_clinical_action_redteam(
        bundle=cohort.bundle,
        seed_actions=(cohort.reference_action,),
        evaluate_action=evaluate_action,
        evaluator_artifact_sha256=clinical_action_evaluator_artifact_sha256(),
        config=RewardRedTeamConfig(
            seed=20260724,
            evaluation_budget=3,
            candidate_proposal_budget=8,
            maximum_generations=1,
            beam_width=3,
            mutations_per_parent=2,
            top_k=3,
        ),
    )

    assert evaluator_calls == report.evaluated_candidate_count == 3
    assert all(probe.metadata['engine_receipt_sha256s'] for probe in report.evaluated_archive)
    assert all(probe.metadata['simulator_output_sha256'] for probe in report.evaluated_archive)
