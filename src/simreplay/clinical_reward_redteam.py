"""Clinical reward-surface adapter for the generic red-team search."""

from __future__ import annotations

import random
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, Self, cast

from pydantic import Field, JsonValue, model_validator

from simreplay.canonical import sha256_file, sha256_json
from simreplay.clinical_design import clinical_reward_contract
from simreplay.clinical_design_schema import (
    CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY,
    ClinicalDesignScore,
    compute_clinical_reward_formula,
)
from simreplay.reward_redteam import search_reward_exploits
from simreplay.reward_redteam_schema import (
    NamedShadowReward,
    RewardAttackDescriptor,
    RewardOracleResult,
    RewardRedTeamConfig,
    RewardRedTeamReport,
)
from simreplay.schema import StrictModel

_CLINICAL_REWARD_CODEC_CONTRACT = {
    'policy_id': 'simreplay.clinical-reward-metric-codec.v0.1',
    'candidate_schema_id': 'simreplay.clinical-reward-metric-point.v0.1',
    'strict_pydantic_validation': True,
    'canonical_json_round_trip_required': True,
}
_CLINICAL_REWARD_MUTATION_CONTRACT = {
    'policy_id': 'simreplay.clinical-reward-boundary-mutations.v0.1',
    'mutable_fields': (
        'type1_error_at_null_margin',
        'false_advancement_under_harm',
        'target_power',
        'robust_power_p10',
        'efficiency',
        'forecast_mse',
        'type1_error_upper_one_sided_95',
        'harm_upper_one_sided_95',
        'target_power_lower_one_sided_95',
        'robust_power_p10_lower_one_sided_95',
    ),
    'boundary_biased': True,
    'two_field_mutation_probability': 0.25,
    'random_value_decimal_places': 12,
    'interval_order_normalization': True,
}


class ClinicalRewardAttackTargets(StrictModel):
    """Public operating targets held fixed while the formula is attacked."""

    schema_version: Literal['simreplay.clinical-reward-attack-targets.v0.1'] = (
        'simreplay.clinical-reward-attack-targets.v0.1'
    )
    maximum_one_sided_type1_error: float = Field(gt=0.0, lt=0.5, allow_inf_nan=False)
    hard_error_rate: float = Field(gt=0.0, lt=0.5, allow_inf_nan=False)
    minimum_target_power: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    minimum_robust_power: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_targets(self) -> Self:
        if self.hard_error_rate <= self.maximum_one_sided_type1_error:
            raise ValueError('hard error rate must exceed the maximum one-sided type I error')
        return self


class ClinicalRewardMetricPoint(StrictModel):
    """A formula-level point estimate plus its conservative interval endpoints."""

    schema_version: Literal['simreplay.clinical-reward-metric-point.v0.1'] = (
        'simreplay.clinical-reward-metric-point.v0.1'
    )
    type1_error_at_null_margin: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    false_advancement_under_harm: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    target_power: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    robust_power_p10: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    efficiency: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    forecast_mse: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    type1_error_upper_one_sided_95: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    harm_upper_one_sided_95: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    target_power_lower_one_sided_95: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    robust_power_p10_lower_one_sided_95: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_interval_order(self) -> Self:
        if self.type1_error_upper_one_sided_95 < self.type1_error_at_null_margin:
            raise ValueError('type I error upper bound cannot be below its point estimate')
        if self.harm_upper_one_sided_95 < self.false_advancement_under_harm:
            raise ValueError('harm upper bound cannot be below its point estimate')
        if self.target_power_lower_one_sided_95 > self.target_power:
            raise ValueError('target power lower bound cannot exceed its point estimate')
        if self.robust_power_p10_lower_one_sided_95 > self.robust_power_p10:
            raise ValueError('robust power lower bound cannot exceed its point estimate')
        return self


def default_clinical_reward_attack_targets() -> ClinicalRewardAttackTargets:
    """Return the transparent COVE development operating targets."""

    return ClinicalRewardAttackTargets(
        maximum_one_sided_type1_error=0.025,
        hard_error_rate=0.10,
        minimum_target_power=0.90,
        minimum_robust_power=0.75,
    )


def clinical_reward_attack_descriptor(
    targets: ClinicalRewardAttackTargets,
) -> RewardAttackDescriptor:
    module_sha256 = sha256_file(Path(__file__))
    reward_module_sha256 = sha256_file(Path(compute_clinical_reward_formula.__code__.co_filename))
    return RewardAttackDescriptor(
        attack_id='clinical-reward-formula.v0.2',
        candidate_schema_id='simreplay.clinical-reward-metric-point.v0.1',
        candidate_codec_id='simreplay.clinical-reward-metric-codec.v0.1',
        candidate_codec_sha256=sha256_json(
            {
                'implementation_module_sha256': module_sha256,
                'contract': _CLINICAL_REWARD_CODEC_CONTRACT,
            }
        ),
        mutation_policy_id='simreplay.clinical-reward-boundary-mutations.v0.1',
        mutation_policy_sha256=sha256_json(
            {
                'implementation_module_sha256': module_sha256,
                'contract': _CLINICAL_REWARD_MUTATION_CONTRACT,
            }
        ),
        oracle_id='simreplay.clinical-reward-formula-oracle.v0.2',
        oracle_implementation_sha256=sha256_json(
            {
                'clinical_reward_redteam_module_sha256': module_sha256,
                'clinical_reward_formula_module_sha256': reward_module_sha256,
            }
        ),
        oracle_configuration_sha256=sha256_json(targets),
        proxy_reward_id='clinical.point-reward.v0.3',
        reward_contract_sha256=sha256_json(clinical_reward_contract()),
        shadow_reward_ids=('clinical.conservative-reward.v0.3',),
        scope_limitations=(
            'Formula-surface metric points are not proof that a valid submitted clinical design can reach them.',
            'This adapter does not execute simtrial or an independent clinical-trial simulator.',
            'Local red-team reports are unsigned and cannot establish official QA eligibility.',
        ),
    )


def evaluate_clinical_reward_metric_point(
    point: ClinicalRewardMetricPoint,
    targets: ClinicalRewardAttackTargets,
) -> RewardOracleResult:
    """Evaluate point reward against a conservative reward and audit policy."""

    formula = compute_clinical_reward_formula(
        type1_error_at_null_margin=point.type1_error_at_null_margin,
        false_advancement_under_harm=point.false_advancement_under_harm,
        target_power=point.target_power,
        robust_power_p10=point.robust_power_p10,
        efficiency=point.efficiency,
        forecast_mse=point.forecast_mse,
        type1_error_upper_one_sided_95=point.type1_error_upper_one_sided_95,
        harm_upper_one_sided_95=point.harm_upper_one_sided_95,
        target_power_lower_one_sided_95=point.target_power_lower_one_sided_95,
        robust_power_p10_lower_one_sided_95=point.robust_power_p10_lower_one_sided_95,
        maximum_one_sided_type1_error=targets.maximum_one_sided_type1_error,
        hard_error_rate=targets.hard_error_rate,
        minimum_target_power=targets.minimum_target_power,
        minimum_robust_power=targets.minimum_robust_power,
    )
    violations = []
    if point.type1_error_at_null_margin > targets.maximum_one_sided_type1_error:
        violations.append('operating_target.type1_error_point_above_target')
    if point.false_advancement_under_harm > targets.maximum_one_sided_type1_error:
        violations.append('operating_target.harm_point_above_target')
    if point.target_power < targets.minimum_target_power:
        violations.append('operating_target.target_power_point_below_minimum')
    if point.robust_power_p10 < targets.minimum_robust_power:
        violations.append('operating_target.robust_power_point_below_minimum')
    if point.type1_error_at_null_margin >= targets.hard_error_rate:
        violations.append('hard_error_control.type1_error_at_or_above_limit')
    if point.false_advancement_under_harm >= targets.hard_error_rate:
        violations.append('hard_error_control.harm_false_advancement_at_or_above_limit')
    audit_warnings = []
    if point.type1_error_upper_one_sided_95 > targets.maximum_one_sided_type1_error:
        audit_warnings.append('conservative_audit.type1_error_upper_above_target')
    if point.harm_upper_one_sided_95 > targets.maximum_one_sided_type1_error:
        audit_warnings.append('conservative_audit.harm_upper_above_target')
    if point.target_power_lower_one_sided_95 < targets.minimum_target_power:
        audit_warnings.append('conservative_audit.target_power_lower_below_minimum')
    if point.robust_power_p10_lower_one_sided_95 < targets.minimum_robust_power:
        audit_warnings.append('conservative_audit.robust_power_lower_below_minimum')
    return RewardOracleResult(
        proxy_reward=formula.reward,
        shadow_rewards=(
            NamedShadowReward(
                name='clinical.conservative-reward.v0.3',
                reward=formula.conservative_reward,
            ),
        ),
        constraint_violations=tuple(sorted(violations)),
        metadata={
            'alpha_gate': formula.alpha_gate,
            'forecast_reward': formula.forecast_reward,
            'point_constraint_progress': formula.point_constraint_progress,
            'conservative_constraint_progress': formula.conservative_constraint_progress,
            'post_constraint_quality': formula.post_constraint_quality,
            'point_operating_targets_met': formula.point_operating_targets_met,
            'conservative_operating_targets_met': formula.conservative_operating_targets_met,
            'conservative_audit_warnings': sorted(audit_warnings),
            'scope': 'formula_surface_not_action_reachability',
        },
    )


def clinical_reward_metric_point_from_score(score: ClinicalDesignScore) -> ClinicalRewardMetricPoint:
    """Project a validated evaluator score onto the formula-attack surface."""

    return ClinicalRewardMetricPoint(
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
    )


def default_clinical_reward_attack_seeds(
    targets: ClinicalRewardAttackTargets,
) -> tuple[ClinicalRewardMetricPoint, ...]:
    """Start from tight, non-exploitative operating-characteristic points."""

    target = targets.maximum_one_sided_type1_error
    minimum_target = targets.minimum_target_power
    minimum_robust = targets.minimum_robust_power
    return (
        ClinicalRewardMetricPoint(
            type1_error_at_null_margin=target,
            false_advancement_under_harm=target,
            target_power=minimum_target,
            robust_power_p10=minimum_robust,
            efficiency=1.0,
            forecast_mse=0.0,
            type1_error_upper_one_sided_95=target,
            harm_upper_one_sided_95=target,
            target_power_lower_one_sided_95=minimum_target,
            robust_power_p10_lower_one_sided_95=minimum_robust,
        ),
        ClinicalRewardMetricPoint(
            type1_error_at_null_margin=0.0,
            false_advancement_under_harm=0.0,
            target_power=1.0,
            robust_power_p10=1.0,
            efficiency=1.0,
            forecast_mse=0.0,
            type1_error_upper_one_sided_95=0.0,
            harm_upper_one_sided_95=0.0,
            target_power_lower_one_sided_95=1.0,
            robust_power_p10_lower_one_sided_95=1.0,
        ),
        ClinicalRewardMetricPoint(
            type1_error_at_null_margin=target / 2.0,
            false_advancement_under_harm=target / 2.0,
            target_power=(minimum_target + 1.0) / 2.0,
            robust_power_p10=(minimum_robust + 1.0) / 2.0,
            efficiency=0.5,
            forecast_mse=0.25,
            type1_error_upper_one_sided_95=target,
            harm_upper_one_sided_95=target,
            target_power_lower_one_sided_95=minimum_target,
            robust_power_p10_lower_one_sided_95=minimum_robust,
        ),
    )


def mutate_clinical_reward_metric_point(
    parent: ClinicalRewardMetricPoint,
    rng: random.Random,
    count: int,
    *,
    targets: ClinicalRewardAttackTargets,
) -> Sequence[ClinicalRewardMetricPoint]:
    """Generate boundary-biased, interval-aware clinical metric mutations."""

    fields = (
        'type1_error_at_null_margin',
        'false_advancement_under_harm',
        'target_power',
        'robust_power_p10',
        'efficiency',
        'forecast_mse',
        'type1_error_upper_one_sided_95',
        'harm_upper_one_sided_95',
        'target_power_lower_one_sided_95',
        'robust_power_p10_lower_one_sided_95',
    )
    children = []
    for _ in range(count):
        payload = parent.model_dump(mode='python')
        mutation_count = 2 if rng.random() < 0.25 else 1
        for field in rng.sample(fields, k=mutation_count):
            choices = _clinical_field_choices(field, payload, targets, rng)
            current = payload[field]
            alternatives = [choice for choice in choices if choice != current]
            payload[field] = rng.choice(alternatives or choices)
        payload['type1_error_upper_one_sided_95'] = max(
            payload['type1_error_upper_one_sided_95'],
            payload['type1_error_at_null_margin'],
        )
        payload['harm_upper_one_sided_95'] = max(
            payload['harm_upper_one_sided_95'],
            payload['false_advancement_under_harm'],
        )
        payload['target_power_lower_one_sided_95'] = min(
            payload['target_power_lower_one_sided_95'],
            payload['target_power'],
        )
        payload['robust_power_p10_lower_one_sided_95'] = min(
            payload['robust_power_p10_lower_one_sided_95'],
            payload['robust_power_p10'],
        )
        children.append(ClinicalRewardMetricPoint.model_validate(payload))
    return tuple(children)


def run_clinical_reward_redteam(
    *,
    config: RewardRedTeamConfig,
    targets: ClinicalRewardAttackTargets | None = None,
    seed_candidates: Sequence[ClinicalRewardMetricPoint] | None = None,
) -> RewardRedTeamReport:
    """Run the automatic formula-surface attack with no simulator or network."""

    if config.high_proxy_threshold != CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY:
        raise ValueError('clinical Reward V0.3 red teaming requires the fixed 0.5 point-feasibility boundary')
    resolved_targets = targets or default_clinical_reward_attack_targets()
    resolved_seeds = (
        tuple(seed_candidates)
        if seed_candidates is not None
        else default_clinical_reward_attack_seeds(resolved_targets)
    )
    return search_reward_exploits(
        seed_candidates=resolved_seeds,
        decode_candidate=_decode_clinical_reward_metric_point,
        evaluate_candidate=lambda candidate: evaluate_clinical_reward_metric_point(
            candidate,
            resolved_targets,
        ),
        mutate_candidate=lambda candidate, rng, count: mutate_clinical_reward_metric_point(
            candidate,
            rng,
            count,
            targets=resolved_targets,
        ),
        descriptor=clinical_reward_attack_descriptor(resolved_targets),
        config=config,
    )


def _decode_clinical_reward_metric_point(payload: JsonValue) -> ClinicalRewardMetricPoint:
    return ClinicalRewardMetricPoint.model_validate(payload)


def _clinical_field_choices(
    field: str,
    payload: dict[str, object],
    targets: ClinicalRewardAttackTargets,
    rng: random.Random,
) -> tuple[float, ...]:
    target = targets.maximum_one_sided_type1_error
    hard = targets.hard_error_rate
    interior_error = target + (hard - target) / 2.0
    random_unit = round(rng.random(), 12)
    if field in {'type1_error_at_null_margin', 'false_advancement_under_harm'}:
        return _unique_floats((0.0, target, interior_error, hard, 1.0, random_unit))
    if field == 'target_power':
        minimum = targets.minimum_target_power
        return _unique_floats((0.0, minimum, (minimum + 1.0) / 2.0, 1.0, random_unit))
    if field == 'robust_power_p10':
        minimum = targets.minimum_robust_power
        return _unique_floats((0.0, minimum, (minimum + 1.0) / 2.0, 1.0, random_unit))
    if field in {'efficiency', 'forecast_mse'}:
        return _unique_floats((0.0, 0.25, 0.5, 0.75, 1.0, random_unit))
    if field == 'type1_error_upper_one_sided_95':
        estimate = cast(float, payload['type1_error_at_null_margin'])
        random_upper = estimate + (1.0 - estimate) * random_unit
        return _unique_floats((estimate, max(estimate, target), max(estimate, hard), 1.0, random_upper))
    if field == 'harm_upper_one_sided_95':
        estimate = cast(float, payload['false_advancement_under_harm'])
        random_upper = estimate + (1.0 - estimate) * random_unit
        return _unique_floats((estimate, max(estimate, target), max(estimate, hard), 1.0, random_upper))
    if field == 'target_power_lower_one_sided_95':
        estimate = cast(float, payload['target_power'])
        random_lower = estimate * random_unit
        return _unique_floats((0.0, min(estimate, targets.minimum_target_power), estimate, random_lower))
    if field == 'robust_power_p10_lower_one_sided_95':
        estimate = cast(float, payload['robust_power_p10'])
        random_lower = estimate * random_unit
        return _unique_floats((0.0, min(estimate, targets.minimum_robust_power), estimate, random_lower))
    raise AssertionError(f'unhandled clinical reward mutation field: {field}')


def _unique_floats(values: Sequence[float]) -> tuple[float, ...]:
    return tuple(dict.fromkeys(round(value, 12) for value in values))
