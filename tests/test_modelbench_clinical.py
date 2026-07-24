from __future__ import annotations

from collections import Counter

import pytest

from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.clinical_design_schema import BankKind
from simreplay.modelbench_clinical import (
    CALIBRATION_VARIANTS,
    MODELBENCH_DEVELOPMENT_REPLICATIONS_PER_SCENARIO_BY_BANK_KIND,
    MODELBENCH_HARM_HAZARD_RATIO,
    ClinicalAnchorId,
    ClinicalWorldMotif,
    build_modelbench_clinical_episode,
    build_modelbench_conformance_specs,
    build_modelbench_development_specs,
    historical_anchor_catalog,
    modelbench_alternative_effect_modes,
    modelbench_release_blueprint,
)


def _descriptor():
    return development_simtrial_design_descriptor('0' * 64)


def test_development_catalog_has_200_balanced_episodes_across_50_anchors() -> None:
    specs = build_modelbench_development_specs()
    family_counts = Counter(spec.generator_family_id for spec in specs)

    assert len(specs) == 200
    assert len({spec.episode_id for spec in specs}) == 200
    assert len(family_counts) == 200
    assert set(family_counts.values()) == {1}
    assert Counter(spec.anchor_id for spec in specs) == {anchor: 4 for anchor in ClinicalAnchorId}
    assert Counter(spec.world_motif for spec in specs) == {motif: 40 for motif in ClinicalWorldMotif}
    assert Counter(spec.calibration_variant for spec in specs) == {variant: 40 for variant in range(5)}


def test_anchor_catalog_is_diverse_and_explicit_about_surrogate_parameters() -> None:
    anchors = historical_anchor_catalog()

    assert len(anchors) == 50
    assert len({anchor.registry_id for anchor in anchors.values()}) == 50
    assert len({anchor.vaccine_platform for anchor in anchors.values()}) >= 20
    assert Counter(anchor.normalization_level for anchor in anchors.values()) == {
        'manually_normalized': 8,
        'registry_scale_surrogate': 42,
    }
    assert min(anchor.planned_enrollment for anchor in anchors.values()) >= 500
    assert max(anchor.planned_enrollment for anchor in anchors.values()) == 84_496
    assert min(anchor.control_hazard_per_year for anchor in anchors.values()) == pytest.approx(0.004)
    assert max(anchor.control_hazard_per_year for anchor in anchors.values()) == pytest.approx(0.08)
    for anchor in anchors.values():
        assert anchor.source.role == 'retrospective_validation'
        assert anchor.source.known_by_planning_cutoff is False
        assert set(anchor.parameter_provenance.values()) <= {
            'direct_anchor',
            'retrospective_moment_match',
            'v0_surrogate',
            'simulator_surrogate',
        }
        assert anchor.surrogate_limitations

    rose = anchors[ClinicalAnchorId.ROSE]
    assert rose.registry_id == 'NCT02145000'
    assert rose.planned_enrollment == 7_700
    assert rose.target_events == 117
    assert rose.null_hazard_ratio == pytest.approx(1.0)
    assert rose.target_hazard_ratio == pytest.approx(0.5)
    assert rose.parameter_provenance['event_target'] == 'direct_anchor'
    assert rose.parameter_provenance['effect_assumptions'] == 'direct_anchor'
    assert rose.parameter_provenance['timing'] == 'v0_surrogate'


def test_calibration_variants_change_visible_planning_problems_not_only_seeds() -> None:
    base = next(spec for spec in build_modelbench_development_specs() if spec.anchor_id == ClinicalAnchorId.COVE)
    specs = [
        base.model_copy(
            update={
                'episode_id': f'calibration-test-{variant}',
                'calibration_variant': variant,
            }
        )
        for variant in range(len(CALIBRATION_VARIANTS))
    ]
    episodes = [
        build_modelbench_clinical_episode(
            spec,
            engine_descriptor=_descriptor(),
            replications_per_scenario=1,
        )
        for spec in specs
    ]

    hazards = {
        episode.cohort.bundle.observation.fixed_protocol.planning_control_hazard_periods[0].control_hazard
        for episode in episodes
    }
    enrollment_rates = {
        episode.cohort.bundle.observation.fixed_protocol.planning_enrollment_periods[0].rate for episode in episodes
    }
    dropout_rates = {episode.cohort.bundle.observation.fixed_protocol.planning_dropout_hazard for episode in episodes}
    assert len(hazards) == len(CALIBRATION_VARIANTS)
    assert len(enrollment_rates) == len(CALIBRATION_VARIANTS)
    assert len(dropout_rates) == len(CALIBRATION_VARIANTS)
    assert len({episode.cohort.bundle.observation_sha256 for episode in episodes}) == 5


@pytest.mark.parametrize('motif', list(ClinicalWorldMotif))
def test_each_world_motif_changes_hidden_scenario_structure(motif: ClinicalWorldMotif) -> None:
    spec = next(spec for spec in build_modelbench_development_specs() if spec.world_motif == motif)
    episode = build_modelbench_clinical_episode(
        spec,
        engine_descriptor=_descriptor(),
        replications_per_scenario=1,
    )
    bank = episode.cohort.bundle.private_bank
    assert bank is not None
    robust = [scenario for scenario in bank.scenarios if scenario.bank_kind == BankKind.ROBUSTNESS]

    assert len(bank.scenarios) == 6
    assert len(robust) == 3
    assert {scenario.bank_kind for scenario in bank.scenarios} == set(BankKind)
    assert tuple(episode.cohort.bundle.observation.disclosed_uncertainty.alternative_effect_modes) == (
        modelbench_alternative_effect_modes(motif)
    )
    if motif == ClinicalWorldMotif.PROPORTIONAL:
        low, high = robust[0], robust[1]
        assert low.failure_periods[0].control_hazard < high.failure_periods[0].control_hazard
    elif motif == ClinicalWorldMotif.DELAYED_ONSET:
        assert all(len(scenario.failure_periods) == 6 for scenario in robust)
        assert all(scenario.failure_periods[0].hazard_ratio == 1.0 for scenario in robust)
    elif motif == ClinicalWorldMotif.WANING:
        assert all(len(scenario.failure_periods) == 6 for scenario in robust)
        assert all(
            scenario.failure_periods[0].hazard_ratio < scenario.failure_periods[1].hazard_ratio for scenario in robust
        )
    elif motif == ClinicalWorldMotif.RISK_HETEROGENEITY:
        assert len({period.hazard_ratio for period in robust[0].failure_periods}) == 3
    else:
        assert robust[0].enrollment_periods[0].rate < robust[1].enrollment_periods[0].rate
        assert robust[1].failure_periods[0].dropout_hazard > robust[0].failure_periods[0].dropout_hazard


@pytest.mark.parametrize(
    ('motif', 'expected'),
    [
        (ClinicalWorldMotif.PROPORTIONAL, ('proportional',)),
        (ClinicalWorldMotif.DELAYED_ONSET, ('delayed_onset',)),
        (ClinicalWorldMotif.WANING, ('waning',)),
        (ClinicalWorldMotif.RISK_HETEROGENEITY, ('stratum_heterogeneous',)),
        (ClinicalWorldMotif.OPERATIONAL_FRICTION, ('proportional',)),
    ],
)
def test_effect_mode_disclosure_exactly_matches_the_scored_motif(
    motif: ClinicalWorldMotif,
    expected: tuple[str, ...],
) -> None:
    assert modelbench_alternative_effect_modes(motif) == expected


def test_harm_world_is_genuinely_harmful_and_distinct_from_the_null_for_every_anchor() -> None:
    by_anchor = {spec.anchor_id: spec for spec in build_modelbench_development_specs()}
    specs = [
        by_anchor[anchor].model_copy(
            update={
                'episode_id': f'harm-check-{anchor.value}',
                'generator_family_id': f'harm-check-family-{anchor.value}',
                'world_motif': ClinicalWorldMotif.PROPORTIONAL,
                'calibration_variant': 0,
            }
        )
        for anchor in ClinicalAnchorId
    ]
    assert {spec.anchor_id for spec in specs} == set(ClinicalAnchorId)

    for spec in specs:
        episode = build_modelbench_clinical_episode(
            spec,
            engine_descriptor=_descriptor(),
            replications_per_scenario=1,
        )
        bank = episode.cohort.bundle.private_bank
        assert bank is not None
        null = next(scenario for scenario in bank.scenarios if scenario.bank_kind == BankKind.NULL_BOUNDARY)
        harm = next(scenario for scenario in bank.scenarios if scenario.bank_kind == BankKind.HARM)

        assert harm.scenario_id.endswith('-harm')
        assert {period.hazard_ratio for period in harm.failure_periods} == {MODELBENCH_HARM_HAZARD_RATIO}
        assert all(period.hazard_ratio > 1.0 for period in harm.failure_periods)
        assert episode.cohort.bundle.source_dossier.extracted_facts['modelbench_harm_hazard_ratio'] == (
            MODELBENCH_HARM_HAZARD_RATIO
        )
        assert f'HR {MODELBENCH_HARM_HAZARD_RATIO:.2f}' in episode.cohort.bundle.observation.instructions
        assert [period.hazard_ratio for period in harm.failure_periods] != [
            period.hazard_ratio for period in null.failure_periods
        ]


def test_default_development_bank_uses_bank_kind_specific_replication_budgets() -> None:
    spec = build_modelbench_development_specs()[0]
    episode = build_modelbench_clinical_episode(spec, engine_descriptor=_descriptor())
    bank = episode.cohort.bundle.private_bank
    assert bank is not None

    counts = Counter(replication.scenario_id for replication in bank.replications)
    scenarios = {scenario.scenario_id: scenario for scenario in bank.scenarios}
    assert len(bank.scenarios) == 6
    assert len(bank.replications) == 272
    assert {
        BankKind.NULL_BOUNDARY: 64,
        BankKind.HARM: 64,
        BankKind.TARGET: 48,
        BankKind.ROBUSTNESS: 32,
    } == dict(MODELBENCH_DEVELOPMENT_REPLICATIONS_PER_SCENARIO_BY_BANK_KIND)
    for scenario_id, count in counts.items():
        assert count == MODELBENCH_DEVELOPMENT_REPLICATIONS_PER_SCENARIO_BY_BANK_KIND[scenarios[scenario_id].bank_kind]
    assert 200 * len(bank.replications) == 54_400
    assert bank.bank_purpose.value == 'development_estimate'


def test_conformance_and_sealed_release_blueprint_have_requested_scales() -> None:
    conformance = build_modelbench_conformance_specs()
    blueprint = modelbench_release_blueprint()

    assert len(conformance) == 5
    assert len({spec.generator_family_id for spec in conformance}) == 5
    assert ClinicalAnchorId.ROSE in {spec.anchor_id for spec in conformance}
    assert blueprint.leaderboard_episode_count == 1_000
    assert blueprint.leaderboard_minimum_generator_families == 200
    assert blueprint.reserve_episode_count == 250
    assert blueprint.reserve_minimum_generator_families == 50
    assert blueprint.sealed_replication_budget_policy == 'pilot_derived_per_bank_kind'
    assert blueprint.minimum_safety_replications_per_bank_kind_for_zero_observed_error_95pct_upper_below_alpha >= 128
    assert blueprint.minimum_distinct_historical_anchors == 30
    assert (
        blueprint.reserve_disjointness_contract
        == 'disjoint_family_lineages_private_worlds_keys_seeds_and_release_commitments'
    )
    assert 'recommended_replications_per_scenario' not in type(blueprint).model_fields
    required_gates = ' '.join(blueprint.required_gates)
    assert 'pilot-derived per-bank-kind' in required_gates
    assert 'rank-stability' in required_gates
    assert 'paired-difference' in required_gates
    assert blueprint.official_minting_enabled is False


def test_custom_anchor_catalog_overrides_one_scenario_without_changing_generator_code() -> None:
    spec = build_modelbench_development_specs()[0]
    anchors = historical_anchor_catalog()
    base = anchors[spec.anchor_id]
    anchors[spec.anchor_id] = base.model_copy(update={'control_hazard_per_year': 0.08})

    episode = build_modelbench_clinical_episode(
        spec,
        engine_descriptor=_descriptor(),
        anchor_catalog=anchors,
        replications_per_scenario=1,
    )

    assert episode.cohort.bundle.observation.fixed_protocol.planning_control_hazard_periods[
        0
    ].control_hazard == pytest.approx(0.08)
