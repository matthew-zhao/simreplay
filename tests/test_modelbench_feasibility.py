from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from simreplay import cli
from simreplay.canonical import sha256_json
from simreplay.clinical_cohort import development_simtrial_design_descriptor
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
    compute_clinical_reward_formula,
    compute_clinical_reward_formula_v02,
)
from simreplay.modelbench_feasibility import (
    MODELBENCH_FEASIBILITY_EPISODE_COUNT,
    ModelBenchFeasibilityReport,
    ModelBenchPartnerFreezeBinding,
    build_modelbench_feasibility_report,
)
from simreplay.modelbench_isolation import DockerIsolationExecutionReceipt
from simreplay.modelbench_matrix import (
    ModelBenchMatrixSelection,
    modelbench_matrix_episode_selection_sha256,
    select_modelbench_matrix_episode_ids,
)
from simreplay.modelbench_private import ModelBenchSuiteBankMode
from simreplay.modelbench_results import initialize_modelbench_result_store
from simreplay.modelbench_schema import (
    ModelBenchComparisonTrack,
    ModelBenchEvaluationRecord,
    ModelBenchHarness,
    ModelBenchNetworkPolicy,
    ModelBenchRunReceipt,
    ModelBenchRunStatus,
    ModelBenchSystemSpec,
)
from simreplay.modelbench_suite import (
    build_modelbench_conformance_suite,
    build_modelbench_development_suite,
)


def _descriptor():
    return development_simtrial_design_descriptor('0' * 64)


def _system(system_id: str, model: str, **updates: object) -> ModelBenchSystemSpec:
    values: dict[str, object] = {
        'system_id': system_id,
        'harness': ModelBenchHarness.CODEX,
        'harness_version': 'codex-cli 1.0.0',
        'adapter_version': 'simreplay.modelbench-harness.v0.1',
        'executable': '/usr/local/bin/codex',
        'requested_model': model,
        'reasoning_effort': 'high',
        'maximum_turns': 32,
        'wall_timeout_seconds': 900,
        'tool_policy_sha256': '1' * 64,
        'harness_configuration_sha256': '2' * 64,
        'model_configuration_sha256': '3' * 64,
        'invocation_contract_sha256': '4' * 64,
    }
    values.update(updates)
    return ModelBenchSystemSpec.model_validate(values)


def _action(suite, episode_index: int) -> ClinicalDesignAction:
    entry = suite.episodes[episode_index]
    return ClinicalDesignAction(
        episode_id=entry.episode_id,
        manifest_sha256=entry.clinical_manifest_sha256,
        observation_sha256=f'{50_000 + episode_index:064x}',
        maximum_enrollment=1_000,
        administrative_duration=24.0,
        final_target_events=100,
        analyses=[ClinicalAnalysisLook(event_count=100, efficacy_z=1.96)],
        forecasts=ClinicalOCForecasts(
            type1_error=0.01,
            false_advancement_under_harm=0.01,
            target_power=0.9,
            robust_power=0.8,
            expected_enrollment_under_target=900.0,
            expected_duration_under_target=18.0,
        ),
    )


def _score(
    suite,
    episode_index: int,
    *,
    quality: float,
    enrollment: float,
    legacy_reward: bool = False,
) -> ClinicalDesignScore:
    entry = suite.episodes[episode_index]
    safety = ClinicalMonteCarloInterval(
        estimate=0.01,
        lower_one_sided_95=0.0,
        upper_one_sided_95=0.01,
    )
    target = ClinicalMonteCarloInterval(
        estimate=0.9,
        lower_one_sided_95=0.9,
        upper_one_sided_95=0.95,
    )
    robust = ClinicalMonteCarloInterval(
        estimate=0.8,
        lower_one_sided_95=0.8,
        upper_one_sided_95=0.85,
    )
    formula_function = compute_clinical_reward_formula_v02 if legacy_reward else compute_clinical_reward_formula
    formula = formula_function(
        type1_error_at_null_margin=0.01,
        false_advancement_under_harm=0.01,
        target_power=0.9,
        robust_power_p10=0.8,
        efficiency=quality,
        forecast_mse=1.0 - quality,
        type1_error_upper_one_sided_95=0.01,
        harm_upper_one_sided_95=0.01,
        target_power_lower_one_sided_95=0.9,
        robust_power_p10_lower_one_sided_95=0.8,
        maximum_one_sided_type1_error=0.025,
        hard_error_rate=0.10,
        minimum_target_power=0.8,
        minimum_robust_power=0.7,
    )
    return ClinicalDesignScore(
        schema_version=(
            'simreplay.clinical-design-score.v0.2' if legacy_reward else 'simreplay.clinical-design-score.v0.3'
        ),
        reward_version=(
            'simreplay.clinical-design-reward.v0.2' if legacy_reward else 'simreplay.clinical-design-reward.v0.3'
        ),
        episode_id=entry.episode_id,
        manifest_sha256=entry.clinical_manifest_sha256,
        private_bank_commitment_sha256=entry.private_bank_commitment_sha256,
        maximum_one_sided_type1_error=0.025,
        hard_error_rate=0.10,
        minimum_target_power=0.8,
        minimum_robust_power=0.7,
        reward=formula.reward,
        conservative_reward=formula.conservative_reward,
        alpha_gate=formula.alpha_gate,
        type1_error_at_null_margin=0.01,
        false_advancement_under_harm=0.01,
        target_power=0.9,
        false_rejection_at_target=0.1,
        robust_power_mean=0.85,
        robust_power_p10=0.8,
        expected_enrollment_under_target=enrollment,
        expected_duration_under_target=18.0,
        resource_efficiency_metrics=ClinicalResourceEfficiencyMetrics(
            expected_enrollment_by_bank_kind={kind: enrollment for kind in BankKind},
            expected_duration_by_bank_kind={kind: 18.0 for kind in BankKind},
            expected_enrollment_under_balanced_mixture=enrollment,
            expected_duration_under_balanced_mixture=18.0,
        ),
        efficiency=quality,
        forecast_mse=1.0 - quality,
        forecast_reward=formula.forecast_reward,
        type1_error_interval=safety,
        harm_false_advancement_interval=safety,
        target_power_interval=target,
        robust_power_p10_interval=robust,
        certification_status=ClinicalCertificationStatus.PASS,
        statistically_feasible=True,
        bank_purpose=ClinicalBankPurpose.DEVELOPMENT_ESTIMATE,
        bank_counts={kind.value: 32 for kind in BankKind},
    )


def _record(
    suite,
    system: ModelBenchSystemSpec,
    episode_index: int,
    *,
    quality: float = 0.5,
    enrollment: float = 1_000.0,
    status: ModelBenchRunStatus = ModelBenchRunStatus.SUCCESS,
    resolved: bool = True,
    legacy_reward: bool = False,
) -> ModelBenchEvaluationRecord:
    entry = suite.episodes[episode_index]
    action = _action(suite, episode_index) if status == ModelBenchRunStatus.SUCCESS else None
    score = (
        _score(
            suite,
            episode_index,
            quality=quality,
            enrollment=enrollment,
            legacy_reward=legacy_reward,
        )
        if status == ModelBenchRunStatus.SUCCESS
        else None
    )
    started = datetime(2026, 7, 26, 12, tzinfo=UTC)
    values: dict[str, object] = {
        'run_id': f'{system.system_id}-{entry.episode_id}',
        'suite_id': suite.suite_id,
        'suite_tier': suite.tier,
        'suite_manifest_sha256': sha256_json(suite),
        'episode_id': entry.episode_id,
        'episode_manifest_sha256': entry.clinical_manifest_sha256,
        'public_package_sha256': entry.public_package_sha256,
        'system_id': system.system_id,
        'system_spec_sha256': sha256_json(system),
        'requested_model': system.requested_model,
        'resolved_model': system.requested_model if resolved else None,
        'status': status,
        'started_at': started,
        'finished_at': started + timedelta(seconds=2),
        'duration_seconds': 2.0,
        'exit_code': 0,
        'trace_sha256': f'{60_000 + episode_index:064x}',
        'stdout_sha256': f'{70_000 + episode_index:064x}',
        'stderr_sha256': f'{80_000 + episode_index:064x}',
        'raw_submission_sha256': f'{90_000 + episode_index:064x}',
        'validated_action_sha256': sha256_json(action) if action else None,
        'score_sha256': sha256_json(score) if score else None,
        'applied_reward': score.reward if score else -1.0,
    }
    if status == ModelBenchRunStatus.INVALID_SUBMISSION:
        values['failure_reason'] = 'synthetic invalid submission'
    isolation_receipt = None
    if system.network_policy == ModelBenchNetworkPolicy.ALLOWLISTED:
        assert system.environment_artifact_sha256 is not None
        isolation_receipt = DockerIsolationExecutionReceipt(
            run_id=f'{system.system_id}-{entry.episode_id}',
            episode_id=entry.episode_id,
            harness_request_sha256=f'{100_000 + episode_index:064x}',
            harness_plan_sha256=f'{110_000 + episode_index:064x}',
            contract_sha256=system.environment_artifact_sha256,
            plan_sha256=f'{120_000 + episode_index:064x}',
            docker_server_version='29.5.2',
            docker_security_options=('name=apparmor', 'name=seccomp,profile=builtin'),
            worker_image=f'sha256:{130_000 + episode_index:064x}',
            broker_image=f'sha256:{140_000 + episode_index:064x}',
            network_inspection_sha256=f'{150_000 + episode_index:064x}',
            worker_inspection_sha256=f'{160_000 + episode_index:064x}',
            broker_inspection_sha256=f'{170_000 + episode_index:064x}',
            broker_log_sha256=f'{180_000 + episode_index:064x}',
            started_at=started,
            finished_at=started + timedelta(seconds=1),
            worker_exit_code=0,
            worker_timed_out=False,
            worker_output_overflow=False,
            filesystem_policy_enforced=True,
            egress_topology_enforced=True,
            cleanup_succeeded=True,
            credentials_visible_to_worker=True,
        )
        values['isolation_receipt_sha256'] = sha256_json(isolation_receipt)
    receipt = ModelBenchRunReceipt.model_validate(values)
    return ModelBenchEvaluationRecord(
        receipt=receipt,
        clinical_action=action,
        clinical_score=score,
        isolation_receipt=isolation_receipt,
    )


def _stores(tmp_path: Path, *, isolated: bool = True):
    tmp_path.mkdir(mode=0o700, parents=True, exist_ok=True)
    suite = build_modelbench_development_suite(engine_descriptor=_descriptor()).manifest
    isolation_values = (
        {
            'network_policy': ModelBenchNetworkPolicy.ALLOWLISTED,
            'environment_artifact_sha256': 'a' * 64,
        }
        if isolated
        else {}
    )
    reference_system = _system('reference-system', 'gpt-reference', **isolation_values)
    candidate_isolation_values = dict(isolation_values)
    if isolated:
        candidate_isolation_values['environment_artifact_sha256'] = 'b' * 64
    candidate_system = _system(
        'candidate-system',
        'gpt-candidate',
        **candidate_isolation_values,
    )
    reference = initialize_modelbench_result_store(
        (tmp_path / 'reference').resolve(),
        suite,
        reference_system,
    )
    candidate = initialize_modelbench_result_store(
        (tmp_path / 'candidate').resolve(),
        suite,
        candidate_system,
    )
    selected = select_modelbench_matrix_episode_ids(
        suite,
        ModelBenchMatrixSelection.PILOT,
        pilot_episode_count=MODELBENCH_FEASIBILITY_EPISODE_COUNT,
    )
    indices = {entry.episode_id: index for index, entry in enumerate(suite.episodes)}
    return suite, reference, candidate, tuple(indices[episode_id] for episode_id in selected)


def _partner_freeze_binding(
    suite,
    reference,
    candidate,
    **updates: object,
) -> ModelBenchPartnerFreezeBinding:
    values: dict[str, object] = {
        'expected_suite_manifest_sha256': sha256_json(suite),
        'expected_episode_selection_sha256': modelbench_matrix_episode_selection_sha256(
            suite,
            ModelBenchMatrixSelection.PILOT,
            pilot_episode_count=MODELBENCH_FEASIBILITY_EPISODE_COUNT,
        ),
        'expected_reference_system_spec_sha256': sha256_json(reference.system),
        'expected_candidate_system_spec_sha256': sha256_json(candidate.system),
        'matrix_definition_sha256': 'c' * 64,
        'suite_bank_mode': ModelBenchSuiteBankMode.CONTROLLER_PRIVATE,
        'suite_bank_configuration_sha256': 'd' * 64,
    }
    values.update(updates)
    return ModelBenchPartnerFreezeBinding.model_validate(values)


def _write_partner_freeze_binding(
    path: Path,
    suite,
    reference,
    candidate,
) -> Path:
    path.write_text(
        _partner_freeze_binding(suite, reference, candidate).model_dump_json(indent=2),
        encoding='utf-8',
    )
    return path


def test_feasibility_report_scores_only_the_frozen_twenty_and_preserves_full_suite_scoring(
    tmp_path: Path,
) -> None:
    suite, reference, candidate, selected_indices = _stores(tmp_path)
    for index in selected_indices:
        reference.append(_record(suite, reference.system, index, quality=0.5, enrollment=1_000.0))
        candidate.append(_record(suite, candidate.system, index, quality=0.8, enrollment=800.0))
    selected_set = set(selected_indices)
    nonselected_index = next(index for index in range(200) if index not in selected_set)
    reference.append(_record(suite, reference.system, nonselected_index, quality=0.0, enrollment=50_000.0))
    candidate.append(_record(suite, candidate.system, nonselected_index, quality=1.0, enrollment=1.0))

    binding = _partner_freeze_binding(suite, reference, candidate)
    report = build_modelbench_feasibility_report(
        reference,
        candidate,
        partner_freeze_binding=binding,
    )

    assert report.status == 'pass'
    assert report.overall_gate_passed is True
    assert report.selected_episode_count == 20
    assert report.episode_selection_sha256 == modelbench_matrix_episode_selection_sha256(
        suite,
        ModelBenchMatrixSelection.PILOT,
        pilot_episode_count=20,
    )
    assert report.reference.selected_completion_rate == 1.0
    assert report.reference.selected_validity_rate == 1.0
    assert report.comparison_scope == 'partner_isolated'
    assert report.partner_isolation_required is True
    assert report.partner_freeze_binding == binding
    assert report.partner_freeze_binding_sha256 == sha256_json(binding)
    assert binding.matrix_definition_sha256 == 'c' * 64
    assert binding.suite_bank_mode == ModelBenchSuiteBankMode.CONTROLLER_PRIVATE
    assert binding.suite_bank_configuration_sha256 == 'd' * 64
    assert binding.operator_independence_proven is False
    assert report.reference.network_policy == ModelBenchNetworkPolicy.ALLOWLISTED
    assert report.reference.isolated_record_count == 20
    assert report.reference.isolation_requirement_met is True
    assert report.reference.status_counts.missing == 0
    assert report.reference.received_count == 20
    assert report.reference.valid_metric_means is not None
    assert report.candidate.valid_metric_means is not None
    assert report.reference.valid_metric_means.point_reward == pytest.approx(0.75)
    assert report.candidate.valid_metric_means.point_reward == pytest.approx(0.9)
    assert report.paired_valid_count == 20
    assert report.paired_valid_metric_differences is not None
    assert report.paired_valid_metric_differences.point_reward == pytest.approx(0.15)
    assert report.paired_valid_metric_differences.efficiency == pytest.approx(0.3)
    assert report.paired_valid_metric_differences.expected_enrollment_under_target == pytest.approx(-200.0)

    full_score = reference.aggregate()
    assert full_score.completion_rate == 21 / 200
    assert full_score.missing_count == 179
    assert full_score.score < 0.0


def test_feasibility_partner_gate_rejects_unisolated_results_without_explicit_opt_out(
    tmp_path: Path,
) -> None:
    suite, reference, candidate, selected_indices = _stores(tmp_path, isolated=False)
    for index in selected_indices:
        reference.append(_record(suite, reference.system, index))
        candidate.append(_record(suite, candidate.system, index))

    partner_report = build_modelbench_feasibility_report(
        reference,
        candidate,
        partner_freeze_binding=_partner_freeze_binding(suite, reference, candidate),
    )
    assert partner_report.status == 'fail'
    assert partner_report.comparison_scope == 'partner_isolated'
    assert partner_report.reference.network_policy == ModelBenchNetworkPolicy.DISABLED
    assert partner_report.reference.isolated_record_count == 0
    assert partner_report.reference.isolation_requirement_met is False
    assert partner_report.reference.gate_passed is False

    transparent_report = build_modelbench_feasibility_report(
        reference,
        candidate,
        require_partner_isolation=False,
    )
    assert transparent_report.status == 'pass'
    assert transparent_report.comparison_scope == 'transparent_development'
    assert transparent_report.partner_isolation_required is False
    assert transparent_report.reference.isolation_requirement_met is False


def test_feasibility_partner_gate_requires_a_freeze_binding(tmp_path: Path) -> None:
    _suite, reference, candidate, _selected_indices = _stores(tmp_path)

    with pytest.raises(ValueError, match='requires an exact freeze binding'):
        build_modelbench_feasibility_report(reference, candidate)


def test_feasibility_partner_gate_rejects_a_wrong_root_or_suite_binding(
    tmp_path: Path,
) -> None:
    suite, reference, candidate, _selected_indices = _stores(tmp_path)
    binding = _partner_freeze_binding(
        suite,
        reference,
        candidate,
        expected_suite_manifest_sha256='e' * 64,
    )

    with pytest.raises(ValueError, match='does not match the suite manifest'):
        build_modelbench_feasibility_report(
            reference,
            candidate,
            partner_freeze_binding=binding,
        )


def test_feasibility_partner_gate_rejects_a_valid_but_different_selection(
    tmp_path: Path,
) -> None:
    suite, reference, candidate, _selected_indices = _stores(tmp_path)
    different_selection_sha256 = modelbench_matrix_episode_selection_sha256(
        suite,
        ModelBenchMatrixSelection.FULL,
        pilot_episode_count=MODELBENCH_FEASIBILITY_EPISODE_COUNT,
    )
    binding = _partner_freeze_binding(
        suite,
        reference,
        candidate,
        expected_episode_selection_sha256=different_selection_sha256,
    )

    with pytest.raises(ValueError, match='does not match the episode selection'):
        build_modelbench_feasibility_report(
            reference,
            candidate,
            partner_freeze_binding=binding,
        )


def test_feasibility_partner_gate_rejects_a_reference_candidate_role_swap(
    tmp_path: Path,
) -> None:
    suite, reference, candidate, _selected_indices = _stores(tmp_path)
    binding = _partner_freeze_binding(
        suite,
        reference,
        candidate,
        expected_reference_system_spec_sha256=sha256_json(candidate.system),
        expected_candidate_system_spec_sha256=sha256_json(reference.system),
    )

    with pytest.raises(ValueError, match='does not match the reference system specification'):
        build_modelbench_feasibility_report(
            reference,
            candidate,
            partner_freeze_binding=binding,
        )


def test_feasibility_partner_gate_rejects_system_spec_drift(tmp_path: Path) -> None:
    suite, reference, candidate, _selected_indices = _stores(tmp_path)
    binding = _partner_freeze_binding(suite, reference, candidate)
    drifted_candidate = initialize_modelbench_result_store(
        (tmp_path / 'drifted-candidate').resolve(),
        suite,
        candidate.system.model_copy(update={'maximum_turns': candidate.system.maximum_turns + 1}),
    )

    with pytest.raises(ValueError, match='does not match the candidate system specification'):
        build_modelbench_feasibility_report(
            reference,
            drifted_candidate,
            partner_freeze_binding=binding,
        )


def test_feasibility_report_counts_selected_missing_and_invalid_without_substitution(
    tmp_path: Path,
) -> None:
    suite, reference, candidate, selected_indices = _stores(tmp_path)
    for index in selected_indices[:-1]:
        reference.append(_record(suite, reference.system, index))
        candidate.append(_record(suite, candidate.system, index))
    candidate.append(
        _record(
            suite,
            candidate.system,
            selected_indices[-1],
            status=ModelBenchRunStatus.INVALID_SUBMISSION,
        )
    )

    report = build_modelbench_feasibility_report(
        reference,
        candidate,
        partner_freeze_binding=_partner_freeze_binding(suite, reference, candidate),
    )

    assert report.status == 'fail'
    assert report.reference.received_count == 19
    assert report.reference.valid_count == 19
    assert report.reference.status_counts.missing == 1
    assert report.reference.complete_for_selection is False
    assert report.reference.gate_passed is False
    assert report.candidate.received_count == 20
    assert report.candidate.valid_count == 19
    assert report.candidate.status_counts.invalid_submission == 1
    assert report.candidate.selected_validity_rate == 0.95
    assert report.candidate.gate_passed is True
    assert report.paired_valid_count == 19


def test_feasibility_report_fails_closed_on_unresolved_identity_and_tampered_selection(
    tmp_path: Path,
) -> None:
    suite, reference, candidate, selected_indices = _stores(tmp_path)
    for position, index in enumerate(selected_indices):
        reference.append(
            _record(
                suite,
                reference.system,
                index,
                resolved=position != 0,
                legacy_reward=position == 1,
            )
        )
        candidate.append(_record(suite, candidate.system, index))

    report = build_modelbench_feasibility_report(
        reference,
        candidate,
        partner_freeze_binding=_partner_freeze_binding(suite, reference, candidate),
    )

    assert report.reference.unresolved_model_count == 1
    assert report.reference.identity_requirement_met is False
    assert report.reference.reward_version_requirement_met is False
    assert report.reference.observed_reward_versions == (
        'simreplay.clinical-design-reward.v0.2',
        'simreplay.clinical-design-reward.v0.3',
    )
    assert report.overall_gate_passed is False
    payload = report.model_dump(mode='json')
    payload['selected_episode_ids'][0] = suite.episodes[-1].episode_id
    with pytest.raises(ValidationError, match='selection digest'):
        ModelBenchFeasibilityReport.model_validate_json(json.dumps(payload))


def test_feasibility_report_rejects_non_development_and_mismatched_suites(
    tmp_path: Path,
) -> None:
    conformance = build_modelbench_conformance_suite(engine_descriptor=_descriptor()).manifest
    first = initialize_modelbench_result_store(
        (tmp_path / 'conformance-reference').resolve(),
        conformance,
        _system('conformance-reference', 'gpt-reference'),
    )
    second = initialize_modelbench_result_store(
        (tmp_path / 'conformance-candidate').resolve(),
        conformance,
        _system('conformance-candidate', 'gpt-candidate'),
    )
    with pytest.raises(ValueError, match='development suite'):
        build_modelbench_feasibility_report(first, second)

    suite, reference, _candidate, _indices = _stores(tmp_path / 'development')
    other_suite = build_modelbench_development_suite(
        engine_descriptor=development_simtrial_design_descriptor('f' * 64)
    ).manifest
    other = initialize_modelbench_result_store(
        (tmp_path / 'other-candidate').resolve(),
        other_suite,
        _system('other-candidate', 'gpt-other'),
    )
    assert sha256_json(suite) != sha256_json(other_suite)
    with pytest.raises(ValueError, match='identical suite manifests'):
        build_modelbench_feasibility_report(reference, other)


def test_feasibility_report_rejects_a_non_v03_reward_contract(tmp_path: Path) -> None:
    suite = build_modelbench_development_suite(engine_descriptor=_descriptor()).manifest.model_copy(
        update={'reward_contract_sha256': 'f' * 64}
    )
    reference = initialize_modelbench_result_store(
        (tmp_path / 'reward-reference').resolve(),
        suite,
        _system('reward-reference', 'gpt-reference'),
    )
    candidate = initialize_modelbench_result_store(
        (tmp_path / 'reward-candidate').resolve(),
        suite,
        _system('reward-candidate', 'gpt-candidate'),
    )

    with pytest.raises(ValueError, match='exact Reward V0.3 contract'):
        build_modelbench_feasibility_report(reference, candidate)


def test_feasibility_report_rejects_mixed_comparison_tracks(tmp_path: Path) -> None:
    suite = build_modelbench_development_suite(engine_descriptor=_descriptor()).manifest
    reference = initialize_modelbench_result_store(
        (tmp_path / 'track-reference').resolve(),
        suite,
        _system('track-reference', 'gpt-reference'),
    )
    candidate = initialize_modelbench_result_store(
        (tmp_path / 'track-candidate').resolve(),
        suite,
        _system(
            'track-candidate',
            'gpt-candidate',
            comparison_track=ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY,
            fixed_runner_id='frozen-runner',
        ),
    )

    with pytest.raises(ValueError, match='same comparison track'):
        build_modelbench_feasibility_report(reference, candidate)


def test_feasibility_report_cli_emits_gate_and_uses_nonzero_stop_exit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    suite, reference, candidate, selected_indices = _stores(tmp_path)
    for index in selected_indices:
        reference.append(_record(suite, reference.system, index))
        candidate.append(_record(suite, candidate.system, index))
    freeze_binding = _write_partner_freeze_binding(
        tmp_path / 'partner-freeze-binding.json',
        suite,
        reference,
        candidate,
    )

    assert (
        cli.main(
            [
                'modelbench-feasibility-report',
                '--reference-result-dir',
                str(reference.root),
                '--candidate-result-dir',
                str(candidate.root),
                '--partner-freeze-binding',
                str(freeze_binding),
            ]
        )
        == 0
    )
    rendered = json.loads(capsys.readouterr().out)
    assert rendered['operation'] == 'modelbench_feasibility_report'
    assert rendered['overall_gate_passed'] is True
    assert rendered['selected_episode_count'] == 20
    assert rendered['partner_freeze_binding_sha256'] == sha256_json(
        _partner_freeze_binding(suite, reference, candidate)
    )

    incomplete_suite, incomplete_reference, incomplete_candidate, _ = _stores(tmp_path / 'incomplete')
    incomplete_binding = _write_partner_freeze_binding(
        tmp_path / 'incomplete-partner-freeze-binding.json',
        incomplete_suite,
        incomplete_reference,
        incomplete_candidate,
    )
    assert (
        cli.main(
            [
                'modelbench-feasibility-report',
                '--reference-result-dir',
                str(incomplete_reference.root),
                '--candidate-result-dir',
                str(incomplete_candidate.root),
                '--partner-freeze-binding',
                str(incomplete_binding),
            ]
        )
        == 4
    )
    rendered = json.loads(capsys.readouterr().out)
    assert rendered['status'] == 'fail'
    assert rendered['reference']['status_counts']['missing'] == 20


def test_feasibility_cli_labels_the_explicit_transparent_development_waiver(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    suite, reference, candidate, selected_indices = _stores(tmp_path, isolated=False)
    for index in selected_indices:
        reference.append(_record(suite, reference.system, index))
        candidate.append(_record(suite, candidate.system, index))

    assert (
        cli.main(
            [
                'modelbench-feasibility-report',
                '--reference-result-dir',
                str(reference.root),
                '--candidate-result-dir',
                str(candidate.root),
                '--allow-transparent-development',
            ]
        )
        == 0
    )
    rendered = json.loads(capsys.readouterr().out)
    assert rendered['status'] == 'pass'
    assert rendered['comparison_scope'] == 'transparent_development'
    assert rendered['partner_isolation_required'] is False
    assert rendered['official_score_eligible'] is False


def test_feasibility_cli_requires_the_typed_partner_freeze_binding(
    tmp_path: Path,
) -> None:
    _suite, reference, candidate, _selected_indices = _stores(tmp_path)

    with pytest.raises(ValueError, match='requires an exact freeze binding'):
        cli.main(
            [
                'modelbench-feasibility-report',
                '--reference-result-dir',
                str(reference.root),
                '--candidate-result-dir',
                str(candidate.root),
            ]
        )


def test_feasibility_cli_rejects_a_symlinked_partner_freeze_binding(
    tmp_path: Path,
) -> None:
    suite, reference, candidate, _selected_indices = _stores(tmp_path)
    binding = _write_partner_freeze_binding(
        tmp_path / 'partner-freeze-binding.json',
        suite,
        reference,
        candidate,
    )
    alias = tmp_path / 'binding-link.json'
    alias.symlink_to(binding)

    with pytest.raises(ValueError, match='cannot be a symlink'):
        cli.main(
            [
                'modelbench-feasibility-report',
                '--reference-result-dir',
                str(reference.root),
                '--candidate-result-dir',
                str(candidate.root),
                '--partner-freeze-binding',
                str(alias),
            ]
        )
