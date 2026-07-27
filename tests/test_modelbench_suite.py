from __future__ import annotations

import copy
from collections import Counter
from collections.abc import Mapping
from datetime import timedelta
from typing import TypeGuard

import pytest

import simreplay.modelbench_suite as modelbench_suite
from simreplay.canonical import sha256_json
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.modelbench_clinical import CALIBRATION_VARIANTS, historical_anchor_catalog
from simreplay.modelbench_schema import ModelBenchTier
from simreplay.modelbench_suite import (
    build_modelbench_conformance_suite,
    build_modelbench_development_suite,
    build_modelbench_suite,
    modelbench_generator_family_fingerprint,
    modelbench_generator_family_lineage_descriptor,
    summarize_modelbench_suite,
)


def _descriptor():
    return development_simtrial_design_descriptor('0' * 64)


def _is_object_mapping(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, Mapping) and all(isinstance(key, str) for key in value)


def test_conformance_suite_has_exactly_five_single_episode_families() -> None:
    generated = build_modelbench_conformance_suite(engine_descriptor=_descriptor())
    manifest = generated.manifest

    assert manifest.episode_count == 5
    assert manifest.generator_family_count == 5
    assert manifest.scientific_cluster_count == 5
    assert len({entry.generator_family_id for entry in manifest.episodes}) == 5
    assert manifest.official_score_eligible is False


def test_development_suite_is_deterministic_and_commits_200_unique_packages() -> None:
    first = build_modelbench_development_suite(engine_descriptor=_descriptor())
    second = build_modelbench_development_suite(engine_descriptor=_descriptor())
    manifest = first.manifest
    family_counts = Counter(entry.generator_family_id for entry in manifest.episodes)

    assert sha256_json(first.manifest) == sha256_json(second.manifest)
    assert manifest.episode_count == 200
    assert manifest.generator_family_count == 200
    assert manifest.scientific_cluster_count == 50
    assert set(family_counts.values()) == {1}
    assert len({entry.generator_family_fingerprint_sha256 for entry in manifest.episodes}) == 200
    assert len({entry.clinical_manifest_sha256 for entry in manifest.episodes}) == 200
    assert len({entry.public_package_sha256 for entry in manifest.episodes}) == 200
    assert len({entry.private_evaluation_commitment_sha256 for entry in manifest.episodes}) == 200
    assert sum(entry.weight for entry in manifest.episodes) == pytest.approx(1.0)

    summary = summarize_modelbench_suite(first)
    assert summary['historical_anchor_count'] == 50
    assert summary['scientific_cluster_count'] == 50
    assert summary['historical_anchors_by_normalization_level'] == {
        'manually_normalized': 8,
        'registry_scale_surrogate': 42,
    }
    episodes_by_anchor = summary['episodes_by_anchor']
    episodes_by_motif = summary['episodes_by_world_motif']
    episodes_by_calibration = summary['episodes_by_calibration_variant']
    assert isinstance(episodes_by_anchor, dict)
    assert isinstance(episodes_by_motif, dict)
    assert isinstance(episodes_by_calibration, dict)
    assert set(episodes_by_anchor.values()) == {4}
    assert set(episodes_by_motif.values()) == {40}
    assert episodes_by_calibration == {str(variant): 40 for variant in range(5)}
    assert summary['maximum_episodes_per_family'] == 1


def test_reviewed_family_fingerprint_ignores_labels_variants_and_rng_membership() -> None:
    descriptor = _descriptor()
    generated = build_modelbench_development_suite(engine_descriptor=_descriptor())
    first = generated.episode_specs[0]
    first_family = tuple(
        first.model_copy(update={'episode_id': f'family-member-{variant}', 'calibration_variant': variant})
        for variant in range(5)
    )
    next_family = generated.episode_specs[1]

    assert (
        len({modelbench_generator_family_fingerprint(spec, engine_descriptor=descriptor) for spec in first_family}) == 1
    )
    relabeled = first_family[0].model_copy(
        update={'episode_id': 'relabeled-episode', 'generator_family_id': 'relabeled-family'}
    )
    assert modelbench_generator_family_fingerprint(
        relabeled,
        engine_descriptor=descriptor,
    ) == modelbench_generator_family_fingerprint(
        first_family[0],
        engine_descriptor=descriptor,
    )
    assert modelbench_generator_family_fingerprint(
        next_family,
        engine_descriptor=descriptor,
    ) != modelbench_generator_family_fingerprint(
        first_family[0],
        engine_descriptor=descriptor,
    )


def test_reviewed_family_fingerprint_binds_complete_anchor_lineage() -> None:
    descriptor = _descriptor()
    spec = build_modelbench_development_suite(engine_descriptor=descriptor).episode_specs[0]
    catalog = historical_anchor_catalog()
    anchor = catalog[spec.anchor_id]
    original = modelbench_generator_family_fingerprint(
        spec,
        engine_descriptor=descriptor,
        anchor_catalog=catalog,
    )
    lineage = modelbench_generator_family_lineage_descriptor(
        spec,
        engine_descriptor=descriptor,
        anchor_catalog=catalog,
    )

    assert lineage['historical_anchor'] == anchor.model_dump(mode='json')
    historical_anchor = lineage['historical_anchor']
    assert _is_object_mapping(historical_anchor)
    source = historical_anchor['source']
    assert _is_object_mapping(source)
    assert source['artifact_sha256'] == anchor.source.artifact_sha256
    assert historical_anchor['surrogate_limitations'] == list(anchor.surrogate_limitations)

    anchor_mutations = (
        {'title': f'{anchor.title} revised'},
        {'pathogen_or_condition': f'{anchor.pathogen_or_condition} revised'},
        {'vaccine_platform': f'{anchor.vaccine_platform} revised'},
        {'registry_id': 'NCT99999999'},
        {'planning_cutoff': anchor.planning_cutoff + timedelta(days=1)},
        {'planned_enrollment': anchor.planned_enrollment + 100},
        {'accrual_years': anchor.accrual_years + 0.01},
        {'administrative_years': anchor.administrative_years + 0.01},
        {'maximum_followup_years': anchor.maximum_followup_years + 0.01},
        {'control_hazard_per_year': anchor.control_hazard_per_year * 1.01},
        {'dropout_hazard_per_year': anchor.dropout_hazard_per_year + 0.001},
        {'null_hazard_ratio': anchor.null_hazard_ratio - 0.01},
        {'target_hazard_ratio': anchor.target_hazard_ratio - 0.01},
        {'target_events': anchor.target_events + 1},
        {'minimum_target_power': anchor.minimum_target_power - 0.01},
        {'minimum_robust_power': anchor.minimum_robust_power - 0.01},
        {'enrollment_fixed': not anchor.enrollment_fixed},
        {'parameter_provenance': {**anchor.parameter_provenance, 'timing': 'v0_surrogate'}},
        {
            'source': anchor.source.model_copy(
                update={'artifact_sha256': 'f' * 64},
            )
        },
        {'surrogate_limitations': (*anchor.surrogate_limitations, 'Additional reviewed limitation.')},
    )
    for update in anchor_mutations:
        mutated_catalog = dict(catalog)
        mutated_catalog[spec.anchor_id] = anchor.model_copy(update=update)
        assert (
            modelbench_generator_family_fingerprint(
                spec,
                engine_descriptor=descriptor,
                anchor_catalog=mutated_catalog,
            )
            != original
        )


def test_reviewed_family_fingerprint_binds_grid_generator_reward_and_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    descriptor = _descriptor()
    spec = build_modelbench_development_suite(engine_descriptor=descriptor).episode_specs[0]
    original = modelbench_generator_family_fingerprint(spec, engine_descriptor=descriptor)
    lineage = modelbench_generator_family_lineage_descriptor(spec, engine_descriptor=descriptor)

    assert lineage['schema_version'] == 'simreplay.modelbench-generator-family-fingerprint.v1.0'
    calibration_grid = lineage['calibration_grid']
    assert _is_object_mapping(calibration_grid)
    assert calibration_grid['variants'] == tuple(variant.model_dump(mode='json') for variant in CALIBRATION_VARIANTS)
    clinical_reward = lineage['clinical_reward']
    assert _is_object_mapping(clinical_reward)
    assert clinical_reward['reward_version'] == 'simreplay.clinical-design-reward.v0.3'
    assert lineage['engine_descriptor'] == descriptor.model_dump(mode='json')
    generator_implementation = lineage['generator_implementation']
    assert _is_object_mapping(generator_implementation)
    bound_runtime_constants = generator_implementation['bound_runtime_constants']
    assert _is_object_mapping(bound_runtime_constants)
    assert bound_runtime_constants['harm_hazard_ratio'] == 1.15

    variants = list(CALIBRATION_VARIANTS)
    variants[0] = variants[0].model_copy(update={'control_hazard_multiplier': 1.01})
    monkeypatch.setattr(modelbench_suite, 'CALIBRATION_VARIANTS', tuple(variants))
    assert modelbench_generator_family_fingerprint(spec, engine_descriptor=descriptor) != original
    monkeypatch.setattr(modelbench_suite, 'CALIBRATION_VARIANTS', CALIBRATION_VARIANTS)

    implementation_contract = copy.deepcopy(modelbench_suite._modelbench_generator_implementation_contract())
    implementation_contract['code_artifact_sha256'] = 'f' * 64
    monkeypatch.setattr(
        modelbench_suite,
        '_modelbench_generator_implementation_contract',
        lambda: implementation_contract,
    )
    assert modelbench_generator_family_fingerprint(spec, engine_descriptor=descriptor) != original

    monkeypatch.undo()
    reward_contract = copy.deepcopy(modelbench_suite.clinical_reward_contract())
    reward_contract['scalar_reward'] = 'reviewed alternative scalar contract'
    monkeypatch.setattr(modelbench_suite, 'clinical_reward_contract', lambda: reward_contract)
    assert modelbench_generator_family_fingerprint(spec, engine_descriptor=descriptor) != original

    monkeypatch.undo()
    monkeypatch.setattr(modelbench_suite.modelbench_clinical, 'MODELBENCH_HARM_HAZARD_RATIO', 1.20)
    assert modelbench_generator_family_fingerprint(spec, engine_descriptor=descriptor) != original

    monkeypatch.undo()
    changed_engine = descriptor.model_copy(update={'engine_artifact_sha256': 'f' * 64})
    assert modelbench_generator_family_fingerprint(spec, engine_descriptor=changed_engine) != original


def test_local_suite_builder_refuses_to_fabricate_a_sealed_release() -> None:
    with pytest.raises(ValueError, match='cannot construct sealed'):
        build_modelbench_suite(
            ModelBenchTier.SEALED_LEADERBOARD,
            engine_descriptor=_descriptor(),
        )


def test_controller_held_suite_root_randomizes_private_banks_reproducibly() -> None:
    descriptor = _descriptor()
    first = build_modelbench_conformance_suite(
        engine_descriptor=descriptor,
        suite_secret_root=b'a' * 32,
    )
    repeated = build_modelbench_conformance_suite(
        engine_descriptor=descriptor,
        suite_secret_root=b'a' * 32,
    )
    different = build_modelbench_conformance_suite(
        engine_descriptor=descriptor,
        suite_secret_root=b'b' * 32,
    )

    assert sha256_json(first.manifest) == sha256_json(repeated.manifest)
    assert sha256_json(first.manifest) != sha256_json(different.manifest)
    episode_id = first.manifest.episodes[0].episode_id
    episode = first.build_episode(
        episode_id,
        engine_descriptor=descriptor,
        suite_secret_root=b'a' * 32,
    )
    assert episode.cohort.bundle.manifest_sha256 == first.manifest.episodes[0].clinical_manifest_sha256
    with pytest.raises(ValueError, match='does not reproduce'):
        first.build_episode(
            episode_id,
            engine_descriptor=descriptor,
            suite_secret_root=b'b' * 32,
        )
    with pytest.raises(ValueError, match='256 bits'):
        build_modelbench_conformance_suite(
            engine_descriptor=descriptor,
            suite_secret_root=b'too-short',
        )
