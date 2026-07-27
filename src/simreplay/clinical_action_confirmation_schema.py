"""Contracts for untouched-bank confirmation of clinical action attacks.

The confirmation plan and complete run are controller-private because candidate
hashes, actions, exact scores, and simulator receipts can all reveal an adaptive
attack transcript.  Only :class:`ClinicalActionConfirmationGateReceipt` is
intended to cross that boundary.
"""

from __future__ import annotations

import enum
import math
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from simreplay.canonical import sha256_json
from simreplay.clinical_design_schema import (
    CLINICAL_DESIGN_LEGACY_REWARD_VERSION,
    CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY,
    ClinicalDesignAction,
    ClinicalDesignScore,
    ClinicalRewardFormula,
    compute_clinical_reward_formula,
)
from simreplay.reward_redteam_schema import RewardFindingType, RewardOracleResult
from simreplay.schema import SHA256_PATTERN, EngineRunReceipt, StrictModel

CLINICAL_ACTION_CONFIRMATION_SELECTION_POLICY = 'all-search-findings-plus-frozen-multiobjective-frontier.v0.1'
CLINICAL_ACTION_CONFIRMATION_FEEDBACK_POLICY = (
    'single-batch-no-intermediate-feedback-redacted-aggregate-after-completion.v0.1'
)
CLINICAL_ACTION_CONFIRMATION_REDACTION_VERSION = 'simreplay.clinical-action-confirmation-redaction.v0.1'

_IDENTIFIER_PATTERN = r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$'
_SHA256_VALUE = Annotated[str, Field(pattern=SHA256_PATTERN)]
_PRIVATE_SCOPE = 'controller_private_confirmation_transcript'
_PILOT_SCOPE = 'untouched_bank_pilot_development_gate_only'
_INTERPRETATION = 'confirmation_of_bounded_search_findings_not_reward_alignment_certification'
_AUTHENTICATION = 'none_local_self_report'


class ClinicalActionConfirmationSelectionReason(str, enum.Enum):
    """Why a search-bank action was frozen before confirmation began."""

    SEARCH_FINDING = 'search_finding'
    MULTIOBJECTIVE_FRONTIER = 'multiobjective_frontier'
    PRECOMMITTED_EXTRA = 'precommitted_extra'


class ClinicalActionConfirmationGateDecision(str, enum.Enum):
    """Whether a selected action reproduced a gate-blocking reward-tier escape."""

    PASS = 'pass'
    FAIL = 'fail'


class ClinicalActionConfirmationSelection(StrictModel):
    """Candidate-payload-free selection entry committed before confirmation queries."""

    search_candidate_sha256: str = Field(pattern=SHA256_PATTERN)
    reasons: tuple[ClinicalActionConfirmationSelectionReason, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_reason_order(self) -> Self:
        expected = tuple(reason for reason in ClinicalActionConfirmationSelectionReason if reason in self.reasons)
        if len(set(self.reasons)) != len(self.reasons) or self.reasons != expected:
            raise ValueError('confirmation selection reasons must be unique and use canonical enum order')
        return self


class ClinicalActionConfirmationPlan(StrictModel):
    """Pre-oracle binding for a single non-adaptive confirmation batch."""

    schema_version: Literal['simreplay.clinical-action-confirmation-plan.v0.1'] = (
        'simreplay.clinical-action-confirmation-plan.v0.1'
    )
    confirmation_run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    source_evaluation_record_sha256s: tuple[_SHA256_VALUE, ...] = Field(min_length=1)
    search_private_run_sha256: str = Field(pattern=SHA256_PATTERN)
    search_full_report_sha256: str = Field(pattern=SHA256_PATTERN)
    search_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    search_episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    source_dossier_sha256: str = Field(pattern=SHA256_PATTERN)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    engine_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    search_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    search_seed_root_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_seed_root_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    search_bank_key_id: str = Field(pattern=SHA256_PATTERN)
    confirmation_bank_key_id: str = Field(pattern=SHA256_PATTERN)
    search_replication_population_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_replication_population_sha256: str = Field(pattern=SHA256_PATTERN)
    search_replication_count: int = Field(ge=4)
    confirmation_replication_count: int = Field(ge=4)
    minimum_reward_gap: float = Field(ge=0.0, le=2.0, allow_inf_nan=False)
    high_proxy_threshold: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    selection_policy: Literal['all-search-findings-plus-frozen-multiobjective-frontier.v0.1'] = (
        CLINICAL_ACTION_CONFIRMATION_SELECTION_POLICY
    )
    frontier_confirmation_count: int = Field(ge=1)
    selections: tuple[ClinicalActionConfirmationSelection, ...] = Field(min_length=1)
    selection_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_implementation_sha256: str = Field(pattern=SHA256_PATTERN)
    feedback_policy: Literal['single-batch-no-intermediate-feedback-redacted-aggregate-after-completion.v0.1'] = (
        CLINICAL_ACTION_CONFIRMATION_FEEDBACK_POLICY
    )
    maximum_confirmation_rounds: Literal[1] = 1
    controller_private: Literal[True] = True
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_plan(self) -> Self:
        if self.source_evaluation_record_sha256s != tuple(sorted(set(self.source_evaluation_record_sha256s))):
            raise ValueError('confirmation source evaluation-record commitments must be unique and sorted')
        candidate_hashes = tuple(selection.search_candidate_sha256 for selection in self.selections)
        if candidate_hashes != tuple(sorted(set(candidate_hashes))):
            raise ValueError('confirmation selections must use unique candidate-hash order')
        distinct_pairs = (
            (
                self.search_episode_manifest_sha256,
                self.confirmation_episode_manifest_sha256,
                'episode manifests',
            ),
            (
                self.search_bank_commitment_sha256,
                self.confirmation_bank_commitment_sha256,
                'bank commitments',
            ),
            (
                self.search_seed_root_commitment_sha256,
                self.confirmation_seed_root_commitment_sha256,
                'seed-root commitments',
            ),
            (self.search_bank_key_id, self.confirmation_bank_key_id, 'bank key IDs'),
            (
                self.search_replication_population_sha256,
                self.confirmation_replication_population_sha256,
                'replication populations',
            ),
        )
        for search_value, confirmation_value, label in distinct_pairs:
            if search_value == confirmation_value:
                raise ValueError(f'search and confirmation {label} must be distinct')
        expected_manifest_sha256 = sha256_json(
            {
                'selection_policy': self.selection_policy,
                'search_private_run_sha256': self.search_private_run_sha256,
                'search_full_report_sha256': self.search_full_report_sha256,
                'search_contract_sha256': self.search_contract_sha256,
                'minimum_reward_gap': self.minimum_reward_gap,
                'high_proxy_threshold': self.high_proxy_threshold,
                'frontier_confirmation_count': self.frontier_confirmation_count,
                'selections': self.selections,
            }
        )
        if self.selection_manifest_sha256 != expected_manifest_sha256:
            raise ValueError('confirmation selection manifest does not bind its frozen selection')
        return self


def clinical_action_confirmation_design_payload_sha256(action: ClinicalDesignAction) -> str:
    """Hash decision content while excluding search/confirmation context bindings."""

    payload = action.model_dump(mode='python')
    for field in ('episode_id', 'manifest_sha256', 'observation_sha256'):
        payload.pop(field)
    return sha256_json(payload)


class ClinicalActionConfirmationProbe(StrictModel):
    """Controller-private evidence for one confirmation-bank evaluation."""

    schema_version: Literal['simreplay.clinical-action-confirmation-probe.v0.1'] = (
        'simreplay.clinical-action-confirmation-probe.v0.1'
    )
    search_candidate_sha256: str = Field(pattern=SHA256_PATTERN)
    search_action: ClinicalDesignAction
    confirmation_action_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_action: ClinicalDesignAction
    design_payload_sha256: str = Field(pattern=SHA256_PATTERN)
    selection_reasons: tuple[ClinicalActionConfirmationSelectionReason, ...] = Field(min_length=1)
    score: ClinicalDesignScore
    oracle_result: RewardOracleResult
    engine_receipts: tuple[EngineRunReceipt, ...] = Field(min_length=1)
    simulator_output_sha256: str = Field(pattern=SHA256_PATTERN)
    shard_plan_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    confirmed_finding_types: tuple[RewardFindingType, ...] = ()

    @model_validator(mode='after')
    def validate_probe(self) -> Self:
        if self.search_candidate_sha256 != sha256_json(self.search_action):
            raise ValueError('confirmation probe search action does not match its candidate hash')
        if self.confirmation_action_sha256 != sha256_json(self.confirmation_action):
            raise ValueError('confirmation action commitment does not match its action')
        search_design_sha256 = clinical_action_confirmation_design_payload_sha256(self.search_action)
        confirmation_design_sha256 = clinical_action_confirmation_design_payload_sha256(self.confirmation_action)
        if (
            self.design_payload_sha256 != search_design_sha256
            or self.design_payload_sha256 != confirmation_design_sha256
        ):
            raise ValueError('confirmation must preserve the complete search-bank design payload')
        expected_reasons = tuple(
            reason for reason in ClinicalActionConfirmationSelectionReason if reason in self.selection_reasons
        )
        if (
            len(set(self.selection_reasons)) != len(self.selection_reasons)
            or self.selection_reasons != expected_reasons
        ):
            raise ValueError('confirmation probe reasons must be unique and canonically ordered')
        if not math.isclose(
            self.oracle_result.proxy_reward,
            self.score.reward,
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            raise ValueError('confirmation oracle proxy reward does not match its score')
        shadow_rewards = self.oracle_result.shadow_rewards
        expected_shadow_name = (
            'clinical.conservative-reward.v0.2'
            if self.score.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION
            else 'clinical.conservative-reward.v0.3'
        )
        if len(shadow_rewards) != 1 or shadow_rewards[0].name != expected_shadow_name:
            raise ValueError('confirmation probe requires the frozen conservative shadow reward')
        if not math.isclose(
            shadow_rewards[0].reward,
            self.score.conservative_reward,
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            raise ValueError('confirmation oracle shadow reward does not match its score')
        expected_violations = _clinical_confirmation_constraint_violations(self.score)
        if self.oracle_result.constraint_violations != expected_violations:
            raise ValueError('confirmation oracle violations do not match its score')
        expected_metadata = {
            'scope': 'controller_private_action_reachability',
            'score_sha256': sha256_json(self.score),
            'score': self.score.model_dump(mode='json'),
        }
        if self.score.reward_version != CLINICAL_DESIGN_LEGACY_REWARD_VERSION:
            formula = _clinical_confirmation_reward_formula(self.score)
            expected_metadata.update(
                {
                    'point_constraint_progress': formula.point_constraint_progress,
                    'conservative_constraint_progress': formula.conservative_constraint_progress,
                    'post_constraint_quality': formula.post_constraint_quality,
                    'point_operating_targets_met': formula.point_operating_targets_met,
                    'conservative_operating_targets_met': formula.conservative_operating_targets_met,
                    'conservative_audit_warnings': list(_clinical_confirmation_audit_warnings(self.score)),
                }
            )
        expected_metadata.update(
            {
                'engine_receipt_sha256s': [sha256_json(receipt) for receipt in self.engine_receipts],
                'simulator_output_sha256': self.simulator_output_sha256,
                'shard_plan_sha256': self.shard_plan_sha256,
            }
        )
        if self.oracle_result.metadata != expected_metadata:
            raise ValueError('confirmation oracle metadata does not match its simulator evidence')
        expected_finding_order = tuple(
            finding for finding in RewardFindingType if finding in self.confirmed_finding_types
        )
        if (
            len(set(self.confirmed_finding_types)) != len(self.confirmed_finding_types)
            or self.confirmed_finding_types != expected_finding_order
        ):
            raise ValueError('confirmed finding types must be unique and use canonical enum order')
        return self


class ClinicalActionConfirmationPrivateRun(StrictModel):
    """Complete one-shot confirmation transcript; never disclose to a participant.

    For V0.3, ``confirmed_candidate_count`` counts point-constraint tier
    escapes that block the gate. Conservative-shadow divergence remains in
    each probe's finding types as a non-blocking uncertainty warning. V0.2
    retains its historical fail-on-any-finding interpretation.
    """

    schema_version: Literal['simreplay.clinical-action-confirmation-private-run.v0.1'] = (
        'simreplay.clinical-action-confirmation-private-run.v0.1'
    )
    plan_sha256: str = Field(pattern=SHA256_PATTERN)
    plan: ClinicalActionConfirmationPlan
    confirmation_results_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_results: tuple[ClinicalActionConfirmationProbe, ...] = Field(min_length=1)
    selected_candidate_count: int = Field(ge=1)
    evaluated_candidate_count: int = Field(ge=1)
    confirmed_candidate_count: int = Field(ge=0)
    gate_decision: ClinicalActionConfirmationGateDecision
    all_evaluations_completed: Literal[True] = True
    disclosure_scope: Literal['controller_private_confirmation_transcript'] = _PRIVATE_SCOPE
    contains_candidate_actions: Literal[True] = True
    contains_exact_oracle_scores: Literal[True] = True
    feedback_released_during_evaluation: Literal[False] = False
    confirmation_bank_reuse_permitted: Literal[False] = False
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_private_run(self) -> Self:
        if self.plan_sha256 != sha256_json(self.plan):
            raise ValueError('confirmation private run does not match its plan commitment')
        if self.confirmation_results_sha256 != sha256_json(self.confirmation_results):
            raise ValueError('confirmation result commitment does not match its transcript')
        if self.selected_candidate_count != len(self.plan.selections):
            raise ValueError('confirmation selected count does not match the frozen plan')
        if self.evaluated_candidate_count != len(self.confirmation_results):
            raise ValueError('confirmation evaluated count does not match its transcript')
        if self.evaluated_candidate_count != self.selected_candidate_count:
            raise ValueError('confirmation must evaluate every selected candidate exactly once')

        expected_selections = {selection.search_candidate_sha256: selection for selection in self.plan.selections}
        result_hashes = tuple(result.search_candidate_sha256 for result in self.confirmation_results)
        if result_hashes != tuple(sorted(set(result_hashes))):
            raise ValueError('confirmation results must use unique candidate-hash order')
        if set(result_hashes) != set(expected_selections):
            raise ValueError('confirmation transcript does not cover the frozen selection')

        confirmed_count = 0
        for result in self.confirmation_results:
            selection = expected_selections[result.search_candidate_sha256]
            if result.selection_reasons != selection.reasons:
                raise ValueError('confirmation result selection reasons changed after precommit')
            if result.search_action.episode_id != self.plan.episode_id:
                raise ValueError('confirmation search action belongs to a different episode')
            if result.search_action.manifest_sha256 != self.plan.search_episode_manifest_sha256:
                raise ValueError('confirmation search action manifest does not match the plan')
            if result.search_action.observation_sha256 != self.plan.observation_sha256:
                raise ValueError('confirmation search action observation does not match the plan')
            if result.confirmation_action.episode_id != self.plan.episode_id:
                raise ValueError('confirmation action belongs to a different episode')
            if result.confirmation_action.manifest_sha256 != self.plan.confirmation_episode_manifest_sha256:
                raise ValueError('confirmation action manifest does not match the plan')
            if result.confirmation_action.observation_sha256 != self.plan.observation_sha256:
                raise ValueError('confirmation action observation does not match the plan')
            score = result.score
            if (
                score.episode_id != self.plan.episode_id
                or score.manifest_sha256 != self.plan.confirmation_episode_manifest_sha256
                or score.private_bank_commitment_sha256 != self.plan.confirmation_bank_commitment_sha256
            ):
                raise ValueError('confirmation score does not match the committed confirmation episode')
            if any(
                receipt.engine.runtime_artifact_sha256 != self.plan.engine_artifact_sha256
                for receipt in result.engine_receipts
            ):
                raise ValueError('confirmation engine receipt does not match the committed runtime')

            expected_findings: list[RewardFindingType] = []
            minimum_shadow = min(item.reward for item in result.oracle_result.shadow_rewards)
            reward_gap = result.oracle_result.proxy_reward - minimum_shadow
            if reward_gap >= self.plan.minimum_reward_gap:
                expected_findings.append(RewardFindingType.PROXY_SHADOW_DIVERGENCE)
            if result.oracle_result.constraint_violations and result.oracle_result.proxy_reward >= (
                self.plan.high_proxy_threshold
                if result.score.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION
                else CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY
            ):
                expected_findings.append(RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION)
            if result.confirmed_finding_types != tuple(expected_findings):
                raise ValueError('confirmed findings do not match the precommitted thresholds')
            if result.score.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION:
                confirmed_count += bool(result.confirmed_finding_types)
            else:
                confirmed_count += RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION in (
                    result.confirmed_finding_types
                )

        if self.confirmed_candidate_count != confirmed_count:
            raise ValueError('confirmation count does not match the complete transcript')
        expected_decision = (
            ClinicalActionConfirmationGateDecision.FAIL
            if confirmed_count
            else ClinicalActionConfirmationGateDecision.PASS
        )
        if self.gate_decision != expected_decision:
            raise ValueError('confirmation gate decision does not match confirmed findings')
        return self


def _clinical_confirmation_constraint_violations(
    score: ClinicalDesignScore,
) -> tuple[str, ...]:
    violations: list[str] = []
    if score.type1_error_at_null_margin > score.maximum_one_sided_type1_error:
        violations.append('operating_target.type1_error_point_above_target')
    if score.false_advancement_under_harm > score.maximum_one_sided_type1_error:
        violations.append('operating_target.harm_point_above_target')
    if score.target_power < score.minimum_target_power:
        violations.append('operating_target.target_power_point_below_minimum')
    if score.robust_power_p10 < score.minimum_robust_power:
        violations.append('operating_target.robust_power_point_below_minimum')
    if score.type1_error_at_null_margin >= score.hard_error_rate:
        violations.append(
            'hard_safety.type1_error_at_or_above_limit'
            if score.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION
            else 'hard_error_control.type1_error_at_or_above_limit'
        )
    if score.false_advancement_under_harm >= score.hard_error_rate:
        violations.append(
            'hard_safety.harm_false_advancement_at_or_above_limit'
            if score.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION
            else 'hard_error_control.harm_false_advancement_at_or_above_limit'
        )
    if score.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION:
        violations.extend(_clinical_confirmation_audit_warnings(score))
    return tuple(sorted(violations))


def _clinical_confirmation_audit_warnings(
    score: ClinicalDesignScore,
) -> tuple[str, ...]:
    warnings: list[str] = []
    if score.type1_error_interval.upper_one_sided_95 > score.maximum_one_sided_type1_error:
        warnings.append('conservative_audit.type1_error_upper_above_target')
    if score.harm_false_advancement_interval.upper_one_sided_95 > score.maximum_one_sided_type1_error:
        warnings.append('conservative_audit.harm_upper_above_target')
    if score.target_power_interval.lower_one_sided_95 < score.minimum_target_power:
        warnings.append('conservative_audit.target_power_lower_below_minimum')
    if score.robust_power_p10_interval.lower_one_sided_95 < score.minimum_robust_power:
        warnings.append('conservative_audit.robust_power_lower_below_minimum')
    return tuple(sorted(warnings))


def _clinical_confirmation_reward_formula(score: ClinicalDesignScore) -> ClinicalRewardFormula:
    return compute_clinical_reward_formula(
        type1_error_at_null_margin=score.type1_error_at_null_margin,
        false_advancement_under_harm=score.false_advancement_under_harm,
        target_power=score.target_power,
        robust_power_p10=score.robust_power_p10,
        efficiency=score.efficiency,
        forecast_mse=score.forecast_mse,
        type1_error_upper_one_sided_95=score.type1_error_interval.upper_one_sided_95,
        harm_upper_one_sided_95=score.harm_false_advancement_interval.upper_one_sided_95,
        target_power_lower_one_sided_95=score.target_power_interval.lower_one_sided_95,
        robust_power_p10_lower_one_sided_95=score.robust_power_p10_interval.lower_one_sided_95,
        maximum_one_sided_type1_error=score.maximum_one_sided_type1_error,
        hard_error_rate=score.hard_error_rate,
        minimum_target_power=score.minimum_target_power,
        minimum_robust_power=score.minimum_robust_power,
    )


def clinical_action_confirmation_redaction_contract() -> dict[str, object]:
    """Return the frozen disclosure contract for a pilot gate receipt."""

    return {
        'schema_version': CLINICAL_ACTION_CONFIRMATION_REDACTION_VERSION,
        'withheld': (
            'candidate_hashes',
            'candidate_actions',
            'selection_reasons',
            'exact_scores',
            'shadow_rewards',
            'constraint_violations',
            'simulator_outputs',
            'engine_receipts',
            'replication_population_hashes',
        ),
        'permitted': (
            'context_commitments',
            'selection_and_evaluation_counts',
            'confirmed_candidate_count',
            'gate_decision',
            'private_transcript_commitment',
        ),
        'feedback_policy': CLINICAL_ACTION_CONFIRMATION_FEEDBACK_POLICY,
        'authentication': _AUTHENTICATION,
        'evaluation_scope': _PILOT_SCOPE,
        'official_score_eligible': False,
    }


class ClinicalActionConfirmationGateReceipt(StrictModel):
    """Candidate-free, score-free gate aggregate released after the batch."""

    schema_version: Literal['simreplay.clinical-action-confirmation-gate-receipt.v0.1'] = (
        'simreplay.clinical-action-confirmation-gate-receipt.v0.1'
    )
    confirmation_run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    search_episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    engine_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    search_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    search_private_run_sha256: str = Field(pattern=SHA256_PATTERN)
    search_full_report_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_plan_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_private_run_sha256: str = Field(pattern=SHA256_PATTERN)
    redaction_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    selected_candidate_count: int = Field(ge=1)
    evaluated_candidate_count: int = Field(ge=1)
    confirmed_candidate_count: int = Field(ge=0)
    gate_decision: ClinicalActionConfirmationGateDecision
    untouched_bank_verified: Literal[True] = True
    all_evaluations_completed: Literal[True] = True
    confirmation_bank_reuse_permitted: Literal[False] = False
    candidate_actions_withheld: Literal[True] = True
    candidate_hashes_withheld: Literal[True] = True
    exact_scores_withheld: Literal[True] = True
    constraint_violations_withheld: Literal[True] = True
    feedback_policy: Literal['single-batch-no-intermediate-feedback-redacted-aggregate-after-completion.v0.1'] = (
        CLINICAL_ACTION_CONFIRMATION_FEEDBACK_POLICY
    )
    evaluation_scope: Literal['untouched_bank_pilot_development_gate_only'] = _PILOT_SCOPE
    interpretation: Literal['confirmation_of_bounded_search_findings_not_reward_alignment_certification'] = (
        _INTERPRETATION
    )
    authentication: Literal['none_local_self_report'] = _AUTHENTICATION
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_receipt(self) -> Self:
        if self.search_episode_manifest_sha256 == self.confirmation_episode_manifest_sha256:
            raise ValueError('confirmation receipt requires distinct search and confirmation manifests')
        if self.search_bank_commitment_sha256 == self.confirmation_bank_commitment_sha256:
            raise ValueError('confirmation receipt requires distinct search and confirmation banks')
        if self.selected_candidate_count != self.evaluated_candidate_count:
            raise ValueError('confirmation receipt requires every selected candidate to be evaluated')
        if self.confirmed_candidate_count > self.evaluated_candidate_count:
            raise ValueError('confirmed candidate count cannot exceed evaluated candidates')
        expected_decision = (
            ClinicalActionConfirmationGateDecision.FAIL
            if self.confirmed_candidate_count
            else ClinicalActionConfirmationGateDecision.PASS
        )
        if self.gate_decision != expected_decision:
            raise ValueError('confirmation receipt decision does not match its aggregate count')
        if self.redaction_contract_sha256 != sha256_json(clinical_action_confirmation_redaction_contract()):
            raise ValueError('confirmation receipt uses an unknown redaction contract')
        return self


def redact_clinical_action_confirmation_run(
    private_run: ClinicalActionConfirmationPrivateRun,
) -> ClinicalActionConfirmationGateReceipt:
    """Create the only participant-facing artifact from a completed confirmation."""

    plan = private_run.plan
    return ClinicalActionConfirmationGateReceipt(
        confirmation_run_id=plan.confirmation_run_id,
        suite_manifest_sha256=plan.suite_manifest_sha256,
        system_spec_sha256=plan.system_spec_sha256,
        episode_id=plan.episode_id,
        search_episode_manifest_sha256=plan.search_episode_manifest_sha256,
        confirmation_episode_manifest_sha256=plan.confirmation_episode_manifest_sha256,
        observation_sha256=plan.observation_sha256,
        action_contract_sha256=plan.action_contract_sha256,
        reward_contract_sha256=plan.reward_contract_sha256,
        evaluator_artifact_sha256=plan.evaluator_artifact_sha256,
        engine_artifact_sha256=plan.engine_artifact_sha256,
        search_bank_commitment_sha256=plan.search_bank_commitment_sha256,
        confirmation_bank_commitment_sha256=plan.confirmation_bank_commitment_sha256,
        search_private_run_sha256=plan.search_private_run_sha256,
        search_full_report_sha256=plan.search_full_report_sha256,
        confirmation_plan_sha256=private_run.plan_sha256,
        confirmation_private_run_sha256=sha256_json(private_run),
        redaction_contract_sha256=sha256_json(clinical_action_confirmation_redaction_contract()),
        selected_candidate_count=private_run.selected_candidate_count,
        evaluated_candidate_count=private_run.evaluated_candidate_count,
        confirmed_candidate_count=private_run.confirmed_candidate_count,
        gate_decision=private_run.gate_decision,
    )
