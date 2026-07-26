from __future__ import annotations

import pytest

from simreplay.canonical import sha256_json
from simreplay.clinical_cohort import (
    COVE_LARGE_DEVELOPMENT_REPLICATIONS,
    build_cove_development_cohort,
    build_cove_large_development_cohort,
    development_simtrial_design_descriptor,
)
from simreplay.clinical_design import ClinicalDesignEvaluator
from simreplay.clinical_design_schema import (
    BankKind,
    ClinicalDesignEngineOutput,
    ClinicalReplicationOutcome,
    ClinicalStopReason,
)
from simreplay.clinical_sharding import (
    aggregate_clinical_shard_outputs,
    build_clinical_shard_plan,
    clinical_design_engine_payload,
    make_clinical_shard_bank,
)


def _cohort(replications: int = 2):
    return build_cove_development_cohort(
        engine_descriptor=development_simtrial_design_descriptor('0' * 64),
        replications_per_scenario=replications,
    )


def _outputs_for_plan(cohort, plan):
    scenarios = {scenario.scenario_id: scenario for scenario in cohort.bundle.private_bank.scenarios}
    outputs = {}
    for shard in plan.shards:
        bank = make_clinical_shard_bank(cohort.bundle, plan, shard)
        outcomes = []
        for replication in bank.replications:
            kind = scenarios[replication.scenario_id].bank_kind
            success = kind in {BankKind.TARGET, BankKind.ROBUSTNESS}
            outcomes.append(
                ClinicalReplicationOutcome(
                    replication_id=replication.replication_id,
                    scenario_id=replication.scenario_id,
                    bank_kind=kind,
                    success=success,
                    stop_reason=(ClinicalStopReason.EFFICACY if success else ClinicalStopReason.FINAL_FAILURE),
                    stop_look_index=2,
                    enrolled=30_000,
                    events=151,
                    duration=0.8,
                    benefit_z=3.0 if success else 0.0,
                )
            )
        outputs[shard.shard_id] = ClinicalDesignEngineOutput(
            package_version='1.0.2',
            runner_version='0.1.1',
            payload_sha256=sha256_json(
                clinical_design_engine_payload(
                    cohort.bundle,
                    cohort.reference_action,
                    bank,
                )
            ),
            benefit_sign_convention='positive_favors_experimental',
            outcomes=outcomes,
        )
    return outputs


def test_shard_plan_is_deterministic_complete_and_bounded() -> None:
    cohort = _cohort()
    first = build_clinical_shard_plan(cohort.bundle, maximum_replications_per_shard=5)
    second = build_clinical_shard_plan(cohort.bundle, maximum_replications_per_shard=5)

    assert first == second
    assert len(first.shards) == 4
    assert all(len(shard.replication_ids) <= 5 for shard in first.shards)
    observed = [item for shard in first.shards for item in shard.replication_ids]
    expected = [item.replication_id for item in cohort.bundle.private_bank.replications]
    assert set(observed) == set(expected)
    assert len(observed) == len(expected)


def test_verified_aggregation_scores_once_over_the_full_bank() -> None:
    cohort = _cohort()
    plan = build_clinical_shard_plan(cohort.bundle, maximum_replications_per_shard=5)
    aggregate = aggregate_clinical_shard_outputs(
        bundle=cohort.bundle,
        action=cohort.reference_action,
        plan=plan,
        outputs_by_shard_id=_outputs_for_plan(cohort, plan),
    )

    assert len(aggregate.outcomes) == len(cohort.bundle.private_bank.replications)
    score = ClinicalDesignEvaluator(cohort.bundle).score(cohort.reference_action, aggregate)
    assert score.target_power == 1.0
    assert score.type1_error_at_null_margin == 0.0


def test_aggregation_rejects_output_bound_to_another_payload() -> None:
    cohort = _cohort()
    plan = build_clinical_shard_plan(cohort.bundle, maximum_replications_per_shard=5)
    outputs = _outputs_for_plan(cohort, plan)
    first_shard = plan.shards[0]
    outputs[first_shard.shard_id] = outputs[first_shard.shard_id].model_copy(update={'payload_sha256': 'f' * 64})

    with pytest.raises(ValueError, match='action and shard payload'):
        aggregate_clinical_shard_outputs(
            bundle=cohort.bundle,
            action=cohort.reference_action,
            plan=plan,
            outputs_by_shard_id=outputs,
        )


def test_large_development_profile_builds_seven_thousand_frozen_replications() -> None:
    cohort = build_cove_large_development_cohort(engine_descriptor=development_simtrial_design_descriptor('0' * 64))
    plan = build_clinical_shard_plan(cohort.bundle, maximum_replications_per_shard=128)
    private_bank = cohort.bundle.private_bank
    assert private_bank is not None

    assert sum(COVE_LARGE_DEVELOPMENT_REPLICATIONS.values()) == 7_000
    assert len(private_bank.replications) == 7_000
    assert len(plan.shards) == 55
    assert plan.total_replications == 7_000
