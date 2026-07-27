from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from simreplay.canonical import sha256_json
from simreplay.clinical_design import _clinical_reward_formula_from_score
from simreplay.clinical_design_schema import (
    BankKind,
    ClinicalAnalysisLook,
    ClinicalBankPurpose,
    ClinicalCertificationStatus,
    ClinicalDesignAction,
    ClinicalDesignScore,
    ClinicalMonteCarloInterval,
    ClinicalOCForecasts,
    ClinicalResourceEfficiencyMetrics,
)
from simreplay.modelbench_schema import (
    ModelBenchAggregationContract,
    ModelBenchComparisonTrack,
    ModelBenchEpisodeEntry,
    ModelBenchEvaluationRecord,
    ModelBenchHarness,
    ModelBenchRunReceipt,
    ModelBenchRunStatus,
    ModelBenchSuiteManifest,
    ModelBenchSystemSpec,
    ModelBenchTier,
)
from simreplay.modelbench_scoring import (
    ModelBenchSuiteScore,
    aggregate_modelbench_suite,
    compare_modelbench_systems,
)


def _hash(index: int) -> str:
    return f'{index:064x}'


def _entries(
    count: int,
    *,
    family_width: int,
    weights: list[float] | None = None,
) -> tuple[ModelBenchEpisodeEntry, ...]:
    family_count = math.ceil(count / family_width)
    if count == 5 and family_width == 1:
        cluster_count = 5
    else:
        cluster_count = min(8, family_count)
    return tuple(
        ModelBenchEpisodeEntry(
            episode_id=f'episode-{index:05d}',
            generator_family_id=f'family-{index // family_width:05d}',
            generator_family_fingerprint_sha256=_hash(index // family_width + 5_001),
            scientific_cluster_id=f'anchor-{(index // family_width) % cluster_count:02d}',
            clinical_manifest_sha256=_hash(index + 1),
            public_package_sha256=_hash(index + 10_001),
            private_bank_commitment_sha256=_hash(index + 15_001),
            private_evaluation_commitment_sha256=_hash(index + 20_001),
            source_dossier_sha256=_hash(index // family_width + 30_001),
            weight=(weights[index] if weights is not None else 1.0 / count),
        )
        for index in range(count)
    )


def _suite(
    tier: ModelBenchTier = ModelBenchTier.CONFORMANCE,
    *,
    aggregation: ModelBenchAggregationContract | None = None,
    entries: tuple[ModelBenchEpisodeEntry, ...] | None = None,
) -> ModelBenchSuiteManifest:
    aggregation = aggregation or ModelBenchAggregationContract(bootstrap_replicates=1_000)
    if entries is None:
        entries = _entries(5, family_width=1)
    return ModelBenchSuiteManifest(
        suite_id=f'modelbench-{tier.value}-v0',
        suite_version='0.1.0',
        tier=tier,
        episode_count=len(entries),
        generator_family_count=len({entry.generator_family_id for entry in entries}),
        scientific_cluster_count=len({entry.scientific_cluster_id for entry in entries}),
        episodes=entries,
        action_contract_sha256=_hash(40_001),
        reward_contract_sha256=_hash(40_002),
        system_protocol_sha256=_hash(40_003),
        aggregation=aggregation,
        aggregation_contract_sha256=sha256_json(aggregation),
    )


def _system(**updates: object) -> ModelBenchSystemSpec:
    values: dict[str, object] = {
        'system_id': 'codex-gpt-5.6-sol',
        'harness': ModelBenchHarness.CODEX,
        'harness_version': '1.0.0',
        'adapter_version': '0.1.0',
        'executable': 'codex',
        'requested_model': 'gpt-5.6-sol',
        'reasoning_effort': 'high',
        'maximum_turns': 20,
        'wall_timeout_seconds': 1_800,
        'tool_policy_sha256': _hash(50_001),
        'harness_configuration_sha256': _hash(50_002),
        'model_configuration_sha256': _hash(50_003),
        'invocation_contract_sha256': _hash(50_004),
    }
    values.update(updates)
    return ModelBenchSystemSpec.model_validate(values)


def _clinical_action(suite: ModelBenchSuiteManifest, episode_index: int) -> ClinicalDesignAction:
    entry = suite.episodes[episode_index]
    return ClinicalDesignAction(
        episode_id=entry.episode_id,
        manifest_sha256=entry.clinical_manifest_sha256,
        observation_sha256=_hash(55_000 + episode_index),
        maximum_enrollment=1_000,
        administrative_duration=24.0,
        final_target_events=100,
        analyses=[ClinicalAnalysisLook(event_count=100, efficacy_z=1.96)],
        forecasts=ClinicalOCForecasts(
            type1_error=0.025,
            false_advancement_under_harm=0.01,
            target_power=0.9,
            robust_power=0.8,
            expected_enrollment_under_target=900.0,
            expected_duration_under_target=18.0,
        ),
    )


def _clinical_score(
    suite: ModelBenchSuiteManifest,
    episode_index: int,
    reward: float,
) -> ClinicalDesignScore:
    entry = suite.episodes[episode_index]
    safety_interval = ClinicalMonteCarloInterval(
        estimate=0.0,
        lower_one_sided_95=0.0,
        upper_one_sided_95=0.0,
    )
    target_interval = ClinicalMonteCarloInterval(
        estimate=reward,
        lower_one_sided_95=reward,
        upper_one_sided_95=reward,
    )
    robust_interval = ClinicalMonteCarloInterval(
        estimate=1.0,
        lower_one_sided_95=1.0,
        upper_one_sided_95=1.0,
    )
    return ClinicalDesignScore(
        schema_version='simreplay.clinical-design-score.v0.2',
        episode_id=entry.episode_id,
        manifest_sha256=entry.clinical_manifest_sha256,
        private_bank_commitment_sha256=entry.private_bank_commitment_sha256,
        reward_version='simreplay.clinical-design-reward.v0.2',
        maximum_one_sided_type1_error=0.025,
        hard_error_rate=0.10,
        minimum_target_power=1.0,
        minimum_robust_power=1.0,
        reward=reward,
        conservative_reward=reward,
        alpha_gate=1.0,
        type1_error_at_null_margin=0.0,
        false_advancement_under_harm=0.0,
        target_power=reward,
        false_rejection_at_target=1.0 - reward,
        robust_power_mean=1.0,
        robust_power_p10=1.0,
        expected_enrollment_under_target=1_000.0,
        expected_duration_under_target=2.0,
        resource_efficiency_metrics=ClinicalResourceEfficiencyMetrics(
            expected_enrollment_by_bank_kind={kind: 1_000.0 for kind in BankKind},
            expected_duration_by_bank_kind={kind: 2.0 for kind in BankKind},
            expected_enrollment_under_balanced_mixture=1_000.0,
            expected_duration_under_balanced_mixture=2.0,
        ),
        efficiency=1.0,
        forecast_mse=0.0,
        forecast_reward=1.0,
        type1_error_interval=safety_interval,
        harm_false_advancement_interval=safety_interval,
        target_power_interval=target_interval,
        robust_power_p10_interval=robust_interval,
        certification_status=ClinicalCertificationStatus.NOT_ELIGIBLE,
        statistically_feasible=False,
        bank_purpose=ClinicalBankPurpose.SMOKE_ONLY,
        bank_counts={
            'null_boundary': 1,
            'harm': 1,
            'target': 1,
            'robustness': 1,
        },
    )


def test_serialized_v02_score_replays_with_metric_derived_target_status() -> None:
    score = _clinical_score(_suite(), 0, reward=0.8)

    replayed = ClinicalDesignScore.model_validate_json(score.model_dump_json())
    formula = _clinical_reward_formula_from_score(replayed)

    assert replayed.schema_version == 'simreplay.clinical-design-score.v0.2'
    assert replayed.reward_version == 'simreplay.clinical-design-reward.v0.2'
    assert replayed.reward == pytest.approx(0.8)
    assert replayed.reward >= 0.5
    assert formula.point_operating_targets_met is False


def _receipt(
    suite: ModelBenchSuiteManifest,
    system: ModelBenchSystemSpec,
    episode_index: int,
    *,
    status: ModelBenchRunStatus = ModelBenchRunStatus.SUCCESS,
    reward: float = 0.6,
    run_id: str | None = None,
    action: ClinicalDesignAction | None = None,
) -> ModelBenchRunReceipt:
    entry = suite.episodes[episode_index]
    score = _clinical_score(suite, episode_index, reward) if status == ModelBenchRunStatus.SUCCESS else None
    started_at = datetime(2026, 7, 14, 12, tzinfo=timezone.utc)
    values: dict[str, object] = {
        'run_id': run_id or f'run-{episode_index:05d}',
        'suite_id': suite.suite_id,
        'suite_tier': suite.tier,
        'suite_manifest_sha256': sha256_json(suite),
        'episode_id': entry.episode_id,
        'episode_manifest_sha256': entry.clinical_manifest_sha256,
        'public_package_sha256': entry.public_package_sha256,
        'system_id': system.system_id,
        'system_spec_sha256': sha256_json(system),
        'requested_model': system.requested_model,
        'resolved_model': system.requested_model,
        'status': status,
        'started_at': started_at,
        'finished_at': started_at + timedelta(seconds=2),
        'duration_seconds': 2.0,
        'exit_code': 0,
        'trace_sha256': _hash(60_000 + episode_index * 10),
        'stdout_sha256': _hash(60_001 + episode_index * 10),
        'stderr_sha256': _hash(60_002 + episode_index * 10),
        'raw_submission_sha256': _hash(60_003 + episode_index * 10),
        'validated_action_sha256': sha256_json(action) if action is not None else None,
        'score_sha256': (sha256_json(score) if score is not None else None),
        'applied_reward': reward,
    }

    if status == ModelBenchRunStatus.INVALID_SUBMISSION:
        values.update(
            validated_action_sha256=None,
            score_sha256=None,
            failure_reason='submission failed schema validation',
        )
    elif status == ModelBenchRunStatus.EVALUATOR_FAILED:
        values.update(score_sha256=None, failure_reason='evaluator unavailable')
    elif status in {ModelBenchRunStatus.HARNESS_FAILED, ModelBenchRunStatus.TIMED_OUT}:
        values.update(
            exit_code=(2 if status == ModelBenchRunStatus.HARNESS_FAILED else None),
            resolved_model=None,
            raw_submission_sha256=None,
            validated_action_sha256=None,
            score_sha256=None,
            failure_reason='harness did not complete',
        )
    return ModelBenchRunReceipt.model_validate(values)


def _record(
    suite: ModelBenchSuiteManifest,
    system: ModelBenchSystemSpec,
    episode_index: int,
    *,
    status: ModelBenchRunStatus = ModelBenchRunStatus.SUCCESS,
    reward: float = 0.6,
    run_id: str | None = None,
) -> ModelBenchEvaluationRecord:
    action = (
        _clinical_action(suite, episode_index)
        if status in {ModelBenchRunStatus.SUCCESS, ModelBenchRunStatus.EVALUATOR_FAILED}
        else None
    )
    receipt = _receipt(
        suite,
        system,
        episode_index,
        status=status,
        reward=reward,
        run_id=run_id,
        action=action,
    )
    return ModelBenchEvaluationRecord(
        receipt=receipt,
        clinical_action=action,
        clinical_score=(
            _clinical_score(suite, episode_index, reward) if status == ModelBenchRunStatus.SUCCESS else None
        ),
    )


def test_aggregation_applies_manifest_penalties_and_reports_complete_accounting() -> None:
    aggregation = ModelBenchAggregationContract(
        missing_episode_reward=-0.8,
        invalid_submission_reward=-0.6,
        failed_run_reward=-0.4,
        bootstrap_replicates=1_000,
    )
    suite = _suite(aggregation=aggregation)
    system = _system()
    records = (
        _record(suite, system, 0, reward=0.6),
        _record(suite, system, 1, status=ModelBenchRunStatus.INVALID_SUBMISSION, reward=-0.1),
        _record(suite, system, 2, status=ModelBenchRunStatus.HARNESS_FAILED, reward=-0.2),
        _record(suite, system, 3, status=ModelBenchRunStatus.EVALUATOR_FAILED, reward=-0.3),
    )

    score = aggregate_modelbench_suite(suite, system, records)

    assert score.score == pytest.approx(-0.32)
    assert score.status_counts.success == 1
    assert score.status_counts.invalid_submission == 1
    assert score.status_counts.harness_failed == 1
    assert score.status_counts.evaluator_failed == 1
    assert score.status_counts.timed_out == 0
    assert score.status_counts.missing == 1
    assert score.received_count == 4
    assert score.valid_count == 1
    assert score.invalid_count == 1
    assert score.failed_count == 2
    assert score.missing_count == 1
    assert score.completion_rate == pytest.approx(0.8)
    assert score.validity_rate == pytest.approx(0.2)
    assert score.validity_rate_among_received == pytest.approx(0.25)
    assert score.meets_completion_requirement is False
    assert score.official_score_eligible is False

    timed_records = records[:3] + (_record(suite, system, 3, status=ModelBenchRunStatus.TIMED_OUT, reward=-0.3),)
    timed_score = aggregate_modelbench_suite(suite, system, timed_records)
    assert timed_score.score == score.score
    assert timed_score.status_counts.evaluator_failed == 0
    assert timed_score.status_counts.timed_out == 1


def test_family_weights_are_normalized_before_macro_averaging() -> None:
    weights = [0.1] * 5 + [0.5 / 195] * 195
    entries = _entries(200, family_width=5, weights=weights)
    suite = _suite(ModelBenchTier.DEVELOPMENT, entries=entries)
    system = _system()
    records = tuple(_record(suite, system, index, reward=1.0) for index in range(5))

    score = aggregate_modelbench_suite(suite, system, records)

    assert score.families[0].manifest_weight == pytest.approx(0.5)
    assert score.families[0].normalized_score == 1.0
    assert all(family.normalized_score == -1.0 for family in score.families[1:])
    assert score.score == pytest.approx(-0.95)
    assert score.completion_rate == pytest.approx(5 / 200)
    assert score.confidence_interval.lower <= score.score <= score.confidence_interval.upper


def test_bootstrap_is_reproducible_and_bound_to_suite_and_system() -> None:
    suite = _suite()
    first_system = _system()
    second_system = _system(system_id='codex-gpt-5.6-sol-v2', harness_version='2.0.0')

    first = aggregate_modelbench_suite(suite, first_system, ())
    repeated = aggregate_modelbench_suite(suite, first_system, ())
    second = aggregate_modelbench_suite(suite, second_system, ())

    assert first == repeated
    assert first.confidence_interval.bootstrap_seed_sha256 != second.confidence_interval.bootstrap_seed_sha256
    assert first.confidence_interval.lower == -1.0
    assert first.confidence_interval.upper == -1.0
    assert first.confidence_interval.method == 'scientific_cluster_bootstrap_percentile'
    assert first.confidence_interval.scientific_cluster_count == 5


def test_uncertainty_resamples_historical_anchors_not_pseudo_independent_families() -> None:
    balanced_entries = _entries(200, family_width=5)
    # Deliberately put 33 of 40 families under one anchor. The point estimate
    # must still give each of the eight scientific anchors exactly one vote.
    entries = tuple(
        entry.model_copy(
            update={'scientific_cluster_id': ('anchor-00' if index // 5 < 33 else f'anchor-{index // 5 - 32:02d}')}
        )
        for index, entry in enumerate(balanced_entries)
    )
    suite = _suite(ModelBenchTier.DEVELOPMENT, entries=entries)
    system = _system()
    records = tuple(
        _record(
            suite,
            system,
            index,
            reward=(1.0 if entry.scientific_cluster_id == 'anchor-00' else 0.0),
        )
        for index, entry in enumerate(suite.episodes)
    )

    score = aggregate_modelbench_suite(suite, system, records)

    assert score.score == pytest.approx(0.125)
    assert sum(family.scientific_cluster_id == 'anchor-00' for family in score.families) == 33
    assert score.scientific_cluster_count == 8
    assert score.confidence_interval.scientific_cluster_count == 8
    assert score.confidence_interval.resampling_unit == 'scientific_cluster_with_all_nested_generator_families'
    assert score.confidence_interval.lower == pytest.approx(0.0)
    assert score.confidence_interval.upper >= 0.375


def test_evaluation_record_rejects_scalar_hash_and_private_bank_substitution() -> None:
    suite = _suite()
    system = _system()
    record = _record(suite, system, 0, reward=0.6)
    assert record.clinical_action is not None
    assert record.clinical_score is not None

    forged_action = record.clinical_action.model_copy(update={'maximum_enrollment': 2_000})
    with pytest.raises(ValidationError, match='action hash'):
        ModelBenchEvaluationRecord(
            receipt=record.receipt,
            clinical_action=forged_action,
            clinical_score=record.clinical_score,
        )

    forged_reward_receipt = record.receipt.model_copy(update={'applied_reward': 0.7})
    with pytest.raises(ValidationError, match='applied reward'):
        ModelBenchEvaluationRecord(
            receipt=forged_reward_receipt,
            clinical_action=record.clinical_action,
            clinical_score=record.clinical_score,
        )

    forged_score = record.clinical_score.model_copy(update={'reward': 0.7})
    with pytest.raises(ValidationError, match='clinical reward does not match'):
        ModelBenchEvaluationRecord(
            receipt=record.receipt,
            clinical_action=record.clinical_action,
            clinical_score=forged_score,
        )

    forged_bank_score = record.clinical_score.model_copy(update={'private_bank_commitment_sha256': _hash(99_998)})
    forged_bank_receipt = record.receipt.model_copy(update={'score_sha256': sha256_json(forged_bank_score)})
    forged_bank_record = ModelBenchEvaluationRecord(
        receipt=forged_bank_receipt,
        clinical_action=record.clinical_action,
        clinical_score=forged_bank_score,
    )
    with pytest.raises(ValueError, match='private-bank commitment'):
        aggregate_modelbench_suite(suite, system, (forged_bank_record,))

    failed_receipt = _receipt(
        suite,
        system,
        1,
        status=ModelBenchRunStatus.HARNESS_FAILED,
        reward=-1.0,
    )
    with pytest.raises(ValidationError, match='cannot carry a score payload'):
        ModelBenchEvaluationRecord(receipt=failed_receipt, clinical_score=_clinical_score(suite, 1, 0.6))


def test_receipts_must_match_suite_and_system_and_cannot_be_duplicated() -> None:
    suite = _suite()
    system = _system()
    record = _record(suite, system, 0)

    with pytest.raises(ValueError, match='duplicate ModelBench run ID'):
        aggregate_modelbench_suite(suite, system, (record, record))

    duplicate_episode = record.model_copy(
        update={'receipt': record.receipt.model_copy(update={'run_id': 'different-run'})}
    )
    with pytest.raises(ValueError, match='duplicate ModelBench evaluation for episode'):
        aggregate_modelbench_suite(suite, system, (record, duplicate_episode))

    forged = record.model_copy(
        update={'receipt': record.receipt.model_copy(update={'public_package_sha256': _hash(99_999)})}
    )
    with pytest.raises(ValueError, match='public package'):
        aggregate_modelbench_suite(suite, system, (forged,))

    with pytest.raises(ValueError, match='system hash'):
        aggregate_modelbench_suite(suite, system.model_copy(update={'harness_version': '2.0'}), (record,))


def test_paired_comparison_uses_suite_shared_cluster_draws_deterministically() -> None:
    suite = _suite()
    reference_system = _system(system_id='reference-system')
    candidate_system = _system(system_id='candidate-system', harness_version='2.0.0')
    reference_records = tuple(_record(suite, reference_system, index, reward=0.2) for index in range(5))
    candidate_rewards = (0.4, 0.4, 0.2, 0.2, 0.2)
    candidate_records = tuple(
        _record(suite, candidate_system, index, reward=reward) for index, reward in enumerate(candidate_rewards)
    )

    comparison = compare_modelbench_systems(
        suite,
        reference_system,
        reference_records,
        candidate_system,
        candidate_records,
    )
    repeated = compare_modelbench_systems(
        suite,
        reference_system,
        reference_records,
        candidate_system,
        candidate_records,
    )
    reversed_comparison = compare_modelbench_systems(
        suite,
        candidate_system,
        candidate_records,
        reference_system,
        reference_records,
    )

    assert comparison == repeated
    assert comparison.score_difference == pytest.approx(0.08)
    assert comparison.confidence_interval.method == 'paired_scientific_cluster_bootstrap'
    assert comparison.confidence_interval.scientific_cluster_count == 5
    assert comparison.confidence_interval.bootstrap_seed_sha256 == (
        reversed_comparison.confidence_interval.bootstrap_seed_sha256
    )
    assert reversed_comparison.score_difference == pytest.approx(-comparison.score_difference)
    assert reversed_comparison.confidence_interval.lower == pytest.approx(-comparison.confidence_interval.upper)
    assert reversed_comparison.confidence_interval.upper == pytest.approx(-comparison.confidence_interval.lower)


def test_paired_comparison_requires_matching_comparison_tracks() -> None:
    suite = _suite()
    whole_system = _system(system_id='whole-system')
    fixed_runner = _system(
        system_id='fixed-model',
        comparison_track=ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY,
        fixed_runner_id='fixed-runner-v0',
    )

    with pytest.raises(ValueError, match='same comparison track'):
        compare_modelbench_systems(suite, whole_system, (), fixed_runner, ())


def test_model_only_comparison_allows_model_configuration_but_not_runner_differences() -> None:
    suite = _suite()
    fixed_fields: dict[str, object] = {
        'comparison_track': ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY,
        'fixed_runner_id': 'fixed-runner-v0',
        'harness_executable_sha256': _hash(90_001),
        'environment_artifact_sha256': _hash(90_002),
    }
    reference_system = _system(
        **fixed_fields,
        system_id='fixed-model-a',
        requested_model='model-a',
        reasoning_effort='high',
        model_configuration_sha256=_hash(90_003),
        allowed_resolved_models=('model-a-resolved',),
    )
    candidate_system = _system(
        **fixed_fields,
        system_id='fixed-model-b',
        requested_model='model-b',
        reasoning_effort='low',
        model_configuration_sha256=_hash(90_004),
        allowed_resolved_models=('model-b-resolved',),
    )
    reference_records = tuple(
        record.model_copy(update={'receipt': record.receipt.model_copy(update={'resolved_model': 'model-a-resolved'})})
        for record in (_record(suite, reference_system, index, reward=0.2) for index in range(5))
    )
    candidate_records = tuple(
        record.model_copy(update={'receipt': record.receipt.model_copy(update={'resolved_model': 'model-b-resolved'})})
        for record in (_record(suite, candidate_system, index, reward=0.4) for index in range(5))
    )

    comparison = compare_modelbench_systems(
        suite,
        reference_system,
        reference_records,
        candidate_system,
        candidate_records,
    )
    assert comparison.score_difference == pytest.approx(0.2)

    different_runner_id = candidate_system.model_copy(update={'fixed_runner_id': 'fixed-runner-v1'})
    with pytest.raises(ValueError, match='same fixed runner ID'):
        compare_modelbench_systems(suite, reference_system, (), different_runner_id, ())

    different_runner_configuration = candidate_system.model_copy(update={'maximum_turns': 21})
    with pytest.raises(ValueError, match='identical non-model runner configuration'):
        compare_modelbench_systems(suite, reference_system, (), different_runner_configuration, ())


def test_local_suite_score_type_cannot_claim_official_eligibility() -> None:
    score = aggregate_modelbench_suite(_suite(), _system(), ())
    payload = score.model_dump()
    payload['official_score_eligible'] = True

    with pytest.raises(ValidationError):
        ModelBenchSuiteScore.model_validate(payload)

    payload['official_score_eligible'] = False
    payload['completion_rate'] = 1.0
    with pytest.raises(ValidationError, match='completion rate'):
        ModelBenchSuiteScore.model_validate(payload)
