import pytest
from pydantic import ValidationError

from simreplay.canonical import sha256_bytes, sha256_json
from simreplay.cimmsim_task_schema import (
    CIMMSIM_OPEN_SET_BANK_ID,
    CIMMSIM_OPEN_SET_DEVELOPMENT_TASK_COUNT,
    CImmSimOpenSetAction,
    CImmSimOpenSetTaskBankManifest,
    CImmSimRegionForecast,
    CImmSimRegionNomination,
    build_cimmsim_open_set_development_task,
    build_cimmsim_open_set_development_tasks,
    build_cimmsim_open_set_task_bank_manifest,
    load_verified_cimmsim_fasta_artifacts,
    validate_cimmsim_open_set_action,
)


def test_open_set_task_uses_real_frozen_artifact_without_candidate_menu() -> None:
    bundle = build_cimmsim_open_set_development_task()
    bundle.validate_integrity()
    antigen = bundle.observation.antigens[0]

    assert bundle.observation.candidate_menu_provided is False
    assert bundle.observation.reward_eligible is False
    assert bundle.task_spec.simulator_labels_available is False
    assert bundle.task_spec.engine_build_id is None
    assert len(antigen.amino_acid_sequence) == antigen.amino_acid_length
    assert antigen.amino_acid_sequence.startswith('MFVFLVLLPLVSSQCV')


def test_open_set_development_bank_is_balanced_unique_and_unscored() -> None:
    tasks = build_cimmsim_open_set_development_tasks()
    manifest = build_cimmsim_open_set_task_bank_manifest(tasks)

    assert len(tasks) == CIMMSIM_OPEN_SET_DEVELOPMENT_TASK_COUNT == 50
    assert manifest.bank_id == CIMMSIM_OPEN_SET_BANK_ID
    assert manifest.task_ids[0] == 'cimmsim-sars2-spike-open-set-dev-001'
    assert manifest.task_ids[-1] == 'cimmsim-sars2-spike-open-set-dev-050'
    assert len(set(manifest.task_ids)) == 50
    assert len(set(manifest.task_spec_sha256s)) == 50
    assert len(manifest.response_profile_ids) == 5
    assert len(manifest.protocol_profile_ids) == 10
    assert {task.observation.response_profile_id for task in tasks} == set(manifest.response_profile_ids)
    assert {task.observation.protocol_profile_id for task in tasks} == set(manifest.protocol_profile_ids)
    for response_profile_id in manifest.response_profile_ids:
        assert sum(task.observation.response_profile_id == response_profile_id for task in tasks) == 10
    for protocol_profile_id in manifest.protocol_profile_ids:
        assert sum(task.observation.protocol_profile_id == protocol_profile_id for task in tasks) == 5
    assert all(task.observation.candidate_menu_provided is False for task in tasks)
    assert all(task.observation.scientific_calibration_claim is False for task in tasks)
    assert all(task.observation.reward_eligible is False for task in tasks)
    assert all(task.task_spec.simulator_labels_available is False for task in tasks)


def test_task_bank_manifest_rejects_empty_or_mutated_custom_banks() -> None:
    tasks = build_cimmsim_open_set_development_tasks()

    with pytest.raises(ValueError, match='exactly 50 tasks'):
        build_cimmsim_open_set_task_bank_manifest(())

    mutated_observation = tasks[0].observation.model_copy(update={'response_profile_id': 'mhc-i-open-set'})
    mutated_spec = tasks[0].task_spec.model_copy(update={'observation_sha256': sha256_json(mutated_observation)})
    mutated_bundle = type(tasks[0])(task_spec=mutated_spec, observation=mutated_observation)
    with pytest.raises(ValueError, match='frozen balanced 5 x 10'):
        build_cimmsim_open_set_task_bank_manifest((mutated_bundle, *tasks[1:]))


def test_task_bank_manifest_types_and_binds_balanced_assignments() -> None:
    manifest = build_cimmsim_open_set_task_bank_manifest()

    payload = manifest.model_dump()
    payload['task_spec_sha256s'] = ('not-a-sha256', *payload['task_spec_sha256s'][1:])
    with pytest.raises(ValidationError):
        CImmSimOpenSetTaskBankManifest.model_validate(payload)

    payload = manifest.model_dump()
    payload['task_response_profile_ids'] = (
        payload['task_response_profile_ids'][1],
        *payload['task_response_profile_ids'][1:],
    )
    with pytest.raises(ValidationError, match='ten tasks per response profile'):
        CImmSimOpenSetTaskBankManifest.model_validate(payload)

    payload = manifest.model_dump()
    payload['task_ids'] = (payload['task_ids'][1], payload['task_ids'][0], *payload['task_ids'][2:])
    with pytest.raises(ValidationError, match='frozen development order'):
        CImmSimOpenSetTaskBankManifest.model_validate(payload)


def test_frozen_fasta_loader_verifies_model_visible_payload() -> None:
    bundle = build_cimmsim_open_set_development_task()

    artifacts = load_verified_cimmsim_fasta_artifacts(bundle)

    assert set(artifacts) == {'sars2-spike-wuhan-hu-1'}
    assert artifacts['sars2-spike-wuhan-hu-1'].startswith('>sp|P0DTC2|SPIKE_SARS2')
    assert sha256_bytes(artifacts['sars2-spike-wuhan-hu-1'].encode('ascii')) == (
        bundle.observation.antigens[0].fasta_sha256
    )


def test_arbitrary_valid_region_nomination_passes_open_set_contract() -> None:
    bundle = build_cimmsim_open_set_development_task()
    action = CImmSimOpenSetAction(
        task_id=bundle.task_spec.task_id,
        task_spec_sha256=bundle.task_spec_sha256,
        observation_sha256=bundle.observation_sha256,
        nominations=(
            CImmSimRegionNomination(
                nomination_id='free-form-region-001',
                protein_id='sars2-spike-wuhan-hu-1',
                start_residue_1_based=300,
                end_residue_1_based_inclusive=318,
                response_channels=('mhc_i_cd8', 'mhc_ii_cd4'),
                forecast=CImmSimRegionForecast(
                    simulator_epitope_probability=0.5,
                    relative_response_magnitude=0.5,
                    predicted_peak_step=120,
                ),
                rationale='Open-set interface conformance example, not a biological claim.',
            ),
        ),
    )

    validate_cimmsim_open_set_action(bundle, action)


def test_region_beyond_frozen_antigen_is_rejected() -> None:
    bundle = build_cimmsim_open_set_development_task()
    action = CImmSimOpenSetAction(
        task_id=bundle.task_spec.task_id,
        task_spec_sha256=bundle.task_spec_sha256,
        observation_sha256=bundle.observation_sha256,
        nominations=(
            CImmSimRegionNomination(
                nomination_id='out-of-range',
                protein_id='sars2-spike-wuhan-hu-1',
                start_residue_1_based=1_270,
                end_residue_1_based_inclusive=1_300,
                response_channels=('b_cell',),
                forecast=CImmSimRegionForecast(
                    simulator_epitope_probability=0.5,
                    relative_response_magnitude=0.5,
                ),
                rationale='Bounds test.',
            ),
        ),
    )

    with pytest.raises(ValueError, match='beyond the frozen antigen'):
        validate_cimmsim_open_set_action(bundle, action)
