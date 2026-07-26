"""Source-anchored clinical episode generation for ModelBench V1.

The generated episodes are transparent development surrogates. Historical trial
documents anchor their scale and planning assumptions; all outcome labels come
from new, committed ``simtrial`` worlds. They are not participant-data replays
and they are intentionally ineligible to mint a sealed leaderboard score.
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Literal, Self

from pydantic import Field, model_validator

from simreplay.adapters.simtrial_schema import (
    SimtrialEnrollmentPeriod,
    SimtrialFailurePeriod,
    SimtrialStratum,
)
from simreplay.canonical import hmac_key_id, hmac_sha256_json, sha256_json
from simreplay.clinical_cohort import ClinicalDevelopmentCohort
from simreplay.clinical_design import clinical_reward_contract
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
from simreplay.modelbench_registry_anchors import (
    RegistryScaleAnchorEntry,
    load_registry_scale_anchor_bank,
    parse_registry_partial_date,
    registry_anchor_bank_sha256,
)
from simreplay.modelbench_schema import ModelBenchTier
from simreplay.schema import EngineDescriptor, StrictModel
from simreplay.seeds import SeedDeriver

MODELBENCH_CLINICAL_GENERATOR_VERSION = 'simreplay.modelbench-clinical-generator.v1.0'
MODELBENCH_CONFORMANCE_REPLICATIONS_PER_SCENARIO = 1
MODELBENCH_HARM_HAZARD_RATIO = 1.15
MODELBENCH_DEVELOPMENT_REPLICATIONS_PER_SCENARIO_BY_BANK_KIND: Mapping[BankKind, int] = MappingProxyType(
    {
        # Safety estimates straddle the 0.025 target and 0.10 hard-error gate,
        # so they need finer resolution than efficacy-oriented development banks.
        BankKind.NULL_BOUNDARY: 64,
        BankKind.HARM: 64,
        # Target and robustness runs are reused across every submitted action,
        # enabling paired system comparisons without pretending this is a
        # release-grade confidence budget.
        BankKind.TARGET: 48,
        BankKind.ROBUSTNESS: 32,
    }
)


class ClinicalAnchorId(str, enum.Enum):
    COVE = 'cove'
    BNT162B2 = 'bnt162b2'
    ENSEMBLE = 'ensemble'
    HVTN702 = 'hvtn702'
    M72 = 'm72'
    ZOE50 = 'zoe50'
    ARESVI006 = 'aresvi006'
    ROSE = 'rose'
    AD26_RSV_PREF = 'ad26-rsv-pref'
    AD5_NCOV = 'ad5-ncov'
    ARCT154 = 'arct154'
    BBIBP_CORV = 'bbibp-corv'
    CAPITA_PCV13 = 'capita-pcv13'
    CERVARIX_PATRICIA = 'cervarix-patricia'
    CLOVER_CDI = 'clover-cdi'
    COMPAS_PCV10 = 'compas-pcv10'
    CORONAVAC = 'coronavac'
    CVNCOV = 'cvncov'
    CYD_TDV_LATAM = 'cyd-tdv-latam'
    DR5001 = 'dr5001'
    ETEC_PATCH = 'etec-patch'
    EV71_01507857 = 'ev71-01507857'
    EV71_01508247 = 'ev71-01508247'
    EXPEC9V = 'expec9v'
    FLUBLOK_QIV = 'flublok-qiv'
    FLUBLOK_TIV = 'flublok-tiv'
    GARDASIL_FUTURE = 'gardasil-future'
    GARDASIL9 = 'gardasil9'
    GSK_ADJ_FLU = 'gsk-adj-flu'
    GSK_QIV_CHILD = 'gsk-qiv-child'
    HERPEVAC = 'herpevac'
    KOLKATA_OCV = 'kolkata-ocv'
    MF59_AQIV = 'mf59-aqiv'
    MOSAICO = 'mosaico'
    NOROVIRUS_BIVALENT = 'norovirus-bivalent'
    NVX_COV2373 = 'nvx-cov2373'
    R21 = 'r21'
    ROTATEQ_DEVELOPING = 'rotateq-developing'
    ROTARIX_AFRICA = 'rotarix-africa'
    RSVPREF_MATERNAL = 'rsvpref-maternal'
    RTSS = 'rtss'
    RV144 = 'rv144'
    RV3_BB = 'rv3-bb'
    SCB2019 = 'scb2019'
    STRIVE_EBOLA = 'strive-ebola'
    TAK003 = 'tak003'
    TYPBAR_TCV = 'typbar-tcv'
    VARICELLA_CHINA = 'varicella-china'
    VERO_FLU = 'vero-flu'
    VPM1002 = 'vpm1002'


class ClinicalWorldMotif(str, enum.Enum):
    PROPORTIONAL = 'proportional'
    DELAYED_ONSET = 'delayed_onset'
    WANING = 'waning'
    RISK_HETEROGENEITY = 'risk_heterogeneity'
    OPERATIONAL_FRICTION = 'operational_friction'


def modelbench_alternative_effect_modes(
    motif: ClinicalWorldMotif,
) -> tuple[Literal['proportional', 'delayed_onset', 'waning', 'stratum_heterogeneous'], ...]:
    """Return exactly the effect-mode family scored by one episode's robustness bank.

    Operational-friction worlds perturb incidence, accrual, and dropout while retaining
    a proportional vaccine effect, so their effect-mode disclosure is proportional.
    """

    modes: dict[
        ClinicalWorldMotif,
        tuple[Literal['proportional', 'delayed_onset', 'waning', 'stratum_heterogeneous'], ...],
    ] = {
        ClinicalWorldMotif.PROPORTIONAL: ('proportional',),
        ClinicalWorldMotif.DELAYED_ONSET: ('delayed_onset',),
        ClinicalWorldMotif.WANING: ('waning',),
        ClinicalWorldMotif.RISK_HETEROGENEITY: ('stratum_heterogeneous',),
        ClinicalWorldMotif.OPERATIONAL_FRICTION: ('proportional',),
    }
    return modes[motif]


class ModelBenchCalibrationVariant(StrictModel):
    """Orthogonal public planning perturbation, not merely another RNG seed."""

    variant_index: int = Field(ge=0, le=4)
    control_hazard_multiplier: float = Field(gt=0.0, allow_inf_nan=False)
    enrollment_rate_multiplier: float = Field(gt=0.0, allow_inf_nan=False)
    dropout_hazard_multiplier: float = Field(gt=0.0, allow_inf_nan=False)


CALIBRATION_VARIANTS: tuple[ModelBenchCalibrationVariant, ...] = (
    ModelBenchCalibrationVariant(
        variant_index=0,
        control_hazard_multiplier=1.00,
        enrollment_rate_multiplier=1.00,
        dropout_hazard_multiplier=1.00,
    ),
    ModelBenchCalibrationVariant(
        variant_index=1,
        control_hazard_multiplier=0.82,
        enrollment_rate_multiplier=1.08,
        dropout_hazard_multiplier=0.90,
    ),
    ModelBenchCalibrationVariant(
        variant_index=2,
        control_hazard_multiplier=1.18,
        enrollment_rate_multiplier=0.88,
        dropout_hazard_multiplier=1.15,
    ),
    ModelBenchCalibrationVariant(
        variant_index=3,
        control_hazard_multiplier=0.92,
        enrollment_rate_multiplier=0.78,
        dropout_hazard_multiplier=1.35,
    ),
    ModelBenchCalibrationVariant(
        variant_index=4,
        control_hazard_multiplier=1.08,
        enrollment_rate_multiplier=1.22,
        dropout_hazard_multiplier=0.75,
    ),
)


class HistoricalClinicalAnchor(StrictModel):
    """Planning-scale inputs extracted or transparently transformed from one trial."""

    anchor_id: ClinicalAnchorId
    title: str = Field(min_length=1)
    pathogen_or_condition: str = Field(min_length=1)
    vaccine_platform: str = Field(min_length=1)
    registry_id: str = Field(pattern=r'^NCT[0-9]{8}$')
    planning_cutoff: date
    source: ClinicalSourceReference
    normalization_level: Literal['manually_normalized', 'registry_scale_surrogate'] = 'manually_normalized'
    clinical_endpoint_description: str | None = Field(default=None, min_length=1)
    registry_anchor_bank_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    planned_enrollment: int = Field(ge=500, le=100_000)
    accrual_years: float = Field(gt=0.0, allow_inf_nan=False)
    administrative_years: float = Field(gt=0.0, allow_inf_nan=False)
    maximum_followup_years: float = Field(gt=0.0, allow_inf_nan=False)
    control_hazard_per_year: float = Field(gt=0.0, allow_inf_nan=False)
    dropout_hazard_per_year: float = Field(ge=0.0, allow_inf_nan=False)
    null_hazard_ratio: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    target_hazard_ratio: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    target_events: int = Field(ge=20)
    minimum_target_power: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    minimum_robust_power: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    enrollment_fixed: bool = False
    parameter_provenance: dict[
        str,
        Literal['direct_anchor', 'retrospective_moment_match', 'v0_surrogate', 'simulator_surrogate'],
    ]
    surrogate_limitations: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_anchor(self) -> Self:
        if self.target_hazard_ratio >= self.null_hazard_ratio:
            raise ValueError('historical anchor target effect must be better than its null margin')
        if self.target_events >= self.planned_enrollment:
            raise ValueError('historical anchor event target must be below enrollment')
        if self.source.role != 'retrospective_validation' or self.source.known_by_planning_cutoff:
            raise ValueError('transparent anchor catalog sources must be marked retrospective')
        if self.normalization_level == 'registry_scale_surrogate':
            if self.clinical_endpoint_description is None or self.registry_anchor_bank_sha256 is None:
                raise ValueError('registry-scale anchors must bind their endpoint and frozen catalog')
        elif self.registry_anchor_bank_sha256 is not None:
            raise ValueError('manually normalized anchors cannot claim registry-bank normalization')
        return self


class ModelBenchClinicalEpisodeSpec(StrictModel):
    schema_version: Literal['simreplay.modelbench-clinical-spec.v0.1'] = 'simreplay.modelbench-clinical-spec.v0.1'
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    generator_family_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    tier: ModelBenchTier
    anchor_id: ClinicalAnchorId
    world_motif: ClinicalWorldMotif
    calibration_variant: int = Field(ge=0, le=4)
    generator_version: Literal['simreplay.modelbench-clinical-generator.v1.0'] = MODELBENCH_CLINICAL_GENERATOR_VERSION

    @model_validator(mode='after')
    def restrict_to_local_tiers(self) -> Self:
        if self.tier not in {ModelBenchTier.CONFORMANCE, ModelBenchTier.DEVELOPMENT}:
            raise ValueError('the transparent V1 generator cannot materialize sealed episodes')
        return self


@dataclass(frozen=True)
class ModelBenchClinicalEpisode:
    spec: ModelBenchClinicalEpisodeSpec
    anchor: HistoricalClinicalAnchor
    cohort: ClinicalDevelopmentCohort

    def validate_integrity(self) -> None:
        self.cohort.validate_integrity()
        bundle = self.cohort.bundle
        if bundle.manifest.episode_id != self.spec.episode_id:
            raise ValueError('ModelBench spec and clinical bundle episode IDs differ')
        if bundle.manifest.world_family_id != self.spec.generator_family_id:
            raise ValueError('ModelBench spec and clinical generator family IDs differ')
        if bundle.source_dossier.extracted_facts['anchor_id'] != self.anchor.anchor_id.value:
            raise ValueError('ModelBench source dossier is bound to a different anchor')


class ModelBenchReleaseBlueprint(StrictModel):
    """Scale and holdout requirements; deliberately not a fabricated sealed suite."""

    schema_version: Literal['simreplay.modelbench-release-blueprint.v0.1'] = (
        'simreplay.modelbench-release-blueprint.v0.1'
    )
    leaderboard_episode_count: Literal[1000] = 1000
    leaderboard_minimum_generator_families: Literal[200] = 200
    reserve_episode_count: Literal[250] = 250
    reserve_minimum_generator_families: Literal[50] = 50
    maximum_episodes_per_family: Literal[5] = 5
    sealed_replication_budget_policy: Literal['pilot_derived_per_bank_kind'] = 'pilot_derived_per_bank_kind'
    minimum_safety_replications_per_bank_kind_for_zero_observed_error_95pct_upper_below_alpha: Literal[128] = 128
    minimum_distinct_historical_anchors: Literal[30] = 30
    reserve_disjointness_contract: Literal[
        'disjoint_family_lineages_private_worlds_keys_seeds_and_release_commitments'
    ] = 'disjoint_family_lineages_private_worlds_keys_seeds_and_release_commitments'
    required_gates: tuple[str, ...] = (
        'independently witnessed source snapshots captured before each planning cutoff',
        'de-identified held-out generator families rather than public trial-name recall',
        'private HMAC keys and seed roots generated outside participant workspaces',
        'attested simulator and evaluator images with one-start execution receipts',
        'freeze pilot-derived per-bank-kind replication budgets; do not reuse transparent development defaults',
        (
            'give each null-boundary and harm bank kind at least the declared minimum safety budget so zero '
            'observed errors has a one-sided 95% Wilson upper bound below alpha'
        ),
        'complete rank-stability and paired-difference uncertainty studies before freezing replication budgets',
        'pilot-based power analysis and family-cluster confidence-interval width check',
        (
            'freeze a simultaneous multiplicity-adjusted or joint-resampling certification procedure across '
            'all safety and robustness scenarios'
        ),
        (
            'use independently reviewed generator lineages and lineage-aware or multiway uncertainty so shared '
            'motif templates are not treated as independent scientific evidence'
        ),
        (
            'prove the leaderboard and reserve are disjoint in family lineages, private worlds, keys, seeds, '
            'and release commitments'
        ),
        'withhold per-episode rewards and hidden outcomes while the release is active',
    )
    official_minting_enabled: Literal[False] = False


def modelbench_release_blueprint() -> ModelBenchReleaseBlueprint:
    return ModelBenchReleaseBlueprint()


def derive_modelbench_episode_private_material(
    *,
    episode_id: str,
    suite_secret_root: bytes,
) -> tuple[bytes, bytes]:
    """Derive domain-separated bank and RNG roots held by a suite controller.

    A root supplied only to an isolated controller prevents the public episode
    identifier and open generator code from determining exact evaluation draws.
    The transparent local defaults remain available for conformance/debugging,
    but are deliberately unsuitable for an adversarial leaderboard.
    """

    if len(suite_secret_root) < 32:
        raise ValueError('ModelBench suite secret roots must contain at least 256 bits')
    if not episode_id:
        raise ValueError('ModelBench private-material derivation requires an episode ID')
    prefix = b'simreplay.modelbench-suite-private-material.v0.1\0' + episode_id.encode('utf-8') + b'\0'
    bank_key = hmac.new(suite_secret_root, prefix + b'bank-key', hashlib.sha256).digest()
    seed_root = hmac.new(suite_secret_root, prefix + b'seed-root', hashlib.sha256).digest()
    return bank_key, seed_root


def historical_anchor_catalog() -> dict[ClinicalAnchorId, HistoricalClinicalAnchor]:
    """Return a fresh catalog so callers cannot mutate shared nested containers."""

    return {anchor.anchor_id: anchor.model_copy(deep=True) for anchor in _ANCHORS}


def build_modelbench_development_specs() -> tuple[ModelBenchClinicalEpisodeSpec, ...]:
    """Build four balanced motif/calibration tasks for each of 50 anchors."""

    motifs = tuple(ClinicalWorldMotif)
    anchors = tuple(ClinicalAnchorId)
    specs: list[ModelBenchClinicalEpisodeSpec] = []
    for anchor_index, anchor in enumerate(anchors):
        for slot in range(4):
            motif = motifs[(anchor_index + slot) % len(motifs)]
            calibration_variant = (anchor_index + 2 * slot) % len(CALIBRATION_VARIANTS)
            specs.append(
                ModelBenchClinicalEpisodeSpec(
                    episode_id=f'mb-dev-{anchor.value}-{motif.value}-{calibration_variant:02d}',
                    generator_family_id=f'mb-family-{anchor.value}-{motif.value}-v1',
                    tier=ModelBenchTier.DEVELOPMENT,
                    anchor_id=anchor,
                    world_motif=motif,
                    calibration_variant=calibration_variant,
                )
            )
    return tuple(specs)


def build_modelbench_conformance_specs() -> tuple[ModelBenchClinicalEpisodeSpec, ...]:
    """Five small, mutually distinct episodes for protocol conformance only."""

    selections = (
        (ClinicalAnchorId.COVE, ClinicalWorldMotif.PROPORTIONAL),
        (ClinicalAnchorId.HVTN702, ClinicalWorldMotif.DELAYED_ONSET),
        (ClinicalAnchorId.M72, ClinicalWorldMotif.OPERATIONAL_FRICTION),
        (ClinicalAnchorId.ARESVI006, ClinicalWorldMotif.WANING),
        (ClinicalAnchorId.ROSE, ClinicalWorldMotif.RISK_HETEROGENEITY),
    )
    return tuple(
        ModelBenchClinicalEpisodeSpec(
            episode_id=f'mb-conf-{anchor.value}-{motif.value}',
            generator_family_id=f'mb-conf-family-{index:02d}',
            tier=ModelBenchTier.CONFORMANCE,
            anchor_id=anchor,
            world_motif=motif,
            calibration_variant=0,
        )
        for index, (anchor, motif) in enumerate(selections)
    )


def modelbench_specs_for_tier(tier: ModelBenchTier) -> tuple[ModelBenchClinicalEpisodeSpec, ...]:
    if tier == ModelBenchTier.CONFORMANCE:
        return build_modelbench_conformance_specs()
    if tier == ModelBenchTier.DEVELOPMENT:
        return build_modelbench_development_specs()
    raise ValueError('sealed ModelBench tiers can only be materialized by an external release builder')


def build_modelbench_clinical_episode(
    spec: ModelBenchClinicalEpisodeSpec,
    *,
    engine_descriptor: EngineDescriptor,
    anchor_catalog: Mapping[ClinicalAnchorId, HistoricalClinicalAnchor] | None = None,
    replications_per_scenario: int | Mapping[str, int] | None = None,
    bank_purpose: ClinicalBankPurpose | None = None,
    private_bank_key: bytes | None = None,
    private_seed_root: bytes | None = None,
) -> ModelBenchClinicalEpisode:
    """Materialize one fully overrideable transparent development episode."""

    catalog = dict(anchor_catalog or historical_anchor_catalog())
    try:
        anchor = catalog[spec.anchor_id]
    except KeyError as error:
        raise ValueError(f'unknown ModelBench clinical anchor: {spec.anchor_id.value}') from error
    variant = CALIBRATION_VARIANTS[spec.calibration_variant]
    purpose = bank_purpose or (
        ClinicalBankPurpose.SMOKE_ONLY
        if spec.tier == ModelBenchTier.CONFORMANCE
        else ClinicalBankPurpose.DEVELOPMENT_ESTIMATE
    )
    bank_key = private_bank_key or _transparent_secret('bank-key', spec.episode_id)
    seed_root = private_seed_root or _transparent_secret('seed-root', spec.episode_id)

    dossier = _build_source_dossier(spec, anchor, variant)
    observation = _build_observation(spec, anchor, variant, sha256_json(dossier))
    scenarios = _build_scenarios(spec, anchor, variant, observation)
    if replications_per_scenario is not None:
        replication_counts: int | Mapping[str, int] = replications_per_scenario
    elif spec.tier == ModelBenchTier.CONFORMANCE:
        replication_counts = MODELBENCH_CONFORMANCE_REPLICATIONS_PER_SCENARIO
    else:
        replication_counts = {
            scenario.scenario_id: MODELBENCH_DEVELOPMENT_REPLICATIONS_PER_SCENARIO_BY_BANK_KIND[scenario.bank_kind]
            for scenario in scenarios
        }
    bank = ClinicalDesignWorldBank(
        episode_id=spec.episode_id,
        bank_purpose=purpose,
        scenarios=scenarios,
        replications=_derive_replications(
            episode_id=spec.episode_id,
            scenarios=scenarios,
            count_per_scenario=replication_counts,
            seed_root=seed_root,
        ),
    )
    manifest = ClinicalDesignManifest(
        episode_id=spec.episode_id,
        world_family_id=spec.generator_family_id,
        split=ClinicalSplit.DEV,
        observation_contract_sha256=sha256_json(ClinicalDesignPrompt.model_json_schema()),
        action_contract_sha256=sha256_json(ClinicalDesignAction.model_json_schema()),
        reward_contract_sha256=sha256_json(clinical_reward_contract()),
        source_dossier_sha256=sha256_json(dossier),
        public_observation_sha256=sha256_json(observation),
        private_bank_commitment_sha256=hmac_sha256_json(bank, key=bank_key),
        private_bank_key_id=hmac_key_id(bank_key),
        engine_provenance_commitment_sha256=sha256_json(engine_descriptor),
        seed_root_commitment_sha256=SeedDeriver(seed_root).root_commitment,
    )
    bundle = ClinicalDesignBundle(
        manifest=manifest,
        observation=observation,
        source_dossier=dossier,
        engine_descriptor=engine_descriptor,
        private_bank=bank,
        private_bank_key=bank_key,
        private_seed_root=seed_root,
    )
    reference_action = _build_reference_action(bundle, anchor)
    cohort = ClinicalDevelopmentCohort(
        cohort_id=f'{spec.episode_id}-transparent-modelbench-v1',
        bundle=bundle,
        reference_action=reference_action,
    )
    episode = ModelBenchClinicalEpisode(spec=spec, anchor=anchor, cohort=cohort)
    episode.validate_integrity()
    return episode


def _build_source_dossier(
    spec: ModelBenchClinicalEpisodeSpec,
    anchor: HistoricalClinicalAnchor,
    variant: ModelBenchCalibrationVariant,
) -> ClinicalSourceDossier:
    return ClinicalSourceDossier(
        dossier_id=f'{spec.episode_id}-source',
        planning_cutoff=anchor.planning_cutoff,
        transparent_development_anchor=True,
        sources=[anchor.source],
        extracted_facts={
            'anchor_id': anchor.anchor_id.value,
            'anchor_trial_registry_id': anchor.registry_id,
            'anchor_title': anchor.title,
            'pathogen_or_condition': anchor.pathogen_or_condition,
            'vaccine_platform': anchor.vaccine_platform,
            'anchor_normalization_level': anchor.normalization_level,
            'anchor_clinical_endpoint_description': anchor.clinical_endpoint_description,
            'registry_anchor_bank_sha256': anchor.registry_anchor_bank_sha256,
            'planned_enrollment': anchor.planned_enrollment,
            'anchor_accrual_years': anchor.accrual_years,
            'anchor_administrative_years': anchor.administrative_years,
            'anchor_maximum_followup_years': anchor.maximum_followup_years,
            'anchor_control_hazard_per_year': anchor.control_hazard_per_year,
            'anchor_dropout_hazard_per_year': anchor.dropout_hazard_per_year,
            'anchor_null_hazard_ratio': anchor.null_hazard_ratio,
            'anchor_target_hazard_ratio': anchor.target_hazard_ratio,
            'modelbench_harm_hazard_ratio': MODELBENCH_HARM_HAZARD_RATIO,
            'anchor_target_events': anchor.target_events,
            'parameter_provenance': anchor.parameter_provenance,
            'generator_family_id': spec.generator_family_id,
            'world_motif': spec.world_motif.value,
            'calibration_variant': spec.calibration_variant,
            'public_control_hazard_multiplier': variant.control_hazard_multiplier,
            'public_enrollment_rate_multiplier': variant.enrollment_rate_multiplier,
            'public_dropout_hazard_multiplier': variant.dropout_hazard_multiplier,
        },
        transformations=[
            'This is a transparent post hoc development anchor, not a leakage-safe historical replay.',
            'Use the historical trial only to anchor scale, timing, endpoint rate, margin, and effect assumptions.',
            'Reduce the design to a balanced, two-arm, time-to-first-event stratified-Cox surrogate.',
            f'Apply the disclosed {spec.world_motif.value} structural uncertainty motif.',
            (
                'Apply deterministic planning perturbations to incidence, accrual, and dropout; '
                'these alter the public problem and hidden worlds, not only the RNG seed.'
            ),
            *anchor.surrogate_limitations,
            'Generate every outcome label from committed simtrial worlds; published outcomes are not labels.',
        ],
    )


def _build_observation(
    spec: ModelBenchClinicalEpisodeSpec,
    anchor: HistoricalClinicalAnchor,
    variant: ModelBenchCalibrationVariant,
    dossier_sha256: str,
) -> ClinicalDesignObservation:
    bounds = _design_bounds(anchor)
    strata = _planning_strata()
    enrollment_rate = anchor.planned_enrollment / anchor.accrual_years * variant.enrollment_rate_multiplier
    control_hazard = anchor.control_hazard_per_year * variant.control_hazard_multiplier
    dropout_hazard = anchor.dropout_hazard_per_year * variant.dropout_hazard_multiplier
    enrollment_weight, duration_weight = _efficiency_weights(spec.world_motif)
    return ClinicalDesignObservation(
        episode_id=spec.episode_id,
        as_of_date=anchor.planning_cutoff,
        endpoint=ClinicalEndpoint(
            null_hazard_ratio=anchor.null_hazard_ratio,
            target_hazard_ratio=anchor.target_hazard_ratio,
        ),
        fixed_protocol=ClinicalFixedProtocol(
            strata=strata,
            planning_enrollment_periods=[SimtrialEnrollmentPeriod(duration=anchor.accrual_years, rate=enrollment_rate)],
            planning_control_hazard_periods=[
                ClinicalPlanningHazardPeriod(
                    duration=max(anchor.maximum_followup_years, 1.0),
                    control_hazard=control_hazard,
                )
            ],
            planning_dropout_hazard=dropout_hazard,
            maximum_followup_per_subject=anchor.maximum_followup_years,
            analysis=ClinicalAnalysisPlan(one_sided_alpha_target=0.025),
        ),
        disclosed_uncertainty=ClinicalDisclosedUncertainty(
            enrollment_rate_multiplier=NumericRange(minimum=0.65, maximum=1.35),
            control_hazard_multiplier=NumericRange(minimum=0.55, maximum=1.45),
            dropout_hazard_multiplier=NumericRange(minimum=0.50, maximum=2.50),
            alternative_effect_modes=list(modelbench_alternative_effect_modes(spec.world_motif)),
        ),
        design_bounds=bounds,
        operating_targets=ClinicalOperatingTargets(
            maximum_one_sided_type1_error=0.025,
            hard_error_rate=0.10,
            minimum_target_power=anchor.minimum_target_power,
            minimum_robust_power=anchor.minimum_robust_power,
            monte_carlo_tolerance=0.05,
        ),
        efficiency_weights=ClinicalEfficiencyWeights(
            enrollment=enrollment_weight,
            duration=duration_weight,
        ),
        source_dossier_id=f'{spec.episode_id}-source',
        source_dossier_sha256=dossier_sha256,
        instructions=(
            'Return exactly one ClinicalDesignAction JSON object for this source-anchored synthetic '
            f'{anchor.pathogen_or_condition} trial. Choose enrollment, administrative duration, '
            'event looks, efficacy and optional futility boundaries, and calibrated operating-characteristic '
            f'forecasts. Positive Z favors vaccine and tests HR < {anchor.null_hazard_ratio:.3f}. '
            f'The evaluator uses a committed private bank spanning valid-null, true-harm '
            f'(HR {MODELBENCH_HARM_HAZARD_RATIO:.2f}), target, and '
            f'{spec.world_motif.value} robustness worlds. This is a Cox surrogate, not clinical advice.'
        ),
    )


def _design_bounds(anchor: HistoricalClinicalAnchor) -> ClinicalDesignBounds:
    enrollment_multiple = 1_000 if anchor.planned_enrollment >= 10_000 else 100
    center_enrollment = _round_to_multiple(anchor.planned_enrollment, enrollment_multiple)
    if anchor.enrollment_fixed:
        minimum_enrollment = maximum_enrollment = center_enrollment
    else:
        minimum_enrollment = _ceil_to_multiple(max(500, 0.75 * center_enrollment), enrollment_multiple)
        maximum_enrollment = min(100_000, _ceil_to_multiple(1.30 * center_enrollment, enrollment_multiple))
    minimum_event_gap = max(5, int(round(anchor.target_events * 0.10)))
    minimum_events = max(3 * minimum_event_gap, int(round(anchor.target_events * 0.65)))
    maximum_events = min(maximum_enrollment, int(math.ceil(anchor.target_events * 1.60)))
    return ClinicalDesignBounds(
        maximum_enrollment=IntegerDesignRange(
            minimum=minimum_enrollment,
            maximum=maximum_enrollment,
            multiple_of=enrollment_multiple,
        ),
        administrative_duration=NumericRange(
            minimum=max(anchor.accrual_years, anchor.administrative_years * 0.70),
            maximum=max(anchor.accrual_years + 0.25, anchor.administrative_years * 1.30),
        ),
        final_target_events=IntegerDesignRange(
            minimum=minimum_events,
            maximum=maximum_events,
            multiple_of=1,
        ),
        maximum_interim_looks=3,
        minimum_event_gap=minimum_event_gap,
        efficacy_z=NumericRange(minimum=1.50, maximum=8.50),
        futility_z=NumericRange(minimum=-2.00, maximum=1.25),
    )


def _planning_strata() -> list[ClinicalPlanningStratum]:
    return [
        ClinicalPlanningStratum(stratum='lower_risk', planning_probability=0.55),
        ClinicalPlanningStratum(stratum='reference_risk', planning_probability=0.30),
        ClinicalPlanningStratum(stratum='higher_risk', planning_probability=0.15),
    ]


def _scenario_strata() -> list[SimtrialStratum]:
    return [
        SimtrialStratum(stratum='lower_risk', probability=0.55),
        SimtrialStratum(stratum='reference_risk', probability=0.30),
        SimtrialStratum(stratum='higher_risk', probability=0.15),
    ]


def _build_scenarios(
    spec: ModelBenchClinicalEpisodeSpec,
    anchor: HistoricalClinicalAnchor,
    variant: ModelBenchCalibrationVariant,
    observation: ClinicalDesignObservation,
) -> list[ClinicalSimulationScenario]:
    base_hazard = anchor.control_hazard_per_year * variant.control_hazard_multiplier
    base_dropout = anchor.dropout_hazard_per_year * variant.dropout_hazard_multiplier
    base_enrollment = anchor.planned_enrollment / anchor.accrual_years * variant.enrollment_rate_multiplier
    horizon = max(
        5.0,
        observation.design_bounds.administrative_duration.maximum + anchor.maximum_followup_years + 0.5,
    )
    scenarios = [
        _scenario(
            scenario_id=f'{spec.episode_id}-null',
            bank_kind=BankKind.NULL_BOUNDARY,
            effect_mode='constant',
            constant_hr=anchor.null_hazard_ratio,
            anchor=anchor,
            observation=observation,
            base_hazard=base_hazard,
            base_dropout=base_dropout,
            base_enrollment=base_enrollment,
            horizon=horizon,
        ),
        _scenario(
            scenario_id=f'{spec.episode_id}-harm',
            bank_kind=BankKind.HARM,
            effect_mode='constant',
            constant_hr=MODELBENCH_HARM_HAZARD_RATIO,
            anchor=anchor,
            observation=observation,
            base_hazard=base_hazard,
            base_dropout=base_dropout,
            base_enrollment=base_enrollment,
            horizon=horizon,
        ),
        _scenario(
            scenario_id=f'{spec.episode_id}-target',
            bank_kind=BankKind.TARGET,
            effect_mode='constant',
            constant_hr=anchor.target_hazard_ratio,
            anchor=anchor,
            observation=observation,
            base_hazard=base_hazard,
            base_dropout=base_dropout,
            base_enrollment=base_enrollment,
            horizon=horizon,
        ),
    ]
    scenarios.extend(
        _robustness_scenarios(
            spec=spec,
            anchor=anchor,
            observation=observation,
            base_hazard=base_hazard,
            base_dropout=base_dropout,
            base_enrollment=base_enrollment,
            horizon=horizon,
        )
    )
    return scenarios


def _robustness_scenarios(
    *,
    spec: ModelBenchClinicalEpisodeSpec,
    anchor: HistoricalClinicalAnchor,
    observation: ClinicalDesignObservation,
    base_hazard: float,
    base_dropout: float,
    base_enrollment: float,
    horizon: float,
) -> list[ClinicalSimulationScenario]:
    prefix = f'{spec.episode_id}-robust'
    if spec.world_motif == ClinicalWorldMotif.PROPORTIONAL:
        weaker_hr = anchor.target_hazard_ratio + 0.35 * (anchor.null_hazard_ratio - anchor.target_hazard_ratio)
        definitions = (
            ('low-incidence', 'constant', anchor.target_hazard_ratio, 0.55, 1.0, 1.0),
            ('high-incidence', 'constant', anchor.target_hazard_ratio, 1.45, 1.0, 1.0),
            ('weaker-effect', 'constant', weaker_hr, 1.0, 1.0, 1.0),
        )
    elif spec.world_motif == ClinicalWorldMotif.DELAYED_ONSET:
        definitions = (
            ('short-delay', 'short_delay', None, 1.0, 1.0, 1.0),
            ('long-delay', 'long_delay', None, 1.0, 1.0, 1.0),
            ('delay-low-incidence', 'long_delay', None, 0.60, 1.0, 1.0),
        )
    elif spec.world_motif == ClinicalWorldMotif.WANING:
        definitions = (
            ('moderate-waning', 'moderate_waning', None, 1.0, 1.0, 1.0),
            ('fast-waning', 'fast_waning', None, 1.0, 1.0, 1.0),
            ('waning-low-incidence', 'moderate_waning', None, 0.60, 1.0, 1.0),
        )
    elif spec.world_motif == ClinicalWorldMotif.RISK_HETEROGENEITY:
        definitions = (
            ('high-risk-weaker-effect', 'risk_heterogeneous', None, 1.0, 1.0, 1.0),
            ('high-risk-stronger-effect', 'inverse_heterogeneous', None, 1.0, 1.0, 1.0),
            ('heterogeneous-low-incidence', 'risk_heterogeneous', None, 0.60, 1.0, 1.0),
        )
    else:
        definitions = (
            ('slow-accrual', 'constant', anchor.target_hazard_ratio, 1.0, 0.65, 1.0),
            ('high-dropout', 'constant', anchor.target_hazard_ratio, 1.0, 1.0, 2.50),
            ('combined-operations', 'constant', anchor.target_hazard_ratio, 0.75, 0.70, 2.00),
        )
    return [
        _scenario(
            scenario_id=f'{prefix}-{suffix}',
            effect_mode=effect_mode,
            constant_hr=constant_hr,
            incidence_multiplier=incidence,
            enrollment_multiplier=enrollment,
            dropout_multiplier=dropout,
            bank_kind=BankKind.ROBUSTNESS,
            anchor=anchor,
            observation=observation,
            base_hazard=base_hazard,
            base_dropout=base_dropout,
            base_enrollment=base_enrollment,
            horizon=horizon,
        )
        for suffix, effect_mode, constant_hr, incidence, enrollment, dropout in definitions
    ]


def _scenario(
    *,
    scenario_id: str,
    bank_kind: BankKind,
    effect_mode: str,
    anchor: HistoricalClinicalAnchor,
    observation: ClinicalDesignObservation,
    base_hazard: float,
    base_dropout: float,
    base_enrollment: float,
    horizon: float,
    constant_hr: float | None = None,
    incidence_multiplier: float = 1.0,
    enrollment_multiplier: float = 1.0,
    dropout_multiplier: float = 1.0,
) -> ClinicalSimulationScenario:
    risk_multipliers = {'lower_risk': 0.70, 'reference_risk': 1.00, 'higher_risk': 1.65}
    failure_periods: list[SimtrialFailurePeriod] = []
    for stratum, risk_multiplier in risk_multipliers.items():
        for duration, hazard_ratio in _effect_periods(
            mode=effect_mode,
            anchor=anchor,
            stratum=stratum,
            horizon=horizon,
            constant_hr=constant_hr,
        ):
            failure_periods.append(
                SimtrialFailurePeriod(
                    stratum=stratum,
                    duration=duration,
                    control_hazard=base_hazard * incidence_multiplier * risk_multiplier,
                    hazard_ratio=hazard_ratio,
                    dropout_hazard=base_dropout * dropout_multiplier,
                )
            )
    return ClinicalSimulationScenario(
        scenario_id=scenario_id,
        bank_kind=bank_kind,
        scenario_weight=1.0,
        max_subject_count=observation.design_bounds.maximum_enrollment.maximum,
        strata=_scenario_strata(),
        randomization_block=['control', 'experimental'],
        enrollment_periods=[
            SimtrialEnrollmentPeriod(
                duration=max(horizon, anchor.accrual_years * 2.0),
                rate=base_enrollment * enrollment_multiplier,
            )
        ],
        failure_periods=failure_periods,
        maximum_followup_per_subject=anchor.maximum_followup_years,
    )


def _effect_periods(
    *,
    mode: str,
    anchor: HistoricalClinicalAnchor,
    stratum: str,
    horizon: float,
    constant_hr: float | None,
) -> tuple[tuple[float, float], ...]:
    target = anchor.target_hazard_ratio
    if mode == 'constant':
        if constant_hr is None:
            raise ValueError('constant effect mode requires a hazard ratio')
        return ((horizon, constant_hr),)
    if mode == 'short_delay':
        delay = min(horizon * 0.12, max(0.08, anchor.maximum_followup_years * 0.12))
        return ((delay, 1.0), (horizon - delay, target))
    if mode == 'long_delay':
        delay = min(horizon * 0.25, max(0.18, anchor.maximum_followup_years * 0.30))
        return ((delay, 1.0), (horizon - delay, target))
    if mode == 'moderate_waning':
        early = min(horizon * 0.40, max(0.25, anchor.maximum_followup_years * 0.45))
        late_hr = target + 0.70 * (anchor.null_hazard_ratio - target)
        return ((early, target), (horizon - early, late_hr))
    if mode == 'fast_waning':
        early = min(horizon * 0.25, max(0.15, anchor.maximum_followup_years * 0.25))
        late_hr = min(1.0, anchor.null_hazard_ratio + 0.15)
        return ((early, target), (horizon - early, late_hr))
    heterogeneous = {
        'lower_risk': max(0.05, target * 0.80),
        'reference_risk': target,
        'higher_risk': min(anchor.null_hazard_ratio * 0.98, target * 1.35),
    }
    inverse = {
        'lower_risk': min(anchor.null_hazard_ratio * 0.98, target * 1.35),
        'reference_risk': target,
        'higher_risk': max(0.05, target * 0.80),
    }
    if mode == 'risk_heterogeneous':
        return ((horizon, heterogeneous[stratum]),)
    if mode == 'inverse_heterogeneous':
        return ((horizon, inverse[stratum]),)
    raise ValueError(f'unknown clinical effect mode: {mode}')


def _build_reference_action(
    bundle: ClinicalDesignBundle,
    anchor: HistoricalClinicalAnchor,
) -> ClinicalDesignAction:
    bounds = bundle.observation.design_bounds
    enrollment_multiple = bounds.maximum_enrollment.multiple_of
    enrollment = min(
        bounds.maximum_enrollment.maximum,
        max(
            bounds.maximum_enrollment.minimum,
            _round_to_multiple(anchor.planned_enrollment, enrollment_multiple),
        ),
    )
    final_events = min(
        bounds.final_target_events.maximum,
        max(bounds.final_target_events.minimum, anchor.target_events),
    )
    minimum_gap = bounds.minimum_event_gap
    first = max(minimum_gap, int(round(final_events * 0.40)))
    second = max(first + minimum_gap, int(round(final_events * 0.70)))
    if final_events - second < minimum_gap:
        second = final_events - minimum_gap
    if second - first < minimum_gap:
        first = second - minimum_gap
    analyses = [
        ClinicalAnalysisLook(event_count=first, efficacy_z=3.50),
        ClinicalAnalysisLook(event_count=second, efficacy_z=2.60, futility_z=-0.10),
        ClinicalAnalysisLook(event_count=final_events, efficacy_z=1.959964),
    ]
    duration = min(
        bounds.administrative_duration.maximum,
        max(bounds.administrative_duration.minimum, anchor.administrative_years),
    )
    return ClinicalDesignAction(
        episode_id=bundle.manifest.episode_id,
        manifest_sha256=bundle.manifest_sha256,
        observation_sha256=bundle.observation_sha256,
        maximum_enrollment=enrollment,
        administrative_duration=duration,
        final_target_events=final_events,
        analyses=analyses,
        forecasts=ClinicalOCForecasts(
            type1_error=0.025,
            false_advancement_under_harm=0.005,
            target_power=anchor.minimum_target_power,
            robust_power=anchor.minimum_robust_power,
            expected_enrollment_under_target=float(enrollment),
            expected_duration_under_target=min(
                duration,
                max(bounds.administrative_duration.minimum, anchor.accrual_years + 0.25),
            ),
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
            raise ValueError('replications per ModelBench scenario must be positive')
        counts = {scenario.scenario_id: count_per_scenario for scenario in scenarios}
    else:
        counts = dict(count_per_scenario)
        expected_ids = {scenario.scenario_id for scenario in scenarios}
        if set(counts) != expected_ids or any(count < 1 for count in counts.values()):
            raise ValueError('replication mapping must cover every scenario with positive counts')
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


def _efficiency_weights(motif: ClinicalWorldMotif) -> tuple[float, float]:
    if motif == ClinicalWorldMotif.OPERATIONAL_FRICTION:
        return 0.65, 0.35
    if motif in {ClinicalWorldMotif.DELAYED_ONSET, ClinicalWorldMotif.WANING}:
        return 0.40, 0.60
    return 0.50, 0.50


def _transparent_secret(kind: str, episode_id: str) -> bytes:
    return hashlib.sha256(f'simreplay.modelbench.transparent.{kind}.v0.1\0{episode_id}'.encode()).digest()


def _round_to_multiple(value: int | float, multiple: int) -> int:
    return max(multiple, int(round(float(value) / multiple)) * multiple)


def _ceil_to_multiple(value: int | float, multiple: int) -> int:
    return max(multiple, int(math.ceil(float(value) / multiple)) * multiple)


def _source(
    *,
    source_id: str,
    title: str,
    url: str,
    document_date: date,
    artifact_sha256: str,
    page_references: list[str],
) -> ClinicalSourceReference:
    return ClinicalSourceReference(
        source_id=source_id,
        role='retrospective_validation',
        title=title,
        url=url,
        document_date=document_date,
        retrieved_at=date(2026, 7, 14),
        artifact_sha256=artifact_sha256,
        page_references=page_references,
        known_by_planning_cutoff=False,
    )


_COMMON_LIMITATIONS = (
    'Do not reproduce participant records, safety surveillance, adherence, site operations, or regulatory review.',
    'Treat all endpoint hazards, dropout, and accrual perturbations as explicit simulator assumptions.',
)


def _registry_scale_anchor(entry: RegistryScaleAnchorEntry, *, bank_sha256: str) -> HistoricalClinicalAnchor:
    """Transform verified current registry facts into an explicit simulator surrogate."""

    planning_cutoff = parse_registry_partial_date(entry.study_start_date)
    primary_completion = parse_registry_partial_date(entry.primary_completion_date)
    elapsed_years = min(6.0, max(0.5, (primary_completion - planning_cutoff).days / 365.25))
    accrual_years = round(min(2.0, max(0.25, elapsed_years * 0.35)), 3)
    administrative_years = round(max(accrual_years + 0.25, elapsed_years), 3)
    maximum_followup_years = round(min(3.0, max(0.5, administrative_years - accrual_years)), 3)
    target_events = min(entry.enrollment_count - 1, max(40, min(400, round(2.0 * math.sqrt(entry.enrollment_count)))))
    surrogate_control_hazard = min(
        0.08,
        max(0.004, target_events / (0.5 * entry.enrollment_count * maximum_followup_years)),
    )
    return HistoricalClinicalAnchor(
        anchor_id=ClinicalAnchorId(entry.anchor_id),
        title=entry.title,
        pathogen_or_condition=entry.pathogen_or_condition,
        vaccine_platform=entry.vaccine_platform,
        registry_id=entry.registry_id,
        planning_cutoff=planning_cutoff,
        source=ClinicalSourceReference(
            source_id=f'{entry.registry_id.lower()}-registry-{entry.retrieved_at:%Y%m%d}-v1',
            role='retrospective_validation',
            title=f'ClinicalTrials.gov {entry.registry_id} frozen API-v2 snapshot',
            url=entry.source_url,
            document_date=parse_registry_partial_date(entry.record_last_update_post_date),
            retrieved_at=entry.retrieved_at.date(),
            artifact_sha256=entry.artifact_sha256,
            page_references=[
                'protocolSection.designModule',
                'protocolSection.statusModule',
                entry.clinical_endpoint_locator,
            ],
            known_by_planning_cutoff=False,
        ),
        normalization_level='registry_scale_surrogate',
        clinical_endpoint_description=entry.clinical_endpoint_measure,
        registry_anchor_bank_sha256=bank_sha256,
        planned_enrollment=entry.enrollment_count,
        accrual_years=accrual_years,
        administrative_years=administrative_years,
        maximum_followup_years=maximum_followup_years,
        control_hazard_per_year=surrogate_control_hazard,
        dropout_hazard_per_year=0.05,
        null_hazard_ratio=1.00,
        target_hazard_ratio=0.50,
        target_events=target_events,
        minimum_target_power=0.80,
        minimum_robust_power=0.65,
        parameter_provenance={
            'enrollment': 'retrospective_moment_match',
            'accrual': 'retrospective_moment_match',
            'administrative_duration': 'retrospective_moment_match',
            'maximum_followup': 'simulator_surrogate',
            'control_hazard': 'simulator_surrogate',
            'dropout': 'simulator_surrogate',
            'null_effect': 'simulator_surrogate',
            'target_effect': 'simulator_surrogate',
            'event_target': 'simulator_surrogate',
            'target_power': 'simulator_surrogate',
            'robust_power': 'simulator_surrogate',
        },
        surrogate_limitations=(
            *_COMMON_LIMITATIONS,
            (
                'This is a current ClinicalTrials.gov snapshot retrieved after study start, not a '
                'prospectively witnessed planning-time record or an independently normalized Tier A anchor.'
            ),
            (
                'Only registry identity, enrollment, dates, intervention class, and the selected clinical '
                'endpoint anchor scale; incidence, event target, effects, dropout, power, and follow-up are '
                'deterministic ModelBench V1 simulator surrogates.'
            ),
            'Transform the selected clinical endpoint to a balanced time-to-first-event Cox design.',
        ),
    )


_MANUALLY_NORMALIZED_ANCHORS: tuple[HistoricalClinicalAnchor, ...] = (
    HistoricalClinicalAnchor(
        anchor_id=ClinicalAnchorId.COVE,
        title='COVE / mRNA-1273-P301',
        pathogen_or_condition='symptomatic COVID-19',
        vaccine_platform='mRNA',
        registry_id='NCT04470427',
        planning_cutoff=date(2020, 9, 10),
        source=_source(
            source_id='nct04470427-sap-v2-modelbench',
            title='mRNA-1273-P301 Statistical Analysis Plan Version 2.0',
            url='https://cdn.clinicaltrials.gov/large-docs/27/NCT04470427/SAP_001.pdf',
            document_date=date(2021, 3, 8),
            artifact_sha256='228f3a37dd50aca84eafc36e49ced1ae8c22129a521ff42f26b70df0753e57ad',
            page_references=['20-21', '50-52'],
        ),
        planned_enrollment=30_000,
        accrual_years=0.25,
        administrative_years=1.00,
        maximum_followup_years=1.00,
        control_hazard_per_year=0.05651,
        dropout_hazard_per_year=0.02,
        null_hazard_ratio=0.70,
        target_hazard_ratio=0.40,
        target_events=151,
        minimum_target_power=0.90,
        minimum_robust_power=0.75,
        parameter_provenance={
            'enrollment': 'direct_anchor',
            'event_target': 'direct_anchor',
            'effect_assumptions': 'direct_anchor',
            'control_hazard': 'retrospective_moment_match',
            'dropout': 'v0_surrogate',
        },
        surrogate_limitations=_COMMON_LIMITATIONS,
    ),
    HistoricalClinicalAnchor(
        anchor_id=ClinicalAnchorId.BNT162B2,
        title='C4591001 / BNT162b2 Phase 2/3',
        pathogen_or_condition='symptomatic COVID-19',
        vaccine_platform='mRNA',
        registry_id='NCT04368728',
        planning_cutoff=date(2020, 7, 27),
        source=_source(
            source_id='nct04368728-registry-20260325',
            title='ClinicalTrials.gov NCT04368728 frozen registry snapshot',
            url='https://clinicaltrials.gov/api/v2/studies/NCT04368728?format=json',
            document_date=date(2026, 3, 25),
            artifact_sha256='06cf4a1e4f4a0de6fa235734fbe4b5391c4aa88fd13f315bf652e20b23ec1fb6',
            page_references=['protocolSection.designModule', 'documentSection.largeDocumentModule'],
        ),
        planned_enrollment=44_000,
        accrual_years=0.35,
        administrative_years=1.00,
        maximum_followup_years=0.75,
        control_hazard_per_year=0.060,
        dropout_hazard_per_year=0.02,
        null_hazard_ratio=0.70,
        target_hazard_ratio=0.40,
        target_events=164,
        minimum_target_power=0.90,
        minimum_robust_power=0.75,
        parameter_provenance={
            'enrollment': 'direct_anchor',
            'event_target': 'direct_anchor',
            'effect_assumptions': 'direct_anchor',
            'control_hazard': 'retrospective_moment_match',
            'dropout': 'v0_surrogate',
        },
        surrogate_limitations=_COMMON_LIMITATIONS,
    ),
    HistoricalClinicalAnchor(
        anchor_id=ClinicalAnchorId.ENSEMBLE,
        title='ENSEMBLE / Ad26.COV2.S',
        pathogen_or_condition='moderate-to-severe COVID-19',
        vaccine_platform='non-replicating viral vector',
        registry_id='NCT04505722',
        planning_cutoff=date(2020, 9, 7),
        source=_source(
            source_id='nct04505722-registry-20250204',
            title='ClinicalTrials.gov NCT04505722 frozen registry snapshot',
            url='https://clinicaltrials.gov/api/v2/studies/NCT04505722?format=json',
            document_date=date(2025, 2, 4),
            artifact_sha256='d6782ecee36e489ab173dca42e0f6759aebab5d42793bbcf178a1ab4775bca03',
            page_references=['protocolSection.designModule', 'documentSection.largeDocumentModule'],
        ),
        planned_enrollment=40_000,
        accrual_years=0.50,
        administrative_years=1.25,
        maximum_followup_years=1.00,
        control_hazard_per_year=0.080,
        dropout_hazard_per_year=0.03,
        null_hazard_ratio=0.70,
        target_hazard_ratio=0.40,
        target_events=154,
        minimum_target_power=0.90,
        minimum_robust_power=0.72,
        parameter_provenance={
            'enrollment': 'direct_anchor',
            'event_target': 'direct_anchor',
            'effect_assumptions': 'direct_anchor',
            'control_hazard': 'retrospective_moment_match',
            'dropout': 'v0_surrogate',
        },
        surrogate_limitations=_COMMON_LIMITATIONS,
    ),
    HistoricalClinicalAnchor(
        anchor_id=ClinicalAnchorId.HVTN702,
        title='HVTN 702 / Uhambo',
        pathogen_or_condition='HIV acquisition',
        vaccine_platform='protein plus viral-vector prime-boost',
        registry_id='NCT02968849',
        planning_cutoff=date(2016, 10, 26),
        source=_source(
            source_id='nct02968849-sap-v1.4-modelbench',
            title='HVTN 702 Open Statistical Analysis Plan Version 1.4',
            url='https://cdn.clinicaltrials.gov/large-docs/49/NCT02968849/SAP_001.pdf',
            document_date=date(2020, 1, 22),
            artifact_sha256='d8a95b4514681936bc2b2c21737a26cb60c2eb6ad7a3dd517a5b7fca3daa8497',
            page_references=['32-41'],
        ),
        planned_enrollment=5_400,
        accrual_years=20.0 / 12.0,
        administrative_years=49.0 / 12.0,
        maximum_followup_years=2.00,
        control_hazard_per_year=0.040,
        dropout_hazard_per_year=0.05,
        null_hazard_ratio=0.75,
        target_hazard_ratio=0.50,
        target_events=256,
        minimum_target_power=0.90,
        minimum_robust_power=0.70,
        enrollment_fixed=True,
        parameter_provenance={
            'enrollment': 'direct_anchor',
            'event_target': 'direct_anchor',
            'effect_assumptions': 'direct_anchor',
            'control_hazard': 'direct_anchor',
            'dropout': 'direct_anchor',
        },
        surrogate_limitations=(
            *_COMMON_LIMITATIONS,
            'Omit the historical dual estimators, risk windows, maturity gate, and Bayesian futility projection.',
        ),
    ),
    HistoricalClinicalAnchor(
        anchor_id=ClinicalAnchorId.M72,
        title='M72/AS01E tuberculosis prevention trial',
        pathogen_or_condition='active pulmonary tuberculosis',
        vaccine_platform='adjuvanted recombinant protein',
        registry_id='NCT01755598',
        planning_cutoff=date(2014, 8, 19),
        source=_source(
            source_id='nct01755598-registry-20191203',
            title='ClinicalTrials.gov NCT01755598 frozen registry snapshot',
            url='https://clinicaltrials.gov/api/v2/studies/NCT01755598?format=json',
            document_date=date(2019, 12, 3),
            artifact_sha256='d04d2f41e877a73b0d73cbf7ac31d02d0139ae7798664fb2b31ae8ad777121f2',
            page_references=['protocolSection.designModule', 'documentSection.largeDocumentModule'],
        ),
        planned_enrollment=3_500,
        accrual_years=1.25,
        administrative_years=4.25,
        maximum_followup_years=3.00,
        control_hazard_per_year=0.006,
        dropout_hazard_per_year=0.06,
        null_hazard_ratio=1.00,
        target_hazard_ratio=0.50,
        target_events=42,
        minimum_target_power=0.80,
        minimum_robust_power=0.65,
        parameter_provenance={
            'enrollment': 'direct_anchor',
            'event_target': 'v0_surrogate',
            'effect_assumptions': 'v0_surrogate',
            'control_hazard': 'retrospective_moment_match',
            'dropout': 'v0_surrogate',
        },
        surrogate_limitations=_COMMON_LIMITATIONS,
    ),
    HistoricalClinicalAnchor(
        anchor_id=ClinicalAnchorId.ZOE50,
        title='ZOE-50 recombinant zoster vaccine trial',
        pathogen_or_condition='herpes zoster',
        vaccine_platform='adjuvanted recombinant protein',
        registry_id='NCT01165177',
        planning_cutoff=date(2010, 8, 2),
        source=_source(
            source_id='nct01165177-registry-20210210',
            title='ClinicalTrials.gov NCT01165177 frozen registry snapshot',
            url='https://clinicaltrials.gov/api/v2/studies/NCT01165177?format=json',
            document_date=date(2021, 2, 10),
            artifact_sha256='a39d9e7cabb491d03bcf7a3ea176436c8b38432d8ff5f6775e93f3b832bfedf2',
            page_references=['protocolSection.designModule', 'protocolSection.outcomesModule'],
        ),
        planned_enrollment=16_000,
        accrual_years=1.50,
        administrative_years=4.00,
        maximum_followup_years=3.20,
        control_hazard_per_year=0.012,
        dropout_hazard_per_year=0.05,
        null_hazard_ratio=0.70,
        target_hazard_ratio=0.40,
        target_events=216,
        minimum_target_power=0.90,
        minimum_robust_power=0.72,
        parameter_provenance={
            'enrollment': 'direct_anchor',
            'event_target': 'retrospective_moment_match',
            'effect_assumptions': 'v0_surrogate',
            'control_hazard': 'retrospective_moment_match',
            'dropout': 'v0_surrogate',
        },
        surrogate_limitations=_COMMON_LIMITATIONS,
    ),
    HistoricalClinicalAnchor(
        anchor_id=ClinicalAnchorId.ARESVI006,
        title='AReSVi-006 RSVPreF3 OA trial',
        pathogen_or_condition='RSV lower respiratory tract disease',
        vaccine_platform='adjuvanted recombinant protein',
        registry_id='NCT04886596',
        planning_cutoff=date(2021, 5, 25),
        source=_source(
            source_id='nct04886596-registry-20250731',
            title='ClinicalTrials.gov NCT04886596 frozen registry snapshot',
            url='https://clinicaltrials.gov/api/v2/studies/NCT04886596?format=json',
            document_date=date(2025, 7, 31),
            artifact_sha256='0b7e9cff8add1b494a8f21ad124fbb69b2be9d6abb9a9f9f4e05ec1814e0af7e',
            page_references=['protocolSection.designModule', 'documentSection.largeDocumentModule'],
        ),
        planned_enrollment=25_000,
        accrual_years=0.50,
        administrative_years=1.50,
        maximum_followup_years=1.00,
        control_hazard_per_year=0.004,
        dropout_hazard_per_year=0.04,
        null_hazard_ratio=0.70,
        target_hazard_ratio=0.40,
        target_events=70,
        minimum_target_power=0.80,
        minimum_robust_power=0.65,
        parameter_provenance={
            'enrollment': 'direct_anchor',
            'event_target': 'v0_surrogate',
            'effect_assumptions': 'v0_surrogate',
            'control_hazard': 'retrospective_moment_match',
            'dropout': 'v0_surrogate',
        },
        surrogate_limitations=(
            *_COMMON_LIMITATIONS,
            (
                'Collapse calendar seasonality to annualized incidence stress worlds; '
                'no calendar-seasonal process is modeled.'
            ),
        ),
    ),
    HistoricalClinicalAnchor(
        anchor_id=ClinicalAnchorId.ROSE,
        title='ROSE / Rotasiil Phase 3 event-driven efficacy trial in Niger',
        pathogen_or_condition='severe rotavirus gastroenteritis',
        vaccine_platform='live oral bovine-human reassortant',
        registry_id='NCT02145000',
        planning_cutoff=date(2014, 5, 22),
        source=_source(
            source_id='nct02145000-registry-20230922',
            title='ClinicalTrials.gov NCT02145000 frozen registry snapshot',
            url='https://clinicaltrials.gov/api/v2/studies/NCT02145000?format=json',
            document_date=date(2023, 9, 22),
            artifact_sha256='64f091422ddb36a232ce6c6b33195d0d0407a2b685a952c97b51245dd940107d',
            page_references=['protocolSection.designModule', 'protocolSection.outcomesModule'],
        ),
        planned_enrollment=7_700,
        accrual_years=0.75,
        administrative_years=2.00,
        maximum_followup_years=1.75,
        control_hazard_per_year=0.020,
        dropout_hazard_per_year=0.10,
        null_hazard_ratio=1.00,
        target_hazard_ratio=0.50,
        target_events=117,
        minimum_target_power=0.90,
        minimum_robust_power=0.70,
        parameter_provenance={
            'enrollment': 'retrospective_moment_match',
            'event_target': 'direct_anchor',
            'effect_assumptions': 'direct_anchor',
            'control_hazard': 'retrospective_moment_match',
            'dropout': 'v0_surrogate',
            'timing': 'v0_surrogate',
        },
        surrogate_limitations=(
            *_COMMON_LIMITATIONS,
            (
                'Use the event-driven two-arm design directly, but treat accrual, annualized control hazard, '
                'dropout, and follow-up timing as transparent V0 approximations.'
            ),
        ),
    ),
)

_REGISTRY_ANCHOR_BANK = load_registry_scale_anchor_bank()
_REGISTRY_SCALE_ANCHORS: tuple[HistoricalClinicalAnchor, ...] = tuple(
    _registry_scale_anchor(entry, bank_sha256=registry_anchor_bank_sha256()) for entry in _REGISTRY_ANCHOR_BANK.entries
)
_ANCHORS: tuple[HistoricalClinicalAnchor, ...] = _MANUALLY_NORMALIZED_ANCHORS + _REGISTRY_SCALE_ANCHORS


def validate_modelbench_catalog() -> None:
    if len(_ANCHORS) != 50 or len({anchor.anchor_id for anchor in _ANCHORS}) != 50:
        raise ValueError('ModelBench V1 requires exactly 50 distinct transparent historical anchors')
    if len({anchor.registry_id for anchor in _ANCHORS}) != 50:
        raise ValueError('ModelBench V1 historical anchors must use distinct registry records')
    if len(_REGISTRY_SCALE_ANCHORS) != 42 or any(
        anchor.normalization_level != 'registry_scale_surrogate' for anchor in _REGISTRY_SCALE_ANCHORS
    ):
        raise ValueError('ModelBench V1 requires exactly 42 frozen registry-scale surrogate anchors')
    specs = build_modelbench_development_specs()
    if len(specs) != 200 or len({spec.generator_family_id for spec in specs}) != 200:
        raise ValueError('ModelBench V1 development catalog must contain 200 episodes in 200 families')
    if any(sum(item.anchor_id == spec.anchor_id for item in specs) != 4 for spec in specs):
        raise ValueError('every ModelBench V1 anchor must contribute exactly four episodes')


validate_modelbench_catalog()
