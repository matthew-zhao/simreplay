"""Strict engine, execution, and provenance contracts."""

from __future__ import annotations

import enum
import json
from typing import Any, Literal, Self, cast

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from simreplay.canonical import canonical_json_bytes, sha256_json

SCHEMA_VERSION = 'simreplay.v0.1'
SHA256_PATTERN = r'^[0-9a-f]{64}$'


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)


class EngineDomain(str, enum.Enum):
    CONFORMANCE_TEST = 'conformance_test'
    CLINICAL_TRIAL = 'clinical_trial'
    IMMUNE_RESPONSE = 'immune_response'


class ExecutionMode(str, enum.Enum):
    NATIVE = 'native'
    CONTAINER = 'container'
    REMOTE = 'remote'
    FIXTURE_REPLAY = 'fixture_replay'


class ProvenanceStatus(str, enum.Enum):
    UNVERIFIED_DEV = 'unverified_dev'
    ATTESTED_RELEASE = 'attested_release'


class RunStatus(str, enum.Enum):
    SUCCESS = 'success'
    FAILED = 'failed'
    UNAVAILABLE = 'unavailable'


class EngineDescriptor(StrictModel):
    schema_version: Literal['simreplay.v0.1'] = SCHEMA_VERSION
    engine_id: str = Field(pattern=r'^[a-z0-9][a-z0-9._-]+$')
    engine_version: str = Field(min_length=1)
    domain: EngineDomain
    adapter_id: str = Field(pattern=r'^[a-z0-9][a-z0-9._-]+$')
    adapter_version: str = Field(min_length=1)
    execution_mode: ExecutionMode
    source_url: str = Field(min_length=1)
    license_id: str = Field(min_length=1)
    license_url: str = Field(min_length=1)
    engine_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    runtime_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    provenance_status: ProvenanceStatus = ProvenanceStatus.UNVERIFIED_DEV
    attestation_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)

    @model_validator(mode='after')
    def validate_attestation(self) -> Self:
        if self.provenance_status == ProvenanceStatus.ATTESTED_RELEASE:
            if self.attestation_sha256 is None:
                raise ValueError('attested engine releases require an attestation hash')
        elif self.attestation_sha256 is not None:
            raise ValueError('unverified development engines cannot carry a release attestation')
        return self


class EngineAvailability(StrictModel):
    engine_id: str = Field(pattern=r'^[a-z0-9][a-z0-9._-]+$')
    execution_mode: ExecutionMode
    available: bool
    detail: str = Field(min_length=1)
    resolved_executable: str | None = None
    resolved_runtime: str | None = None


class EngineRunRequest(StrictModel):
    schema_version: Literal['simreplay.v0.1'] = SCHEMA_VERSION
    run_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    scenario_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    engine: EngineDescriptor
    scenario: JsonValue
    scenario_sha256: str = Field(pattern=SHA256_PATTERN)
    configuration: JsonValue
    configuration_sha256: str = Field(pattern=SHA256_PATTERN)
    seed: int = Field(ge=0, le=2**31 - 1)

    @model_validator(mode='after')
    def validate_payload_hashes(self) -> Self:
        self.validate_integrity()
        return self

    def validate_integrity(self) -> None:
        """Recheck mutable JSON containers immediately before engine execution."""

        if sha256_json(self.scenario) != self.scenario_sha256:
            raise ValueError('scenario hash does not match scenario payload')
        if sha256_json(self.configuration) != self.configuration_sha256:
            raise ValueError('configuration hash does not match configuration payload')


class EngineRunReceipt(StrictModel):
    schema_version: Literal['simreplay.v0.1'] = SCHEMA_VERSION
    run_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    request_sha256: str = Field(pattern=SHA256_PATTERN)
    engine: EngineDescriptor
    status: RunStatus
    actual_engine_executed: bool
    argv: tuple[str, ...] = Field(default_factory=tuple)
    exit_code: int | None = None
    input_sha256: str = Field(pattern=SHA256_PATTERN)
    stdout_sha256: str = Field(pattern=SHA256_PATTERN)
    stderr_sha256: str = Field(pattern=SHA256_PATTERN)
    output_schema_id: str | None = Field(default=None, pattern=r'^[a-z0-9][a-z0-9._-]+$')
    output_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    fixture_source_run_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    failure_reason: str | None = None

    @model_validator(mode='after')
    def validate_execution_claim(self) -> Self:
        if self.engine.execution_mode == ExecutionMode.FIXTURE_REPLAY:
            if self.actual_engine_executed:
                raise ValueError('fixture replay cannot claim that the engine was executed')
            if self.fixture_source_run_sha256 is None:
                raise ValueError('fixture replay must bind the source engine-run receipt')
        elif self.fixture_source_run_sha256 is not None:
            raise ValueError('only fixture replay may bind a fixture source run')

        if self.status == RunStatus.SUCCESS:
            if (
                self.exit_code != 0
                or self.output_schema_id is None
                or self.output_sha256 is None
                or self.failure_reason is not None
            ):
                raise ValueError('successful runs require exit code 0, an output schema/hash, and no failure reason')
            if self.engine.execution_mode != ExecutionMode.FIXTURE_REPLAY and not self.actual_engine_executed:
                raise ValueError('successful non-fixture runs must execute the declared engine')
        else:
            if self.output_schema_id is not None or self.output_sha256 is not None:
                raise ValueError('failed or unavailable runs cannot publish a scientific output schema/hash')
            if not self.failure_reason:
                raise ValueError('failed or unavailable runs require a failure reason')
        return self


class EngineExecution(StrictModel):
    """Canonical envelope around a receipt and optional validated engine output."""

    schema_version: Literal['simreplay.v0.1'] = SCHEMA_VERSION
    run_receipt: EngineRunReceipt
    output_schema_id: str | None = Field(default=None, pattern=r'^[a-z0-9][a-z0-9._-]+$')
    canonical_output_json: str | None = None

    @property
    def payload(self) -> dict[str, Any] | None:
        """Return a fresh decoded copy so callers cannot mutate receipt-bound state."""

        if self.canonical_output_json is None:
            return None
        return cast(dict[str, Any], json.loads(self.canonical_output_json))

    @model_validator(mode='after')
    def validate_output_presence(self) -> Self:
        if self.run_receipt.status == RunStatus.SUCCESS:
            if self.output_schema_id is None or self.canonical_output_json is None:
                raise ValueError('successful execution requires a typed output payload')
            if self.output_schema_id != self.run_receipt.output_schema_id:
                raise ValueError('execution output schema does not match the run receipt')
            try:
                decoded = json.loads(self.canonical_output_json)
            except json.JSONDecodeError as error:
                raise ValueError('successful execution output must be valid JSON') from error
            if not isinstance(decoded, dict):
                raise ValueError('successful execution output must be a JSON object')
            canonical = canonical_json_bytes(decoded).decode('utf-8')
            if canonical != self.canonical_output_json:
                raise ValueError('successful execution output must use canonical JSON')
            if sha256_json(decoded) != self.run_receipt.output_sha256:
                raise ValueError('execution output does not match the run receipt output hash')
        elif self.output_schema_id is not None or self.canonical_output_json is not None:
            raise ValueError('failed or unavailable execution cannot expose an output payload')
        return self


class SimulatorOutput(EngineExecution):
    """Successful engine execution convenience type."""

    output_schema_id: str = Field(pattern=r'^[a-z0-9][a-z0-9._-]+$')
    canonical_output_json: str

    @model_validator(mode='after')
    def require_success(self) -> Self:
        if self.run_receipt.status != RunStatus.SUCCESS:
            raise ValueError('simulator output requires a successful run receipt')
        return self
