from pathlib import Path

import pytest

from simreplay.canonical import sha256_file
from simreplay.cimmsim_task_schema import (
    CImmSimOpenSetAction,
    CImmSimRegionForecast,
    CImmSimRegionNomination,
    build_cimmsim_open_set_development_task,
    validate_cimmsim_open_set_action,
)


def test_open_set_task_uses_real_frozen_artifact_without_candidate_menu() -> None:
    bundle = build_cimmsim_open_set_development_task()
    bundle.validate_integrity()
    antigen = bundle.observation.antigens[0]
    root = Path(__file__).parents[1]

    assert bundle.observation.candidate_menu_provided is False
    assert bundle.observation.reward_eligible is False
    assert bundle.task_spec.simulator_labels_available is False
    assert bundle.task_spec.engine_build_id is None
    assert sha256_file(root / antigen.frozen_artifact_path) == antigen.fasta_sha256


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
