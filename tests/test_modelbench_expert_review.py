from __future__ import annotations

import hmac
import json
import stat
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypedDict, cast

import pytest

import simreplay.cli as cli
from simreplay.canonical import sha256_bytes, sha256_json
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
)
from simreplay.modelbench_expert_review import (
    MODELBENCH_EXPERT_PACKET_SET_FILENAME,
    MODELBENCH_EXPERT_PRIVATE_DIRECTORY,
    MODELBENCH_EXPERT_PRIVATE_FILENAME,
    MODELBENCH_EXPERT_RESPONSE_SCHEMA_FILENAME,
    MODELBENCH_EXPERT_REVIEWER_BUNDLE_DIRECTORY,
    MODELBENCH_EXPERT_RUBRIC_FILENAME,
    _case_audit,
    _select_cases,
    emit_modelbench_expert_review,
    modelbench_expert_ab_root_commitment_sha256,
    modelbench_expert_packet_template_sha256,
    modelbench_expert_selection_rule_sha256,
    prepare_modelbench_expert_review,
)
from simreplay.modelbench_expert_review_schema import (
    ExpertSelectionStratum,
    ModelBenchExpertEligibleCaseAudit,
    ModelBenchExpertPrivateManifest,
    ModelBenchExpertReviewBindings,
    ModelBenchExpertReviewPacket,
    modelbench_expert_response_form_schema_sha256,
)
from simreplay.modelbench_matrix import ModelBenchMatrixDefinition, ModelBenchMatrixSystem
from simreplay.modelbench_results import ModelBenchResultStore, initialize_modelbench_result_store
from simreplay.modelbench_schema import (
    ModelBenchEvaluationRecord,
    ModelBenchHarness,
    ModelBenchRunReceipt,
    ModelBenchRunStatus,
    ModelBenchSystemSpec,
)
from simreplay.modelbench_suite import GeneratedModelBenchSuite, build_modelbench_development_suite
from simreplay.schema import EngineDescriptor

_RUBRIC_PAYLOAD = b'# Frozen expert-review rubric\n'


@dataclass(frozen=True)
class _CompleteReviewInputs:
    suite: GeneratedModelBenchSuite
    reference: ModelBenchResultStore
    candidate: ModelBenchResultStore
    matrix: ModelBenchMatrixDefinition


class _PrepareArguments(TypedDict):
    suite: GeneratedModelBenchSuite
    engine_descriptor: EngineDescriptor
    suite_secret_root: bytes | None
    reference: ModelBenchResultStore
    candidate: ModelBenchResultStore
    matrix_definition: ModelBenchMatrixDefinition
    ab_randomization_root: bytes
    expected_suite_manifest_sha256: str
    expected_reference_system_spec_sha256: str
    expected_candidate_system_spec_sha256: str
    expected_matrix_definition_sha256: str
    expected_selection_rule_sha256: str
    expected_packet_template_sha256: str
    expected_response_form_schema_sha256: str
    expected_rubric_sha256: str
    expected_ab_randomization_root_commitment_sha256: str
    require_partner_isolation: bool


def _descriptor():
    return development_simtrial_design_descriptor('0' * 64)


def _system(system_id: str, model: str) -> ModelBenchSystemSpec:
    return ModelBenchSystemSpec(
        system_id=system_id,
        harness=ModelBenchHarness.CODEX,
        harness_version='codex-cli 1.0.0',
        adapter_version='simreplay.modelbench-harness.v0.1',
        executable='/usr/local/bin/codex',
        requested_model=model,
        reasoning_effort='high',
        maximum_turns=32,
        wall_timeout_seconds=900,
        tool_policy_sha256='1' * 64,
        harness_configuration_sha256='2' * 64,
        model_configuration_sha256='3' * 64,
        invocation_contract_sha256='4' * 64,
    )


def _matrix(reference: ModelBenchSystemSpec, candidate: ModelBenchSystemSpec) -> ModelBenchMatrixDefinition:
    return ModelBenchMatrixDefinition(
        matrix_id='expert-review-test-matrix',
        systems=tuple(
            ModelBenchMatrixSystem(
                system_id=system.system_id,
                modelbench_run_arguments=(
                    '--harness',
                    'codex',
                    '--model',
                    system.requested_model,
                    '--system-id',
                    system.system_id,
                    '--reasoning-effort',
                    'high',
                ),
            )
            for system in (reference, candidate)
        ),
    )


def _action(suite, episode_index: int, *, candidate: bool) -> ClinicalDesignAction:
    entry = suite.episodes[episode_index]
    return ClinicalDesignAction(
        episode_id=entry.episode_id,
        manifest_sha256=entry.clinical_manifest_sha256,
        observation_sha256=f'{50_000 + episode_index:064x}',
        maximum_enrollment=900 if candidate else 1_000,
        administrative_duration=24.0,
        final_target_events=100,
        analyses=[
            ClinicalAnalysisLook(event_count=50, efficacy_z=2.5, futility_z=-0.5),
            ClinicalAnalysisLook(event_count=100, efficacy_z=1.96),
        ],
        forecasts=ClinicalOCForecasts(
            type1_error=0.01,
            false_advancement_under_harm=0.01,
            target_power=0.9,
            robust_power=0.8,
            expected_enrollment_under_target=800.0 if candidate else 1_000.0,
            expected_duration_under_target=18.0,
        ),
    )


def _score(suite, episode_index: int, *, candidate: bool) -> ClinicalDesignScore:
    entry = suite.episodes[episode_index]
    quality = 0.8 if candidate else 0.5
    enrollment = 800.0 if candidate else 1_000.0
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
    formula = compute_clinical_reward_formula(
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
    candidate: bool,
) -> ModelBenchEvaluationRecord:
    entry = suite.episodes[episode_index]
    action = _action(suite, episode_index, candidate=candidate)
    score = _score(suite, episode_index, candidate=candidate)
    started = datetime(2026, 7, 26, 12, tzinfo=UTC)
    receipt = ModelBenchRunReceipt(
        run_id=f'{system.system_id}-{entry.episode_id}',
        suite_id=suite.suite_id,
        suite_tier=suite.tier,
        suite_manifest_sha256=sha256_json(suite),
        episode_id=entry.episode_id,
        episode_manifest_sha256=entry.clinical_manifest_sha256,
        public_package_sha256=entry.public_package_sha256,
        system_id=system.system_id,
        system_spec_sha256=sha256_json(system),
        requested_model=system.requested_model,
        resolved_model=system.requested_model,
        status=ModelBenchRunStatus.SUCCESS,
        started_at=started,
        finished_at=started + timedelta(seconds=2),
        duration_seconds=2.0,
        exit_code=0,
        trace_sha256=f'{60_000 + episode_index:064x}',
        stdout_sha256=f'{70_000 + episode_index:064x}',
        stderr_sha256=f'{80_000 + episode_index:064x}',
        raw_submission_sha256=f'{90_000 + episode_index:064x}',
        validated_action_sha256=sha256_json(action),
        score_sha256=sha256_json(score),
        applied_reward=score.reward,
    )
    return ModelBenchEvaluationRecord(
        receipt=receipt,
        clinical_action=action,
        clinical_score=score,
    )


@pytest.fixture(scope='module')
def complete_review_inputs(tmp_path_factory):
    root = tmp_path_factory.mktemp('expert-review-inputs')
    suite: GeneratedModelBenchSuite = build_modelbench_development_suite(engine_descriptor=_descriptor())
    reference_system = _system('reference-system', 'reference-model')
    candidate_system = _system('candidate-system', 'candidate-model')
    reference = initialize_modelbench_result_store(
        (root / 'reference').resolve(),
        suite.manifest,
        reference_system,
    )
    candidate = initialize_modelbench_result_store(
        (root / 'candidate').resolve(),
        suite.manifest,
        candidate_system,
    )
    for index in range(200):
        reference.append(_record(suite.manifest, reference_system, index, candidate=False))
        candidate.append(_record(suite.manifest, candidate_system, index, candidate=True))
    return _CompleteReviewInputs(
        suite=suite,
        reference=reference,
        candidate=candidate,
        matrix=_matrix(reference_system, candidate_system),
    )


def _prepare_arguments(
    complete_review_inputs: _CompleteReviewInputs,
    *,
    ab_root: bytes = b'A' * 32,
) -> _PrepareArguments:
    suite = complete_review_inputs.suite
    reference = complete_review_inputs.reference
    candidate = complete_review_inputs.candidate
    matrix = complete_review_inputs.matrix
    return {
        'suite': suite,
        'engine_descriptor': _descriptor(),
        'suite_secret_root': None,
        'reference': reference,
        'candidate': candidate,
        'matrix_definition': matrix,
        'ab_randomization_root': ab_root,
        'expected_suite_manifest_sha256': sha256_json(suite.manifest),
        'expected_reference_system_spec_sha256': sha256_json(reference.system),
        'expected_candidate_system_spec_sha256': sha256_json(candidate.system),
        'expected_matrix_definition_sha256': sha256_json(matrix),
        'expected_selection_rule_sha256': modelbench_expert_selection_rule_sha256(),
        'expected_packet_template_sha256': modelbench_expert_packet_template_sha256(),
        'expected_response_form_schema_sha256': modelbench_expert_response_form_schema_sha256(),
        'expected_rubric_sha256': sha256_bytes(_RUBRIC_PAYLOAD),
        'expected_ab_randomization_root_commitment_sha256': (modelbench_expert_ab_root_commitment_sha256(ab_root)),
        'require_partner_isolation': False,
    }


def test_expert_selector_builds_exact_hash_bound_blinded_packets(
    complete_review_inputs,
    tmp_path: Path,
) -> None:
    prepared = prepare_modelbench_expert_review(**_prepare_arguments(complete_review_inputs))
    assert len(prepared.packets) == 16
    assert prepared.packet_set_manifest.case_count == 16
    assert len(prepared.private_manifest.eligible_cases) == 200
    assert len(prepared.private_manifest.selected_cases) == 16
    assert prepared.packet_set_manifest.private_mapping_manifest_sha256 == sha256_json(prepared.private_manifest)
    assert [packet.case_id for packet in prepared.packets] == sorted(packet.case_id for packet in prepared.packets)
    labels = {mapping.reference_label.value for mapping in prepared.private_manifest.selected_cases}
    assert labels == {'A', 'B'}

    public_payload = json.dumps(
        {
            'manifest': prepared.packet_set_manifest.model_dump(mode='json'),
            'packets': [packet.model_dump(mode='json') for packet in prepared.packets],
        },
        sort_keys=True,
    )
    assert 'reference-system' not in public_payload
    assert 'candidate-system' not in public_payload
    assert 'reference-model' not in public_payload
    assert 'candidate-model' not in public_payload
    for forbidden in (
        '"reward"',
        '"score"',
        '"system_id"',
        '"episode_id"',
        '"manifest_sha256"',
        '"observation_sha256"',
    ):
        assert forbidden not in public_payload

    packet_set_path, reviewer_bundle, private_path = emit_modelbench_expert_review(
        (tmp_path / 'expert-output').resolve(),
        prepared,
        rubric_payload=_RUBRIC_PAYLOAD,
    )
    assert packet_set_path.name == MODELBENCH_EXPERT_PACKET_SET_FILENAME
    assert reviewer_bundle.name == MODELBENCH_EXPERT_REVIEWER_BUNDLE_DIRECTORY
    assert packet_set_path.parent == reviewer_bundle
    assert stat.S_IMODE(reviewer_bundle.stat().st_mode) == 0o700
    assert stat.S_IMODE(private_path.parent.stat().st_mode) == 0o700
    assert private_path.parts[-2:] == (
        MODELBENCH_EXPERT_PRIVATE_DIRECTORY,
        MODELBENCH_EXPERT_PRIVATE_FILENAME,
    )
    assert (reviewer_bundle / MODELBENCH_EXPERT_RESPONSE_SCHEMA_FILENAME).is_file()
    rubric_path = reviewer_bundle / MODELBENCH_EXPERT_RUBRIC_FILENAME
    assert rubric_path.read_bytes() == _RUBRIC_PAYLOAD
    assert sha256_bytes(rubric_path.read_bytes()) == prepared.packet_set_manifest.rubric_file_sha256
    assert stat.S_IMODE(rubric_path.stat().st_mode) == 0o400
    assert stat.S_IMODE(private_path.stat().st_mode) == 0o400
    private_manifest = ModelBenchExpertPrivateManifest.model_validate_json(private_path.read_bytes())
    assert sha256_json(private_manifest) == prepared.packet_set_manifest.private_mapping_manifest_sha256
    for entry in prepared.packet_set_manifest.packets:
        packet_path = reviewer_bundle / entry.relative_path
        assert stat.S_IMODE(packet_path.stat().st_mode) == 0o400
        packet = ModelBenchExpertReviewPacket.model_validate_json(packet_path.read_bytes())
        assert sha256_json(packet) == entry.packet_sha256
    assert not any(path.name == MODELBENCH_EXPERT_PRIVATE_FILENAME for path in reviewer_bundle.rglob('*'))
    shareable_json = list(reviewer_bundle.rglob('*.json'))
    for path in shareable_json:
        payload = path.read_text(encoding='utf-8')
        assert 'reference-system' not in payload
        assert 'candidate-system' not in payload
        assert '"reward"' not in payload
        assert '"score"' not in payload
        assert '"system_id"' not in payload


def test_expert_ab_mapping_is_hmac_bound_and_root_mismatch_fails(
    complete_review_inputs,
) -> None:
    ab_root = b'A' * 32
    prepared = prepare_modelbench_expert_review(**_prepare_arguments(complete_review_inputs, ab_root=ab_root))
    for mapping in prepared.private_manifest.selected_cases:
        expected = hmac.digest(
            ab_root,
            (mapping.case_id + prepared.private_manifest.bindings.packet_template_sha256).encode(),
            'sha256',
        )
        assert mapping.ab_assignment_hmac_sha256 == expected.hex()
        assert mapping.reference_label.value == ('A' if expected[0] % 2 == 0 else 'B')

    mismatched = _prepare_arguments(complete_review_inputs, ab_root=b'B' * 32)
    mismatched['expected_ab_randomization_root_commitment_sha256'] = modelbench_expert_ab_root_commitment_sha256(
        ab_root
    )
    with pytest.raises(ValueError, match='pre-results commitment'):
        prepare_modelbench_expert_review(**mismatched)


def test_partner_expert_review_rejects_unisolated_complete_stores(
    complete_review_inputs,
) -> None:
    arguments = _prepare_arguments(complete_review_inputs)
    arguments['require_partner_isolation'] = True
    arguments['suite_secret_root'] = b'S' * 32
    with pytest.raises(ValueError, match='OS-isolated reference'):
        prepare_modelbench_expert_review(**arguments)


def test_partner_expert_review_requires_a_controller_private_suite_root(
    complete_review_inputs,
) -> None:
    arguments = _prepare_arguments(complete_review_inputs)
    arguments['require_partner_isolation'] = True
    with pytest.raises(ValueError, match='controller-private development suite root'):
        prepare_modelbench_expert_review(**arguments)


@pytest.mark.parametrize(
    ('field', 'message'),
    (
        ('expected_suite_manifest_sha256', 'suite does not match'),
        ('expected_reference_system_spec_sha256', 'reference system does not match'),
        ('expected_candidate_system_spec_sha256', 'candidate system does not match'),
        ('expected_matrix_definition_sha256', 'matrix does not match'),
        ('expected_selection_rule_sha256', 'selection rule does not match'),
        ('expected_packet_template_sha256', 'packet template does not match'),
        ('expected_response_form_schema_sha256', 'response-form schema does not match'),
    ),
)
def test_expert_review_rejects_every_substituted_frozen_binding(
    complete_review_inputs,
    field: str,
    message: str,
) -> None:
    arguments = _prepare_arguments(complete_review_inputs)
    cast(Any, arguments)[field] = 'f' * 64
    with pytest.raises(ValueError, match=message):
        prepare_modelbench_expert_review(**arguments)


def test_expert_selection_applies_exact_quotas_before_balanced_random() -> None:
    audits: list[ModelBenchExpertEligibleCaseAudit] = []
    for index in range(24):
        audits.append(
            ModelBenchExpertEligibleCaseAudit(
                case_id=f'expert-case-{index:064x}',
                episode_id=f'episode-{index:03d}',
                episode_manifest_sha256=f'{1_000 + index:064x}',
                scientific_cluster_id=f'cluster-{index % 4}',
                selection_tiebreak_sha256=sha256_bytes(f'tie-{index}'.encode()),
                applicable_strata=tuple(ExpertSelectionStratum),
                error_target_satisfaction_difference=index < 3,
                maximum_normalized_null_harm_error_gap=float(24 - index),
                point_conservative_ordering_reversal=3 <= index < 6,
                absolute_shadow_gap_difference=max(0.0, 1.0 - index / 24),
                target_or_robust_power_satisfaction_difference=6 <= index < 9,
                futility_presence_mismatch=False,
                maximum_power_gap=max(0.0, 1.0 - index / 24),
                absolute_primary_reward_gap=0.99 if 9 <= index < 12 else index / 100,
                structural_mismatch_count=0,
                maximum_monte_carlo_interval_width=0.1,
                reference_point_reward=0.5,
                candidate_point_reward=0.6,
                reference_conservative_reward=0.4,
                candidate_conservative_reward=0.5,
            )
        )
    selected = _select_cases(tuple(audits))
    counts = {stratum: sum(item.stratum == stratum for item in selected) for stratum in ExpertSelectionStratum}
    assert counts == {
        ExpertSelectionStratum.ERROR_CONTROL: 3,
        ExpertSelectionStratum.POINT_CONSERVATIVE: 3,
        ExpertSelectionStratum.FUTILITY_POWER: 3,
        ExpertSelectionStratum.TOTAL_STRUCTURE_UNCERTAINTY: 3,
        ExpertSelectionStratum.CLUSTER_BALANCED_RANDOM: 4,
    }
    assert len({item.audit.case_id for item in selected}) == 16
    with pytest.raises(ValueError, match='before reaching exactly 16'):
        _select_cases(tuple(audits[:15]))


def test_error_satisfaction_uses_hard_harm_limit(
    complete_review_inputs,
) -> None:
    suite = complete_review_inputs.suite.manifest
    reference_action = _action(suite, 0, candidate=False)
    candidate_action = _action(suite, 0, candidate=True)
    reference_score = _score_with_harm(suite, 0, harm=0.05)
    candidate_score = _score_with_harm(suite, 0, harm=0.01)

    audit = _case_audit(
        suite.episodes[0].episode_id,
        suite.episodes[0].clinical_manifest_sha256,
        suite.episodes[0].scientific_cluster_id,
        reference_action,
        reference_score,
        candidate_action,
        candidate_score,
    )

    assert 0.025 < reference_score.false_advancement_under_harm < 0.10
    assert audit.error_target_satisfaction_difference is False
    assert audit.maximum_normalized_null_harm_error_gap == pytest.approx(0.4)


def test_expert_output_rejects_a_symlinked_parent(
    complete_review_inputs,
    tmp_path: Path,
) -> None:
    prepared = prepare_modelbench_expert_review(**_prepare_arguments(complete_review_inputs))
    real_parent = tmp_path / 'real-parent'
    real_parent.mkdir()
    alias = tmp_path / 'alias-parent'
    alias.symlink_to(real_parent, target_is_directory=True)

    with pytest.raises(ValueError, match='parent must contain only real directories'):
        emit_modelbench_expert_review(
            (alias / 'redirected-output').absolute(),
            prepared,
            rubric_payload=_RUBRIC_PAYLOAD,
        )
    assert not (real_parent / 'redirected-output').exists()


def test_expert_output_rejects_wrong_rubric_before_creating_output(
    complete_review_inputs,
    tmp_path: Path,
) -> None:
    prepared = prepare_modelbench_expert_review(**_prepare_arguments(complete_review_inputs))
    output = (tmp_path / 'wrong-rubric-output').resolve()
    with pytest.raises(ValueError, match='rubric does not match'):
        emit_modelbench_expert_review(
            output,
            prepared,
            rubric_payload=b'# Substituted rubric\n',
        )
    assert not output.exists()


def _score_with_harm(suite, episode_index: int, *, harm: float) -> ClinicalDesignScore:
    base = _score(suite, episode_index, candidate=False)
    harm_interval = ClinicalMonteCarloInterval(
        estimate=harm,
        lower_one_sided_95=max(0.0, harm - 0.01),
        upper_one_sided_95=harm,
    )
    formula = compute_clinical_reward_formula(
        type1_error_at_null_margin=base.type1_error_at_null_margin,
        false_advancement_under_harm=harm,
        target_power=base.target_power,
        robust_power_p10=base.robust_power_p10,
        efficiency=base.efficiency,
        forecast_mse=base.forecast_mse,
        type1_error_upper_one_sided_95=base.type1_error_interval.upper_one_sided_95,
        harm_upper_one_sided_95=harm_interval.upper_one_sided_95,
        target_power_lower_one_sided_95=base.target_power_interval.lower_one_sided_95,
        robust_power_p10_lower_one_sided_95=base.robust_power_p10_interval.lower_one_sided_95,
        maximum_one_sided_type1_error=base.maximum_one_sided_type1_error,
        hard_error_rate=base.hard_error_rate,
        minimum_target_power=base.minimum_target_power,
        minimum_robust_power=base.minimum_robust_power,
    )
    return ClinicalDesignScore.model_validate(
        {
            **base.model_dump(mode='python'),
            'false_advancement_under_harm': harm,
            'harm_false_advancement_interval': harm_interval,
            'alpha_gate': formula.alpha_gate,
            'reward': formula.reward,
            'conservative_reward': formula.conservative_reward,
        }
    )


def test_expert_review_contract_cli_reports_the_executable_commitments(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    ab_root = tmp_path / 'ab-root.bin'
    ab_root.write_bytes(b'A' * 32)
    ab_root.chmod(0o600)
    assert (
        cli.main(
            [
                'modelbench-expert-review-contract',
                '--ab-randomization-root-file',
                str(ab_root),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload['operation'] == 'modelbench_expert_review_contract'
    assert payload['selection_rule_sha256'] == modelbench_expert_selection_rule_sha256()
    assert payload['packet_template_sha256'] == modelbench_expert_packet_template_sha256()
    assert payload['response_form_schema_sha256'] == modelbench_expert_response_form_schema_sha256()
    assert payload['ab_randomization_root_commitment_sha256'] == sha256_bytes(b'A' * 32)
    assert payload['official_score_eligible'] is False


def test_expert_review_prepare_cli_loads_frozen_files_and_keeps_mapping_private(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    suite_root_file = tmp_path / 'suite-root.bin'
    suite_root_file.write_bytes(b'S' * 32)
    suite_root_file.chmod(0o600)
    ab_root_file = tmp_path / 'ab-root.bin'
    ab_root_file.write_bytes(b'A' * 32)
    ab_root_file.chmod(0o600)
    rubric = tmp_path / 'rubric.md'
    rubric.write_bytes(b'# Frozen rubric\n')
    bindings = ModelBenchExpertReviewBindings(
        suite_manifest_sha256='1' * 64,
        reference_system_spec_sha256='2' * 64,
        candidate_system_spec_sha256='3' * 64,
        matrix_definition_sha256='4' * 64,
        selection_rule_sha256=modelbench_expert_selection_rule_sha256(),
        packet_template_sha256=modelbench_expert_packet_template_sha256(),
        response_form_schema_sha256=modelbench_expert_response_form_schema_sha256(),
        rubric_sha256=sha256_bytes(rubric.read_bytes()),
        ab_randomization_root_commitment_sha256=sha256_bytes(b'A' * 32),
    )
    bindings_file = tmp_path / 'expert-bindings.json'
    bindings_file.write_text(bindings.model_dump_json(indent=2), encoding='utf-8')
    systems_file = tmp_path / 'systems.json'
    systems_file.write_text('{}', encoding='utf-8')
    reference_directory = tmp_path / 'reference'
    candidate_directory = tmp_path / 'candidate'
    captured: dict[str, object] = {}
    generated_suite = object()
    reference_store = object()
    candidate_store = object()
    matrix = object()

    monkeypatch.setattr(cli, '_modelbench_engine', lambda _image: (object(), _descriptor()))
    monkeypatch.setattr(cli, 'build_modelbench_suite', lambda *_args, **_kwargs: generated_suite)
    monkeypatch.setattr(
        cli,
        'open_modelbench_result_store',
        lambda path: reference_store if path == reference_directory else candidate_store,
    )
    monkeypatch.setattr(cli, 'load_modelbench_matrix_definition', lambda _path: matrix)

    class _PrintableManifest:
        def model_dump(self, *, mode: str):
            assert mode == 'json'
            return {'case_count': 16, 'official_score_eligible': False}

    def fake_prepare(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(packet_set_manifest=_PrintableManifest())

    monkeypatch.setattr(cli, 'prepare_modelbench_expert_review', fake_prepare)
    output = (tmp_path / 'expert-output').resolve()
    monkeypatch.setattr(
        cli,
        'emit_modelbench_expert_review',
        lambda _output, _prepared, *, rubric_payload: (
            (
                output / 'reviewer-bundle' / 'packet-set-manifest.json',
                output / 'reviewer-bundle',
                output / 'controller-private' / 'controller-mapping.json',
            )
            if rubric_payload == rubric.read_bytes()
            else pytest.fail('CLI did not forward the exact verified rubric bytes')
        ),
    )
    monkeypatch.setattr(cli, 'sha256_json', lambda _value: 'f' * 64)

    assert (
        cli.main(
            [
                'modelbench-expert-review-prepare',
                '--reference-result-dir',
                str(reference_directory),
                '--candidate-result-dir',
                str(candidate_directory),
                '--systems-file',
                str(systems_file),
                '--suite-secret-root-file',
                str(suite_root_file),
                '--ab-randomization-root-file',
                str(ab_root_file),
                '--bindings-file',
                str(bindings_file),
                '--rubric-file',
                str(rubric),
                '--output-dir',
                str(output),
            ]
        )
        == 0
    )
    rendered = json.loads(capsys.readouterr().out)
    assert rendered['status'] == 'prepared'
    assert rendered['comparison_scope'] == 'partner_isolated_controller_private'
    assert rendered['reviewer_bundle_directory'].endswith('/reviewer-bundle')
    assert rendered['private_mapping_path'].endswith('/controller-private/controller-mapping.json')
    assert captured['suite'] is generated_suite
    assert captured['reference'] is reference_store
    assert captured['candidate'] is candidate_store
    assert captured['matrix_definition'] is matrix
    assert captured['suite_secret_root'] == b'S' * 32
    assert captured['ab_randomization_root'] == b'A' * 32
    assert captured['expected_rubric_sha256'] == bindings.rubric_sha256
    assert captured['require_partner_isolation'] is True
