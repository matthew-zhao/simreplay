"""Pinned, container-backed adapter for Merck simtrial 1.0.2."""

from __future__ import annotations

import json
import os
import stat
from importlib.resources import files
from pathlib import Path

from simreplay.adapters.simtrial_schema import (
    SIMTRIAL_OUTPUT_SCHEMA,
    SimtrialConfiguration,
    SimtrialOutputPayload,
    SimtrialScenario,
)
from simreplay.canonical import canonical_json_bytes, sha256_bytes, sha256_json
from simreplay.engine import deterministic_environment, resolve_executable, run_process
from simreplay.schema import (
    EngineAvailability,
    EngineDescriptor,
    EngineDomain,
    EngineExecution,
    EngineRunReceipt,
    EngineRunRequest,
    ExecutionMode,
    ProvenanceStatus,
    RunStatus,
)

SIMTRIAL_VERSION = '1.0.2'
SIMTRIAL_SOURCE_SHA256 = 'db3e3c5f582bbc019e4a8c02b40932547d4232de7ed8d3ca73c0b037b4c6b706'
DEFAULT_IMAGE = 'simreplay-simtrial:1.0.2-r4.5.1-v0.1'
ADAPTER_VERSION = '0.1.0'


class SimtrialContainerAdapter:
    def __init__(self, *, image: str = DEFAULT_IMAGE, docker_executable: str = 'docker'):
        self._image = image
        self._docker_executable = docker_executable

    def _docker_path(self) -> Path | None:
        return resolve_executable(self._docker_executable)

    def _image_sha256(self) -> str | None:
        docker = self._docker_path()
        if docker is None:
            return None
        result = run_process(
            [str(docker), 'image', 'inspect', self._image, '--format', '{{.Id}}'],
            cwd=Path.cwd(),
            timeout_seconds=10,
        )
        if result.exit_code != 0:
            return None
        identity = result.stdout.decode('ascii', errors='strict').strip()
        if identity.startswith('sha256:') and len(identity) == 71:
            return identity.removeprefix('sha256:')
        return None

    def availability(self) -> EngineAvailability:
        docker = self._docker_path()
        if docker is None:
            return EngineAvailability(
                engine_id='org.merck.simtrial',
                execution_mode=ExecutionMode.CONTAINER,
                available=False,
                detail='docker executable is unavailable',
            )
        image_sha256 = self._image_sha256()
        if image_sha256 is None:
            return EngineAvailability(
                engine_id='org.merck.simtrial',
                execution_mode=ExecutionMode.CONTAINER,
                available=False,
                detail=f'pinned simtrial image is not present: {self._image}',
                resolved_executable=str(docker),
            )
        return EngineAvailability(
            engine_id='org.merck.simtrial',
            execution_mode=ExecutionMode.CONTAINER,
            available=True,
            detail='pinned simtrial container image is available',
            resolved_executable=str(docker),
            resolved_runtime=f'{self._image}@sha256:{image_sha256}',
        )

    def descriptor(self) -> EngineDescriptor:
        image_sha256 = self._image_sha256()
        if image_sha256 is None:
            raise RuntimeError(f'pinned simtrial image is unavailable: {self._image}')
        return EngineDescriptor(
            engine_id='org.merck.simtrial',
            engine_version=SIMTRIAL_VERSION,
            domain=EngineDomain.CLINICAL_TRIAL,
            adapter_id='simreplay.simtrial.container',
            adapter_version=ADAPTER_VERSION,
            execution_mode=ExecutionMode.CONTAINER,
            source_url='https://cran.r-project.org/src/contrib/simtrial_1.0.2.tar.gz',
            license_id='GPL-3.0-only',
            license_url='https://cran.r-project.org/web/licenses/GPL-3',
            engine_artifact_sha256=SIMTRIAL_SOURCE_SHA256,
            runtime_artifact_sha256=image_sha256,
            provenance_status=ProvenanceStatus.UNVERIFIED_DEV,
        )

    def make_request(
        self,
        *,
        run_id: str,
        scenario: SimtrialScenario,
        configuration: SimtrialConfiguration,
        seed: int,
    ) -> EngineRunRequest:
        return EngineRunRequest(
            run_id=run_id,
            scenario_id=scenario.scenario_id,
            engine=self.descriptor(),
            scenario=scenario.model_dump(mode='json'),
            scenario_sha256=sha256_json(scenario),
            configuration=configuration.model_dump(mode='json'),
            configuration_sha256=sha256_json(configuration),
            seed=seed,
        )

    def run(self, request: EngineRunRequest, workspace: Path) -> EngineExecution:
        request.validate_integrity()
        descriptor = self.descriptor()
        if request.engine != descriptor:
            raise ValueError('run request engine descriptor does not match the active adapter')
        scenario = SimtrialScenario.model_validate(request.scenario)
        configuration = SimtrialConfiguration.model_validate(request.configuration)
        if scenario.scenario_id != request.scenario_id:
            raise ValueError('scenario ID does not match the run request')

        _prepare_private_workspace(workspace)
        runner = files('simreplay.adapters').joinpath('simtrial_runner.R')
        runner_sha256 = sha256_bytes(runner.read_bytes())
        engine_input = {
            'adapter_runner_sha256': runner_sha256,
            'seed': request.seed,
            'scenario': scenario.model_dump(mode='json'),
            'configuration': configuration.model_dump(mode='json'),
        }
        input_bytes = canonical_json_bytes(engine_input)
        _write_private(workspace / 'request.json', canonical_json_bytes(request))
        _write_private(workspace / 'engine-input.json', input_bytes)
        docker = self._docker_path()
        if docker is None:
            raise RuntimeError('docker became unavailable after the descriptor was resolved')
        argv = (
            str(docker),
            'run',
            '--rm',
            '--interactive',
            '--network=none',
            '--read-only',
            '--cap-drop=ALL',
            '--security-opt=no-new-privileges',
            '--pids-limit=128',
            '--memory=1g',
            '--cpus=1',
            '--tmpfs=/tmp:rw,noexec,nosuid,size=256m',
            f'sha256:{descriptor.runtime_artifact_sha256}',
        )
        process = run_process(
            argv,
            cwd=workspace,
            timeout_seconds=120,
            stdin=input_bytes,
            environment=deterministic_environment(),
            maximum_output_bytes=64 * 1024 * 1024,
        )
        _write_private(workspace / 'stdout.bin', process.stdout)
        _write_private(workspace / 'stderr.bin', process.stderr)
        common_receipt = {
            'run_id': request.run_id,
            'request_sha256': sha256_json(request),
            'engine': descriptor,
            'actual_engine_executed': process.exit_code is not None,
            'argv': process.argv,
            'exit_code': process.exit_code,
            'input_sha256': sha256_bytes(input_bytes),
            'stdout_sha256': sha256_bytes(process.stdout),
            'stderr_sha256': sha256_bytes(process.stderr),
        }
        if process.output_overflow or process.timed_out or process.exit_code != 0:
            if process.output_overflow:
                reason = 'simtrial container output exceeded the configured bound'
            elif process.timed_out:
                reason = 'simtrial container timed out'
            else:
                reason = _failure_detail(process.stderr)
            receipt = EngineRunReceipt.model_validate(
                {**common_receipt, 'status': RunStatus.FAILED, 'failure_reason': reason}
            )
            _write_receipt(workspace, receipt)
            return EngineExecution(run_receipt=receipt)

        try:
            parsed = json.loads(process.stdout)
            payload = SimtrialOutputPayload.model_validate(parsed)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            receipt = EngineRunReceipt.model_validate(
                {
                    **common_receipt,
                    'status': RunStatus.FAILED,
                    'failure_reason': f'invalid simtrial output: {error}',
                }
            )
            _write_receipt(workspace, receipt)
            return EngineExecution(run_receipt=receipt)
        if payload.seed != request.seed or len(payload.latent_subjects) != scenario.subject_count:
            receipt = EngineRunReceipt.model_validate(
                {
                    **common_receipt,
                    'status': RunStatus.FAILED,
                    'failure_reason': 'simtrial output is not bound to the requested seed and subject count',
                }
            )
            _write_receipt(workspace, receipt)
            return EngineExecution(run_receipt=receipt)

        receipt = EngineRunReceipt.model_validate(
            {
                **common_receipt,
                'status': RunStatus.SUCCESS,
                'output_schema_id': SIMTRIAL_OUTPUT_SCHEMA,
                'output_sha256': sha256_json(payload),
            }
        )
        _write_private(workspace / 'normalized-output.json', canonical_json_bytes(payload))
        _write_receipt(workspace, receipt)
        return EngineExecution(
            run_receipt=receipt,
            output_schema_id=SIMTRIAL_OUTPUT_SCHEMA,
            canonical_output_json=canonical_json_bytes(payload).decode('utf-8'),
        )


def _failure_detail(stderr: bytes) -> str:
    detail = stderr.decode('utf-8', errors='replace').strip()
    return f'simtrial container exited unsuccessfully: {detail[-2000:]}'


def _write_receipt(workspace: Path, receipt: EngineRunReceipt) -> None:
    _write_private(workspace / 'run-receipt.json', canonical_json_bytes(receipt))


def _prepare_private_workspace(workspace: Path) -> None:
    if workspace.is_symlink():
        raise ValueError('simtrial run workspace cannot be a symlink')
    workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = workspace.lstat()
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError('simtrial run workspace must be a directory')
    if hasattr(os, 'geteuid') and metadata.st_uid != os.geteuid():
        raise PermissionError('simtrial run workspace must be owned by the current user')
    os.chmod(workspace, 0o700)
    if any(workspace.iterdir()):
        raise ValueError('simtrial run workspace must be empty')


def _write_private(path: Path, payload: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as destination:
            destination.write(payload)
    except BaseException:
        try:
            os.close(descriptor)
        except OSError:
            pass
        raise
