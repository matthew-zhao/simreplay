import json
from pathlib import Path
from statistics import NormalDist

import pytest
from pydantic import ValidationError

from simreplay.adapters.simtrial_schema import SimtrialAnalysis, SimtrialScenario


def _example() -> dict[str, object]:
    path = Path(__file__).parents[1] / 'examples' / 'simtrial' / 'delayed_effect.json'
    return json.loads(path.read_text(encoding='utf-8'))


def test_example_scenario_is_valid() -> None:
    scenario = SimtrialScenario.model_validate(_example())
    assert scenario.subject_count == 240
    assert scenario.randomization_block.count('control') == 2


def test_scenario_requires_complete_strata_and_balanced_randomization() -> None:
    raw = _example()
    raw['randomization_block'] = ['control', 'experimental', 'experimental']
    with pytest.raises(ValidationError, match='balanced'):
        SimtrialScenario.model_validate(raw)

    raw = _example()
    raw['strata'] = [
        {'stratum': 'Low', 'probability': 0.5},
        {'stratum': 'High', 'probability': 0.5},
    ]
    with pytest.raises(ValidationError, match='failure periods must cover'):
        SimtrialScenario.model_validate(raw)


def test_v0_subject_bound_matches_adapter_resource_envelope() -> None:
    raw = _example()
    raw['subject_count'] = 10_001
    with pytest.raises(ValidationError, match='less than or equal to 10000'):
        SimtrialScenario.model_validate(raw)


def test_estimable_analysis_enforces_sign_and_p_value_algebra() -> None:
    valid = {
        'analysis_status': 'estimable',
        'enrolled': 20,
        'events': 10,
        'control_subjects': 10,
        'experimental_subjects': 10,
        'benefit_z': 2.0,
        'p_one_sided': NormalDist().cdf(-2.0),
        'estimate': -1.0,
        'standard_error': 0.5,
        'information': 4.0,
    }
    assert SimtrialAnalysis.model_validate(valid).analysis_status == 'estimable'
    with pytest.raises(ValidationError, match='p-value'):
        SimtrialAnalysis.model_validate({**valid, 'p_one_sided': 0.5})


def test_insufficient_analysis_reason_must_match_counts() -> None:
    with pytest.raises(ValidationError, match='inconsistent with counts'):
        SimtrialAnalysis(
            analysis_status='insufficient_information',
            enrolled=1,
            events=0,
            control_subjects=1,
            experimental_subjects=0,
            insufficient_reason='no_enrollment',
        )
