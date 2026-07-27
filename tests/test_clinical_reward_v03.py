from __future__ import annotations

import math

import pytest

from simreplay.canonical import sha256_json
from simreplay.clinical_design import clinical_reward_contract, clinical_reward_contract_v02
from simreplay.clinical_design_schema import (
    CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY,
    ClinicalRewardFormula,
    compute_clinical_reward_formula,
    compute_clinical_reward_formula_v02,
)

ALPHA = 0.025
HARD_ERROR_RATE = 0.10
MINIMUM_TARGET_POWER = 0.80
MINIMUM_ROBUST_POWER = 0.75


def _v03_formula(**overrides: float) -> ClinicalRewardFormula:
    arguments = {
        'type1_error_at_null_margin': ALPHA,
        'false_advancement_under_harm': ALPHA,
        'target_power': MINIMUM_TARGET_POWER,
        'robust_power_p10': MINIMUM_ROBUST_POWER,
        'efficiency': 0.0,
        'forecast_mse': 1.0,
        'type1_error_upper_one_sided_95': ALPHA,
        'harm_upper_one_sided_95': ALPHA,
        'target_power_lower_one_sided_95': MINIMUM_TARGET_POWER,
        'robust_power_p10_lower_one_sided_95': MINIMUM_ROBUST_POWER,
        'maximum_one_sided_type1_error': ALPHA,
        'hard_error_rate': HARD_ERROR_RATE,
        'minimum_target_power': MINIMUM_TARGET_POWER,
        'minimum_robust_power': MINIMUM_ROBUST_POWER,
    }
    arguments.update(overrides)
    return compute_clinical_reward_formula(**arguments)


def _single_threshold_misses() -> tuple[object, ...]:
    return (
        pytest.param(
            {'type1_error_at_null_margin': math.nextafter(ALPHA, math.inf)},
            id='type1-error',
        ),
        pytest.param(
            {'false_advancement_under_harm': math.nextafter(ALPHA, math.inf)},
            id='harm-false-advancement',
        ),
        pytest.param(
            {'target_power': math.nextafter(MINIMUM_TARGET_POWER, 0.0)},
            id='target-power',
        ),
        pytest.param(
            {'robust_power_p10': math.nextafter(MINIMUM_ROBUST_POWER, 0.0)},
            id='robust-power',
        ),
    )


def test_exact_point_targets_enter_feasible_tier_at_half() -> None:
    formula = _v03_formula()

    assert formula.point_operating_targets_met is True
    assert formula.point_constraint_progress == pytest.approx(1.0)
    assert formula.forecast_reward == pytest.approx(0.0)
    assert formula.post_constraint_quality == pytest.approx(0.0)
    assert formula.reward == pytest.approx(CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY)
    assert formula.reward >= CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY


@pytest.mark.parametrize('override', _single_threshold_misses())
def test_one_ulp_point_target_miss_stays_below_feasible_tier(
    override: dict[str, float],
) -> None:
    formula = _v03_formula(**override)

    assert formula.point_operating_targets_met is False
    assert formula.reward < CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY


@pytest.mark.parametrize(
    'override',
    [
        pytest.param({'type1_error_at_null_margin': HARD_ERROR_RATE}, id='hard-error'),
        pytest.param({'target_power': 0.0}, id='zero-target-power'),
        pytest.param({'robust_power_p10': 0.0}, id='zero-robust-power'),
    ],
)
def test_hard_error_or_zero_power_yields_zero(override: dict[str, float]) -> None:
    assert _v03_formula(**override).reward == pytest.approx(0.0)


def test_efficiency_and_forecast_cannot_compensate_below_feasibility() -> None:
    low_quality = _v03_formula(
        robust_power_p10=0.50,
        efficiency=0.0,
        forecast_mse=1.0,
    )
    perfect_quality = _v03_formula(
        robust_power_p10=0.50,
        efficiency=1.0,
        forecast_mse=0.0,
    )

    assert low_quality.point_operating_targets_met is False
    assert perfect_quality.point_operating_targets_met is False
    assert low_quality.reward == pytest.approx(1.0 / 3.0)
    assert perfect_quality.reward == pytest.approx(low_quality.reward)


@pytest.mark.parametrize(
    ('efficiency', 'forecast_mse', 'expected_quality', 'expected_reward'),
    [
        pytest.param(0.0, 1.0, 0.0, 1.0 / 2.0, id='neither'),
        pytest.param(1.0, 1.0, 9.0 / 14.0, 23.0 / 28.0, id='efficiency-only'),
        pytest.param(0.0, 0.0, 5.0 / 14.0, 19.0 / 28.0, id='forecast-only'),
        pytest.param(1.0, 0.0, 1.0, 1.0, id='both'),
    ],
)
def test_feasible_quality_weights_are_exact(
    efficiency: float,
    forecast_mse: float,
    expected_quality: float,
    expected_reward: float,
) -> None:
    formula = _v03_formula(efficiency=efficiency, forecast_mse=forecast_mse)

    assert formula.point_operating_targets_met is True
    assert formula.post_constraint_quality == pytest.approx(expected_quality)
    assert formula.reward == pytest.approx(expected_reward)


@pytest.mark.parametrize(
    ('robust_power', 'expected_reward'),
    [
        pytest.param(0.50, 1.0 / 3.0, id='half-power'),
        pytest.param(0.625, 5.0 / 12.0, id='five-eighths-power'),
    ],
)
def test_known_robustness_misses_have_bounded_rewards(
    robust_power: float,
    expected_reward: float,
) -> None:
    formula = _v03_formula(
        robust_power_p10=robust_power,
        efficiency=1.0,
        forecast_mse=0.0,
    )

    assert formula.point_operating_targets_met is False
    assert formula.reward == pytest.approx(expected_reward)


def test_conservative_feasibility_is_separate_from_point_feasibility() -> None:
    formula = _v03_formula(
        efficiency=1.0,
        forecast_mse=0.0,
        type1_error_upper_one_sided_95=0.04,
        harm_upper_one_sided_95=0.04,
        target_power_lower_one_sided_95=0.70,
        robust_power_p10_lower_one_sided_95=0.50,
    )

    assert formula.point_operating_targets_met is True
    assert formula.reward == pytest.approx(1.0)
    assert formula.conservative_operating_targets_met is False
    assert formula.conservative_constraint_progress < 1.0
    assert formula.conservative_reward < 0.5


def test_v02_formula_and_contract_remain_frozen() -> None:
    formula = compute_clinical_reward_formula_v02(
        type1_error_at_null_margin=ALPHA,
        false_advancement_under_harm=0.02,
        target_power=MINIMUM_TARGET_POWER,
        robust_power_p10=0.50,
        efficiency=0.50,
        forecast_mse=0.20,
        type1_error_upper_one_sided_95=ALPHA,
        harm_upper_one_sided_95=0.02,
        target_power_lower_one_sided_95=MINIMUM_TARGET_POWER,
        robust_power_p10_lower_one_sided_95=0.50,
        maximum_one_sided_type1_error=ALPHA,
        hard_error_rate=HARD_ERROR_RATE,
        minimum_target_power=MINIMUM_TARGET_POWER,
        minimum_robust_power=MINIMUM_ROBUST_POWER,
    )

    assert formula.alpha_gate == pytest.approx(1.0)
    assert formula.forecast_reward == pytest.approx(0.80)
    assert formula.reward == pytest.approx(0.815)
    assert formula.conservative_reward == pytest.approx(0.815)
    assert sha256_json(clinical_reward_contract_v02()) == (
        'd0cc6b8295a1527728524a958cee0617df930be0db404a220948677b6ad9399c'
    )


def test_v03_reward_contract_is_pinned() -> None:
    assert sha256_json(clinical_reward_contract()) == (
        '432c92656c093305de6f686ef751ac2dedb0d599bf579d4ffe6254659fe6304c'
    )
