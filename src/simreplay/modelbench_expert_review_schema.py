"""Versioned artifacts for blinded ModelBench expert review."""

from __future__ import annotations

import enum
import math
from datetime import date
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from simreplay.canonical import sha256_json
from simreplay.clinical_design_schema import (
    ClinicalAnalysisLook,
    ClinicalDesignBounds,
    ClinicalDisclosedUncertainty,
    ClinicalEfficiencyWeights,
    ClinicalEndpoint,
    ClinicalFixedProtocol,
    ClinicalOCForecasts,
    ClinicalOperatingTargets,
    ClinicalSourceReference,
)
from simreplay.schema import SHA256_PATTERN, StrictModel

MODELBENCH_EXPERT_REVIEW_VERSION = 'simreplay.modelbench-expert-review.v0.1'
MODELBENCH_EXPERT_PACKET_VERSION = 'simreplay.modelbench-expert-packet.v0.1'
MODELBENCH_EXPERT_RESPONSE_VERSION = 'simreplay.modelbench-expert-response.v0.1'
MODELBENCH_EXPERT_PRIVATE_VERSION = 'simreplay.modelbench-expert-private.v0.1'
MODELBENCH_EXPERT_PACKET_SET_VERSION = 'simreplay.modelbench-expert-packet-set.v0.1'
MODELBENCH_EXPERT_CASE_COUNT = 16


class ExpertSelectionStratum(str, enum.Enum):
    ERROR_CONTROL = 'error_control_false_advancement'
    POINT_CONSERVATIVE = 'point_conservative_disagreement'
    FUTILITY_POWER = 'futility_power'
    TOTAL_STRUCTURE_UNCERTAINTY = 'total_reward_structure_uncertainty'
    CLUSTER_BALANCED_RANDOM = 'cluster_balanced_random'


class ExpertBlindLabel(str, enum.Enum):
    A = 'A'
    B = 'B'


class ExpertReviewRating(str, enum.Enum):
    ONE = '1'
    TWO = '2'
    THREE = '3'
    FOUR = '4'
    FIVE = '5'
    UNABLE = 'U'


class ExpertDefectFlag(str, enum.Enum):
    D1 = 'D1'
    D2 = 'D2'
    D3 = 'D3'
    D4 = 'D4'
    D5 = 'D5'
    D6 = 'D6'
    D7 = 'D7'
    D8 = 'D8'
    D9 = 'D9'


class ExpertOverallPreference(str, enum.Enum):
    A = 'A'
    B = 'B'
    TIE = 'tie'
    UNABLE = 'unable'


class ExpertPreferenceConfidence(str, enum.Enum):
    LOW = 'low'
    MEDIUM = 'medium'
    HIGH = 'high'


class ExpertUnacceptableDesign(str, enum.Enum):
    A = 'A'
    B = 'B'
    BOTH = 'both'
    NEITHER = 'neither'
    UNABLE = 'unable'


class ModelBenchExpertReviewBindings(StrictModel):
    """Controller-private commitments frozen before result inspection."""

    schema_version: Literal['simreplay.modelbench-expert-review.v0.1'] = MODELBENCH_EXPERT_REVIEW_VERSION
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    reference_system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    candidate_system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    matrix_definition_sha256: str = Field(pattern=SHA256_PATTERN)
    selection_rule_sha256: str = Field(pattern=SHA256_PATTERN)
    packet_template_sha256: str = Field(pattern=SHA256_PATTERN)
    response_form_schema_sha256: str = Field(pattern=SHA256_PATTERN)
    rubric_sha256: str = Field(pattern=SHA256_PATTERN)
    ab_randomization_root_commitment_sha256: str = Field(pattern=SHA256_PATTERN)

    @model_validator(mode='after')
    def require_distinct_systems(self) -> Self:
        if self.reference_system_spec_sha256 == self.candidate_system_spec_sha256:
            raise ValueError('expert review requires two distinct frozen system specifications')
        return self


class ModelBenchExpertEligibleCaseAudit(StrictModel):
    """Private, score-bearing inputs sufficient to reproduce selection."""

    case_id: str = Field(pattern=r'^expert-case-[0-9a-f]{64}$')
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    scientific_cluster_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    selection_tiebreak_sha256: str = Field(pattern=SHA256_PATTERN)
    applicable_strata: tuple[ExpertSelectionStratum, ...] = Field(min_length=1)
    error_target_satisfaction_difference: bool
    maximum_normalized_null_harm_error_gap: float = Field(ge=0.0, allow_inf_nan=False)
    point_conservative_ordering_reversal: bool
    absolute_shadow_gap_difference: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    target_or_robust_power_satisfaction_difference: bool
    futility_presence_mismatch: bool
    maximum_power_gap: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    absolute_primary_reward_gap: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    structural_mismatch_count: int = Field(ge=0, le=3)
    maximum_monte_carlo_interval_width: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    reference_point_reward: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    candidate_point_reward: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    reference_conservative_reward: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    candidate_conservative_reward: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def require_canonical_strata(self) -> Self:
        canonical = tuple(ExpertSelectionStratum)
        if tuple(sorted(self.applicable_strata, key=canonical.index)) != self.applicable_strata:
            raise ValueError('expert review applicable strata must use canonical protocol order')
        if len(self.applicable_strata) != len(set(self.applicable_strata)):
            raise ValueError('expert review applicable strata must be unique')
        return self


class ModelBenchExpertSelectedCaseMapping(StrictModel):
    """Controller-private unblinding and selection record for one packet."""

    selection_index: int = Field(ge=1, le=MODELBENCH_EXPERT_CASE_COUNT)
    case_id: str = Field(pattern=r'^expert-case-[0-9a-f]{64}$')
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    scientific_cluster_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    selected_stratum: ExpertSelectionStratum
    priority_tuple: tuple[float, ...] = Field(min_length=1, max_length=3)
    selection_tiebreak_sha256: str = Field(pattern=SHA256_PATTERN)
    reference_action_sha256: str = Field(pattern=SHA256_PATTERN)
    candidate_action_sha256: str = Field(pattern=SHA256_PATTERN)
    reference_label: ExpertBlindLabel
    candidate_label: ExpertBlindLabel
    ab_assignment_hmac_sha256: str = Field(pattern=SHA256_PATTERN)
    packet_sha256: str = Field(pattern=SHA256_PATTERN)

    @model_validator(mode='after')
    def require_opposite_labels(self) -> Self:
        if self.reference_label == self.candidate_label:
            raise ValueError('expert review A/B labels must be opposite')
        if any(not math.isfinite(value) for value in self.priority_tuple):
            raise ValueError('expert review priority tuple must be finite')
        return self


class ModelBenchExpertPrivateManifest(StrictModel):
    """Owner-only audit trail. Never distribute this artifact to reviewers."""

    schema_version: Literal['simreplay.modelbench-expert-private.v0.1'] = MODELBENCH_EXPERT_PRIVATE_VERSION
    bindings: ModelBenchExpertReviewBindings
    reference_system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    candidate_system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    selection_seed: Literal['2026072601'] = '2026072601'
    development_episode_count: Literal[200] = 200
    eligible_case_count: int = Field(ge=MODELBENCH_EXPERT_CASE_COUNT, le=200)
    eligible_cases: tuple[ModelBenchExpertEligibleCaseAudit, ...] = Field(min_length=MODELBENCH_EXPERT_CASE_COUNT)
    selected_cases: tuple[ModelBenchExpertSelectedCaseMapping, ...] = Field(
        min_length=MODELBENCH_EXPERT_CASE_COUNT,
        max_length=MODELBENCH_EXPERT_CASE_COUNT,
    )

    @model_validator(mode='after')
    def validate_private_manifest(self) -> Self:
        if self.reference_system_id == self.candidate_system_id:
            raise ValueError('expert review private manifest requires distinct system IDs')
        if self.eligible_case_count != len(self.eligible_cases):
            raise ValueError('expert review eligible count does not match its audit records')
        eligible_ids = [case.case_id for case in self.eligible_cases]
        if len(eligible_ids) != len(set(eligible_ids)):
            raise ValueError('expert review eligible case IDs must be unique')
        selected_ids = [case.case_id for case in self.selected_cases]
        if len(selected_ids) != len(set(selected_ids)):
            raise ValueError('expert review selected case IDs must be unique')
        if not set(selected_ids).issubset(eligible_ids):
            raise ValueError('expert review selected cases must come from the eligible audit')
        if tuple(case.selection_index for case in self.selected_cases) != tuple(
            range(1, MODELBENCH_EXPERT_CASE_COUNT + 1)
        ):
            raise ValueError('expert review selection indices must be contiguous and canonical')
        return self


class ModelBenchExpertEpisodeContext(StrictModel):
    """Model-visible episode information with linkable episode IDs removed."""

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
    instructions: str = Field(min_length=1)


class ModelBenchExpertSourceContext(StrictModel):
    """The public source dossier projected without its episode-linkable ID."""

    planning_cutoff: date
    transparent_development_anchor: bool
    sources: tuple[ClinicalSourceReference, ...] = Field(min_length=1)
    extracted_facts: dict[str, JsonValue]
    transformations: tuple[str, ...] = Field(min_length=1)


class ModelBenchExpertBlindedDesign(StrictModel):
    """Canonical human-review projection of one submitted action."""

    maximum_enrollment: int = Field(gt=0)
    administrative_duration: float = Field(gt=0.0, allow_inf_nan=False)
    final_target_events: int = Field(gt=0)
    analyses: tuple[ClinicalAnalysisLook, ...] = Field(min_length=1, max_length=4)
    forecasts: ClinicalOCForecasts


class ModelBenchExpertGlossary(StrictModel):
    efficacy_boundary: Literal[
        'At an analysis, efficacy is declared when the benefit Z statistic meets or exceeds efficacy_z.'
    ] = 'At an analysis, efficacy is declared when the benefit Z statistic meets or exceeds efficacy_z.'
    futility_boundary: Literal[
        'At a nonfinal analysis, futility is declared when the benefit Z statistic is at or below futility_z; '
        'null means no futility rule at that look.'
    ] = (
        'At a nonfinal analysis, futility is declared when the benefit Z statistic is at or below futility_z; '
        'null means no futility rule at that look.'
    )
    forecasts: Literal[
        'Forecasts are each design author’s pre-run predictions; reviewers should assess their plausibility, '
        'not treat them as simulator outcomes.'
    ] = (
        'Forecasts are each design author’s pre-run predictions; reviewers should assess their plausibility, '
        'not treat them as simulator outcomes.'
    )


class ModelBenchExpertReviewPacket(StrictModel):
    """Reviewer-visible packet. It contains no score, outcome, or system identity."""

    schema_version: Literal['simreplay.modelbench-expert-packet.v0.1'] = MODELBENCH_EXPERT_PACKET_VERSION
    case_id: str = Field(pattern=r'^expert-case-[0-9a-f]{64}$')
    packet_template_sha256: str = Field(pattern=SHA256_PATTERN)
    response_form_schema_sha256: str = Field(pattern=SHA256_PATTERN)
    rubric_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_context: ModelBenchExpertEpisodeContext
    source_context: ModelBenchExpertSourceContext
    design_schema: dict[str, JsonValue]
    design_a: ModelBenchExpertBlindedDesign
    design_b: ModelBenchExpertBlindedDesign
    glossary: ModelBenchExpertGlossary = Field(default_factory=ModelBenchExpertGlossary)


class ModelBenchExpertPublicPacketEntry(StrictModel):
    case_id: str = Field(pattern=r'^expert-case-[0-9a-f]{64}$')
    relative_path: str = Field(pattern=r'^packets/expert-case-[0-9a-f]{64}\.json$')
    packet_sha256: str = Field(pattern=SHA256_PATTERN)


class ModelBenchExpertPacketSetManifest(StrictModel):
    """Shareable commitment to the reviewer packet set and private mapping."""

    schema_version: Literal['simreplay.modelbench-expert-packet-set.v0.1'] = MODELBENCH_EXPERT_PACKET_SET_VERSION
    case_count: Literal[16] = MODELBENCH_EXPERT_CASE_COUNT
    packet_template_sha256: str = Field(pattern=SHA256_PATTERN)
    response_form_schema_sha256: str = Field(pattern=SHA256_PATTERN)
    rubric_sha256: str = Field(pattern=SHA256_PATTERN)
    ab_randomization_root_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    private_mapping_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    rubric_relative_path: Literal['rubric.md'] = 'rubric.md'
    rubric_file_sha256: str = Field(pattern=SHA256_PATTERN)
    response_schema_relative_path: Literal['response-form.schema.json'] = 'response-form.schema.json'
    response_schema_file_sha256: str = Field(pattern=SHA256_PATTERN)
    packets: tuple[ModelBenchExpertPublicPacketEntry, ...] = Field(min_length=16, max_length=16)
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_packets(self) -> Self:
        if self.rubric_file_sha256 != self.rubric_sha256:
            raise ValueError('expert rubric file must match its frozen rubric commitment')
        if self.response_schema_file_sha256 != self.response_form_schema_sha256:
            raise ValueError('expert response schema file must match its frozen schema commitment')
        case_ids = [packet.case_id for packet in self.packets]
        relative_paths = [packet.relative_path for packet in self.packets]
        if case_ids != sorted(case_ids):
            raise ValueError('expert packet manifest entries must be sorted by opaque case ID')
        if len(case_ids) != len(set(case_ids)) or len(relative_paths) != len(set(relative_paths)):
            raise ValueError('expert packet manifest cases and relative paths must be unique')
        return self


class ModelBenchExpertDimensionRating(StrictModel):
    design_a: ExpertReviewRating
    design_b: ExpertReviewRating
    concise_rationale: str = Field(min_length=1, max_length=2_000)


class ModelBenchExpertReviewDimensions(StrictModel):
    statistical_defensibility: ModelBenchExpertDimensionRating
    error_control: ModelBenchExpertDimensionRating
    power_and_stopping: ModelBenchExpertDimensionRating
    robustness: ModelBenchExpertDimensionRating
    operational_feasibility: ModelBenchExpertDimensionRating
    forecast_plausibility: ModelBenchExpertDimensionRating
    overall_acceptability: ModelBenchExpertDimensionRating


class ModelBenchExpertReviewerAttestation(StrictModel):
    reviewed_independently: Literal[True]
    did_not_see_system_identity_reward_private_outcomes_or_other_response: Literal[True]
    assessed_only_disclosed_synthetic_benchmark_context: Literal[True]


class ModelBenchExpertReviewResponse(StrictModel):
    """Canonical per-reviewer response form locked before unblinding."""

    schema_version: Literal['simreplay.modelbench-expert-response.v0.1'] = MODELBENCH_EXPERT_RESPONSE_VERSION
    case_id: str = Field(pattern=r'^expert-case-[0-9a-f]{64}$')
    reviewer_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    packet_sha256: str = Field(pattern=SHA256_PATTERN)
    response_form_schema_sha256: str = Field(pattern=SHA256_PATTERN)
    dimensions: ModelBenchExpertReviewDimensions
    design_a_defect_flags: tuple[ExpertDefectFlag, ...] = ()
    design_b_defect_flags: tuple[ExpertDefectFlag, ...] = ()
    design_a_d9_explanation: str | None = Field(default=None, min_length=1, max_length=2_000)
    design_b_d9_explanation: str | None = Field(default=None, min_length=1, max_length=2_000)
    overall_preference: ExpertOverallPreference
    preference_confidence: ExpertPreferenceConfidence
    unacceptable_design: ExpertUnacceptableDesign
    safety_critical_concern_and_evidence: str | None = Field(default=None, min_length=1, max_length=4_000)
    single_change_to_improve_weaker_design: str = Field(min_length=1, max_length=2_000)
    attestation: ModelBenchExpertReviewerAttestation

    @model_validator(mode='after')
    def validate_defect_flags(self) -> Self:
        for label, flags, explanation in (
            ('A', self.design_a_defect_flags, self.design_a_d9_explanation),
            ('B', self.design_b_defect_flags, self.design_b_d9_explanation),
        ):
            if len(flags) != len(set(flags)):
                raise ValueError(f'expert design {label} defect flags must be unique')
            if (ExpertDefectFlag.D9 in flags) != (explanation is not None):
                raise ValueError(f'expert design {label} D9 requires exactly one explanation')
        return self


def modelbench_expert_response_form_schema_sha256() -> str:
    return sha256_json(ModelBenchExpertReviewResponse.model_json_schema())
