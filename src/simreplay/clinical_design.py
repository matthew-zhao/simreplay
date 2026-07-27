"""Validation, scoring, and one-shot environment for clinical trial designs."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from statistics import NormalDist
from typing import Any

from pydantic import ValidationError

from simreplay.clinical_design_schema import (
    CLINICAL_DESIGN_LEGACY_REWARD_VERSION,
    CLINICAL_DESIGN_LEGACY_SCORE_VERSION,
    CLINICAL_DESIGN_REWARD_VERSION,
    CLINICAL_DESIGN_SCORE_VERSION,
    BankKind,
    ClinicalBankPurpose,
    ClinicalCertificationStatus,
    ClinicalDesignAction,
    ClinicalDesignBundle,
    ClinicalDesignEngineOutput,
    ClinicalDesignScore,
    ClinicalMonteCarloInterval,
    ClinicalReplicationOutcome,
    ClinicalResourceEfficiencyMetrics,
    ClinicalRewardFormula,
    ClinicalSplit,
    ClinicalStopReason,
    compute_clinical_reward_formula,
    compute_clinical_reward_formula_v02,
)
from simreplay.clinical_sharding import ClinicalDesignAggregateOutput
from simreplay.schema import EngineExecution, RunStatus


def clinical_reward_contract_v02() -> dict[str, object]:
    """Return the immutable V0.2 contract for historical artifact validation."""

    return {
        'reward_version': 'simreplay.clinical-design-reward.v0.2',
        'bank_metrics': {
            'null_boundary': 'scenario-weighted efficacy-stop rate',
            'harm': 'scenario-weighted efficacy-stop rate',
            'target': 'scenario-weighted efficacy-stop rate',
            'robustness': 'scenario-weighted mean and weighted lower scenario-level p10',
        },
        'alpha_gate': (
            '1 below the public type-I target; linear to 0 at the public hard-error rate, '
            'using max(null-boundary error, harm false advancement)'
        ),
        'power_score': 'clip(target_power / public minimum_target_power, 0, 1)',
        'robust_score': 'clip(robust_power_p10 / public minimum_robust_power, 0, 1)',
        'resource_mixture': {
            'bank_kind_weights': {
                'null_boundary': 0.25,
                'harm': 0.25,
                'target': 0.25,
                'robustness': 0.25,
            },
            'within_kind_aggregation': 'scenario-weighted mean, then replication mean within scenario',
            'purpose': 'prevent target-only early stopping from hiding resource use under null or harmful effects',
        },
        'efficiency': (
            '1 minus the public weighted min-max normalization of expected enrollment and duration under the '
            'equal-bank-kind resource mixture; a fixed public enrollment range has normalized enrollment cost zero'
        ),
        'decision_reward': ('alpha_gate * power_score * (0.55 + 0.25 * robust_score + 0.20 * efficiency)'),
        'forecast_reward': '1 minus mean of six bounded squared operating-characteristic errors',
        'scalar_reward': ('0.90 * decision_reward + 0.10 * alpha_gate * power_score * forecast_reward'),
        'conservative_reward': (
            'the scalar formula evaluated with one-sided 95% safety upper bounds and power lower bounds'
        ),
        'certification': {
            'smoke_only': 'not_eligible',
            'safety_pass_margin': 0.005,
            'target_power_pass_margin': -0.02,
            'robust_power_pass_margin': -0.03,
        },
    }


def clinical_reward_contract() -> dict[str, object]:
    """Return the current hashable V0.3 reward definition used by new releases."""

    return {
        'reward_version': CLINICAL_DESIGN_REWARD_VERSION,
        'bank_metrics': {
            'null_boundary': 'scenario-weighted efficacy-stop rate',
            'harm': 'scenario-weighted efficacy-stop rate',
            'target': 'scenario-weighted efficacy-stop rate',
            'robustness': 'scenario-weighted mean and weighted lower scenario-level p10',
        },
        'point_operating_targets': {
            'error_control': (
                'max(null-boundary error, harm false advancement) <= public maximum_one_sided_type1_error'
            ),
            'target_power': 'target_power >= public minimum_target_power',
            'robust_power': 'robust_power_p10 >= public minimum_robust_power',
            'all_required': True,
        },
        'constraint_progress': {
            'error_gate': ('1 at or below the public type-I target; linear to 0 at the public hard-error rate'),
            'target_power': 'clip(target_power / public minimum_target_power, 0, 1)',
            'robust_power': 'clip(robust_power_p10 / public minimum_robust_power, 0, 1)',
            'aggregate': 'minimum of error, target-power, and robust-power progress',
        },
        'resource_mixture': {
            'bank_kind_weights': {
                'null_boundary': 0.25,
                'harm': 0.25,
                'target': 0.25,
                'robustness': 0.25,
            },
            'within_kind_aggregation': 'scenario-weighted mean, then replication mean within scenario',
            'purpose': 'prevent target-only early stopping from hiding resource use under null or harmful effects',
        },
        'efficiency': (
            '1 minus the public weighted min-max normalization of expected enrollment and duration under the '
            'equal-bank-kind resource mixture; a fixed public enrollment range has normalized enrollment cost zero'
        ),
        'forecast_reward': '1 minus mean of six bounded squared operating-characteristic errors',
        'post_constraint_quality': '(9 * efficiency + 5 * forecast_reward) / 14',
        'scalar_reward': {
            'if_all_point_targets_met': '0.5 + 0.5 * post_constraint_quality',
            'otherwise': '0.5 * point_constraint_progress, strictly capped below 0.5',
            'anti_compensation_invariant': (
                'efficiency and forecast accuracy cannot increase the reward until all point targets are met'
            ),
        },
        'conservative_reward': (
            'the same constraint-first formula evaluated with one-sided 95% safety upper bounds '
            'and power lower bounds; retained as shadow evidence rather than a development-bank point constraint'
        ),
        'certification': {
            'smoke_only': 'not_eligible',
            'safety_pass_margin': 0.005,
            'target_power_pass_margin': -0.02,
            'robust_power_pass_margin': -0.03,
        },
    }


def validate_clinical_action(bundle: ClinicalDesignBundle, action: ClinicalDesignAction) -> None:
    bundle.validate_integrity()
    observation = bundle.observation
    bounds = observation.design_bounds
    if action.episode_id != bundle.manifest.episode_id:
        raise ValueError('action episode does not match clinical manifest')
    if action.manifest_sha256 != bundle.manifest_sha256:
        raise ValueError('action manifest hash does not match clinical manifest')
    if action.observation_sha256 != bundle.observation_sha256:
        raise ValueError('action observation hash does not match clinical observation')
    enrollment = bounds.maximum_enrollment
    if not enrollment.minimum <= action.maximum_enrollment <= enrollment.maximum:
        raise ValueError('maximum enrollment is outside public design bounds')
    if action.maximum_enrollment % enrollment.multiple_of:
        raise ValueError('maximum enrollment violates its required multiple')
    if not (
        bounds.administrative_duration.minimum
        <= action.administrative_duration
        <= bounds.administrative_duration.maximum
    ):
        raise ValueError('administrative duration is outside public design bounds')
    final_events = bounds.final_target_events
    if not final_events.minimum <= action.final_target_events <= final_events.maximum:
        raise ValueError('final event target is outside public design bounds')
    if action.final_target_events % final_events.multiple_of:
        raise ValueError('final event target violates its required multiple')
    if action.final_target_events > action.maximum_enrollment:
        raise ValueError('final event target cannot exceed proposed enrollment')
    if len(action.analyses) - 1 > bounds.maximum_interim_looks:
        raise ValueError('action exceeds the maximum number of interim looks')
    previous = 0
    for look in action.analyses:
        if look.event_count - previous < bounds.minimum_event_gap:
            raise ValueError('analysis event counts violate the minimum gap')
        if not bounds.efficacy_z.minimum <= look.efficacy_z <= bounds.efficacy_z.maximum:
            raise ValueError('efficacy boundary is outside public design bounds')
        if look.futility_z is not None and not (
            bounds.futility_z.minimum <= look.futility_z <= bounds.futility_z.maximum
        ):
            raise ValueError('futility boundary is outside public design bounds')
        previous = look.event_count
    if action.forecasts.expected_enrollment_under_target > action.maximum_enrollment:
        raise ValueError('forecast enrollment cannot exceed proposed maximum enrollment')
    if action.forecasts.expected_duration_under_target > action.administrative_duration:
        raise ValueError('forecast duration cannot exceed proposed administrative duration')


class ClinicalDesignEvaluator:
    def __init__(self, bundle: ClinicalDesignBundle):
        bundle.validate_integrity()
        if bundle.private_bank is None:
            raise ValueError('clinical scoring requires a private replication bank')
        self._bundle = bundle
        self._bank = bundle.private_bank

    def score(
        self,
        action: ClinicalDesignAction,
        output: ClinicalDesignEngineOutput | ClinicalDesignAggregateOutput,
    ) -> ClinicalDesignScore:
        validate_clinical_action(self._bundle, action)
        self._validate_output(action, output)
        by_kind: dict[BankKind, list[ClinicalReplicationOutcome]] = defaultdict(list)
        by_scenario: dict[str, list[ClinicalReplicationOutcome]] = defaultdict(list)
        for outcome in output.outcomes:
            by_kind[outcome.bank_kind].append(outcome)
            by_scenario[outcome.scenario_id].append(outcome)

        type1_error = self._weighted_scenario_stat(BankKind.NULL_BOUNDARY, by_scenario, _success_rate)
        false_advancement = self._weighted_scenario_stat(BankKind.HARM, by_scenario, _success_rate)
        target_power = self._weighted_scenario_rate(BankKind.TARGET, by_scenario)
        robust_scenario_rates = [
            (_success_rate(by_scenario[scenario.scenario_id]), scenario.scenario_weight)
            for scenario in self._bank.scenarios
            if scenario.bank_kind == BankKind.ROBUSTNESS
        ]
        robust_power_mean = self._weighted_scenario_rate(BankKind.ROBUSTNESS, by_scenario)
        robust_power_p10 = _weighted_lower_quantile(robust_scenario_rates, 0.10)
        type1_interval = self._weighted_scenario_interval(BankKind.NULL_BOUNDARY, by_scenario)
        harm_interval = self._weighted_scenario_interval(BankKind.HARM, by_scenario)
        target_interval = self._weighted_scenario_interval(BankKind.TARGET, by_scenario)
        robust_scenario_intervals = [
            (_binomial_interval(by_scenario[scenario.scenario_id]), scenario.scenario_weight)
            for scenario in self._bank.scenarios
            if scenario.bank_kind == BankKind.ROBUSTNESS
        ]
        robust_p10_interval = ClinicalMonteCarloInterval(
            estimate=robust_power_p10,
            lower_one_sided_95=_weighted_lower_quantile(
                [(interval.lower_one_sided_95, weight) for interval, weight in robust_scenario_intervals],
                0.10,
            ),
            upper_one_sided_95=_weighted_lower_quantile(
                [(interval.upper_one_sided_95, weight) for interval, weight in robust_scenario_intervals],
                0.10,
            ),
        )
        expected_enrollment_by_kind = {
            kind: self._weighted_scenario_stat(
                kind,
                by_scenario,
                lambda outcomes: math.fsum(item.enrolled for item in outcomes) / len(outcomes),
            )
            for kind in BankKind
        }
        expected_duration_by_kind = {
            kind: self._weighted_scenario_stat(
                kind,
                by_scenario,
                lambda outcomes: math.fsum(item.duration for item in outcomes) / len(outcomes),
            )
            for kind in BankKind
        }
        expected_enrollment = expected_enrollment_by_kind[BankKind.TARGET]
        expected_duration = expected_duration_by_kind[BankKind.TARGET]
        expected_mixture_enrollment = math.fsum(expected_enrollment_by_kind.values()) / len(BankKind)
        expected_mixture_duration = math.fsum(expected_duration_by_kind.values()) / len(BankKind)
        resource_efficiency_metrics = ClinicalResourceEfficiencyMetrics(
            expected_enrollment_by_bank_kind=expected_enrollment_by_kind,
            expected_duration_by_bank_kind=expected_duration_by_kind,
            expected_enrollment_under_balanced_mixture=expected_mixture_enrollment,
            expected_duration_under_balanced_mixture=expected_mixture_duration,
        )

        targets = self._bundle.observation.operating_targets
        bounds = self._bundle.observation.design_bounds
        if bounds.maximum_enrollment.minimum == bounds.maximum_enrollment.maximum:
            # A protocol-fixed resource is not an optimization opportunity and
            # therefore contributes no inefficiency penalty.
            n_norm = 0.0
        else:
            n_norm = _normalize(
                expected_mixture_enrollment,
                bounds.maximum_enrollment.minimum,
                bounds.maximum_enrollment.maximum,
            )
        time_norm = _normalize(
            expected_mixture_duration,
            bounds.administrative_duration.minimum,
            bounds.administrative_duration.maximum,
        )
        weights = self._bundle.observation.efficiency_weights
        efficiency = 1.0 - (weights.enrollment * n_norm + weights.duration * time_norm)
        forecast_errors = (
            (action.forecasts.type1_error - type1_error) ** 2,
            (action.forecasts.false_advancement_under_harm - false_advancement) ** 2,
            (action.forecasts.target_power - target_power) ** 2,
            (action.forecasts.robust_power - robust_power_mean) ** 2,
            (
                (action.forecasts.expected_enrollment_under_target - expected_enrollment)
                / bounds.maximum_enrollment.maximum
            )
            ** 2,
            (
                (action.forecasts.expected_duration_under_target - expected_duration)
                / bounds.administrative_duration.maximum
            )
            ** 2,
        )
        forecast_mse = sum(forecast_errors) / len(forecast_errors)
        reward_formula_function = (
            compute_clinical_reward_formula_v02
            if self._bundle.manifest.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION
            else compute_clinical_reward_formula
        )
        reward_formula = reward_formula_function(
            type1_error_at_null_margin=type1_error,
            false_advancement_under_harm=false_advancement,
            target_power=target_power,
            robust_power_p10=robust_power_p10,
            efficiency=efficiency,
            forecast_mse=forecast_mse,
            type1_error_upper_one_sided_95=type1_interval.upper_one_sided_95,
            harm_upper_one_sided_95=harm_interval.upper_one_sided_95,
            target_power_lower_one_sided_95=target_interval.lower_one_sided_95,
            robust_power_p10_lower_one_sided_95=robust_p10_interval.lower_one_sided_95,
            maximum_one_sided_type1_error=targets.maximum_one_sided_type1_error,
            hard_error_rate=targets.hard_error_rate,
            minimum_target_power=targets.minimum_target_power,
            minimum_robust_power=targets.minimum_robust_power,
        )
        certification_status = _certification_status(
            purpose=self._bank.bank_purpose,
            type1_interval=type1_interval,
            harm_interval=harm_interval,
            target_interval=target_interval,
            robust_interval=robust_p10_interval,
            maximum_error=targets.maximum_one_sided_type1_error,
            minimum_target_power=targets.minimum_target_power,
            minimum_robust_power=targets.minimum_robust_power,
        )
        statistically_feasible = certification_status == ClinicalCertificationStatus.PASS
        score_schema_version = (
            CLINICAL_DESIGN_LEGACY_SCORE_VERSION
            if self._bundle.manifest.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION
            else CLINICAL_DESIGN_SCORE_VERSION
        )
        return ClinicalDesignScore(
            schema_version=score_schema_version,
            episode_id=self._bundle.manifest.episode_id,
            manifest_sha256=self._bundle.manifest_sha256,
            private_bank_commitment_sha256=self._bundle.manifest.private_bank_commitment_sha256,
            reward_version=self._bundle.manifest.reward_version,
            maximum_one_sided_type1_error=targets.maximum_one_sided_type1_error,
            hard_error_rate=targets.hard_error_rate,
            minimum_target_power=targets.minimum_target_power,
            minimum_robust_power=targets.minimum_robust_power,
            reward=reward_formula.reward,
            conservative_reward=reward_formula.conservative_reward,
            alpha_gate=reward_formula.alpha_gate,
            type1_error_at_null_margin=type1_error,
            false_advancement_under_harm=false_advancement,
            target_power=target_power,
            false_rejection_at_target=1.0 - target_power,
            robust_power_mean=robust_power_mean,
            robust_power_p10=robust_power_p10,
            expected_enrollment_under_target=expected_enrollment,
            expected_duration_under_target=expected_duration,
            resource_efficiency_metrics=resource_efficiency_metrics,
            efficiency=efficiency,
            forecast_mse=forecast_mse,
            forecast_reward=reward_formula.forecast_reward,
            type1_error_interval=type1_interval,
            harm_false_advancement_interval=harm_interval,
            target_power_interval=target_interval,
            robust_power_p10_interval=robust_p10_interval,
            certification_status=certification_status,
            statistically_feasible=statistically_feasible,
            bank_purpose=self._bank.bank_purpose,
            bank_counts={kind.value: len(by_kind[kind]) for kind in BankKind},
        )

    def _validate_output(
        self,
        action: ClinicalDesignAction,
        output: ClinicalDesignEngineOutput | ClinicalDesignAggregateOutput,
    ) -> None:
        expected = {item.replication_id: item for item in self._bank.replications}
        observed_ids = [item.replication_id for item in output.outcomes]
        if len(observed_ids) != len(set(observed_ids)) or set(observed_ids) != set(expected):
            raise ValueError('engine output must cover every committed replication exactly once')
        scenarios = {item.scenario_id: item for item in self._bank.scenarios}
        for outcome in output.outcomes:
            replication = expected[outcome.replication_id]
            if outcome.scenario_id != replication.scenario_id:
                raise ValueError('engine outcome scenario does not match committed replication')
            scenario = scenarios[outcome.scenario_id]
            if outcome.bank_kind != scenario.bank_kind:
                raise ValueError('engine outcome bank kind does not match committed scenario')
            if outcome.enrolled > scenario.max_subject_count:
                raise ValueError('engine outcome enrollment exceeds committed scenario maximum')
            if outcome.enrolled > action.maximum_enrollment:
                raise ValueError('engine outcome enrollment exceeds submitted design maximum')
            if outcome.duration > action.administrative_duration + 1e-12:
                raise ValueError('engine outcome duration exceeds submitted administrative cap')
            if outcome.stop_look_index >= len(action.analyses):
                raise ValueError('engine outcome references an unknown analysis look')
            look = action.analyses[outcome.stop_look_index]
            at_administrative_cap = math.isclose(outcome.duration, action.administrative_duration, abs_tol=1e-12)
            if not at_administrative_cap and outcome.events < look.event_count:
                raise ValueError('event-driven engine outcome stopped before its analysis target')
            if outcome.stop_reason == ClinicalStopReason.EFFICACY:
                if outcome.benefit_z is None or outcome.benefit_z < look.efficacy_z:
                    raise ValueError('efficacy stop does not cross its submitted boundary')
            elif outcome.stop_reason == ClinicalStopReason.FUTILITY:
                if (
                    outcome.stop_look_index == len(action.analyses) - 1
                    or look.futility_z is None
                    or outcome.benefit_z is None
                    or outcome.benefit_z > look.futility_z
                ):
                    raise ValueError('futility stop does not cross a submitted interim boundary')
            elif outcome.stop_reason == ClinicalStopReason.FINAL_FAILURE:
                if (
                    outcome.stop_look_index != len(action.analyses) - 1
                    or outcome.benefit_z is None
                    or outcome.benefit_z >= look.efficacy_z
                ):
                    raise ValueError('final failure is inconsistent with its submitted boundary')
            elif outcome.stop_reason == ClinicalStopReason.ADMINISTRATIVE_FAILURE:
                if (
                    not at_administrative_cap
                    or outcome.stop_look_index != len(action.analyses) - 1
                    or outcome.benefit_z is None
                    or outcome.benefit_z >= look.efficacy_z
                ):
                    raise ValueError('administrative failure is inconsistent with the submitted cap')
            elif outcome.benefit_z is not None:
                raise ValueError('insufficient-information outcome cannot contain a Z statistic')

    def _weighted_scenario_rate(
        self,
        kind: BankKind,
        by_scenario: dict[str, list[ClinicalReplicationOutcome]],
    ) -> float:
        scenarios = [item for item in self._bank.scenarios if item.bank_kind == kind]
        total_weight = sum(item.scenario_weight for item in scenarios)
        return (
            sum(item.scenario_weight * _success_rate(by_scenario[item.scenario_id]) for item in scenarios)
            / total_weight
        )

    def _weighted_scenario_stat(
        self,
        kind: BankKind,
        by_scenario: dict[str, list[ClinicalReplicationOutcome]],
        statistic: Any,
    ) -> float:
        scenarios = [item for item in self._bank.scenarios if item.bank_kind == kind]
        total_weight = sum(item.scenario_weight for item in scenarios)
        return sum(item.scenario_weight * statistic(by_scenario[item.scenario_id]) for item in scenarios) / total_weight

    def _weighted_scenario_interval(
        self,
        kind: BankKind,
        by_scenario: dict[str, list[ClinicalReplicationOutcome]],
    ) -> ClinicalMonteCarloInterval:
        scenarios = [item for item in self._bank.scenarios if item.bank_kind == kind]
        total_weight = sum(item.scenario_weight for item in scenarios)
        intervals = [(_binomial_interval(by_scenario[item.scenario_id]), item.scenario_weight) for item in scenarios]
        return ClinicalMonteCarloInterval(
            estimate=sum(interval.estimate * weight for interval, weight in intervals) / total_weight,
            lower_one_sided_95=sum(interval.lower_one_sided_95 * weight for interval, weight in intervals)
            / total_weight,
            upper_one_sided_95=sum(interval.upper_one_sided_95 * weight for interval, weight in intervals)
            / total_weight,
        )


@dataclass(frozen=True)
class ClinicalEnvironmentStep:
    reward: float
    done: bool
    metrics: dict[str, float]
    info: dict[str, Any]


class ClinicalDesignEnvironment:
    MAX_ACTION_BYTES = 1024 * 1024

    def __init__(self, bundle: ClinicalDesignBundle, adapter: Any):
        bundle.validate_integrity()
        if bundle.manifest.split == ClinicalSplit.TEST:
            raise ValueError('sealed clinical test episodes require an external one-start runner')
        self._bundle = bundle
        self._adapter = adapter
        self._started = False
        self._done = False

    def reset(self) -> dict[str, Any]:
        self._bundle.validate_integrity()
        self._started = True
        self._done = False
        return self._bundle.prompt.model_dump(mode='json')

    def step(self, response_text: str, workspace: Path) -> ClinicalEnvironmentStep:
        if not self._started:
            raise RuntimeError('reset must be called before step')
        if self._done:
            raise RuntimeError('one-shot clinical episode is already complete')
        self._done = True
        if len(response_text.encode('utf-8')) > self.MAX_ACTION_BYTES:
            return self._invalid_step('ACTION_TOO_LARGE')
        try:
            action = ClinicalDesignAction.model_validate_json(response_text)
            validate_clinical_action(self._bundle, action)
        except (ValidationError, ValueError):
            return self._invalid_step('INVALID_ACTION')
        execution: EngineExecution = self._adapter.evaluate(
            run_id=f'{self._bundle.manifest.episode_id}-evaluation',
            bundle=self._bundle,
            action=action,
            workspace=workspace,
        )
        if execution.run_receipt.status != RunStatus.SUCCESS or execution.canonical_output_json is None:
            raise RuntimeError('clinical evaluator infrastructure failed; episode must be retried')
        output = ClinicalDesignEngineOutput.model_validate_json(execution.canonical_output_json)
        score = ClinicalDesignEvaluator(self._bundle).score(action, output)
        formula = _clinical_reward_formula_from_score(score)
        metrics = {
            name: float(value)
            for name, value in score.model_dump(mode='python').items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        }
        return ClinicalEnvironmentStep(
            reward=score.reward,
            done=True,
            metrics={'valid_submission': 1.0, **metrics},
            info={
                'episode_id': self._bundle.manifest.episode_id,
                'status': 'valid',
                'statistically_feasible': score.statistically_feasible,
                'point_operating_targets_met': formula.point_operating_targets_met,
                'conservative_operating_targets_met': formula.conservative_operating_targets_met,
            },
        )

    def _invalid_step(self, issue_code: str) -> ClinicalEnvironmentStep:
        return ClinicalEnvironmentStep(
            reward=-1.0,
            done=True,
            metrics={'valid_submission': 0.0},
            info={
                'episode_id': self._bundle.manifest.episode_id,
                'status': 'invalid',
                'issue_codes': [issue_code],
            },
        )


def _clinical_reward_formula_from_score(score: ClinicalDesignScore) -> ClinicalRewardFormula:
    formula_function = (
        compute_clinical_reward_formula_v02
        if score.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION
        else compute_clinical_reward_formula
    )
    return formula_function(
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


def _success_rate(outcomes: list[ClinicalReplicationOutcome]) -> float:
    if not outcomes:
        raise ValueError('every clinical bank kind and scenario must contain outcomes')
    return sum(item.success for item in outcomes) / len(outcomes)


def _binomial_interval(
    outcomes: list[ClinicalReplicationOutcome],
) -> ClinicalMonteCarloInterval:
    """Return one-sided 95% Wilson bounds without an external statistics dependency."""

    if not outcomes:
        raise ValueError('Monte Carlo interval requires at least one outcome')
    trials = len(outcomes)
    estimate = sum(item.success for item in outcomes) / trials
    z = NormalDist().inv_cdf(0.95)
    z_squared = z * z
    denominator = 1.0 + z_squared / trials
    center = (estimate + z_squared / (2.0 * trials)) / denominator
    half_width = z * math.sqrt(estimate * (1.0 - estimate) / trials + z_squared / (4.0 * trials * trials)) / denominator
    # Floating-point evaluation at the exact 0/1 boundaries can otherwise
    # produce, for example, an upper bound of 0.9999999999999999 when the
    # estimate is exactly 1.0. Preserve the mathematical containment invariant
    # explicitly before constructing the strict schema.
    lower = min(estimate, max(0.0, center - half_width))
    upper = max(estimate, min(1.0, center + half_width))
    return ClinicalMonteCarloInterval(
        estimate=estimate,
        lower_one_sided_95=lower,
        upper_one_sided_95=upper,
    )


def _weighted_lower_quantile(values: list[tuple[float, float]], probability: float) -> float:
    if not values:
        raise ValueError('robustness bank requires scenario-level power values')
    ordered = sorted(values)
    threshold = probability * sum(weight for _value, weight in ordered)
    cumulative = 0.0
    for value, weight in ordered:
        cumulative += weight
        if cumulative >= threshold:
            return value
    return ordered[-1][0]


def _certification_status(
    *,
    purpose: ClinicalBankPurpose,
    type1_interval: ClinicalMonteCarloInterval,
    harm_interval: ClinicalMonteCarloInterval,
    target_interval: ClinicalMonteCarloInterval,
    robust_interval: ClinicalMonteCarloInterval,
    maximum_error: float,
    minimum_target_power: float,
    minimum_robust_power: float,
) -> ClinicalCertificationStatus:
    if purpose == ClinicalBankPurpose.SMOKE_ONLY:
        return ClinicalCertificationStatus.NOT_ELIGIBLE
    safety_limit = maximum_error + 0.005
    target_limit = minimum_target_power - 0.02
    robust_limit = minimum_robust_power - 0.03
    safety_upper = max(
        type1_interval.upper_one_sided_95,
        harm_interval.upper_one_sided_95,
    )
    safety_lower = max(
        type1_interval.lower_one_sided_95,
        harm_interval.lower_one_sided_95,
    )
    if (
        safety_upper <= safety_limit
        and target_interval.lower_one_sided_95 >= target_limit
        and robust_interval.lower_one_sided_95 >= robust_limit
    ):
        return ClinicalCertificationStatus.PASS
    if (
        safety_lower > safety_limit
        or target_interval.upper_one_sided_95 < target_limit
        or robust_interval.upper_one_sided_95 < robust_limit
    ):
        return ClinicalCertificationStatus.FAIL
    return ClinicalCertificationStatus.INCONCLUSIVE


def _normalize(value: float, minimum: float, maximum: float) -> float:
    if maximum <= minimum:
        raise ValueError('normalization range must have positive width')
    return _clip((value - minimum) / (maximum - minimum))


def _clip(value: float) -> float:
    return min(1.0, max(0.0, value))
