import pytest
from pydantic import ValidationError

from simreplay.canonical import canonical_json_bytes, sha256_json
from simreplay.schema import (
    EngineDescriptor,
    EngineDomain,
    EngineExecution,
    EngineRunReceipt,
    EngineRunRequest,
    ExecutionMode,
    ProvenanceStatus,
    RunStatus,
)

HASH = 'a' * 64


def _engine(mode: ExecutionMode) -> EngineDescriptor:
    return EngineDescriptor(
        engine_id='example.engine',
        engine_version='1.0',
        domain=EngineDomain.CLINICAL_TRIAL,
        adapter_id='simreplay.example',
        adapter_version='0.1',
        execution_mode=mode,
        source_url='https://example.test/engine',
        license_id='Example-1.0',
        license_url='https://example.test/license',
        engine_artifact_sha256=HASH,
        runtime_artifact_sha256=HASH,
    )


def test_real_success_requires_actual_engine_execution() -> None:
    with pytest.raises(ValidationError, match='must execute the declared engine'):
        EngineRunReceipt(
            run_id='run-1',
            request_sha256=HASH,
            engine=_engine(ExecutionMode.NATIVE),
            status=RunStatus.SUCCESS,
            actual_engine_executed=False,
            exit_code=0,
            input_sha256=HASH,
            stdout_sha256=HASH,
            stderr_sha256=HASH,
            output_schema_id='example.output.v1',
            output_sha256=HASH,
        )


def test_fixture_success_is_explicit_and_binds_source_run() -> None:
    receipt = EngineRunReceipt(
        run_id='run-1',
        request_sha256=HASH,
        engine=_engine(ExecutionMode.FIXTURE_REPLAY),
        status=RunStatus.SUCCESS,
        actual_engine_executed=False,
        exit_code=0,
        input_sha256=HASH,
        stdout_sha256=HASH,
        stderr_sha256=HASH,
        output_schema_id='example.output.v1',
        output_sha256=HASH,
        fixture_source_run_sha256='b' * 64,
    )
    assert not receipt.actual_engine_executed


def test_attested_release_requires_attestation_hash() -> None:
    with pytest.raises(ValidationError, match='attestation hash'):
        EngineDescriptor.model_validate(
            {
                **_engine(ExecutionMode.CONTAINER).model_dump(),
                'provenance_status': ProvenanceStatus.ATTESTED_RELEASE,
            }
        )


def test_failure_cannot_publish_scientific_output() -> None:
    with pytest.raises(ValidationError, match='cannot publish'):
        EngineRunReceipt(
            run_id='run-1',
            request_sha256=HASH,
            engine=_engine(ExecutionMode.CONTAINER),
            status=RunStatus.FAILED,
            actual_engine_executed=True,
            exit_code=2,
            input_sha256=HASH,
            stdout_sha256=HASH,
            stderr_sha256=HASH,
            output_sha256=HASH,
            failure_reason='engine failed',
        )


def test_execution_output_is_hash_bound_and_exposed_as_a_fresh_copy() -> None:
    payload = {'value': 1, 'nested': {'label': 'bound'}}
    receipt = EngineRunReceipt(
        run_id='run-1',
        request_sha256=HASH,
        engine=_engine(ExecutionMode.CONTAINER),
        status=RunStatus.SUCCESS,
        actual_engine_executed=True,
        exit_code=0,
        input_sha256=HASH,
        stdout_sha256=HASH,
        stderr_sha256=HASH,
        output_schema_id='example.output.v1',
        output_sha256=sha256_json(payload),
    )
    execution = EngineExecution(
        run_receipt=receipt,
        output_schema_id='example.output.v1',
        canonical_output_json=canonical_json_bytes(payload).decode('utf-8'),
    )
    decoded = execution.payload
    assert decoded is not None
    decoded['value'] = 2
    assert execution.payload == payload

    with pytest.raises(ValidationError, match='output hash'):
        EngineExecution(
            run_receipt=receipt.model_copy(update={'output_sha256': 'b' * 64}),
            output_schema_id='example.output.v1',
            canonical_output_json=canonical_json_bytes(payload).decode('utf-8'),
        )

    with pytest.raises(ValidationError, match='output schema'):
        EngineExecution(
            run_receipt=receipt,
            output_schema_id='different.output.v1',
            canonical_output_json=canonical_json_bytes(payload).decode('utf-8'),
        )


def test_mutated_request_payload_is_rejected_before_execution() -> None:
    scenario = {'nested': {'hazard_ratio': 0.7}}
    configuration = {'analysis': 'wlr'}
    request = EngineRunRequest(
        run_id='run-1',
        scenario_id='scenario-1',
        engine=_engine(ExecutionMode.CONTAINER),
        scenario=scenario,
        scenario_sha256=sha256_json(scenario),
        configuration=configuration,
        configuration_sha256=sha256_json(configuration),
        seed=42,
    )
    bound_scenario = request.scenario
    assert isinstance(bound_scenario, dict)
    nested_scenario = bound_scenario['nested']
    assert isinstance(nested_scenario, dict)
    nested_scenario['hazard_ratio'] = 0.4
    with pytest.raises(ValueError, match='scenario hash'):
        request.validate_integrity()
