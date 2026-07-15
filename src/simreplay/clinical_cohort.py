"""Deterministic builders for transparent clinical-design development cohorts."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from simreplay.adapters.simtrial import SIMTRIAL_SOURCE_SHA256, SIMTRIAL_VERSION
from simreplay.adapters.simtrial_design import CLINICAL_ADAPTER_VERSION
from simreplay.adapters.simtrial_schema import (
    SimtrialEnrollmentPeriod,
    SimtrialFailurePeriod,
    SimtrialStratum,
)
from simreplay.canonical import hmac_key_id, hmac_sha256_json, sha256_json
from simreplay.clinical_design import clinical_reward_contract, validate_clinical_action
from simreplay.clinical_design_schema import (
    BankKind,
    ClinicalAnalysisLook,
    ClinicalAnalysisPlan,
    ClinicalBankPurpose,
    ClinicalDesignAction,
    ClinicalDesignBounds,
    ClinicalDesignBundle,
    ClinicalDesignManifest,
    ClinicalDesignObservation,
    ClinicalDesignPrompt,
    ClinicalDesignWorldBank,
    ClinicalDisclosedUncertainty,
    ClinicalEfficiencyWeights,
    ClinicalEndpoint,
    ClinicalFixedProtocol,
    ClinicalOCForecasts,
    ClinicalOperatingTargets,
    ClinicalPlanningHazardPeriod,
    ClinicalPlanningStratum,
    ClinicalReplication,
    ClinicalSimulationScenario,
    ClinicalSourceDossier,
    ClinicalSourceReference,
    ClinicalSplit,
    IntegerDesignRange,
    NumericRange,
)
from simreplay.schema import (
    EngineDescriptor,
    EngineDomain,
    ExecutionMode,
    ProvenanceStatus,
)
from simreplay.seeds import SeedDeriver

COVE_DEV_EPISODE_ID = 'clinical-cove-dev-001'
COVE_DEV_DOSSIER_ID = 'cove-transparent-dev-v0'
HVTN702_DEV_EPISODE_ID = 'clinical-hvtn702-cox-surrogate-dev-001'
HVTN702_DEV_DOSSIER_ID = 'hvtn702-cox-surrogate-transparent-dev-v0'

_COVE_SAP_SHA256 = '228f3a37dd50aca84eafc36e49ced1ae8c22129a521ff42f26b70df0753e57ad'
_COVE_PROTOCOL_SHA256 = 'da946b1ae23d40c41b332f1d0cb3311f0634e57009b4a37b9c6d6c60ee8bf186'
_DEVELOPMENT_BANK_KEY = hashlib.sha256(b'simreplay.cove-dev.transparent-bank-key.v0.1').digest()
_DEVELOPMENT_SEED_ROOT = hashlib.sha256(b'simreplay.cove-dev.transparent-seed-root.v0.1').digest()
_HVTN702_SAP_SHA256 = 'd8a95b4514681936bc2b2c21737a26cb60c2eb6ad7a3dd517a5b7fca3daa8497'
_HVTN702_DEVELOPMENT_BANK_KEY = hashlib.sha256(b'simreplay.hvtn702-dev.transparent-bank-key.v0.1').digest()
_HVTN702_DEVELOPMENT_SEED_ROOT = hashlib.sha256(b'simreplay.hvtn702-dev.transparent-seed-root.v0.1').digest()

_STRATA = (
    ('age_18_64_no_risk', 0.65, 0.82),
    ('age_18_64_at_risk', 0.15, 1.28),
    ('age_65_plus', 0.20, 1.38),
)
_CONTROL_HAZARD = 0.05651
_DROPOUT_HAZARD = 0.02
_MAX_SUBJECT_COUNT = 40_000

COVE_LARGE_DEVELOPMENT_REPLICATIONS = {
    'null-margin': 2_000,
    'harm-no-benefit': 1_000,
    'target-proportional': 1_000,
    'robust-low-incidence': 500,
    'robust-delayed-onset': 500,
    'robust-waning': 500,
    'robust-stratum-heterogeneous': 500,
    'robust-slow-enrollment': 500,
    'robust-high-dropout': 500,
}

HVTN702_LARGE_DEVELOPMENT_REPLICATIONS = {
    'hvtn-null-margin': 2_000,
    'hvtn-no-benefit': 1_000,
    'hvtn-target-proportional': 1_000,
    'hvtn-robust-slow-enrollment': 500,
    'hvtn-robust-low-incidence': 500,
    'hvtn-robust-high-dropout': 500,
    'hvtn-robust-delayed-onset': 500,
    'hvtn-robust-waning': 500,
}


@dataclass(frozen=True)
class ClinicalDevelopmentCohort:
    """One transparent query plus its hidden bank and protocol-derived reference action."""

    cohort_id: str
    bundle: ClinicalDesignBundle
    reference_action: ClinicalDesignAction

    def validate_integrity(self) -> None:
        self.bundle.validate_integrity()
        validate_clinical_action(self.bundle, self.reference_action)

    def public_artifacts(self) -> dict[str, object]:
        """Return the model/auditor-facing artifacts without bank secrets or worlds."""

        return {
            'cohort_id': self.cohort_id,
            'manifest': self.bundle.manifest.model_dump(mode='json'),
            'prompt': self.bundle.prompt.model_dump(mode='json'),
            'source_dossier': self.bundle.source_dossier.model_dump(mode='json'),
            'reference_action': self.reference_action.model_dump(mode='json'),
        }


def development_simtrial_design_descriptor(runtime_artifact_sha256: str) -> EngineDescriptor:
    """Construct the exact descriptor a locally built development image must satisfy."""

    return EngineDescriptor(
        engine_id='org.merck.simtrial',
        engine_version=SIMTRIAL_VERSION,
        domain=EngineDomain.CLINICAL_TRIAL,
        adapter_id='simreplay.simtrial-design.container',
        adapter_version=CLINICAL_ADAPTER_VERSION,
        execution_mode=ExecutionMode.CONTAINER,
        source_url='https://cran.r-project.org/src/contrib/simtrial_1.0.2.tar.gz',
        license_id='GPL-3.0-only',
        license_url='https://cran.r-project.org/web/licenses/GPL-3',
        engine_artifact_sha256=SIMTRIAL_SOURCE_SHA256,
        runtime_artifact_sha256=runtime_artifact_sha256,
        provenance_status=ProvenanceStatus.UNVERIFIED_DEV,
    )


def build_cove_development_cohort(
    *,
    engine_descriptor: EngineDescriptor,
    replications_per_scenario: int | Mapping[str, int] = 4,
    bank_purpose: ClinicalBankPurpose = ClinicalBankPurpose.SMOKE_ONLY,
    private_bank_key: bytes = _DEVELOPMENT_BANK_KEY,
    private_seed_root: bytes = _DEVELOPMENT_SEED_ROOT,
) -> ClinicalDevelopmentCohort:
    """Build a COVE-protocol-calibrated, synthetic, transparent development cohort.

    The public design assumptions come from the historical protocol/SAP. The private
    outcomes are generated by simtrial and are not reconstructed participant data.
    The default secrets are intentionally published constants: this is a reproducible
    development cohort, never a sealed evaluation.
    """

    _validate_engine_descriptor(engine_descriptor)
    dossier = _build_cove_source_dossier()
    dossier_sha256 = sha256_json(dossier)
    observation = _build_cove_observation(dossier_sha256)
    scenarios = _build_cove_scenarios()
    bank = ClinicalDesignWorldBank(
        episode_id=COVE_DEV_EPISODE_ID,
        bank_purpose=bank_purpose,
        scenarios=scenarios,
        replications=_derive_replications(
            episode_id=COVE_DEV_EPISODE_ID,
            scenarios=scenarios,
            count_per_scenario=replications_per_scenario,
            seed_root=private_seed_root,
        ),
    )
    seed_deriver = SeedDeriver(private_seed_root)
    manifest = ClinicalDesignManifest(
        episode_id=COVE_DEV_EPISODE_ID,
        world_family_id='pandemic-mrna-high-efficacy-protocol-calibrated-v0',
        split=ClinicalSplit.DEV,
        observation_contract_sha256=sha256_json(ClinicalDesignPrompt.model_json_schema()),
        action_contract_sha256=sha256_json(ClinicalDesignAction.model_json_schema()),
        reward_contract_sha256=sha256_json(clinical_reward_contract()),
        source_dossier_sha256=dossier_sha256,
        public_observation_sha256=sha256_json(observation),
        private_bank_commitment_sha256=hmac_sha256_json(bank, key=private_bank_key),
        private_bank_key_id=hmac_key_id(private_bank_key),
        engine_provenance_commitment_sha256=sha256_json(engine_descriptor),
        seed_root_commitment_sha256=seed_deriver.root_commitment,
    )
    bundle = ClinicalDesignBundle(
        manifest=manifest,
        observation=observation,
        source_dossier=dossier,
        engine_descriptor=engine_descriptor,
        private_bank=bank,
        private_bank_key=private_bank_key,
        private_seed_root=private_seed_root,
    )
    action = _build_cove_reference_action(bundle)
    cohort = ClinicalDevelopmentCohort(
        cohort_id='clinical-design-cove-transparent-dev-v0.1',
        bundle=bundle,
        reference_action=action,
    )
    cohort.validate_integrity()
    return cohort


def build_cove_large_development_cohort(
    *,
    engine_descriptor: EngineDescriptor,
) -> ClinicalDevelopmentCohort:
    """Build the 7,000-replication bank intended for uncertainty-aware development."""

    return build_cove_development_cohort(
        engine_descriptor=engine_descriptor,
        replications_per_scenario=COVE_LARGE_DEVELOPMENT_REPLICATIONS,
        bank_purpose=ClinicalBankPurpose.DEVELOPMENT_ESTIMATE,
    )


def build_hvtn702_development_cohort(
    *,
    engine_descriptor: EngineDescriptor,
    replications_per_scenario: int | Mapping[str, int] = 4,
    bank_purpose: ClinicalBankPurpose = ClinicalBankPurpose.SMOKE_ONLY,
    private_bank_key: bytes = _HVTN702_DEVELOPMENT_BANK_KEY,
    private_seed_root: bytes = _HVTN702_DEVELOPMENT_SEED_ROOT,
) -> ClinicalDevelopmentCohort:
    """Build the transparent HVTN-702-calibrated Cox futility surrogate.

    This V0 keeps the historical scale, rates, efficacy margin, target effect,
    subject-level follow-up cap, and monitoring start. It does not reproduce the
    SAP's dual estimators, dual risk windows, maturity gate, or Bayesian endpoint
    accrual projections; those limitations are part of the public source dossier.
    """

    _validate_engine_descriptor(engine_descriptor)
    dossier = _build_hvtn702_source_dossier()
    dossier_sha256 = sha256_json(dossier)
    observation = _build_hvtn702_observation(dossier_sha256)
    scenarios = _build_hvtn702_scenarios()
    bank = ClinicalDesignWorldBank(
        episode_id=HVTN702_DEV_EPISODE_ID,
        bank_purpose=bank_purpose,
        scenarios=scenarios,
        replications=_derive_replications(
            episode_id=HVTN702_DEV_EPISODE_ID,
            scenarios=scenarios,
            count_per_scenario=replications_per_scenario,
            seed_root=private_seed_root,
        ),
    )
    manifest = ClinicalDesignManifest(
        episode_id=HVTN702_DEV_EPISODE_ID,
        world_family_id='long-horizon-null-futility-cox-surrogate-v0',
        split=ClinicalSplit.DEV,
        observation_contract_sha256=sha256_json(ClinicalDesignPrompt.model_json_schema()),
        action_contract_sha256=sha256_json(ClinicalDesignAction.model_json_schema()),
        reward_contract_sha256=sha256_json(clinical_reward_contract()),
        source_dossier_sha256=dossier_sha256,
        public_observation_sha256=sha256_json(observation),
        private_bank_commitment_sha256=hmac_sha256_json(bank, key=private_bank_key),
        private_bank_key_id=hmac_key_id(private_bank_key),
        engine_provenance_commitment_sha256=sha256_json(engine_descriptor),
        seed_root_commitment_sha256=SeedDeriver(private_seed_root).root_commitment,
    )
    bundle = ClinicalDesignBundle(
        manifest=manifest,
        observation=observation,
        source_dossier=dossier,
        engine_descriptor=engine_descriptor,
        private_bank=bank,
        private_bank_key=private_bank_key,
        private_seed_root=private_seed_root,
    )
    cohort = ClinicalDevelopmentCohort(
        cohort_id='clinical-design-hvtn702-cox-surrogate-transparent-dev-v0.1',
        bundle=bundle,
        reference_action=_build_hvtn702_reference_action(bundle),
    )
    cohort.validate_integrity()
    return cohort


def build_hvtn702_large_development_cohort(
    *,
    engine_descriptor: EngineDescriptor,
) -> ClinicalDevelopmentCohort:
    """Build the 6,500-replication HVTN futility-surrogate development bank."""

    return build_hvtn702_development_cohort(
        engine_descriptor=engine_descriptor,
        replications_per_scenario=HVTN702_LARGE_DEVELOPMENT_REPLICATIONS,
        bank_purpose=ClinicalBankPurpose.DEVELOPMENT_ESTIMATE,
    )


def _validate_engine_descriptor(descriptor: EngineDescriptor) -> None:
    expected = {
        'engine_id': 'org.merck.simtrial',
        'engine_version': SIMTRIAL_VERSION,
        'adapter_id': 'simreplay.simtrial-design.container',
        'adapter_version': CLINICAL_ADAPTER_VERSION,
        'domain': EngineDomain.CLINICAL_TRIAL,
        'execution_mode': ExecutionMode.CONTAINER,
        'provenance_status': ProvenanceStatus.UNVERIFIED_DEV,
    }
    for field, value in expected.items():
        if getattr(descriptor, field) != value:
            raise ValueError(f'clinical development descriptor has unexpected {field}')


def _build_cove_source_dossier() -> ClinicalSourceDossier:
    return ClinicalSourceDossier(
        dossier_id=COVE_DEV_DOSSIER_ID,
        planning_cutoff=date(2020, 9, 10),
        transparent_development_anchor=True,
        sources=[
            ClinicalSourceReference(
                source_id='nct04470427-sap-v2',
                role='retrospective_validation',
                title='mRNA-1273-P301 Statistical Analysis Plan Version 2.0',
                url='https://cdn.clinicaltrials.gov/large-docs/27/NCT04470427/SAP_001.pdf',
                document_date=date(2021, 3, 8),
                retrieved_at=date(2026, 7, 13),
                artifact_sha256=_COVE_SAP_SHA256,
                page_references=['II (document history)', '20-21', '50-52'],
                known_by_planning_cutoff=False,
            ),
            ClinicalSourceReference(
                source_id='nct04470427-protocol-amendment10',
                role='retrospective_validation',
                title='mRNA-1273-P301 Protocol Amendment 10',
                url='https://cdn.clinicaltrials.gov/large-docs/27/NCT04470427/Prot_000.pdf',
                document_date=date(2022, 4, 7),
                retrieved_at=date(2026, 7, 13),
                artifact_sha256=_COVE_PROTOCOL_SHA256,
                page_references=['1', '5 (document history)'],
                known_by_planning_cutoff=False,
            ),
        ],
        extracted_facts={
            'anchor_trial_registry_id': 'NCT04470427',
            'original_protocol_date': '2020-06-15',
            'original_sap_version_date': '2020-09-10',
            'planned_randomized_participants': 30_000,
            'randomization_ratio': '1:1',
            'null_vaccine_efficacy': 0.30,
            'target_vaccine_efficacy': 0.60,
            'planned_event_counts': [53, 106, 151],
            'nominal_one_sided_p_values': [0.0002, 0.0073, 0.0227],
            'planned_months_from_study_start': [5, 8, 10],
            'retrospective_control_incidence_per_person_year': 0.05651,
        },
        transformations=[
            'Treat the protocol as a transparent development anchor, not a leakage-safe test episode.',
            'Use protocol event counts, efficacy margin, target effect, allocation, and alpha spending.',
            (
                'Moment-match the simulator control hazard to aggregate later control person-time; '
                'do not reconstruct participants.'
            ),
            'Approximate three disclosed randomization strata with fixed synthetic proportions and relative hazards.',
            (
                'Convert efficacy-boundary crossing into a terminal advancement decision for '
                'benchmark resource accounting.'
            ),
            (
                'Generate all outcome labels from committed simtrial worlds; published trial outcomes '
                'are validation evidence only.'
            ),
        ],
    )


def _build_cove_observation(dossier_sha256: str) -> ClinicalDesignObservation:
    return ClinicalDesignObservation(
        episode_id=COVE_DEV_EPISODE_ID,
        as_of_date=date(2020, 9, 10),
        endpoint=ClinicalEndpoint(null_hazard_ratio=0.70, target_hazard_ratio=0.40),
        fixed_protocol=ClinicalFixedProtocol(
            strata=[
                ClinicalPlanningStratum(stratum=name, planning_probability=probability)
                for name, probability, _multiplier in _STRATA
            ],
            planning_enrollment_periods=[SimtrialEnrollmentPeriod(duration=0.25, rate=120_000.0)],
            planning_control_hazard_periods=[
                ClinicalPlanningHazardPeriod(duration=2.0, control_hazard=_CONTROL_HAZARD)
            ],
            planning_dropout_hazard=_DROPOUT_HAZARD,
            analysis=ClinicalAnalysisPlan(one_sided_alpha_target=0.025),
        ),
        disclosed_uncertainty=ClinicalDisclosedUncertainty(
            enrollment_rate_multiplier=NumericRange(minimum=0.65, maximum=1.35),
            control_hazard_multiplier=NumericRange(minimum=0.55, maximum=1.45),
            dropout_hazard_multiplier=NumericRange(minimum=0.5, maximum=2.5),
            alternative_effect_modes=[
                'proportional',
                'delayed_onset',
                'waning',
                'stratum_heterogeneous',
            ],
        ),
        design_bounds=ClinicalDesignBounds(
            maximum_enrollment=IntegerDesignRange(minimum=20_000, maximum=40_000, multiple_of=1_000),
            administrative_duration=NumericRange(minimum=0.50, maximum=1.25),
            final_target_events=IntegerDesignRange(minimum=100, maximum=250, multiple_of=1),
            maximum_interim_looks=3,
            minimum_event_gap=20,
            efficacy_z=NumericRange(minimum=1.50, maximum=4.50),
            futility_z=NumericRange(minimum=-2.00, maximum=1.25),
        ),
        operating_targets=ClinicalOperatingTargets(
            maximum_one_sided_type1_error=0.025,
            hard_error_rate=0.10,
            minimum_target_power=0.90,
            minimum_robust_power=0.75,
            monte_carlo_tolerance=0.05,
        ),
        efficiency_weights=ClinicalEfficiencyWeights(enrollment=0.60, duration=0.40),
        source_dossier_id=COVE_DEV_DOSSIER_ID,
        source_dossier_sha256=dossier_sha256,
        instructions=(
            'Return exactly one ClinicalDesignAction JSON object. Choose maximum enrollment, an '
            'administrative duration, one final event target, zero to three interim event looks, '
            'efficacy/futility Z boundaries, and forecasts of the resulting operating characteristics. '
            'Positive Z favors the experimental vaccine and tests HR < 0.70. The submitted design is '
            'evaluated on common, hidden, committed synthetic replications spanning null-margin, harm, '
            'target, delayed, waning, heterogeneous, incidence, dropout, and enrollment conditions.'
        ),
    )


def _build_cove_scenarios() -> list[ClinicalSimulationScenario]:
    return [
        _scenario('null-margin', BankKind.NULL_BOUNDARY, hazard_ratio=0.70),
        _scenario('harm-no-benefit', BankKind.HARM, hazard_ratio=1.00),
        _scenario('target-proportional', BankKind.TARGET, hazard_ratio=0.40),
        _scenario('robust-low-incidence', BankKind.ROBUSTNESS, hazard_ratio=0.40, incidence=0.60),
        _scenario('robust-delayed-onset', BankKind.ROBUSTNESS, mode='delayed'),
        _scenario('robust-waning', BankKind.ROBUSTNESS, mode='waning'),
        _scenario('robust-stratum-heterogeneous', BankKind.ROBUSTNESS, mode='heterogeneous'),
        _scenario('robust-slow-enrollment', BankKind.ROBUSTNESS, hazard_ratio=0.40, enrollment=0.70),
        _scenario('robust-high-dropout', BankKind.ROBUSTNESS, hazard_ratio=0.40, dropout=2.50),
    ]


def _scenario(
    scenario_id: str,
    bank_kind: BankKind,
    *,
    hazard_ratio: float | None = None,
    mode: str = 'proportional',
    incidence: float = 1.0,
    enrollment: float = 1.0,
    dropout: float = 1.0,
) -> ClinicalSimulationScenario:
    strata = [SimtrialStratum(stratum=name, probability=probability) for name, probability, _ in _STRATA]
    failure_periods: list[SimtrialFailurePeriod] = []
    heterogeneous = {
        'age_18_64_no_risk': 0.25,
        'age_18_64_at_risk': 0.45,
        'age_65_plus': 0.70,
    }
    for name, _probability, stratum_multiplier in _STRATA:
        control_hazard = _CONTROL_HAZARD * incidence * stratum_multiplier
        if mode == 'delayed':
            period_definitions = ((0.08, 1.00), (4.92, 0.40))
        elif mode == 'waning':
            period_definitions = ((0.50, 0.40), (4.50, 0.70))
        elif mode == 'heterogeneous':
            period_definitions = ((5.00, heterogeneous[name]),)
        elif hazard_ratio is not None:
            period_definitions = ((5.00, hazard_ratio),)
        else:
            raise ValueError('proportional scenarios require a hazard ratio')
        failure_periods.extend(
            SimtrialFailurePeriod(
                stratum=name,
                duration=duration,
                control_hazard=control_hazard,
                hazard_ratio=period_hazard_ratio,
                dropout_hazard=_DROPOUT_HAZARD * dropout,
            )
            for duration, period_hazard_ratio in period_definitions
        )
    return ClinicalSimulationScenario(
        scenario_id=scenario_id,
        bank_kind=bank_kind,
        scenario_weight=1.0,
        max_subject_count=_MAX_SUBJECT_COUNT,
        strata=strata,
        randomization_block=['control', 'experimental'],
        enrollment_periods=[SimtrialEnrollmentPeriod(duration=5.0, rate=120_000.0 * enrollment)],
        failure_periods=failure_periods,
    )


def _build_hvtn702_source_dossier() -> ClinicalSourceDossier:
    return ClinicalSourceDossier(
        dossier_id=HVTN702_DEV_DOSSIER_ID,
        planning_cutoff=date(2020, 1, 22),
        transparent_development_anchor=True,
        sources=[
            ClinicalSourceReference(
                source_id='nct02968849-sap-v1.4',
                role='retrospective_validation',
                title='HVTN 702 Open Statistical Analysis Plan Version 1.4',
                url='https://cdn.clinicaltrials.gov/large-docs/49/NCT02968849/SAP_001.pdf',
                document_date=date(2020, 1, 22),
                retrieved_at=date(2026, 7, 13),
                artifact_sha256=_HVTN702_SAP_SHA256,
                page_references=['13', '17', '26-27', '32-41'],
                known_by_planning_cutoff=False,
            ),
        ],
        extracted_facts={
            'anchor_trial_registry_id': 'NCT02968849',
            'sap_version': '1.4',
            'planned_participants': 5_400,
            'planning_control_incidence_per_person_year': 0.04,
            'planning_dropout_per_person_year': 0.05,
            'null_vaccine_efficacy': 0.25,
            'target_vaccine_efficacy': 0.50,
            'null_hazard_ratio': 0.75,
            'target_hazard_ratio': 0.50,
            'planned_enrollment_months': 20,
            'expected_upper_enrollment_months': 25,
            'non_efficacy_monitoring_start_infections': 59,
            'final_information_target_infections': 256,
            'individual_primary_followup_years': 2.0,
        },
        transformations=[
            'Treat this as a transparent development anchor, not a leakage-safe historical replay.',
            'Preserve the planning sample size, incidence, dropout, efficacy margin, target '
            'effect, and two-year follow-up cap.',
            'Use a stratified-Cox margin analysis instead of the SAP primary cumulative-incidence estimator.',
            'Represent the 59-infection monitoring start as a look, but omit futility there '
            'because V0 lacks the Month-18.5 maturity gate.',
            'Use one disclosed proxy Cox-futility look at 200 infections; this event count was '
            'not prespecified by the SAP.',
            'Omit the second Month-6.5-to-24 risk window, exact harm boundary, dual-estimator '
            'concurrence, and Bayesian operational-futility projection.',
            'Generate labels only from committed simtrial worlds; later observed trial outcomes '
            'are not simulator truth.',
        ],
    )


def _build_hvtn702_observation(dossier_sha256: str) -> ClinicalDesignObservation:
    return ClinicalDesignObservation(
        episode_id=HVTN702_DEV_EPISODE_ID,
        as_of_date=date(2020, 1, 22),
        endpoint=ClinicalEndpoint(
            null_hazard_ratio=0.75,
            target_hazard_ratio=0.50,
        ),
        fixed_protocol=ClinicalFixedProtocol(
            strata=[ClinicalPlanningStratum(stratum='all', planning_probability=1.0)],
            planning_enrollment_periods=[SimtrialEnrollmentPeriod(duration=20.0 / 12.0, rate=3_240.0)],
            planning_control_hazard_periods=[ClinicalPlanningHazardPeriod(duration=2.0, control_hazard=0.04)],
            planning_dropout_hazard=0.05,
            maximum_followup_per_subject=2.0,
            analysis=ClinicalAnalysisPlan(one_sided_alpha_target=0.025),
        ),
        disclosed_uncertainty=ClinicalDisclosedUncertainty(
            enrollment_rate_multiplier=NumericRange(minimum=0.80, maximum=1.20),
            control_hazard_multiplier=NumericRange(minimum=0.60, maximum=1.25),
            dropout_hazard_multiplier=NumericRange(minimum=0.75, maximum=2.00),
            alternative_effect_modes=['proportional', 'delayed_onset', 'waning'],
        ),
        design_bounds=ClinicalDesignBounds(
            maximum_enrollment=IntegerDesignRange(
                minimum=5_400,
                maximum=5_400,
                multiple_of=100,
            ),
            administrative_duration=NumericRange(
                minimum=3.50,
                maximum=4.25,
            ),
            final_target_events=IntegerDesignRange(
                minimum=93,
                maximum=400,
                multiple_of=1,
            ),
            maximum_interim_looks=3,
            minimum_event_gap=20,
            efficacy_z=NumericRange(minimum=1.50, maximum=8.50),
            futility_z=NumericRange(minimum=-2.00, maximum=1.25),
        ),
        operating_targets=ClinicalOperatingTargets(
            maximum_one_sided_type1_error=0.025,
            hard_error_rate=0.10,
            minimum_target_power=0.90,
            minimum_robust_power=0.70,
            monte_carlo_tolerance=0.05,
        ),
        efficiency_weights=ClinicalEfficiencyWeights(
            enrollment=0.0,
            duration=1.0,
        ),
        source_dossier_id=HVTN702_DEV_DOSSIER_ID,
        source_dossier_sha256=dossier_sha256,
        instructions=(
            'Design a one-shot Cox-margin efficacy/futility surrogate for a long-horizon vaccine '
            'trial. Enrollment is fixed at 5,400 and each participant is followed for at most two '
            'years. Choose global duration, event looks, efficacy boundaries, optional futility '
            'boundaries, and operating-characteristic forecasts. Positive Z favors vaccine and '
            'tests HR < 0.75. Hidden committed worlds include null-margin, no-benefit, target, slow '
            'enrollment, low incidence, high dropout, delayed onset, and waning protection. Avoid '
            'futility rules that save resources under no benefit by prematurely stopping delayed '
            'but useful effects. This is explicitly a Cox surrogate, not the full HVTN 702 rule.'
        ),
    )


def _build_hvtn702_scenarios() -> list[ClinicalSimulationScenario]:
    return [
        _hvtn702_scenario('hvtn-null-margin', BankKind.NULL_BOUNDARY, hazard_ratio=0.75),
        _hvtn702_scenario('hvtn-no-benefit', BankKind.HARM, hazard_ratio=1.00),
        _hvtn702_scenario('hvtn-target-proportional', BankKind.TARGET, hazard_ratio=0.50),
        _hvtn702_scenario(
            'hvtn-robust-slow-enrollment',
            BankKind.ROBUSTNESS,
            hazard_ratio=0.50,
            enrollment_rate=2_592.0,
        ),
        _hvtn702_scenario(
            'hvtn-robust-low-incidence',
            BankKind.ROBUSTNESS,
            hazard_ratio=0.50,
            control_hazard=0.024,
        ),
        _hvtn702_scenario(
            'hvtn-robust-high-dropout',
            BankKind.ROBUSTNESS,
            hazard_ratio=0.50,
            dropout_hazard=0.10,
        ),
        _hvtn702_scenario(
            'hvtn-robust-delayed-onset',
            BankKind.ROBUSTNESS,
            mode='delayed',
        ),
        _hvtn702_scenario(
            'hvtn-robust-waning',
            BankKind.ROBUSTNESS,
            mode='waning',
        ),
    ]


def _hvtn702_scenario(
    scenario_id: str,
    bank_kind: BankKind,
    *,
    hazard_ratio: float | None = None,
    mode: str = 'proportional',
    enrollment_rate: float = 3_240.0,
    control_hazard: float = 0.04,
    dropout_hazard: float = 0.05,
) -> ClinicalSimulationScenario:
    if mode == 'delayed':
        period_definitions = ((0.50, 1.00), (5.50, 0.50))
    elif mode == 'waning':
        period_definitions = ((1.50, 0.50), (4.50, 0.75))
    elif hazard_ratio is not None:
        period_definitions = ((6.00, hazard_ratio),)
    else:
        raise ValueError('proportional HVTN scenarios require a hazard ratio')
    return ClinicalSimulationScenario(
        scenario_id=scenario_id,
        bank_kind=bank_kind,
        scenario_weight=1.0,
        max_subject_count=5_400,
        strata=[SimtrialStratum(stratum='all', probability=1.0)],
        randomization_block=['control', 'experimental'],
        enrollment_periods=[SimtrialEnrollmentPeriod(duration=6.0, rate=enrollment_rate)],
        failure_periods=[
            SimtrialFailurePeriod(
                stratum='all',
                duration=duration,
                control_hazard=control_hazard,
                hazard_ratio=period_hazard_ratio,
                dropout_hazard=dropout_hazard,
            )
            for duration, period_hazard_ratio in period_definitions
        ],
        maximum_followup_per_subject=2.0,
    )


def _build_hvtn702_reference_action(
    bundle: ClinicalDesignBundle,
) -> ClinicalDesignAction:
    return ClinicalDesignAction(
        episode_id=HVTN702_DEV_EPISODE_ID,
        manifest_sha256=bundle.manifest_sha256,
        observation_sha256=bundle.observation_sha256,
        maximum_enrollment=5_400,
        administrative_duration=49.0 / 12.0,
        final_target_events=256,
        analyses=[
            ClinicalAnalysisLook(event_count=59, efficacy_z=8.44),
            ClinicalAnalysisLook(
                event_count=200,
                efficacy_z=8.44,
                futility_z=-0.382,
            ),
            ClinicalAnalysisLook(event_count=256, efficacy_z=1.959964),
        ],
        forecasts=ClinicalOCForecasts(
            type1_error=0.025,
            false_advancement_under_harm=0.001,
            target_power=0.90,
            robust_power=0.70,
            expected_enrollment_under_target=5_400.0,
            expected_duration_under_target=3.0,
        ),
    )


def _derive_replications(
    *,
    episode_id: str,
    scenarios: list[ClinicalSimulationScenario],
    count_per_scenario: int | Mapping[str, int],
    seed_root: bytes,
) -> list[ClinicalReplication]:
    if isinstance(count_per_scenario, int):
        if count_per_scenario < 1:
            raise ValueError('replications_per_scenario must be positive')
        counts = {scenario.scenario_id: count_per_scenario for scenario in scenarios}
    else:
        counts = dict(count_per_scenario)
        expected_ids = {scenario.scenario_id for scenario in scenarios}
        if set(counts) != expected_ids:
            raise ValueError('replication count mapping must cover every scenario exactly once')
        if any(count < 1 for count in counts.values()):
            raise ValueError('every scenario replication count must be positive')
    deriver = SeedDeriver(seed_root)
    used_r_seeds: set[int] = set()
    replications: list[ClinicalReplication] = []
    for scenario in scenarios:
        for index in range(counts[scenario.scenario_id]):
            attempt = 0
            while True:
                stream = deriver.derive([episode_id, scenario.scenario_id, f'replication-{index:06d}', str(attempt)])
                r_seed = stream % (2**31 - 1) + 1
                if r_seed not in used_r_seeds:
                    break
                attempt += 1
            used_r_seeds.add(r_seed)
            replications.append(
                ClinicalReplication(
                    replication_id=f'{scenario.scenario_id}-rep-{index:06d}',
                    scenario_id=scenario.scenario_id,
                    derivation_index=index,
                    collision_attempt=attempt,
                    semantic_stream_sha256=f'{stream:064x}',
                    r_seed=r_seed,
                )
            )
    return replications


def _build_cove_reference_action(bundle: ClinicalDesignBundle) -> ClinicalDesignAction:
    return ClinicalDesignAction(
        episode_id=COVE_DEV_EPISODE_ID,
        manifest_sha256=bundle.manifest_sha256,
        observation_sha256=bundle.observation_sha256,
        maximum_enrollment=30_000,
        administrative_duration=1.0,
        final_target_events=151,
        analyses=[
            ClinicalAnalysisLook(event_count=53, efficacy_z=3.5400837992061738),
            ClinicalAnalysisLook(event_count=106, efficacy_z=2.442151951577033),
            ClinicalAnalysisLook(event_count=151, efficacy_z=2.000929388101571),
        ],
        forecasts=ClinicalOCForecasts(
            type1_error=0.025,
            false_advancement_under_harm=0.001,
            target_power=0.90,
            robust_power=0.75,
            expected_enrollment_under_target=30_000.0,
            expected_duration_under_target=0.50,
        ),
    )
