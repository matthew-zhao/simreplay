from __future__ import annotations

import json
from pathlib import Path

import pytest

from simreplay import cli
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.modelbench_matrix import ModelBenchMatrixDefinition, ModelBenchMatrixSystem


def test_modelbench_matrix_cli_dry_run_is_read_only_and_preserves_exact_arguments(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    descriptor = development_simtrial_design_descriptor('0' * 64)
    monkeypatch.setattr(cli, '_modelbench_engine', lambda _image: (None, descriptor))
    exact_arguments = (
        '--harness',
        'cursor',
        '--model',
        'glm-test',
        '--system-id',
        'cursor-glm-test',
        '--reasoning-effort',
        'high',
        '--maximum-turns',
        '17',
    )
    definition = ModelBenchMatrixDefinition(
        matrix_id='cli-dry-run',
        systems=(
            ModelBenchMatrixSystem(
                system_id='cursor-glm-test',
                modelbench_run_arguments=exact_arguments,
            ),
        ),
    )
    systems_file = tmp_path / 'systems.json'
    systems_file.write_text(definition.model_dump_json(indent=2), encoding='utf-8')
    controller = tmp_path / 'must-not-be-created'

    assert (
        cli.main(
            [
                'modelbench-matrix',
                '--systems-file',
                str(systems_file),
                '--selection',
                'conformance',
                '--controller-dir',
                str(controller),
                '--simreplay-executable',
                str(tmp_path / 'not-executed-simreplay'),
                '--dry-run',
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report['status'] == 'dry_run'
    assert report['selected_episode_count'] == 5
    assert report['pending_run_count'] == 5
    assert report['paid_model_runs_started'] is False
    assert report['filesystem_changed'] is False
    assert report['systems'][0]['modelbench_run_arguments'] == list(exact_arguments)
    command = report['commands'][0]
    assert command[6 : 6 + len(exact_arguments)] == list(exact_arguments)
    assert not controller.exists()
