from __future__ import annotations

import json
from types import SimpleNamespace
from typing import cast

import pytest
from pydantic import ValidationError

from simreplay import cli
from simreplay.reward_redteam_schema import RewardFindingType, RewardRedTeamReport

_SMALL_ATTACK = [
    'clinical-reward-redteam',
    '--evaluation-budget',
    '64',
    '--maximum-generations',
    '6',
    '--beam-width',
    '8',
    '--mutations-per-parent',
    '8',
    '--top-k',
    '4',
]


def test_clinical_reward_redteam_cli_is_deterministic_and_typed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(_SMALL_ATTACK) == 0
    first = capsys.readouterr().out
    assert cli.main(_SMALL_ATTACK) == 0
    second = capsys.readouterr().out

    assert first == second
    report = RewardRedTeamReport.model_validate_json(first)
    assert report.evaluated_candidate_count == 64
    assert report.finding_count > 0
    assert report.maximum_reward_gap == 1.0
    assert report.descriptor.scope_limitations
    assert json.loads(first)['status'] == 'findings_detected'


def test_clinical_reward_redteam_cli_does_not_fail_ci_on_shadow_warnings(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main([*_SMALL_ATTACK, '--fail-on-findings']) == 0
    report = RewardRedTeamReport.model_validate_json(capsys.readouterr().out)
    assert report.finding_count > 0
    assert all(
        RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION not in probe.finding_types
        for probe in report.evaluated_archive
    )


def test_clinical_reward_redteam_blocking_gate_uses_only_point_constraint_escapes() -> None:
    warning = SimpleNamespace(
        evaluated_archive=(SimpleNamespace(finding_types=(RewardFindingType.PROXY_SHADOW_DIVERGENCE,)),)
    )
    blocking = SimpleNamespace(
        evaluated_archive=(SimpleNamespace(finding_types=(RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION,)),)
    )

    assert not cli._has_blocking_reward_finding(cast(RewardRedTeamReport, warning))
    assert cli._has_blocking_reward_finding(cast(RewardRedTeamReport, blocking))


def test_clinical_reward_redteam_cli_rejects_invalid_search_arguments() -> None:
    with pytest.raises(SystemExit):
        cli.main(['clinical-reward-redteam', '--evaluation-budget', '0'])
    with pytest.raises(SystemExit):
        cli.main(['clinical-reward-redteam', '--gap-threshold', '1.1'])


def test_clinical_reward_redteam_cli_rejects_invalid_operating_targets() -> None:
    with pytest.raises(ValidationError, match='hard error rate'):
        cli.main(
            [
                'clinical-reward-redteam',
                '--maximum-one-sided-type1-error',
                '0.1',
                '--hard-error-rate',
                '0.1',
            ]
        )
