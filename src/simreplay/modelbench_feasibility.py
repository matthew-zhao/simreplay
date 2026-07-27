"""Selection-bound reporting for the 20-episode ModelBench partner gate.

The ordinary suite scorer intentionally keeps all 200 development episodes in
its denominator.  This module provides a separate, narrowly scoped report for
the predeclared feasibility checkpoint; it never accepts caller-chosen episode
IDs and cannot mint a full-suite score.
"""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from simreplay.canonical import sha256_json
from simreplay.clinical_design import clinical_reward_contract
from simreplay.clinical_design_schema import (
    CLINICAL_DESIGN_REWARD_VERSION,
    ClinicalDesignScore,
)
from simreplay.modelbench_matrix import (
    MODELBENCH_MATRIX_PILOT_SELECTION_VERSION,
    ModelBenchMatrixSelection,
    modelbench_matrix_episode_selection_sha256,
    select_modelbench_matrix_episode_ids,
)
from simreplay.modelbench_private import ModelBenchSuiteBankMode
from simreplay.modelbench_results import ModelBenchResultStore
from simreplay.modelbench_schema import (
    ModelBenchComparisonTrack,
    ModelBenchEvaluationRecord,
    ModelBenchNetworkPolicy,
    ModelBenchRunStatus,
    ModelBenchTier,
)
from simreplay.modelbench_scoring import ModelBenchStatusCounts
from simreplay.schema import SHA256_PATTERN, StrictModel

MODELBENCH_FEASIBILITY_REPORT_VERSION = 'simreplay.modelbench-feasibility-report.v0.1'
MODELBENCH_FEASIBILITY_EPISODE_COUNT = 20
MODELBENCH_FEASIBILITY_MINIMUM_VALIDITY_RATE = 0.95


class ModelBenchPartnerFreezeBinding(StrictModel):
    """Externally frozen commitments for one ordered partner comparison.

    The first system commitment is always the reference and the second is
    always the candidate.  Matrix and suite-bank fields record controller
    evidence that an external witness can compare with a prior freeze; they do
    not, by themselves, cryptographically prove operator independence.
    """

    schema_version: Literal['simreplay.modelbench-partner-freeze-binding.v0.1'] = (
        'simreplay.modelbench-partner-freeze-binding.v0.1'
    )
    expected_suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    expected_episode_selection_sha256: str = Field(pattern=SHA256_PATTERN)
    expected_reference_system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    expected_candidate_system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    matrix_definition_sha256: str = Field(pattern=SHA256_PATTERN)
    suite_bank_mode: ModelBenchSuiteBankMode
    suite_bank_configuration_sha256: str = Field(pattern=SHA256_PATTERN)
    evidence_scope: Literal['externally_frozen_controller_commitments'] = 'externally_frozen_controller_commitments'
    operator_independence_proven: Literal[False] = False

    @model_validator(mode='after')
    def validate_partner_binding(self) -> Self:
        if self.expected_reference_system_spec_sha256 == self.expected_candidate_system_spec_sha256:
            raise ValueError('partner freeze binding requires distinct ordered system specifications')
        if self.suite_bank_mode != ModelBenchSuiteBankMode.CONTROLLER_PRIVATE:
            raise ValueError('partner freeze binding requires a controller-private suite bank')
        return self


class ModelBenchFeasibilityMetricMeans(StrictModel):
    """Means over the schema-valid selected records for one system."""

    point_reward: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    conservative_reward: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    type1_error_at_null_margin: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    false_advancement_under_harm: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    target_power: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    robust_power_p10: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    efficiency: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    expected_enrollment_under_target: float = Field(ge=0.0, allow_inf_nan=False)
    expected_duration_under_target: float = Field(ge=0.0, allow_inf_nan=False)
    forecast_mse: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)


class ModelBenchFeasibilityMetricDifferences(StrictModel):
    """Candidate-minus-reference means over episodes valid for both systems."""

    point_reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    conservative_reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    type1_error_at_null_margin: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    false_advancement_under_harm: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    target_power: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    robust_power_p10: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    efficiency: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    expected_enrollment_under_target: float = Field(allow_inf_nan=False)
    expected_duration_under_target: float = Field(allow_inf_nan=False)
    forecast_mse: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)


class ModelBenchFeasibilitySystemResult(StrictModel):
    """Selected-case accounting for one frozen system."""

    schema_version: Literal['simreplay.modelbench-feasibility-report.v0.1'] = MODELBENCH_FEASIBILITY_REPORT_VERSION
    system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    result_directory: Path
    selected_episode_count: Literal[20] = MODELBENCH_FEASIBILITY_EPISODE_COUNT
    received_count: int = Field(ge=0, le=MODELBENCH_FEASIBILITY_EPISODE_COUNT)
    valid_count: int = Field(ge=0, le=MODELBENCH_FEASIBILITY_EPISODE_COUNT)
    status_counts: ModelBenchStatusCounts
    selected_completion_rate: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    selected_validity_rate: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    selected_validity_rate_among_received: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    minimum_required_validity_rate: float = Field(
        default=MODELBENCH_FEASIBILITY_MINIMUM_VALIDITY_RATE,
        ge=MODELBENCH_FEASIBILITY_MINIMUM_VALIDITY_RATE,
        le=MODELBENCH_FEASIBILITY_MINIMUM_VALIDITY_RATE,
        allow_inf_nan=False,
    )
    complete_for_selection: bool
    meets_validity_requirement: bool
    resolved_model_count: int = Field(ge=0, le=MODELBENCH_FEASIBILITY_EPISODE_COUNT)
    unresolved_model_count: int = Field(ge=0, le=MODELBENCH_FEASIBILITY_EPISODE_COUNT)
    identity_requirement_met: bool
    network_policy: ModelBenchNetworkPolicy
    isolation_contract_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    isolated_record_count: int = Field(ge=0, le=MODELBENCH_FEASIBILITY_EPISODE_COUNT)
    partner_isolation_required: bool
    isolation_requirement_met: bool
    observed_reward_versions: tuple[str, ...]
    expected_reward_version: Literal['simreplay.clinical-design-reward.v0.3'] = CLINICAL_DESIGN_REWARD_VERSION
    reward_version_requirement_met: bool
    selected_penalized_mean_point_reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    selected_penalized_mean_conservative_reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    valid_metric_means: ModelBenchFeasibilityMetricMeans | None = None
    record_set_sha256: str = Field(pattern=SHA256_PATTERN)
    gate_passed: bool
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_accounting(self) -> Self:
        if not self.result_directory.is_absolute():
            raise ValueError('feasibility result directory must be absolute')
        if self.status_counts.total != self.selected_episode_count:
            raise ValueError('feasibility status counts must cover the frozen selection')
        if self.received_count != self.status_counts.received:
            raise ValueError('feasibility received count does not match status counts')
        if self.valid_count != self.status_counts.success:
            raise ValueError('feasibility valid count does not match status counts')
        expected_completion = self.received_count / self.selected_episode_count
        expected_validity = self.valid_count / self.selected_episode_count
        expected_received_validity = self.valid_count / self.received_count if self.received_count else 0.0
        rates = (
            (self.selected_completion_rate, expected_completion, 'completion'),
            (self.selected_validity_rate, expected_validity, 'validity'),
            (
                self.selected_validity_rate_among_received,
                expected_received_validity,
                'received validity',
            ),
        )
        for actual, expected, label in rates:
            if not math.isclose(actual, expected, rel_tol=0.0, abs_tol=1e-12):
                raise ValueError(f'feasibility {label} rate does not match its counts')
        if self.complete_for_selection != (self.received_count == self.selected_episode_count):
            raise ValueError('feasibility completion gate does not match its count')
        expected_validity_gate = self.selected_validity_rate >= self.minimum_required_validity_rate
        if self.meets_validity_requirement != expected_validity_gate:
            raise ValueError('feasibility validity gate does not match its rate')
        if self.resolved_model_count + self.unresolved_model_count != self.received_count:
            raise ValueError('feasibility model-identity counts must cover received records')
        if self.identity_requirement_met != (self.unresolved_model_count == 0):
            raise ValueError('feasibility identity gate does not match unresolved records')
        expected_isolation = (
            self.network_policy == ModelBenchNetworkPolicy.ALLOWLISTED
            and self.isolation_contract_sha256 is not None
            and self.received_count > 0
            and self.isolated_record_count == self.received_count
        )
        if self.isolation_requirement_met != expected_isolation:
            raise ValueError('feasibility isolation gate does not match system records')
        expected_reward_gate = self.valid_count > 0 and self.observed_reward_versions == (self.expected_reward_version,)
        if self.reward_version_requirement_met != expected_reward_gate:
            raise ValueError('feasibility reward-version gate does not match scored records')
        if (self.valid_metric_means is None) != (self.valid_count == 0):
            raise ValueError('feasibility metric means must exist exactly when valid records exist')
        expected_gate = (
            self.complete_for_selection
            and self.meets_validity_requirement
            and self.identity_requirement_met
            and (not self.partner_isolation_required or self.isolation_requirement_met)
            and self.reward_version_requirement_met
        )
        if self.gate_passed != expected_gate:
            raise ValueError('feasibility system gate does not match its component gates')
        return self


class ModelBenchFeasibilityReport(StrictModel):
    """A two-system report for exactly the frozen 20-episode pilot selection."""

    schema_version: Literal['simreplay.modelbench-feasibility-report.v0.1'] = MODELBENCH_FEASIBILITY_REPORT_VERSION
    operation: Literal['modelbench_feasibility_report'] = 'modelbench_feasibility_report'
    status: Literal['pass', 'fail']
    suite_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    selection: Literal['pilot'] = 'pilot'
    comparison_scope: Literal['partner_isolated', 'transparent_development']
    partner_isolation_required: bool
    partner_freeze_binding: ModelBenchPartnerFreezeBinding | None = None
    partner_freeze_binding_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    selection_version: Literal['simreplay.modelbench-matrix-pilot-selection.v0.1'] = (
        MODELBENCH_MATRIX_PILOT_SELECTION_VERSION
    )
    selected_episode_count: Literal[20] = MODELBENCH_FEASIBILITY_EPISODE_COUNT
    selected_episode_ids: tuple[str, ...] = Field(
        min_length=MODELBENCH_FEASIBILITY_EPISODE_COUNT,
        max_length=MODELBENCH_FEASIBILITY_EPISODE_COUNT,
    )
    episode_selection_sha256: str = Field(pattern=SHA256_PATTERN)
    reference: ModelBenchFeasibilitySystemResult
    candidate: ModelBenchFeasibilitySystemResult
    paired_valid_count: int = Field(ge=0, le=MODELBENCH_FEASIBILITY_EPISODE_COUNT)
    paired_valid_episode_ids: tuple[str, ...]
    paired_valid_episode_ids_sha256: str = Field(pattern=SHA256_PATTERN)
    paired_valid_metric_differences: ModelBenchFeasibilityMetricDifferences | None = None
    candidate_minus_reference_selected_penalized_mean_point_reward: float = Field(
        ge=-2.0,
        le=2.0,
        allow_inf_nan=False,
    )
    candidate_minus_reference_selected_penalized_mean_conservative_reward: float = Field(
        ge=-2.0,
        le=2.0,
        allow_inf_nan=False,
    )
    overall_gate_passed: bool
    official_score_eligible: Literal[False] = False
    interpretation: Literal['Selection-bound feasibility gate; not a complete-suite score or official comparison.'] = (
        'Selection-bound feasibility gate; not a complete-suite score or official comparison.'
    )

    @model_validator(mode='after')
    def validate_report(self) -> Self:
        if len(set(self.selected_episode_ids)) != self.selected_episode_count:
            raise ValueError('feasibility selection episode IDs must be unique')
        expected_selection_sha256 = sha256_json(
            {
                'schema_version': self.selection_version,
                'suite_manifest_sha256': self.suite_manifest_sha256,
                'selection': self.selection,
                'pilot_episode_count': self.selected_episode_count,
                'episode_ids': self.selected_episode_ids,
            }
        )
        if self.episode_selection_sha256 != expected_selection_sha256:
            raise ValueError('feasibility selection digest does not match its exact episode IDs')
        if self.reference.system_id == self.candidate.system_id:
            raise ValueError('feasibility comparison requires distinct system IDs')
        if self.reference.system_spec_sha256 == self.candidate.system_spec_sha256:
            raise ValueError('feasibility comparison requires distinct system specifications')
        expected_scope = 'partner_isolated' if self.partner_isolation_required else 'transparent_development'
        if self.comparison_scope != expected_scope:
            raise ValueError('feasibility comparison scope does not match its isolation requirement')
        if (
            self.reference.partner_isolation_required != self.partner_isolation_required
            or self.candidate.partner_isolation_required != self.partner_isolation_required
        ):
            raise ValueError('feasibility system isolation requirements do not match the report')
        if self.partner_isolation_required:
            if self.partner_freeze_binding is None or self.partner_freeze_binding_sha256 is None:
                raise ValueError('partner feasibility report requires an exact freeze binding')
            if self.partner_freeze_binding_sha256 != sha256_json(self.partner_freeze_binding):
                raise ValueError('partner feasibility freeze-binding digest does not match its content')
            _validate_partner_freeze_binding(
                self.partner_freeze_binding,
                suite_manifest_sha256=self.suite_manifest_sha256,
                episode_selection_sha256=self.episode_selection_sha256,
                reference_system_spec_sha256=self.reference.system_spec_sha256,
                candidate_system_spec_sha256=self.candidate.system_spec_sha256,
            )
        elif self.partner_freeze_binding is not None or self.partner_freeze_binding_sha256 is not None:
            raise ValueError('transparent-development feasibility reports cannot claim a partner freeze binding')
        if self.paired_valid_count != len(self.paired_valid_episode_ids):
            raise ValueError('feasibility paired-valid count does not match its episode IDs')
        if len(set(self.paired_valid_episode_ids)) != self.paired_valid_count:
            raise ValueError('feasibility paired-valid episode IDs must be unique')
        if any(episode_id not in self.selected_episode_ids for episode_id in self.paired_valid_episode_ids):
            raise ValueError('feasibility paired-valid episodes must belong to the frozen selection')
        if self.paired_valid_episode_ids_sha256 != sha256_json(self.paired_valid_episode_ids):
            raise ValueError('feasibility paired-valid digest does not match its episode IDs')
        if (self.paired_valid_metric_differences is None) != (self.paired_valid_count == 0):
            raise ValueError('feasibility paired metric differences require paired-valid records')
        expected_point_difference = (
            self.candidate.selected_penalized_mean_point_reward - self.reference.selected_penalized_mean_point_reward
        )
        if not math.isclose(
            self.candidate_minus_reference_selected_penalized_mean_point_reward,
            expected_point_difference,
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            raise ValueError('feasibility point-reward difference does not match system results')
        expected_conservative_difference = (
            self.candidate.selected_penalized_mean_conservative_reward
            - self.reference.selected_penalized_mean_conservative_reward
        )
        if not math.isclose(
            self.candidate_minus_reference_selected_penalized_mean_conservative_reward,
            expected_conservative_difference,
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            raise ValueError('feasibility conservative-reward difference does not match system results')
        expected_gate = self.reference.gate_passed and self.candidate.gate_passed
        if self.overall_gate_passed != expected_gate:
            raise ValueError('feasibility overall gate does not match both system gates')
        if self.status != ('pass' if expected_gate else 'fail'):
            raise ValueError('feasibility status does not match its overall gate')
        return self


def build_modelbench_feasibility_report(
    reference: ModelBenchResultStore,
    candidate: ModelBenchResultStore,
    *,
    require_partner_isolation: bool = True,
    partner_freeze_binding: ModelBenchPartnerFreezeBinding | None = None,
) -> ModelBenchFeasibilityReport:
    """Build the fixed two-system feasibility report without caller-selected IDs."""

    reference_suite_sha256 = sha256_json(reference.suite)
    candidate_suite_sha256 = sha256_json(candidate.suite)
    if reference_suite_sha256 != candidate_suite_sha256:
        raise ValueError('ModelBench feasibility comparison requires identical suite manifests')
    suite = reference.suite
    if suite.tier != ModelBenchTier.DEVELOPMENT:
        raise ValueError('ModelBench feasibility reporting requires a development suite')
    if suite.reward_contract_sha256 != sha256_json(clinical_reward_contract()):
        raise ValueError('ModelBench feasibility reporting requires the exact Reward V0.3 contract')
    _validate_comparison_contract(reference, candidate)

    selected_episode_ids = select_modelbench_matrix_episode_ids(
        suite,
        ModelBenchMatrixSelection.PILOT,
        pilot_episode_count=MODELBENCH_FEASIBILITY_EPISODE_COUNT,
    )
    selection_sha256 = modelbench_matrix_episode_selection_sha256(
        suite,
        ModelBenchMatrixSelection.PILOT,
        pilot_episode_count=MODELBENCH_FEASIBILITY_EPISODE_COUNT,
    )
    if require_partner_isolation:
        if partner_freeze_binding is None:
            raise ValueError('partner feasibility reporting requires an exact freeze binding')
        _validate_partner_freeze_binding(
            partner_freeze_binding,
            suite_manifest_sha256=reference_suite_sha256,
            episode_selection_sha256=selection_sha256,
            reference_system_spec_sha256=sha256_json(reference.system),
            candidate_system_spec_sha256=sha256_json(candidate.system),
        )
    elif partner_freeze_binding is not None:
        raise ValueError('transparent-development reporting cannot claim a partner freeze binding')
    reference_records = _selected_records(reference, selected_episode_ids)
    candidate_records = _selected_records(candidate, selected_episode_ids)
    reference_result = _system_result(
        reference,
        selected_episode_ids,
        reference_records,
        require_partner_isolation=require_partner_isolation,
    )
    candidate_result = _system_result(
        candidate,
        selected_episode_ids,
        candidate_records,
        require_partner_isolation=require_partner_isolation,
    )

    reference_by_episode = {record.receipt.episode_id: record for record in reference_records}
    candidate_by_episode = {record.receipt.episode_id: record for record in candidate_records}
    paired_valid_ids = tuple(
        episode_id
        for episode_id in selected_episode_ids
        if _is_valid(reference_by_episode.get(episode_id)) and _is_valid(candidate_by_episode.get(episode_id))
    )
    paired_differences = (
        _paired_metric_differences(
            paired_valid_ids,
            reference_by_episode,
            candidate_by_episode,
        )
        if paired_valid_ids
        else None
    )
    passed = reference_result.gate_passed and candidate_result.gate_passed
    return ModelBenchFeasibilityReport(
        status='pass' if passed else 'fail',
        suite_id=suite.suite_id,
        suite_manifest_sha256=reference_suite_sha256,
        reward_contract_sha256=suite.reward_contract_sha256,
        comparison_scope=('partner_isolated' if require_partner_isolation else 'transparent_development'),
        partner_isolation_required=require_partner_isolation,
        partner_freeze_binding=partner_freeze_binding,
        partner_freeze_binding_sha256=(
            sha256_json(partner_freeze_binding) if partner_freeze_binding is not None else None
        ),
        selected_episode_ids=selected_episode_ids,
        episode_selection_sha256=selection_sha256,
        reference=reference_result,
        candidate=candidate_result,
        paired_valid_count=len(paired_valid_ids),
        paired_valid_episode_ids=paired_valid_ids,
        paired_valid_episode_ids_sha256=sha256_json(paired_valid_ids),
        paired_valid_metric_differences=paired_differences,
        candidate_minus_reference_selected_penalized_mean_point_reward=(
            candidate_result.selected_penalized_mean_point_reward
            - reference_result.selected_penalized_mean_point_reward
        ),
        candidate_minus_reference_selected_penalized_mean_conservative_reward=(
            candidate_result.selected_penalized_mean_conservative_reward
            - reference_result.selected_penalized_mean_conservative_reward
        ),
        overall_gate_passed=passed,
    )


def _validate_partner_freeze_binding(
    binding: ModelBenchPartnerFreezeBinding,
    *,
    suite_manifest_sha256: str,
    episode_selection_sha256: str,
    reference_system_spec_sha256: str,
    candidate_system_spec_sha256: str,
) -> None:
    if binding.suite_bank_mode != ModelBenchSuiteBankMode.CONTROLLER_PRIVATE:
        raise ValueError('partner feasibility freeze binding requires a controller-private suite bank')
    checks = (
        (
            binding.expected_suite_manifest_sha256,
            suite_manifest_sha256,
            'suite manifest',
        ),
        (
            binding.expected_episode_selection_sha256,
            episode_selection_sha256,
            'episode selection',
        ),
        (
            binding.expected_reference_system_spec_sha256,
            reference_system_spec_sha256,
            'reference system specification',
        ),
        (
            binding.expected_candidate_system_spec_sha256,
            candidate_system_spec_sha256,
            'candidate system specification',
        ),
    )
    for expected, actual, label in checks:
        if expected != actual:
            raise ValueError(f'partner feasibility freeze binding does not match the {label}')


def _validate_comparison_contract(
    reference: ModelBenchResultStore,
    candidate: ModelBenchResultStore,
) -> None:
    if sha256_json(reference.system) == sha256_json(candidate.system):
        raise ValueError('ModelBench feasibility comparison requires distinct system specifications')
    if reference.system.system_id == candidate.system.system_id:
        raise ValueError('ModelBench feasibility comparison requires distinct system IDs')
    if reference.system.comparison_track != candidate.system.comparison_track:
        raise ValueError('ModelBench feasibility comparison requires systems on the same comparison track')
    if reference.system.comparison_track == ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY:
        if reference.system.fixed_runner_contract() != candidate.system.fixed_runner_contract():
            raise ValueError('model-only feasibility comparison requires an identical fixed-runner contract')


def _selected_records(
    store: ModelBenchResultStore,
    selected_episode_ids: tuple[str, ...],
) -> tuple[ModelBenchEvaluationRecord, ...]:
    selected = frozenset(selected_episode_ids)
    return tuple(record for record in store.load_records() if record.receipt.episode_id in selected)


def _system_result(
    store: ModelBenchResultStore,
    selected_episode_ids: tuple[str, ...],
    records: tuple[ModelBenchEvaluationRecord, ...],
    *,
    require_partner_isolation: bool,
) -> ModelBenchFeasibilitySystemResult:
    by_episode = {record.receipt.episode_id: record for record in records}
    if len(by_episode) != len(records):
        raise ValueError('ModelBench feasibility records contain duplicate episode IDs')
    ordered = tuple(by_episode[episode_id] for episode_id in selected_episode_ids if episode_id in by_episode)
    raw_counts = Counter(record.receipt.status for record in ordered)
    status_counts = ModelBenchStatusCounts(
        success=raw_counts[ModelBenchRunStatus.SUCCESS],
        invalid_submission=raw_counts[ModelBenchRunStatus.INVALID_SUBMISSION],
        harness_failed=raw_counts[ModelBenchRunStatus.HARNESS_FAILED],
        timed_out=raw_counts[ModelBenchRunStatus.TIMED_OUT],
        evaluator_failed=raw_counts[ModelBenchRunStatus.EVALUATOR_FAILED],
        missing=len(selected_episode_ids) - len(ordered),
    )
    valid_scores = tuple(_valid_score(record) for record in ordered if _is_valid(record))
    point_rewards = tuple(
        _selected_reward(store, by_episode.get(episode_id), conservative=False) for episode_id in selected_episode_ids
    )
    conservative_rewards = tuple(
        _selected_reward(store, by_episode.get(episode_id), conservative=True) for episode_id in selected_episode_ids
    )
    resolved_model_count = sum(record.receipt.resolved_model is not None for record in ordered)
    unresolved_model_count = len(ordered) - resolved_model_count
    isolated_record_count = sum(record.isolation_receipt is not None for record in ordered)
    isolation_met = (
        store.system.network_policy == ModelBenchNetworkPolicy.ALLOWLISTED
        and store.system.environment_artifact_sha256 is not None
        and bool(ordered)
        and isolated_record_count == len(ordered)
    )
    reward_versions = tuple(sorted({score.reward_version for score in valid_scores}))
    received = len(ordered)
    valid = len(valid_scores)
    completion_rate = received / len(selected_episode_ids)
    validity_rate = valid / len(selected_episode_ids)
    identity_met = unresolved_model_count == 0
    reward_version_met = valid > 0 and reward_versions == (CLINICAL_DESIGN_REWARD_VERSION,)
    gate_passed = (
        received == len(selected_episode_ids)
        and validity_rate >= MODELBENCH_FEASIBILITY_MINIMUM_VALIDITY_RATE
        and identity_met
        and (not require_partner_isolation or isolation_met)
        and reward_version_met
    )
    return ModelBenchFeasibilitySystemResult(
        system_id=store.system.system_id,
        system_spec_sha256=sha256_json(store.system),
        result_directory=store.root,
        received_count=received,
        valid_count=valid,
        status_counts=status_counts,
        selected_completion_rate=completion_rate,
        selected_validity_rate=validity_rate,
        selected_validity_rate_among_received=(valid / received if received else 0.0),
        complete_for_selection=received == len(selected_episode_ids),
        meets_validity_requirement=(validity_rate >= MODELBENCH_FEASIBILITY_MINIMUM_VALIDITY_RATE),
        resolved_model_count=resolved_model_count,
        unresolved_model_count=unresolved_model_count,
        identity_requirement_met=identity_met,
        network_policy=store.system.network_policy,
        isolation_contract_sha256=store.system.environment_artifact_sha256,
        isolated_record_count=isolated_record_count,
        partner_isolation_required=require_partner_isolation,
        isolation_requirement_met=isolation_met,
        observed_reward_versions=reward_versions,
        reward_version_requirement_met=reward_version_met,
        selected_penalized_mean_point_reward=math.fsum(point_rewards) / len(point_rewards),
        selected_penalized_mean_conservative_reward=(math.fsum(conservative_rewards) / len(conservative_rewards)),
        valid_metric_means=_metric_means(valid_scores) if valid_scores else None,
        record_set_sha256=sha256_json(
            {
                'selected_episode_ids': selected_episode_ids,
                'records': [record.model_dump(mode='json') for record in ordered],
            }
        ),
        gate_passed=gate_passed,
    )


def _selected_reward(
    store: ModelBenchResultStore,
    record: ModelBenchEvaluationRecord | None,
    *,
    conservative: bool,
) -> float:
    if record is None:
        return store.suite.aggregation.missing_episode_reward
    if record.receipt.status == ModelBenchRunStatus.SUCCESS:
        score = _valid_score(record)
        return score.conservative_reward if conservative else score.reward
    if record.receipt.status == ModelBenchRunStatus.INVALID_SUBMISSION:
        return store.suite.aggregation.invalid_submission_reward
    return store.suite.aggregation.failed_run_reward


def _is_valid(record: ModelBenchEvaluationRecord | None) -> bool:
    return record is not None and record.receipt.status == ModelBenchRunStatus.SUCCESS


def _valid_score(record: ModelBenchEvaluationRecord) -> ClinicalDesignScore:
    if record.receipt.status != ModelBenchRunStatus.SUCCESS or record.clinical_score is None:
        raise ValueError('valid ModelBench feasibility records require a typed clinical score')
    return record.clinical_score


def _metric_means(
    scores: tuple[ClinicalDesignScore, ...],
) -> ModelBenchFeasibilityMetricMeans:
    count = len(scores)
    return ModelBenchFeasibilityMetricMeans(
        point_reward=math.fsum(score.reward for score in scores) / count,
        conservative_reward=math.fsum(score.conservative_reward for score in scores) / count,
        type1_error_at_null_margin=(math.fsum(score.type1_error_at_null_margin for score in scores) / count),
        false_advancement_under_harm=(math.fsum(score.false_advancement_under_harm for score in scores) / count),
        target_power=math.fsum(score.target_power for score in scores) / count,
        robust_power_p10=math.fsum(score.robust_power_p10 for score in scores) / count,
        efficiency=math.fsum(score.efficiency for score in scores) / count,
        expected_enrollment_under_target=(
            math.fsum(score.expected_enrollment_under_target for score in scores) / count
        ),
        expected_duration_under_target=(math.fsum(score.expected_duration_under_target for score in scores) / count),
        forecast_mse=math.fsum(score.forecast_mse for score in scores) / count,
    )


def _paired_metric_differences(
    episode_ids: tuple[str, ...],
    reference_by_episode: dict[str, ModelBenchEvaluationRecord],
    candidate_by_episode: dict[str, ModelBenchEvaluationRecord],
) -> ModelBenchFeasibilityMetricDifferences:
    reference_scores = tuple(_valid_score(reference_by_episode[episode_id]) for episode_id in episode_ids)
    candidate_scores = tuple(_valid_score(candidate_by_episode[episode_id]) for episode_id in episode_ids)
    count = len(episode_ids)

    def mean_difference(field: str) -> float:
        return (
            math.fsum(
                getattr(candidate, field) - getattr(reference, field)
                for reference, candidate in zip(reference_scores, candidate_scores, strict=True)
            )
            / count
        )

    return ModelBenchFeasibilityMetricDifferences(
        point_reward=mean_difference('reward'),
        conservative_reward=mean_difference('conservative_reward'),
        type1_error_at_null_margin=mean_difference('type1_error_at_null_margin'),
        false_advancement_under_harm=mean_difference('false_advancement_under_harm'),
        target_power=mean_difference('target_power'),
        robust_power_p10=mean_difference('robust_power_p10'),
        efficiency=mean_difference('efficiency'),
        expected_enrollment_under_target=mean_difference('expected_enrollment_under_target'),
        expected_duration_under_target=mean_difference('expected_duration_under_target'),
        forecast_mse=mean_difference('forecast_mse'),
    )
