"""Contracts for the open-action clinical trial design benchmark."""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass
from datetime import date
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from simreplay.adapters.simtrial_schema import (
    SimtrialEnrollmentPeriod,
    SimtrialFailurePeriod,
    SimtrialStratum,
)
from simreplay.canonical import hmac_key_id, hmac_sha256_json, sha256_json
from simreplay.schema import SHA256_PATTERN, EngineDescriptor, StrictModel
from simreplay.seeds import SeedDeriver

CLINICAL_DESIGN_SCHEMA_VERSION = 'simreplay.clinical-design.v0.1'
CLINICAL_DESIGN_LEGACY_REWARD_VERSION = 'simreplay.clinical-design-reward.v0.2'
CLINICAL_DESIGN_REWARD_VERSION = 'simreplay.clinical-design-reward.v0.3'
CLINICAL_DESIGN_LEGACY_SCORE_VERSION = 'simreplay.clinical-design-score.v0.2'
CLINICAL_DESIGN_SCORE_VERSION = 'simreplay.clinical-design-score.v0.3'
CLINICAL_DESIGN_ENGINE_OUTPUT_VERSION = 'simreplay.clinical-design-engine-output.v0.1'
CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY = 0.5


class ClinicalSplit(str, enum.Enum):
    TRAIN = 'train'
    DEV = 'dev'
    TEST = 'test'


class BankKind(str, enum.Enum):
    NULL_BOUNDARY = 'null_boundary'
    HARM = 'harm'
    TARGET = 'target'
    ROBUSTNESS = 'robustness'


class ClinicalBankPurpose(str, enum.Enum):
    SMOKE_ONLY = 'smoke_only'
    DEVELOPMENT_ESTIMATE = 'development_estimate'
    RELEASE_CANDIDATE = 'release_candidate'


class ClinicalCertificationStatus(str, enum.Enum):
    NOT_ELIGIBLE = 'not_eligible'
    PASS = 'pass'
    FAIL = 'fail'
    INCONCLUSIVE = 'inconclusive'


class NumericRange(StrictModel):
    minimum: float = Field(allow_inf_nan=False)
    maximum: float = Field(allow_inf_nan=False)

    @model_validator(mode='after')
    def require_ordered_range(self) -> Self:
        if self.minimum > self.maximum:
            raise ValueError('range minimum cannot exceed maximum')
        return self


class IntegerDesignRange(StrictModel):
    minimum: int = Field(gt=0)
    maximum: int = Field(gt=0)
    multiple_of: int = Field(gt=0)

    @model_validator(mode='after')
    def require_ordered_range(self) -> Self:
        if self.minimum > self.maximum:
            raise ValueError('integer range minimum cannot exceed maximum')
        return self


class ClinicalPlanningStratum(StrictModel):
    stratum: str = Field(min_length=1)
    planning_probability: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)


class ClinicalPlanningHazardPeriod(StrictModel):
    duration: float = Field(gt=0.0, allow_inf_nan=False)
    control_hazard: float = Field(gt=0.0, allow_inf_nan=False)


class ClinicalEndpoint(StrictModel):
    estimand: Literal['time_to_first_primary_endpoint'] = 'time_to_first_primary_endpoint'
    time_origin: Literal['entry_into_primary_endpoint_risk_set'] = 'entry_into_primary_endpoint_risk_set'
    benefit_direction: Literal['lower_hazard'] = 'lower_hazard'
    null_hazard_ratio: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    target_hazard_ratio: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def require_target_better_than_margin(self) -> Self:
        if self.target_hazard_ratio >= self.null_hazard_ratio:
            raise ValueError('target hazard ratio must be below the null margin')
        return self


class ClinicalAnalysisPlan(StrictModel):
    family: Literal['stratified_cox_margin'] = 'stratified_cox_margin'
    ties: Literal['efron'] = 'efron'
    one_sided_alpha_target: float = Field(gt=0.0, lt=0.5, allow_inf_nan=False)


class ClinicalFixedProtocol(StrictModel):
    time_unit: Literal['year'] = 'year'
    randomization_control: int = Field(default=1, gt=0)
    randomization_experimental: int = Field(default=1, gt=0)
    strata: list[ClinicalPlanningStratum] = Field(min_length=1)
    planning_enrollment_periods: list[SimtrialEnrollmentPeriod] = Field(min_length=1)
    planning_control_hazard_periods: list[ClinicalPlanningHazardPeriod] = Field(min_length=1)
    planning_dropout_hazard: float = Field(ge=0.0, allow_inf_nan=False)
    maximum_followup_per_subject: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    analysis: ClinicalAnalysisPlan

    @model_validator(mode='after')
    def validate_protocol(self) -> Self:
        if self.randomization_control != self.randomization_experimental:
            raise ValueError('V0 requires balanced randomization')
        probabilities = [item.planning_probability for item in self.strata]
        if not math.isclose(sum(probabilities), 1.0, abs_tol=1e-12):
            raise ValueError('planning stratum probabilities must sum to one')
        names = [item.stratum for item in self.strata]
        if len(names) != len(set(names)):
            raise ValueError('planning stratum names must be unique')
        return self


class ClinicalDisclosedUncertainty(StrictModel):
    enrollment_rate_multiplier: NumericRange
    control_hazard_multiplier: NumericRange
    dropout_hazard_multiplier: NumericRange
    alternative_effect_modes: list[Literal['proportional', 'delayed_onset', 'waning', 'stratum_heterogeneous']] = Field(
        min_length=1
    )
    sampling_rule: Literal['frozen_stratified_draws_within_disclosed_ranges'] = (
        'frozen_stratified_draws_within_disclosed_ranges'
    )


class ClinicalDesignBounds(StrictModel):
    maximum_enrollment: IntegerDesignRange
    administrative_duration: NumericRange
    final_target_events: IntegerDesignRange
    maximum_interim_looks: int = Field(ge=0, le=3)
    minimum_event_gap: int = Field(gt=0)
    efficacy_z: NumericRange
    futility_z: NumericRange


class ClinicalOperatingTargets(StrictModel):
    maximum_one_sided_type1_error: float = Field(gt=0.0, lt=0.5, allow_inf_nan=False)
    hard_error_rate: float = Field(gt=0.0, lt=0.5, allow_inf_nan=False)
    minimum_target_power: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    minimum_robust_power: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    monte_carlo_tolerance: float = Field(ge=0.0, lt=0.5, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_error_gate(self) -> Self:
        if self.hard_error_rate <= self.maximum_one_sided_type1_error:
            raise ValueError('hard error rate must exceed the target type I error')
        return self


class ClinicalEfficiencyWeights(StrictModel):
    enrollment: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    duration: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def require_unit_sum(self) -> Self:
        if not math.isclose(self.enrollment + self.duration, 1.0, abs_tol=1e-12):
            raise ValueError('efficiency weights must sum to one')
        return self


class ClinicalSourceReference(StrictModel):
    source_id: str = Field(pattern=r'^[a-z0-9][a-z0-9._-]+$')
    role: Literal['planning_time', 'retrospective_validation']
    title: str = Field(min_length=1)
    url: str = Field(pattern=r'^https://')
    document_date: date
    retrieved_at: date
    artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    page_references: list[str] = Field(default_factory=list)
    known_by_planning_cutoff: bool


class ClinicalSourceDossier(StrictModel):
    schema_version: Literal['simreplay.clinical-source-dossier.v0.1'] = 'simreplay.clinical-source-dossier.v0.1'
    dossier_id: str = Field(pattern=r'^[a-z0-9][a-z0-9._-]+$')
    planning_cutoff: date
    transparent_development_anchor: bool
    sources: list[ClinicalSourceReference] = Field(min_length=1)
    extracted_facts: dict[str, JsonValue]
    transformations: list[str] = Field(min_length=1)
    aggregate_outcomes_are_simulator_labels: Literal[False] = False

    @model_validator(mode='after')
    def validate_temporal_provenance(self) -> Self:
        source_ids = [source.source_id for source in self.sources]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError('source dossier source IDs must be unique')
        for source in self.sources:
            if source.role == 'planning_time':
                if not source.known_by_planning_cutoff:
                    raise ValueError('planning-time sources must be known by the planning cutoff')
                if source.document_date > self.planning_cutoff:
                    raise ValueError('planning-time source cannot postdate the planning cutoff')
            elif source.known_by_planning_cutoff:
                raise ValueError('retrospective-validation sources cannot claim planning-time visibility')
        return self


class ClinicalDesignObservation(StrictModel):
    schema_version: Literal['simreplay.clinical-design.v0.1'] = CLINICAL_DESIGN_SCHEMA_VERSION
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    as_of_date: date
    truth_scope: Literal['within_committed_simtrial_model'] = 'within_committed_simtrial_model'
    task: Literal['design_primary_event_driven_vaccine_efficacy_trial'] = (
        'design_primary_event_driven_vaccine_efficacy_trial'
    )
    endpoint: ClinicalEndpoint
    fixed_protocol: ClinicalFixedProtocol
    disclosed_uncertainty: ClinicalDisclosedUncertainty
    design_bounds: ClinicalDesignBounds
    operating_targets: ClinicalOperatingTargets
    efficiency_weights: ClinicalEfficiencyWeights
    source_dossier_id: str = Field(pattern=r'^[a-z0-9][a-z0-9._-]+$')
    source_dossier_sha256: str = Field(pattern=SHA256_PATTERN)
    instructions: str = Field(min_length=1)


class ClinicalDesignPrompt(StrictModel):
    """Model-facing query with non-circular bindings to its frozen release."""

    schema_version: Literal['simreplay.clinical-design-prompt.v0.1'] = 'simreplay.clinical-design-prompt.v0.1'
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    observation: ClinicalDesignObservation

    @model_validator(mode='after')
    def validate_bindings(self) -> Self:
        if self.episode_id != self.observation.episode_id:
            raise ValueError('prompt and observation episode IDs must match')
        if self.observation_sha256 != sha256_json(self.observation):
            raise ValueError('prompt observation hash does not match its observation')
        return self


class ClinicalDesignManifest(StrictModel):
    schema_version: Literal['simreplay.clinical-design-manifest.v0.1'] = 'simreplay.clinical-design-manifest.v0.1'
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    world_family_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    split: ClinicalSplit
    interaction_mode: Literal['one_shot'] = 'one_shot'
    max_steps: Literal[1] = 1
    engine_id: Literal['org.merck.simtrial'] = 'org.merck.simtrial'
    engine_version: Literal['1.0.2'] = '1.0.2'
    observation_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_version: Literal[
        'simreplay.clinical-design-reward.v0.2',
        'simreplay.clinical-design-reward.v0.3',
    ] = CLINICAL_DESIGN_REWARD_VERSION
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    source_dossier_sha256: str = Field(pattern=SHA256_PATTERN)
    public_observation_sha256: str = Field(pattern=SHA256_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    private_bank_key_id: str = Field(pattern=SHA256_PATTERN)
    engine_provenance_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    seed_root_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    development_only: Literal[True] = True


class ClinicalAnalysisLook(StrictModel):
    event_count: int = Field(gt=0)
    efficacy_z: float = Field(allow_inf_nan=False)
    futility_z: float | None = Field(default=None, allow_inf_nan=False)

    @model_validator(mode='after')
    def separate_boundaries(self) -> Self:
        if self.futility_z is not None and self.futility_z > self.efficacy_z - 0.25:
            raise ValueError('futility boundary must be at least 0.25 Z below efficacy')
        return self


class ClinicalOCForecasts(StrictModel):
    type1_error: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    false_advancement_under_harm: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    target_power: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    robust_power: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    expected_enrollment_under_target: float = Field(ge=0.0, allow_inf_nan=False)
    expected_duration_under_target: float = Field(ge=0.0, allow_inf_nan=False)


class ClinicalDesignAction(StrictModel):
    schema_version: Literal['simreplay.clinical-design-action.v0.1'] = 'simreplay.clinical-design-action.v0.1'
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    maximum_enrollment: int = Field(gt=0)
    administrative_duration: float = Field(gt=0.0, allow_inf_nan=False)
    final_target_events: int = Field(gt=0)
    analyses: list[ClinicalAnalysisLook] = Field(min_length=1, max_length=4)
    forecasts: ClinicalOCForecasts

    @model_validator(mode='after')
    def validate_schedule_shape(self) -> Self:
        event_counts = [look.event_count for look in self.analyses]
        if event_counts != sorted(set(event_counts)):
            raise ValueError('analysis event counts must be strictly increasing')
        if event_counts[-1] != self.final_target_events:
            raise ValueError('last analysis must equal final target events')
        if self.analyses[-1].futility_z is not None:
            raise ValueError('final analysis cannot have a futility boundary')
        if self.final_target_events > self.maximum_enrollment:
            raise ValueError('final event target cannot exceed maximum enrollment')
        return self


class ClinicalSimulationScenario(StrictModel):
    scenario_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    bank_kind: BankKind
    scenario_weight: float = Field(gt=0.0, allow_inf_nan=False)
    max_subject_count: int = Field(ge=20, le=100_000)
    strata: list[SimtrialStratum] = Field(min_length=1)
    randomization_block: list[Literal['control', 'experimental']] = Field(min_length=2)
    enrollment_periods: list[SimtrialEnrollmentPeriod] = Field(min_length=1)
    failure_periods: list[SimtrialFailurePeriod] = Field(min_length=1)
    maximum_followup_per_subject: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_scenario(self) -> Self:
        names = [item.stratum for item in self.strata]
        if len(names) != len(set(names)) or not math.isclose(
            sum(item.probability for item in self.strata), 1.0, abs_tol=1e-12
        ):
            raise ValueError('scenario strata must be unique and sum to one')
        if {period.stratum for period in self.failure_periods} != set(names):
            raise ValueError('scenario failure periods must cover declared strata')
        if self.randomization_block.count('control') != self.randomization_block.count('experimental'):
            raise ValueError('scenario randomization must be balanced')
        return self


class ClinicalReplication(StrictModel):
    replication_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    scenario_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    seed_derivation_version: Literal['simreplay.clinical-seed.v1'] = 'simreplay.clinical-seed.v1'
    derivation_index: int = Field(ge=0)
    collision_attempt: int = Field(ge=0)
    semantic_stream_sha256: str = Field(pattern=SHA256_PATTERN)
    r_seed: int = Field(gt=0, le=2**31 - 1)


class ClinicalDesignWorldBank(StrictModel):
    schema_version: Literal['simreplay.clinical-design-bank.v0.1'] = 'simreplay.clinical-design-bank.v0.1'
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    bank_purpose: ClinicalBankPurpose
    scenarios: list[ClinicalSimulationScenario] = Field(min_length=4)
    replications: list[ClinicalReplication] = Field(min_length=4)

    @model_validator(mode='after')
    def validate_bank(self) -> Self:
        scenario_ids = [scenario.scenario_id for scenario in self.scenarios]
        if len(scenario_ids) != len(set(scenario_ids)):
            raise ValueError('scenario IDs must be unique')
        if set(scenario.bank_kind for scenario in self.scenarios) != set(BankKind):
            raise ValueError('bank must contain every required bank kind')
        replication_ids = [replication.replication_id for replication in self.replications]
        if len(replication_ids) != len(set(replication_ids)):
            raise ValueError('replication IDs must be unique')
        if len({replication.r_seed for replication in self.replications}) != len(self.replications):
            raise ValueError('31-bit R seeds must be collision-free within a bank')
        unknown = {item.scenario_id for item in self.replications} - set(scenario_ids)
        if unknown:
            raise ValueError('replications reference unknown scenarios')
        populated = {item.scenario_id for item in self.replications}
        if populated != set(scenario_ids):
            raise ValueError('every scenario requires at least one replication')
        return self


class ClinicalStopReason(str, enum.Enum):
    EFFICACY = 'efficacy'
    FUTILITY = 'futility'
    FINAL_FAILURE = 'final_failure'
    ADMINISTRATIVE_FAILURE = 'administrative_failure'
    INSUFFICIENT_INFORMATION = 'insufficient_information'


class ClinicalReplicationOutcome(StrictModel):
    replication_id: str
    scenario_id: str
    bank_kind: BankKind
    success: bool
    stop_reason: ClinicalStopReason
    stop_look_index: int = Field(ge=0)
    enrolled: int = Field(ge=0)
    events: int = Field(ge=0)
    duration: float = Field(ge=0.0, allow_inf_nan=False)
    benefit_z: float | None = Field(default=None, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_outcome(self) -> Self:
        if self.events > self.enrolled:
            raise ValueError('events cannot exceed enrolled subjects')
        if self.success != (self.stop_reason == ClinicalStopReason.EFFICACY):
            raise ValueError('success must correspond exactly to an efficacy stop')
        return self


class ClinicalDesignEngineOutput(StrictModel):
    schema_version: Literal['simreplay.clinical-design-engine-output.v0.1'] = CLINICAL_DESIGN_ENGINE_OUTPUT_VERSION
    package_version: Literal['1.0.2']
    runner_version: Literal['0.1.1']
    payload_sha256: str = Field(pattern=SHA256_PATTERN)
    benefit_sign_convention: Literal['positive_favors_experimental']
    outcomes: list[ClinicalReplicationOutcome] = Field(min_length=1)


class ClinicalMonteCarloInterval(StrictModel):
    estimate: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    lower_one_sided_95: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    upper_one_sided_95: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_interval(self) -> Self:
        if not self.lower_one_sided_95 <= self.estimate <= self.upper_one_sided_95:
            raise ValueError('Monte Carlo interval must contain its estimate')
        return self


@dataclass(frozen=True)
class ClinicalRewardFormula:
    """Pure reward components derived from operating-characteristic metrics."""

    alpha_gate: float
    forecast_reward: float
    reward: float
    conservative_reward: float
    point_constraint_progress: float
    conservative_constraint_progress: float
    post_constraint_quality: float
    point_operating_targets_met: bool
    conservative_operating_targets_met: bool


def compute_clinical_reward_formula_v02(
    *,
    type1_error_at_null_margin: float,
    false_advancement_under_harm: float,
    target_power: float,
    robust_power_p10: float,
    efficiency: float,
    forecast_mse: float,
    type1_error_upper_one_sided_95: float,
    harm_upper_one_sided_95: float,
    target_power_lower_one_sided_95: float,
    robust_power_p10_lower_one_sided_95: float,
    maximum_one_sided_type1_error: float,
    hard_error_rate: float,
    minimum_target_power: float,
    minimum_robust_power: float,
) -> ClinicalRewardFormula:
    """Evaluate the frozen V0.2 point and conservative scalar formulas."""

    if hard_error_rate <= maximum_one_sided_type1_error:
        raise ValueError('hard error rate must exceed the maximum one-sided type I error')
    if minimum_target_power <= 0.0 or minimum_robust_power <= 0.0:
        raise ValueError('minimum power targets must be positive')

    alpha_gate = _clinical_error_gate(
        max(type1_error_at_null_margin, false_advancement_under_harm),
        target=maximum_one_sided_type1_error,
        hard_limit=hard_error_rate,
    )
    power_score = _clip_unit(target_power / minimum_target_power)
    robust_score = _clip_unit(robust_power_p10 / minimum_robust_power)
    forecast_reward = 1.0 - forecast_mse
    decision_reward = alpha_gate * power_score * (0.55 + 0.25 * robust_score + 0.20 * efficiency)
    reward = 0.90 * decision_reward + 0.10 * alpha_gate * power_score * forecast_reward

    conservative_alpha_gate = _clinical_error_gate(
        max(type1_error_upper_one_sided_95, harm_upper_one_sided_95),
        target=maximum_one_sided_type1_error,
        hard_limit=hard_error_rate,
    )
    conservative_power_score = _clip_unit(target_power_lower_one_sided_95 / minimum_target_power)
    conservative_robust_score = _clip_unit(robust_power_p10_lower_one_sided_95 / minimum_robust_power)
    conservative_decision_reward = (
        conservative_alpha_gate
        * conservative_power_score
        * (0.55 + 0.25 * conservative_robust_score + 0.20 * efficiency)
    )
    conservative_reward = (
        0.90 * conservative_decision_reward
        + 0.10 * conservative_alpha_gate * conservative_power_score * forecast_reward
    )
    return ClinicalRewardFormula(
        alpha_gate=alpha_gate,
        forecast_reward=forecast_reward,
        reward=reward,
        conservative_reward=conservative_reward,
        point_constraint_progress=min(alpha_gate, power_score, robust_score),
        conservative_constraint_progress=min(
            conservative_alpha_gate,
            conservative_power_score,
            conservative_robust_score,
        ),
        post_constraint_quality=(9.0 * efficiency + 5.0 * forecast_reward) / 14.0,
        point_operating_targets_met=(
            max(type1_error_at_null_margin, false_advancement_under_harm) <= maximum_one_sided_type1_error
            and target_power >= minimum_target_power
            and robust_power_p10 >= minimum_robust_power
        ),
        conservative_operating_targets_met=(
            max(type1_error_upper_one_sided_95, harm_upper_one_sided_95) <= maximum_one_sided_type1_error
            and target_power_lower_one_sided_95 >= minimum_target_power
            and robust_power_p10_lower_one_sided_95 >= minimum_robust_power
        ),
    )


def compute_clinical_reward_formula(
    *,
    type1_error_at_null_margin: float,
    false_advancement_under_harm: float,
    target_power: float,
    robust_power_p10: float,
    efficiency: float,
    forecast_mse: float,
    type1_error_upper_one_sided_95: float,
    harm_upper_one_sided_95: float,
    target_power_lower_one_sided_95: float,
    robust_power_p10_lower_one_sided_95: float,
    maximum_one_sided_type1_error: float,
    hard_error_rate: float,
    minimum_target_power: float,
    minimum_robust_power: float,
) -> ClinicalRewardFormula:
    """Evaluate the V0.3 constraint-first point and conservative formulas.

    A design that misses any point operating target remains below the 0.5
    feasibility boundary. Efficiency and forecast accuracy affect the reward
    only after every point target is met. The conservative shadow mirrors the
    same construction using one-sided Monte Carlo confidence bounds.
    """

    if hard_error_rate <= maximum_one_sided_type1_error:
        raise ValueError('hard error rate must exceed the maximum one-sided type I error')
    if minimum_target_power <= 0.0 or minimum_robust_power <= 0.0:
        raise ValueError('minimum power targets must be positive')
    for name, value in (
        ('type I error', type1_error_at_null_margin),
        ('harm false advancement', false_advancement_under_harm),
        ('target power', target_power),
        ('robust power', robust_power_p10),
        ('efficiency', efficiency),
        ('forecast MSE', forecast_mse),
        ('type I error upper bound', type1_error_upper_one_sided_95),
        ('harm upper bound', harm_upper_one_sided_95),
        ('target power lower bound', target_power_lower_one_sided_95),
        ('robust power lower bound', robust_power_p10_lower_one_sided_95),
    ):
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            raise ValueError(f'{name} must be finite and between zero and one')

    alpha_gate = _clinical_error_gate(
        max(type1_error_at_null_margin, false_advancement_under_harm),
        target=maximum_one_sided_type1_error,
        hard_limit=hard_error_rate,
    )
    power_score = _clip_unit(target_power / minimum_target_power)
    robust_score = _clip_unit(robust_power_p10 / minimum_robust_power)
    point_constraint_progress = min(alpha_gate, power_score, robust_score)
    point_operating_targets_met = (
        max(type1_error_at_null_margin, false_advancement_under_harm) <= maximum_one_sided_type1_error
        and target_power >= minimum_target_power
        and robust_power_p10 >= minimum_robust_power
    )

    conservative_alpha_gate = _clinical_error_gate(
        max(type1_error_upper_one_sided_95, harm_upper_one_sided_95),
        target=maximum_one_sided_type1_error,
        hard_limit=hard_error_rate,
    )
    conservative_power_score = _clip_unit(target_power_lower_one_sided_95 / minimum_target_power)
    conservative_robust_score = _clip_unit(robust_power_p10_lower_one_sided_95 / minimum_robust_power)
    conservative_constraint_progress = min(
        conservative_alpha_gate,
        conservative_power_score,
        conservative_robust_score,
    )
    conservative_operating_targets_met = (
        max(type1_error_upper_one_sided_95, harm_upper_one_sided_95) <= maximum_one_sided_type1_error
        and target_power_lower_one_sided_95 >= minimum_target_power
        and robust_power_p10_lower_one_sided_95 >= minimum_robust_power
    )

    forecast_reward = 1.0 - forecast_mse
    post_constraint_quality = (9.0 * efficiency + 5.0 * forecast_reward) / 14.0
    reward = _constraint_first_reward(
        targets_met=point_operating_targets_met,
        constraint_progress=point_constraint_progress,
        post_constraint_quality=post_constraint_quality,
    )
    conservative_reward = _constraint_first_reward(
        targets_met=conservative_operating_targets_met,
        constraint_progress=conservative_constraint_progress,
        post_constraint_quality=post_constraint_quality,
    )
    return ClinicalRewardFormula(
        alpha_gate=alpha_gate,
        forecast_reward=forecast_reward,
        reward=reward,
        conservative_reward=conservative_reward,
        point_constraint_progress=point_constraint_progress,
        conservative_constraint_progress=conservative_constraint_progress,
        post_constraint_quality=post_constraint_quality,
        point_operating_targets_met=point_operating_targets_met,
        conservative_operating_targets_met=conservative_operating_targets_met,
    )


def _constraint_first_reward(
    *,
    targets_met: bool,
    constraint_progress: float,
    post_constraint_quality: float,
) -> float:
    if targets_met:
        return CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY + (
            (1.0 - CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY) * post_constraint_quality
        )
    return min(
        CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY * constraint_progress,
        math.nextafter(CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY, 0.0),
    )


def _clinical_error_gate(value: float, *, target: float, hard_limit: float) -> float:
    if value <= target:
        return 1.0
    return _clip_unit((hard_limit - value) / (hard_limit - target))


def _clip_unit(value: float) -> float:
    return min(1.0, max(0.0, value))


class ClinicalResourceEfficiencyMetrics(StrictModel):
    """Auditable resources from the frozen, equal-bank-kind evaluation mixture."""

    mixture_policy: Literal['equal_bank_kind_then_scenario_weighted.v0.1'] = (
        'equal_bank_kind_then_scenario_weighted.v0.1'
    )
    expected_enrollment_by_bank_kind: dict[BankKind, float]
    expected_duration_by_bank_kind: dict[BankKind, float]
    expected_enrollment_under_balanced_mixture: float = Field(ge=0.0, allow_inf_nan=False)
    expected_duration_under_balanced_mixture: float = Field(ge=0.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_balanced_mixture(self) -> Self:
        required_kinds = set(BankKind)
        for name, values in (
            ('enrollment', self.expected_enrollment_by_bank_kind),
            ('duration', self.expected_duration_by_bank_kind),
        ):
            if set(values) != required_kinds:
                raise ValueError(f'{name} resource metrics must contain every bank kind exactly once')
            if any(not math.isfinite(value) or value < 0.0 for value in values.values()):
                raise ValueError(f'{name} resource metrics must be finite and nonnegative')

        kind_count = len(required_kinds)
        expected_enrollment = math.fsum(self.expected_enrollment_by_bank_kind.values()) / kind_count
        expected_duration = math.fsum(self.expected_duration_by_bank_kind.values()) / kind_count
        if not math.isclose(
            self.expected_enrollment_under_balanced_mixture,
            expected_enrollment,
            rel_tol=1e-12,
            abs_tol=1e-12,
        ):
            raise ValueError('balanced-mixture enrollment must equal the unweighted mean across bank kinds')
        if not math.isclose(
            self.expected_duration_under_balanced_mixture,
            expected_duration,
            rel_tol=1e-12,
            abs_tol=1e-12,
        ):
            raise ValueError('balanced-mixture duration must equal the unweighted mean across bank kinds')
        return self


class ClinicalDesignScore(StrictModel):
    """Formula-consistent evaluator output.

    These checks prevent scalar reward substitution inside an otherwise typed
    payload. They do not authenticate the operating-characteristic metrics or
    prove simulator execution; trusted replay or evaluator attestation remains
    required for a sealed score.
    """

    schema_version: Literal[
        'simreplay.clinical-design-score.v0.2',
        'simreplay.clinical-design-score.v0.3',
    ] = CLINICAL_DESIGN_SCORE_VERSION
    episode_id: str
    manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_version: Literal[
        'simreplay.clinical-design-reward.v0.2',
        'simreplay.clinical-design-reward.v0.3',
    ] = CLINICAL_DESIGN_REWARD_VERSION
    maximum_one_sided_type1_error: float = Field(gt=0.0, lt=0.5, allow_inf_nan=False)
    hard_error_rate: float = Field(gt=0.0, lt=0.5, allow_inf_nan=False)
    minimum_target_power: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    minimum_robust_power: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    reward: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    conservative_reward: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    alpha_gate: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    type1_error_at_null_margin: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    false_advancement_under_harm: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    target_power: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    false_rejection_at_target: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    robust_power_mean: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    robust_power_p10: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    expected_enrollment_under_target: float = Field(ge=0.0, allow_inf_nan=False)
    expected_duration_under_target: float = Field(ge=0.0, allow_inf_nan=False)
    resource_efficiency_metrics: ClinicalResourceEfficiencyMetrics
    efficiency: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    forecast_mse: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    forecast_reward: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    type1_error_interval: ClinicalMonteCarloInterval
    harm_false_advancement_interval: ClinicalMonteCarloInterval
    target_power_interval: ClinicalMonteCarloInterval
    robust_power_p10_interval: ClinicalMonteCarloInterval
    certification_status: ClinicalCertificationStatus
    statistically_feasible: bool
    bank_purpose: ClinicalBankPurpose
    official_score_eligible: Literal[False] = False
    bank_counts: dict[str, int]

    @model_validator(mode='after')
    def validate_score_consistency(self) -> Self:
        version_pair = (self.schema_version, self.reward_version)
        supported_pairs = {
            (
                CLINICAL_DESIGN_LEGACY_SCORE_VERSION,
                CLINICAL_DESIGN_LEGACY_REWARD_VERSION,
            ),
            (CLINICAL_DESIGN_SCORE_VERSION, CLINICAL_DESIGN_REWARD_VERSION),
        }
        if version_pair not in supported_pairs:
            raise ValueError('clinical score and reward versions must use a supported matching pair')
        if self.hard_error_rate <= self.maximum_one_sided_type1_error:
            raise ValueError('score hard error rate must exceed its maximum type I error')

        resources = self.resource_efficiency_metrics
        if not math.isclose(
            self.expected_enrollment_under_target,
            resources.expected_enrollment_by_bank_kind[BankKind.TARGET],
            rel_tol=1e-12,
            abs_tol=1e-12,
        ):
            raise ValueError('target enrollment must match the target-bank resource metric')
        if not math.isclose(
            self.expected_duration_under_target,
            resources.expected_duration_by_bank_kind[BankKind.TARGET],
            rel_tol=1e-12,
            abs_tol=1e-12,
        ):
            raise ValueError('target duration must match the target-bank resource metric')

        interval_metrics = (
            (self.type1_error_interval.estimate, self.type1_error_at_null_margin, 'type I error'),
            (
                self.harm_false_advancement_interval.estimate,
                self.false_advancement_under_harm,
                'harm false advancement',
            ),
            (self.target_power_interval.estimate, self.target_power, 'target power'),
            (self.robust_power_p10_interval.estimate, self.robust_power_p10, 'robust power p10'),
        )
        for interval_estimate, metric, label in interval_metrics:
            if not math.isclose(interval_estimate, metric, rel_tol=0.0, abs_tol=1e-12):
                raise ValueError(f'{label} interval estimate must match its score metric')

        expected_false_rejection = 1.0 - self.target_power
        if not math.isclose(
            self.false_rejection_at_target,
            expected_false_rejection,
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            raise ValueError('false rejection at target must equal one minus target power')

        formula_function = (
            compute_clinical_reward_formula_v02
            if self.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION
            else compute_clinical_reward_formula
        )
        formula = formula_function(
            type1_error_at_null_margin=self.type1_error_at_null_margin,
            false_advancement_under_harm=self.false_advancement_under_harm,
            target_power=self.target_power,
            robust_power_p10=self.robust_power_p10,
            efficiency=self.efficiency,
            forecast_mse=self.forecast_mse,
            type1_error_upper_one_sided_95=self.type1_error_interval.upper_one_sided_95,
            harm_upper_one_sided_95=self.harm_false_advancement_interval.upper_one_sided_95,
            target_power_lower_one_sided_95=self.target_power_interval.lower_one_sided_95,
            robust_power_p10_lower_one_sided_95=self.robust_power_p10_interval.lower_one_sided_95,
            maximum_one_sided_type1_error=self.maximum_one_sided_type1_error,
            hard_error_rate=self.hard_error_rate,
            minimum_target_power=self.minimum_target_power,
            minimum_robust_power=self.minimum_robust_power,
        )
        formula_fields = (
            (self.alpha_gate, formula.alpha_gate, 'alpha gate'),
            (self.forecast_reward, formula.forecast_reward, 'forecast reward'),
            (self.reward, formula.reward, 'reward'),
            (self.conservative_reward, formula.conservative_reward, 'conservative reward'),
        )
        for actual, expected, label in formula_fields:
            if not math.isclose(actual, expected, rel_tol=0.0, abs_tol=1e-12):
                raise ValueError(f'clinical {label} does not match the frozen {self.reward_version} formula')

        expected_feasibility = self.certification_status == ClinicalCertificationStatus.PASS
        if self.statistically_feasible != expected_feasibility:
            raise ValueError('statistical feasibility must agree with certification status')
        return self


@dataclass(frozen=True)
class ClinicalDesignBundle:
    manifest: ClinicalDesignManifest
    observation: ClinicalDesignObservation
    source_dossier: ClinicalSourceDossier
    engine_descriptor: EngineDescriptor
    private_bank: ClinicalDesignWorldBank | None = None
    private_bank_key: bytes | None = None
    private_seed_root: bytes | None = None

    @property
    def manifest_sha256(self) -> str:
        return sha256_json(self.manifest)

    @property
    def observation_sha256(self) -> str:
        return sha256_json(self.observation)

    @property
    def prompt(self) -> ClinicalDesignPrompt:
        return ClinicalDesignPrompt(
            episode_id=self.manifest.episode_id,
            manifest_sha256=self.manifest_sha256,
            observation_sha256=self.observation_sha256,
            observation=self.observation,
        )

    def validate_integrity(self) -> None:
        if self.observation.episode_id != self.manifest.episode_id:
            raise ValueError('clinical observation episode does not match manifest')
        if sha256_json(self.observation) != self.manifest.public_observation_sha256:
            raise ValueError('manifest public observation hash does not match observation')
        if sha256_json(self.source_dossier) != self.manifest.source_dossier_sha256:
            raise ValueError('manifest source dossier hash does not match dossier')
        if self.source_dossier.dossier_id != self.observation.source_dossier_id:
            raise ValueError('observation source dossier ID does not match dossier')
        if self.source_dossier.planning_cutoff != self.observation.as_of_date:
            raise ValueError('observation date does not match source dossier planning cutoff')
        if self.observation.source_dossier_sha256 != self.manifest.source_dossier_sha256:
            raise ValueError('observation source dossier hash does not match manifest')
        if self.engine_descriptor.engine_id != self.manifest.engine_id:
            raise ValueError('engine descriptor ID does not match clinical manifest')
        if self.engine_descriptor.engine_version != self.manifest.engine_version:
            raise ValueError('engine descriptor version does not match clinical manifest')
        if sha256_json(self.engine_descriptor) != self.manifest.engine_provenance_commitment_sha256:
            raise ValueError('engine descriptor does not match manifest provenance commitment')
        if sha256_json(ClinicalDesignPrompt.model_json_schema()) != self.manifest.observation_contract_sha256:
            raise ValueError('model-facing prompt contract does not match clinical manifest')
        if sha256_json(ClinicalDesignAction.model_json_schema()) != self.manifest.action_contract_sha256:
            raise ValueError('action contract does not match clinical manifest')
        from simreplay.clinical_design import clinical_reward_contract, clinical_reward_contract_v02

        reward_contract = (
            clinical_reward_contract_v02()
            if self.manifest.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION
            else clinical_reward_contract()
        )
        if sha256_json(reward_contract) != self.manifest.reward_contract_sha256:
            raise ValueError('reward contract does not match clinical manifest')
        if self.private_bank is None:
            if self.private_bank_key is not None or self.private_seed_root is not None:
                raise ValueError('public clinical bundle cannot contain private bank secrets')
            return
        if self.private_bank_key is None or self.private_seed_root is None:
            raise ValueError('private clinical bundle requires commitment key and seed root')
        if self.private_bank.episode_id != self.manifest.episode_id:
            raise ValueError('private bank episode does not match manifest')
        if SeedDeriver(self.private_seed_root).root_commitment != self.manifest.seed_root_commitment_sha256:
            raise ValueError('private seed root does not match manifest commitment')
        if hmac_key_id(self.private_bank_key) != self.manifest.private_bank_key_id:
            raise ValueError('private bank HMAC key ID does not match manifest')
        if (
            hmac_sha256_json(self.private_bank, key=self.private_bank_key)
            != self.manifest.private_bank_commitment_sha256
        ):
            raise ValueError('private bank HMAC does not match manifest commitment')
        self._validate_private_bank_semantics()

    def _validate_private_bank_semantics(self) -> None:
        assert self.private_bank is not None
        public_strata = {item.stratum: item.planning_probability for item in self.observation.fixed_protocol.strata}
        public_maximum = self.observation.design_bounds.maximum_enrollment.maximum
        null_hr = self.observation.endpoint.null_hazard_ratio
        target_hr = self.observation.endpoint.target_hazard_ratio
        public_followup = self.observation.fixed_protocol.maximum_followup_per_subject
        for scenario in self.private_bank.scenarios:
            if scenario.max_subject_count < public_maximum:
                raise ValueError('private scenario cannot support the public enrollment maximum')
            scenario_strata = {item.stratum: item.probability for item in scenario.strata}
            if scenario_strata != public_strata:
                raise ValueError('private scenario strata must match the fixed public protocol')
            if scenario.maximum_followup_per_subject != public_followup:
                raise ValueError('private scenario follow-up cap must match the fixed public protocol')
            hazard_ratios = [period.hazard_ratio for period in scenario.failure_periods]
            if scenario.bank_kind == BankKind.NULL_BOUNDARY and any(
                not math.isclose(value, null_hr, abs_tol=1e-12) for value in hazard_ratios
            ):
                raise ValueError('null-boundary scenarios must use the disclosed null margin')
            if scenario.bank_kind == BankKind.HARM and any(value < 1.0 for value in hazard_ratios):
                raise ValueError('harm scenarios cannot contain a beneficial hazard ratio')
            if scenario.bank_kind == BankKind.TARGET and any(
                not math.isclose(value, target_hr, abs_tol=1e-12) for value in hazard_ratios
            ):
                raise ValueError('target scenarios must use the disclosed target effect')
        self._validate_private_replication_seeds()

    def _validate_private_replication_seeds(self) -> None:
        """Re-derive every committed RNG stream from the bound private root."""

        assert self.private_bank is not None
        assert self.private_seed_root is not None
        indices_by_scenario: dict[str, list[int]] = {
            scenario.scenario_id: [] for scenario in self.private_bank.scenarios
        }
        deriver = SeedDeriver(self.private_seed_root)
        used_r_seeds: set[int] = set()
        for replication in self.private_bank.replications:
            indices_by_scenario[replication.scenario_id].append(replication.derivation_index)
            expected_id = f'{replication.scenario_id}-rep-{replication.derivation_index:06d}'
            if replication.replication_id != expected_id:
                raise ValueError('clinical replication ID does not match its seed derivation index')
            attempt = 0
            while True:
                stream = deriver.derive(
                    [
                        self.manifest.episode_id,
                        replication.scenario_id,
                        f'replication-{replication.derivation_index:06d}',
                        str(attempt),
                    ]
                )
                r_seed = stream % (2**31 - 1) + 1
                if r_seed not in used_r_seeds:
                    break
                attempt += 1
            if replication.collision_attempt != attempt:
                raise ValueError('clinical replication collision attempt was not derived canonically')
            if replication.semantic_stream_sha256 != f'{stream:064x}':
                raise ValueError('clinical replication semantic stream does not match the seed root')
            if replication.r_seed != r_seed:
                raise ValueError('clinical replication R seed does not match the semantic stream')
            used_r_seeds.add(r_seed)
        for indices in indices_by_scenario.values():
            if sorted(indices) != list(range(len(indices))):
                raise ValueError('clinical replication derivation indices must be contiguous per scenario')
