from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import ValidationError

from simreplay.canonical import sha256_json
from simreplay.clinical_cohort import (
    build_cove_development_cohort,
    build_hvtn702_development_cohort,
    development_simtrial_design_descriptor,
)
from simreplay.clinical_design import (
    ClinicalDesignEnvironment,
    ClinicalDesignEvaluator,
    validate_clinical_action,
)
from simreplay.clinical_design_schema import (
    BankKind,
    ClinicalDesignEngineOutput,
    ClinicalDesignPrompt,
    ClinicalDesignScore,
    ClinicalReplicationOutcome,
    ClinicalResourceEfficiencyMetrics,
    ClinicalStopReason,
)


def _cohort():
    descriptor = development_simtrial_design_descriptor('0' * 64)
    return build_cove_development_cohort(
        engine_descriptor=descriptor,
        replications_per_scenario=1,
    )


def _perfect_output(cohort) -> ClinicalDesignEngineOutput:
    scenarios = {scenario.scenario_id: scenario for scenario in cohort.bundle.private_bank.scenarios}
    outcomes = []
    for replication in cohort.bundle.private_bank.replications:
        scenario = scenarios[replication.scenario_id]
        succeeds = scenario.bank_kind in {BankKind.TARGET, BankKind.ROBUSTNESS}
        outcomes.append(
            ClinicalReplicationOutcome(
                replication_id=replication.replication_id,
                scenario_id=scenario.scenario_id,
                bank_kind=scenario.bank_kind,
                success=succeeds,
                stop_reason=(ClinicalStopReason.EFFICACY if succeeds else ClinicalStopReason.FINAL_FAILURE),
                stop_look_index=2,
                enrolled=30_000,
                events=151,
                duration=0.8,
                benefit_z=3.0 if succeeds else 0.0,
            )
        )
    return ClinicalDesignEngineOutput(
        package_version='1.0.2',
        runner_version='0.1.1',
        payload_sha256='1' * 64,
        benefit_sign_convention='positive_favors_experimental',
        outcomes=outcomes,
    )


def test_cove_development_cohort_is_deterministic_and_bound() -> None:
    first = _cohort()
    second = _cohort()

    first.validate_integrity()
    assert first.bundle.manifest_sha256 == second.bundle.manifest_sha256
    assert sha256_json(first.reference_action) == sha256_json(second.reference_action)
    assert len(first.bundle.private_bank.scenarios) == 9
    assert len(first.bundle.private_bank.replications) == 9
    assert first.bundle.source_dossier.transparent_development_anchor is True
    assert all(not source.known_by_planning_cutoff for source in first.bundle.source_dossier.sources)


def test_private_replication_streams_are_rederived_from_committed_root() -> None:
    cohort = _cohort()
    bank = cohort.bundle.private_bank
    replications = list(bank.replications)
    replications[0] = replications[0].model_copy(update={'semantic_stream_sha256': 'f' * 64})
    corrupted_bank = bank.model_copy(update={'replications': replications})
    corrupted_bundle = replace(cohort.bundle, private_bank=corrupted_bank)

    with pytest.raises(ValueError, match='semantic stream'):
        corrupted_bundle._validate_private_bank_semantics()

    cohort.bundle.validate_integrity()


def test_model_facing_prompt_supplies_action_bindings_without_private_bank() -> None:
    cohort = _cohort()
    prompt = cohort.bundle.prompt

    assert prompt.manifest_sha256 == cohort.bundle.manifest_sha256
    assert prompt.observation_sha256 == cohort.bundle.observation_sha256
    public_json = prompt.model_dump_json()
    assert 'r_seed' not in public_json
    assert 'failure_periods' not in public_json
    assert 'private_bank' not in public_json

    public_bundle = replace(
        cohort.bundle,
        private_bank=None,
        private_bank_key=None,
        private_seed_root=None,
    )
    public_bundle.validate_integrity()
    validate_clinical_action(public_bundle, cohort.reference_action)


def test_prompt_rejects_observation_hash_mismatch() -> None:
    cohort = _cohort()

    with pytest.raises(ValidationError, match='observation hash'):
        ClinicalDesignPrompt(
            episode_id=cohort.bundle.manifest.episode_id,
            manifest_sha256=cohort.bundle.manifest_sha256,
            observation_sha256='f' * 64,
            observation=cohort.bundle.observation,
        )


def test_evaluator_scores_all_bank_kinds_and_marks_smoke_only() -> None:
    cohort = _cohort()
    score = ClinicalDesignEvaluator(cohort.bundle).score(
        cohort.reference_action,
        _perfect_output(cohort),
    )

    assert score.type1_error_at_null_margin == 0.0
    assert score.false_advancement_under_harm == 0.0
    assert score.target_power == 1.0
    assert score.robust_power_p10 == 1.0
    assert score.statistically_feasible is False
    assert score.certification_status.value == 'not_eligible'
    assert score.conservative_reward == 0.0
    assert score.bank_purpose.value == 'smoke_only'
    assert score.official_score_eligible is False
    assert score.resource_efficiency_metrics.expected_enrollment_under_balanced_mixture == 30_000.0
    assert 0.0 < score.reward <= 1.0


def test_score_freezes_operating_targets_and_rejects_scalar_formula_forgery() -> None:
    cohort = _cohort()
    score = ClinicalDesignEvaluator(cohort.bundle).score(
        cohort.reference_action,
        _perfect_output(cohort),
    )
    targets = cohort.bundle.observation.operating_targets

    assert score.maximum_one_sided_type1_error == targets.maximum_one_sided_type1_error
    assert score.hard_error_rate == targets.hard_error_rate
    assert score.minimum_target_power == targets.minimum_target_power
    assert score.minimum_robust_power == targets.minimum_robust_power
    assert ClinicalDesignScore.model_validate_json(score.model_dump_json()) == score

    mutations = (
        ('alpha_gate', 0.0, 'alpha gate'),
        ('forecast_reward', 0.0, 'forecast reward'),
        ('reward', 0.0, 'clinical reward'),
        ('conservative_reward', 0.1, 'conservative reward'),
        ('false_rejection_at_target', 0.2, 'false rejection'),
        ('statistically_feasible', True, 'statistical feasibility'),
    )
    for field, forged_value, expected_error in mutations:
        payload = score.model_dump(mode='python')
        payload[field] = forged_value
        with pytest.raises(ValidationError, match=expected_error):
            ClinicalDesignScore.model_validate(payload)


def test_score_rejects_interval_metric_and_operating_target_inconsistency() -> None:
    cohort = _cohort()
    score = ClinicalDesignEvaluator(cohort.bundle).score(
        cohort.reference_action,
        _perfect_output(cohort),
    )

    interval_payload = score.model_dump(mode='python')
    target_interval = dict(interval_payload['target_power_interval'])
    target_interval['estimate'] = 0.5
    interval_payload['target_power_interval'] = target_interval
    with pytest.raises(ValidationError, match='target power interval estimate'):
        ClinicalDesignScore.model_validate(interval_payload)

    target_payload = score.model_dump(mode='python')
    target_payload['hard_error_rate'] = score.maximum_one_sided_type1_error
    with pytest.raises(ValidationError, match='hard error rate'):
        ClinicalDesignScore.model_validate(target_payload)


@pytest.mark.parametrize(
    ('schema_version', 'reward_version'),
    [
        (
            'simreplay.clinical-design-score.v0.2',
            'simreplay.clinical-design-reward.v0.3',
        ),
        (
            'simreplay.clinical-design-score.v0.3',
            'simreplay.clinical-design-reward.v0.2',
        ),
    ],
)
def test_score_rejects_mismatched_score_and_reward_versions(
    schema_version: str,
    reward_version: str,
) -> None:
    cohort = _cohort()
    score = ClinicalDesignEvaluator(cohort.bundle).score(
        cohort.reference_action,
        _perfect_output(cohort),
    )
    payload = score.model_dump(mode='python')
    payload['schema_version'] = schema_version
    payload['reward_version'] = reward_version

    with pytest.raises(ValidationError, match='matching pair'):
        ClinicalDesignScore.model_validate(payload)


def test_balanced_resource_mixture_penalizes_null_and_harm_resource_gaming() -> None:
    cohort = _cohort()
    analyses = list(cohort.reference_action.analyses)
    analyses[0] = analyses[0].model_copy(update={'futility_z': 0.5})
    action = cohort.reference_action.model_copy(update={'analyses': analyses})
    expensive_output = _perfect_output(cohort)
    economical_outcomes = [
        outcome.model_copy(
            update={
                'stop_reason': ClinicalStopReason.FUTILITY,
                'stop_look_index': 0,
                'enrolled': 10_000,
                'events': 53,
                'duration': 0.4,
                'benefit_z': 0.0,
            }
        )
        if outcome.bank_kind in {BankKind.NULL_BOUNDARY, BankKind.HARM}
        else outcome
        for outcome in expensive_output.outcomes
    ]
    economical_output = expensive_output.model_copy(update={'outcomes': economical_outcomes})

    evaluator = ClinicalDesignEvaluator(cohort.bundle)
    expensive = evaluator.score(action, expensive_output)
    economical = evaluator.score(action, economical_output)

    # Safety, target, and robustness decisions are identical. Only resources in
    # null and harm worlds differ, so target-only efficiency would tie them.
    assert expensive.alpha_gate == economical.alpha_gate
    assert expensive.target_power == economical.target_power
    assert expensive.robust_power_p10 == economical.robust_power_p10
    assert expensive.expected_enrollment_under_target == economical.expected_enrollment_under_target
    assert expensive.expected_duration_under_target == economical.expected_duration_under_target
    assert economical.resource_efficiency_metrics.expected_enrollment_under_balanced_mixture < (
        expensive.resource_efficiency_metrics.expected_enrollment_under_balanced_mixture
    )
    assert economical.resource_efficiency_metrics.expected_duration_under_balanced_mixture < (
        expensive.resource_efficiency_metrics.expected_duration_under_balanced_mixture
    )
    assert economical.efficiency > expensive.efficiency
    assert economical.reward > expensive.reward


def test_resource_metrics_reject_incomplete_or_inconsistent_balanced_mixture() -> None:
    enrollment = {kind: 1_000.0 for kind in BankKind}
    duration = {kind: 2.0 for kind in BankKind}
    with pytest.raises(ValidationError, match='every bank kind'):
        ClinicalResourceEfficiencyMetrics(
            expected_enrollment_by_bank_kind={BankKind.TARGET: 1_000.0},
            expected_duration_by_bank_kind=duration,
            expected_enrollment_under_balanced_mixture=1_000.0,
            expected_duration_under_balanced_mixture=2.0,
        )
    with pytest.raises(ValidationError, match='unweighted mean'):
        ClinicalResourceEfficiencyMetrics(
            expected_enrollment_by_bank_kind=enrollment,
            expected_duration_by_bank_kind=duration,
            expected_enrollment_under_balanced_mixture=999.0,
            expected_duration_under_balanced_mixture=2.0,
        )


def test_fixed_enrollment_anchor_does_not_apply_an_enrollment_cost() -> None:
    cohort = build_hvtn702_development_cohort(
        engine_descriptor=development_simtrial_design_descriptor('0' * 64),
        replications_per_scenario=1,
    )
    bank = cohort.bundle.private_bank
    assert bank is not None
    scenarios = {scenario.scenario_id: scenario for scenario in bank.scenarios}

    def output(non_target_enrollment: int) -> ClinicalDesignEngineOutput:
        outcomes = []
        for replication in bank.replications:
            scenario = scenarios[replication.scenario_id]
            succeeds = scenario.bank_kind in {BankKind.TARGET, BankKind.ROBUSTNESS}
            enrolled = 5_400 if scenario.bank_kind == BankKind.TARGET else non_target_enrollment
            outcomes.append(
                ClinicalReplicationOutcome(
                    replication_id=replication.replication_id,
                    scenario_id=scenario.scenario_id,
                    bank_kind=scenario.bank_kind,
                    success=succeeds,
                    stop_reason=(ClinicalStopReason.EFFICACY if succeeds else ClinicalStopReason.FINAL_FAILURE),
                    stop_look_index=2,
                    enrolled=enrolled,
                    events=256,
                    duration=3.0,
                    benefit_z=3.0 if succeeds else 0.0,
                )
            )
        return ClinicalDesignEngineOutput(
            package_version='1.0.2',
            runner_version='0.1.1',
            payload_sha256='2' * 64,
            benefit_sign_convention='positive_favors_experimental',
            outcomes=outcomes,
        )

    evaluator = ClinicalDesignEvaluator(cohort.bundle)
    low_mixture_enrollment = evaluator.score(cohort.reference_action, output(1_000))
    high_mixture_enrollment = evaluator.score(cohort.reference_action, output(5_400))

    assert low_mixture_enrollment.resource_efficiency_metrics.expected_enrollment_under_balanced_mixture < (
        high_mixture_enrollment.resource_efficiency_metrics.expected_enrollment_under_balanced_mixture
    )
    assert low_mixture_enrollment.efficiency == high_mixture_enrollment.efficiency
    assert low_mixture_enrollment.reward == high_mixture_enrollment.reward


def test_evaluator_rejects_forged_success_without_boundary_crossing() -> None:
    cohort = _cohort()
    output = _perfect_output(cohort)
    outcomes = list(output.outcomes)
    target_index = next(index for index, outcome in enumerate(outcomes) if outcome.bank_kind == BankKind.TARGET)
    outcomes[target_index] = outcomes[target_index].model_copy(update={'benefit_z': None})
    forged = output.model_copy(update={'outcomes': outcomes})

    with pytest.raises(ValueError, match='efficacy stop'):
        ClinicalDesignEvaluator(cohort.bundle).score(cohort.reference_action, forged)


def test_environment_reset_is_answerable_and_malformed_action_gets_penalty(
    tmp_path: Path,
) -> None:
    cohort = _cohort()
    environment = ClinicalDesignEnvironment(cohort.bundle, adapter=object())

    prompt = environment.reset()
    assert prompt['manifest_sha256'] == cohort.bundle.manifest_sha256
    assert prompt['observation_sha256'] == cohort.bundle.observation_sha256
    step = environment.step('{not-json', tmp_path)
    assert step.reward == -1.0
    assert step.done is True
    assert step.info['status'] == 'invalid'
