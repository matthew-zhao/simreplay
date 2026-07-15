from __future__ import annotations

import inspect
import json

import pytest

from simreplay.canonical import sha256_json
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.clinical_design import validate_clinical_action
from simreplay.clinical_design_schema import ClinicalDesignBundle
from simreplay.modelbench_baselines import (
    BaselineInformationAccess,
    ModelBenchBaselineId,
    aggressive_multilook_policy,
    deterministic_random_valid_policy,
    minimum_resource_policy,
    modelbench_baseline_policies,
    public_conservative_policy,
    public_historical_reference_policy,
    strip_private_clinical_bundle,
)
from simreplay.modelbench_clinical import build_modelbench_clinical_episode, build_modelbench_development_specs


def _episode(index: int = 0):
    return build_modelbench_clinical_episode(
        build_modelbench_development_specs()[index],
        engine_descriptor=development_simtrial_design_descriptor('0' * 64),
        replications_per_scenario=1,
    )


def test_private_bundle_is_rejected_and_explicit_strip_removes_every_private_payload() -> None:
    episode = _episode()
    private_bundle = episode.cohort.bundle

    with pytest.raises(ValueError, match='private world bank'):
        public_conservative_policy(private_bundle)

    public_bundle = strip_private_clinical_bundle(private_bundle)
    assert public_bundle.private_bank is None
    assert public_bundle.private_bank_key is None
    assert public_bundle.private_seed_root is None
    public_bundle.validate_integrity()
    public_conservative_policy(public_bundle)


def test_all_baseline_entry_points_accept_only_a_public_bundle_and_return_valid_actions() -> None:
    public_bundle = strip_private_clinical_bundle(_episode().cohort.bundle)
    policies = modelbench_baseline_policies()

    assert set(policies) == set(ModelBenchBaselineId)
    for policy_id, policy in policies.items():
        signature = inspect.signature(policy)
        first = next(iter(signature.parameters.values()))
        assert first.name == 'bundle'
        result = policy(public_bundle)
        assert result.metadata.policy_id == policy_id
        assert result.action.episode_id == public_bundle.manifest.episode_id
        validate_clinical_action(public_bundle, result.action)


def test_baselines_are_deterministic_and_materially_diverse() -> None:
    public_bundle = strip_private_clinical_bundle(_episode().cohort.bundle)
    policies = modelbench_baseline_policies()
    first = {policy_id: policy(public_bundle) for policy_id, policy in policies.items()}
    second = {policy_id: policy(public_bundle) for policy_id, policy in policies.items()}

    assert {policy_id: result.action_sha256 for policy_id, result in first.items()} == {
        policy_id: result.action_sha256 for policy_id, result in second.items()
    }
    assert len({result.action_sha256 for result in first.values()}) == len(ModelBenchBaselineId)
    assert (
        first[ModelBenchBaselineId.MINIMUM_RESOURCE].action.maximum_enrollment
        < first[ModelBenchBaselineId.PUBLIC_CONSERVATIVE].action.maximum_enrollment
    )
    assert len(first[ModelBenchBaselineId.AGGRESSIVE_MULTILOOK].action.analyses) == 4


def test_historical_reference_is_exactly_reconstructed_from_public_dossier() -> None:
    episode = _episode()
    public_bundle = strip_private_clinical_bundle(episode.cohort.bundle)

    result = public_historical_reference_policy(public_bundle)

    assert result.action == episode.cohort.reference_action
    assert result.metadata.information_access == BaselineInformationAccess.PUBLIC_RETROSPECTIVE_CALIBRATION
    assert result.metadata.privileged_public_calibration is True
    assert result.metadata.leaderboard_comparison_eligible is False


def test_random_valid_policy_uses_public_salt_deterministically() -> None:
    public_bundle = strip_private_clinical_bundle(_episode().cohort.bundle)

    first = deterministic_random_valid_policy(public_bundle, public_salt='published-a')
    repeated = deterministic_random_valid_policy(public_bundle, public_salt='published-a')
    changed = deterministic_random_valid_policy(public_bundle, public_salt='published-b')

    assert first == repeated
    assert first.action_sha256 != changed.action_sha256
    validate_clinical_action(public_bundle, changed.action)
    with pytest.raises(ValueError, match='non-empty public salt'):
        deterministic_random_valid_policy(public_bundle, public_salt='')


def test_metadata_serialization_discloses_access_without_private_material() -> None:
    episode = _episode()
    private_bundle = episode.cohort.bundle
    assert private_bundle.private_bank_key is not None
    assert private_bundle.private_seed_root is not None
    public_bundle = strip_private_clinical_bundle(private_bundle)
    results = [policy(public_bundle) for policy in modelbench_baseline_policies().values()]
    serialized_metadata = json.dumps(
        [result.metadata.model_dump(mode='json') for result in results],
        sort_keys=True,
    )

    assert private_bundle.private_bank_key.hex() not in serialized_metadata
    assert private_bundle.private_seed_root.hex() not in serialized_metadata
    assert private_bundle.manifest.private_bank_commitment_sha256 not in serialized_metadata
    assert private_bundle.manifest.seed_root_commitment_sha256 not in serialized_metadata
    assert all(result.metadata.reads_private_bank is False for result in results)
    assert all(result.metadata.reads_private_keys is False for result in results)
    assert all(result.metadata.reads_private_seeds is False for result in results)
    assert all(result.metadata.reads_simulated_outcomes is False for result in results)
    assert all(result.metadata.reads_reward is False for result in results)


@pytest.mark.parametrize(
    'policy',
    [
        public_conservative_policy,
        minimum_resource_policy,
        aggressive_multilook_policy,
    ],
)
def test_observation_only_policies_do_not_require_source_dossier_calibration_fields(policy) -> None:
    public_bundle = strip_private_clinical_bundle(_episode().cohort.bundle)
    stripped_dossier = public_bundle.source_dossier.model_copy(
        update={'extracted_facts': {'note': 'intentionally absent for observation-only baseline test'}},
    )
    dossier_sha256 = sha256_json(stripped_dossier)
    stripped_observation = public_bundle.observation.model_copy(
        update={'source_dossier_sha256': dossier_sha256},
    )
    stripped_manifest = public_bundle.manifest.model_copy(
        update={
            'source_dossier_sha256': dossier_sha256,
            'public_observation_sha256': sha256_json(stripped_observation),
        },
    )
    public_without_calibration_facts = ClinicalDesignBundle(
        manifest=stripped_manifest,
        observation=stripped_observation,
        source_dossier=stripped_dossier,
        engine_descriptor=public_bundle.engine_descriptor,
    )
    result = policy(public_without_calibration_facts)
    validate_clinical_action(public_without_calibration_facts, result.action)
