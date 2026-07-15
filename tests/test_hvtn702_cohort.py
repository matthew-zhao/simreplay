from __future__ import annotations

from collections import Counter

import pytest

from simreplay.canonical import sha256_json
from simreplay.clinical_cohort import (
    HVTN702_DEV_DOSSIER_ID,
    HVTN702_DEV_EPISODE_ID,
    HVTN702_LARGE_DEVELOPMENT_REPLICATIONS,
    build_hvtn702_development_cohort,
    build_hvtn702_large_development_cohort,
    development_simtrial_design_descriptor,
)
from simreplay.clinical_design_schema import BankKind, ClinicalBankPurpose
from simreplay.clinical_sharding import build_clinical_shard_plan


def _descriptor():
    return development_simtrial_design_descriptor('0' * 64)


def _cohort():
    return build_hvtn702_development_cohort(
        engine_descriptor=_descriptor(),
        replications_per_scenario=1,
    )


def test_hvtn702_cohort_is_deterministic_and_integrity_bound() -> None:
    first = _cohort()
    second = _cohort()

    first.validate_integrity()
    assert first.bundle.manifest_sha256 == second.bundle.manifest_sha256
    assert sha256_json(first.reference_action) == sha256_json(second.reference_action)
    assert first.bundle.manifest.episode_id == HVTN702_DEV_EPISODE_ID
    assert first.bundle.manifest.world_family_id == 'long-horizon-null-futility-cox-surrogate-v0'
    assert first.bundle.private_bank is not None
    assert len(first.bundle.private_bank.replications) == 8


def test_hvtn702_bank_has_expected_eight_scenario_families() -> None:
    cohort = _cohort()
    assert cohort.bundle.private_bank is not None
    scenarios = {scenario.scenario_id: scenario for scenario in cohort.bundle.private_bank.scenarios}

    assert set(scenarios) == set(HVTN702_LARGE_DEVELOPMENT_REPLICATIONS)
    assert Counter(scenario.bank_kind for scenario in scenarios.values()) == {
        BankKind.NULL_BOUNDARY: 1,
        BankKind.HARM: 1,
        BankKind.TARGET: 1,
        BankKind.ROBUSTNESS: 5,
    }
    assert [period.hazard_ratio for period in scenarios['hvtn-null-margin'].failure_periods] == [0.75]
    assert [period.hazard_ratio for period in scenarios['hvtn-no-benefit'].failure_periods] == [1.0]
    assert [period.hazard_ratio for period in scenarios['hvtn-target-proportional'].failure_periods] == [0.5]


def test_hvtn702_fixes_enrollment_and_subject_followup_to_historical_scale() -> None:
    cohort = _cohort()
    observation = cohort.bundle.observation
    bounds = observation.design_bounds.maximum_enrollment
    assert cohort.bundle.private_bank is not None

    assert (bounds.minimum, bounds.maximum, bounds.multiple_of) == (5_400, 5_400, 100)
    assert cohort.reference_action.maximum_enrollment == 5_400
    assert observation.fixed_protocol.maximum_followup_per_subject == pytest.approx(2.0)
    assert all(scenario.max_subject_count == 5_400 for scenario in cohort.bundle.private_bank.scenarios)
    assert all(
        scenario.maximum_followup_per_subject == pytest.approx(2.0) for scenario in cohort.bundle.private_bank.scenarios
    )


def test_hvtn702_is_explicitly_retrospective_null_futility_surrogate() -> None:
    cohort = _cohort()
    dossier = cohort.bundle.source_dossier
    observation = cohort.bundle.observation

    assert dossier.dossier_id == HVTN702_DEV_DOSSIER_ID
    assert dossier.transparent_development_anchor is True
    assert [(source.role, source.known_by_planning_cutoff) for source in dossier.sources] == [
        ('retrospective_validation', False)
    ]
    assert dossier.aggregate_outcomes_are_simulator_labels is False
    assert observation.endpoint.null_hazard_ratio == pytest.approx(0.75)
    assert observation.endpoint.target_hazard_ratio == pytest.approx(0.50)
    assert dossier.extracted_facts['null_vaccine_efficacy'] == pytest.approx(0.25)
    assert dossier.extracted_facts['non_efficacy_monitoring_start_infections'] == 59
    assert 'Cox surrogate' in observation.instructions
    assert any('not a leakage-safe historical replay' in item for item in dossier.transformations)


def test_hvtn702_reference_action_exposes_proxy_futility_structure() -> None:
    cohort = _cohort()
    action = cohort.reference_action

    assert action.administrative_duration == pytest.approx(49.0 / 12.0)
    assert action.final_target_events == 256
    assert [look.event_count for look in action.analyses] == [59, 200, 256]
    assert [look.futility_z for look in action.analyses] == [None, pytest.approx(-0.382), None]
    assert [look.efficacy_z for look in action.analyses] == [
        pytest.approx(8.44),
        pytest.approx(8.44),
        pytest.approx(1.959964),
    ]
    assert any('59-infection monitoring start' in item for item in cohort.bundle.source_dossier.transformations)
    assert any('proxy Cox-futility look at 200' in item for item in cohort.bundle.source_dossier.transformations)


def test_hvtn702_large_profile_has_6500_committed_replications_and_shards() -> None:
    cohort = build_hvtn702_large_development_cohort(engine_descriptor=_descriptor())
    assert cohort.bundle.private_bank is not None
    bank = cohort.bundle.private_bank
    plan = build_clinical_shard_plan(cohort.bundle, maximum_replications_per_shard=128)

    counts = Counter(replication.scenario_id for replication in bank.replications)
    assert sum(HVTN702_LARGE_DEVELOPMENT_REPLICATIONS.values()) == 6_500
    assert counts == Counter(HVTN702_LARGE_DEVELOPMENT_REPLICATIONS)
    assert bank.bank_purpose == ClinicalBankPurpose.DEVELOPMENT_ESTIMATE
    assert len(bank.replications) == 6_500
    assert plan.total_replications == 6_500
    assert len(plan.shards) == 51
    assert all(len(shard.replication_ids) <= 128 for shard in plan.shards)
