import json
import os
import stat
from pathlib import Path

import pytest

from simreplay.adapters.simtrial import SimtrialContainerAdapter
from simreplay.adapters.simtrial_schema import (
    SimtrialConfiguration,
    SimtrialOutputPayload,
    SimtrialScenario,
    split_simtrial_output,
)
from simreplay.canonical import canonical_json_bytes, sha256_file
from simreplay.schema import RunStatus


@pytest.mark.skipif(
    os.environ.get('SIMREPLAY_RUN_ENGINE_TESTS') != '1',
    reason='set SIMREPLAY_RUN_ENGINE_TESTS=1 to run pinned external engines',
)
def test_pinned_simtrial_container_is_deterministic(tmp_path: Path) -> None:
    scenario_path = Path(__file__).parents[1] / 'examples' / 'simtrial' / 'delayed_effect.json'
    scenario = SimtrialScenario.model_validate(json.loads(scenario_path.read_text(encoding='utf-8')))
    configuration = SimtrialConfiguration()
    adapter = SimtrialContainerAdapter()
    assert adapter.availability().available

    first_request = adapter.make_request(
        run_id='simtrial-smoke-1',
        scenario=scenario,
        configuration=configuration,
        seed=20260713,
    )
    second_request = adapter.make_request(
        run_id='simtrial-smoke-2',
        scenario=scenario,
        configuration=configuration,
        seed=20260713,
    )
    first = adapter.run(first_request, tmp_path / 'first')
    second = adapter.run(second_request, tmp_path / 'second')

    assert first.run_receipt.status == RunStatus.SUCCESS
    assert second.run_receipt.status == RunStatus.SUCCESS
    assert first.run_receipt.output_sha256 == second.run_receipt.output_sha256
    assert first.payload == second.payload
    assert first.payload is not None
    assert first.payload['analysis']['analysis_status'] == 'estimable'
    assert first.payload['analysis']['benefit_z'] > 0
    assert sha256_file(tmp_path / 'first' / 'engine-input.json') == first.run_receipt.input_sha256
    assert sha256_file(tmp_path / 'first' / 'stdout.bin') == first.run_receipt.stdout_sha256
    assert sha256_file(tmp_path / 'first' / 'stderr.bin') == first.run_receipt.stderr_sha256
    assert sha256_file(tmp_path / 'first' / 'normalized-output.json') == first.run_receipt.output_sha256
    assert stat.S_IMODE((tmp_path / 'first').stat().st_mode) == 0o700
    for artifact in (tmp_path / 'first').iterdir():
        assert stat.S_IMODE(artifact.stat().st_mode) == 0o600

    output = SimtrialOutputPayload.model_validate(first.payload)
    public, private = split_simtrial_output(scenario, configuration, output)
    public_bytes = canonical_json_bytes(public)
    assert b'hazard_ratio' not in public_bytes
    assert b'control_hazard' not in public_bytes
    assert b'latent_subjects' not in public_bytes
    assert b'"seed"' not in public_bytes
    assert scenario.scenario_id.encode() not in public_bytes
    assert private.seed == 20260713
    assert len(private.latent_subjects) == 240

    zero_dropout = scenario.model_copy(
        update={
            'scenario_id': 'simtrial-scenario-002',
            'failure_periods': [
                period.model_copy(update={'dropout_hazard': 0.0}) for period in scenario.failure_periods
            ],
        }
    )
    zero_dropout_execution = adapter.run(
        adapter.make_request(
            run_id='simtrial-zero-dropout',
            scenario=zero_dropout,
            configuration=configuration,
            seed=20260714,
        ),
        tmp_path / 'zero-dropout',
    )
    assert zero_dropout_execution.run_receipt.status == RunStatus.SUCCESS
    assert zero_dropout_execution.payload is not None
    zero_dropout_output = SimtrialOutputPayload.model_validate(zero_dropout_execution.payload)
    assert all(subject.dropout_time is None for subject in zero_dropout_output.latent_subjects)

    early_cut = scenario.model_copy(update={'scenario_id': 'simtrial-scenario-003', 'interim_cut_date': 1e-9})
    early_execution = adapter.run(
        adapter.make_request(
            run_id='simtrial-early-cut',
            scenario=early_cut,
            configuration=configuration,
            seed=20260715,
        ),
        tmp_path / 'early-cut',
    )
    assert early_execution.run_receipt.status == RunStatus.SUCCESS
    assert early_execution.payload is not None
    early_output = SimtrialOutputPayload.model_validate(early_execution.payload)
    assert early_output.analysis.analysis_status == 'insufficient_information'
    assert early_output.analysis.insufficient_reason in {'no_enrollment', 'missing_treatment_arm'}
    assert early_output.analysis.benefit_z is None
