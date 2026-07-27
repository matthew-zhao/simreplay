from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import simreplay.cli as cli
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.clinical_design import _binomial_interval
from simreplay.clinical_design_schema import (
    BankKind,
    ClinicalDesignEngineOutput,
    ClinicalReplicationOutcome,
    ClinicalStopReason,
)
from simreplay.pilot_dress_rehearsal import (
    PILOT_DRESS_REHEARSAL_REPORT_FILENAME,
    PilotDressRehearsalReport,
    run_pilot_dress_rehearsal,
)
from simreplay.schema import RunStatus


class _DeterministicEvaluator:
    def __init__(self) -> None:
        self.calls = 0

    def evaluate(self, *, bundle, action, **_kwargs):
        self.calls += 1
        assert bundle.private_bank is not None
        scenarios = {scenario.scenario_id: scenario for scenario in bundle.private_bank.scenarios}
        final_index = len(action.analyses) - 1
        final_look = action.analyses[final_index]
        outcomes = []
        for replication in bundle.private_bank.replications:
            scenario = scenarios[replication.scenario_id]
            succeeds = scenario.bank_kind in {BankKind.TARGET, BankKind.ROBUSTNESS}
            outcomes.append(
                ClinicalReplicationOutcome(
                    replication_id=replication.replication_id,
                    scenario_id=scenario.scenario_id,
                    bank_kind=scenario.bank_kind,
                    success=succeeds,
                    stop_reason=(ClinicalStopReason.EFFICACY if succeeds else ClinicalStopReason.FINAL_FAILURE),
                    stop_look_index=final_index,
                    enrolled=action.maximum_enrollment,
                    events=action.final_target_events,
                    duration=action.administrative_duration,
                    benefit_z=final_look.efficacy_z + 1.0 if succeeds else final_look.efficacy_z - 1.0,
                )
            )
        output = ClinicalDesignEngineOutput(
            package_version='1.0.2',
            runner_version='0.1.1',
            payload_sha256='1' * 64,
            benefit_sign_convention='positive_favors_experimental',
            outcomes=outcomes,
        )
        return SimpleNamespace(
            run_receipt=SimpleNamespace(status=RunStatus.SUCCESS),
            canonical_output_json=output.model_dump_json(),
        )


def test_binomial_interval_contains_exact_boundary_estimate() -> None:
    outcomes = [
        ClinicalReplicationOutcome(
            replication_id=f'rep-{index}',
            scenario_id='target',
            bank_kind=BankKind.TARGET,
            success=True,
            stop_reason=ClinicalStopReason.EFFICACY,
            stop_look_index=0,
            enrolled=100,
            events=50,
            duration=1.0,
            benefit_z=3.0,
        )
        for index in range(64)
    ]

    interval = _binomial_interval(outcomes)

    assert interval.estimate == 1.0
    assert interval.upper_one_sided_95 == 1.0
    assert interval.lower_one_sided_95 <= interval.estimate <= interval.upper_one_sided_95


def test_pilot_dress_rehearsal_runs_exact_five_plus_twenty_for_two_baselines(
    tmp_path: Path,
) -> None:
    evaluator = _DeterministicEvaluator()
    descriptor = development_simtrial_design_descriptor('0' * 64)

    report = run_pilot_dress_rehearsal(
        output_directory=tmp_path / 'pilot',
        evaluator_adapter=evaluator,
        engine_descriptor=descriptor,
        shard_size=10_000,
        maximum_workers=1,
    )

    assert report.status == 'pass'
    assert report.overall_gate_passed is True
    assert len(report.conformance.selected_episode_ids) == 5
    assert len(report.feasibility.selected_episode_ids) == 20
    assert evaluator.calls == 2 * (5 + 20)
    assert all(system.received_count == system.valid_count == 5 for system in report.conformance.systems)
    assert all(system.received_count == system.valid_count == 20 for system in report.feasibility.systems)
    assert len(set(report.feasibility.selected_episode_ids)) == 20
    stored = PilotDressRehearsalReport.model_validate_json(
        (tmp_path / 'pilot' / PILOT_DRESS_REHEARSAL_REPORT_FILENAME).read_text(encoding='utf-8')
    )
    assert stored == report
    assert json.loads(report.model_dump_json())['official_score_eligible'] is False


def test_completed_pilot_dress_rehearsal_is_immutable(tmp_path: Path) -> None:
    evaluator = _DeterministicEvaluator()
    descriptor = development_simtrial_design_descriptor('0' * 64)
    output = tmp_path / 'pilot'
    output.mkdir()
    (output / PILOT_DRESS_REHEARSAL_REPORT_FILENAME).write_text('{}', encoding='utf-8')

    with pytest.raises(ValueError, match='already complete'):
        run_pilot_dress_rehearsal(
            output_directory=output,
            evaluator_adapter=evaluator,
            engine_descriptor=descriptor,
            shard_size=10_000,
            maximum_workers=1,
        )


def test_pilot_dress_rehearsal_cli_dispatches_frozen_shape(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    descriptor = development_simtrial_design_descriptor('0' * 64)
    evaluator = object()
    observed = {}

    class _Report:
        overall_gate_passed = True

        @staticmethod
        def model_dump(*, mode):
            assert mode == 'json'
            return {'status': 'pass', 'operation': 'pilot_dress_rehearsal'}

    def fake_run(**kwargs):
        observed.update(kwargs)
        return _Report()

    monkeypatch.setattr(cli, '_modelbench_engine', lambda _image: (evaluator, descriptor))
    monkeypatch.setattr(cli, 'run_pilot_dress_rehearsal', fake_run)

    output = tmp_path / 'pilot'
    assert (
        cli.main(
            [
                'pilot-dress-rehearsal',
                '--output-dir',
                str(output),
                '--shard-size',
                '256',
                '--workers',
                '2',
            ]
        )
        == 0
    )

    assert observed == {
        'output_directory': output,
        'evaluator_adapter': evaluator,
        'engine_descriptor': descriptor,
        'shard_size': 256,
        'maximum_workers': 2,
    }
    assert json.loads(capsys.readouterr().out)['operation'] == 'pilot_dress_rehearsal'
