"""Container-backed batch evaluator for open clinical trial designs."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path

from simreplay.adapters.simtrial import (
    DEFAULT_IMAGE,
    SimtrialContainerAdapter,
    _failure_detail,
    _prepare_private_workspace,
    _write_private,
    _write_receipt,
)
from simreplay.canonical import canonical_json_bytes, sha256_bytes, sha256_json
from simreplay.clinical_design import validate_clinical_action
from simreplay.clinical_design_schema import (
    CLINICAL_DESIGN_ENGINE_OUTPUT_VERSION,
    ClinicalDesignAction,
    ClinicalDesignBundle,
    ClinicalDesignEngineOutput,
    ClinicalDesignWorldBank,
)
from simreplay.clinical_sharding import (
    ClinicalDesignShardBank,
    ClinicalReplicationShard,
    ClinicalShardPlan,
    clinical_design_engine_payload,
    make_clinical_shard_bank,
)
from simreplay.engine import deterministic_environment, run_process
from simreplay.schema import (
    EngineAvailability,
    EngineDescriptor,
    EngineExecution,
    EngineRunReceipt,
    RunStatus,
)

CLINICAL_ADAPTER_VERSION = '0.1.0'


class SimtrialDesignAdapter:
    def __init__(self, *, image: str = DEFAULT_IMAGE, docker_executable: str = 'docker'):
        self._base = SimtrialContainerAdapter(
            image=image,
            docker_executable=docker_executable,
        )

    def availability(self) -> EngineAvailability:
        return self._base.availability()

    def descriptor(self) -> EngineDescriptor:
        base = self._base.descriptor()
        return EngineDescriptor.model_validate(
            {
                **base.model_dump(mode='python'),
                'adapter_id': 'simreplay.simtrial-design.container',
                'adapter_version': CLINICAL_ADAPTER_VERSION,
            }
        )

    def evaluate(
        self,
        *,
        run_id: str,
        bundle: ClinicalDesignBundle,
        action: ClinicalDesignAction,
        workspace: Path,
    ) -> EngineExecution:
        bundle.validate_integrity()
        validate_clinical_action(bundle, action)
        if bundle.private_bank is None:
            raise ValueError('clinical design execution requires a private bank')
        return self._evaluate_bank(
            run_id=run_id,
            bundle=bundle,
            action=action,
            bank=bundle.private_bank,
            workspace=workspace,
        )

    def evaluate_shard(
        self,
        *,
        run_id: str,
        bundle: ClinicalDesignBundle,
        action: ClinicalDesignAction,
        plan: ClinicalShardPlan,
        shard: ClinicalReplicationShard,
        workspace: Path,
    ) -> EngineExecution:
        """Execute one independently retryable subset of the committed full bank."""

        bundle.validate_integrity()
        validate_clinical_action(bundle, action)
        bank = make_clinical_shard_bank(bundle, plan, shard)
        return self._evaluate_bank(
            run_id=run_id,
            bundle=bundle,
            action=action,
            bank=bank,
            workspace=workspace,
        )

    def _evaluate_bank(
        self,
        *,
        run_id: str,
        bundle: ClinicalDesignBundle,
        action: ClinicalDesignAction,
        bank: ClinicalDesignWorldBank | ClinicalDesignShardBank,
        workspace: Path,
    ) -> EngineExecution:
        descriptor = self.descriptor()
        if descriptor != bundle.engine_descriptor:
            raise ValueError('active simtrial adapter does not match the cohort engine commitment')
        _prepare_private_workspace(workspace)
        runner = files('simreplay.adapters').joinpath('simtrial_design_runner.R')
        runner_sha256 = sha256_bytes(runner.read_bytes())
        payload = clinical_design_engine_payload(bundle, action, bank)
        payload_sha256 = sha256_json(payload)
        engine_input = {
            'adapter_runner_sha256': runner_sha256,
            'payload_sha256': payload_sha256,
            'payload': payload,
        }
        input_bytes = canonical_json_bytes(engine_input)
        request_sha256 = sha256_json(
            {
                'manifest_sha256': bundle.manifest_sha256,
                'observation_sha256': bundle.observation_sha256,
                'payload_sha256': payload_sha256,
                'engine': descriptor,
            }
        )
        _write_private(workspace / 'engine-input.json', input_bytes)
        docker = self._base._docker_path()
        if docker is None:
            raise RuntimeError('docker became unavailable before clinical design evaluation')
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
            '--memory=2g',
            '--cpus=1',
            '--tmpfs=/tmp:rw,noexec,nosuid,size=256m',
            '--entrypoint=Rscript',
            f'sha256:{descriptor.runtime_artifact_sha256}',
            '--vanilla',
            '/opt/simreplay/simtrial_design_runner.R',
        )
        process = run_process(
            argv,
            cwd=workspace,
            timeout_seconds=300,
            stdin=input_bytes,
            environment=deterministic_environment(),
            maximum_output_bytes=16 * 1024 * 1024,
        )
        _write_private(workspace / 'stdout.bin', process.stdout)
        _write_private(workspace / 'stderr.bin', process.stderr)
        common_receipt = {
            'run_id': run_id,
            'request_sha256': request_sha256,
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
                reason = 'clinical design output exceeded the configured bound'
            elif process.timed_out:
                reason = 'clinical design container timed out'
            else:
                reason = _failure_detail(process.stderr)
            receipt = EngineRunReceipt.model_validate(
                {**common_receipt, 'status': RunStatus.FAILED, 'failure_reason': reason}
            )
            _write_receipt(workspace, receipt)
            return EngineExecution(run_receipt=receipt)
        try:
            output = ClinicalDesignEngineOutput.model_validate_json(process.stdout)
        except (UnicodeDecodeError, ValueError) as error:
            receipt = EngineRunReceipt.model_validate(
                {
                    **common_receipt,
                    'status': RunStatus.FAILED,
                    'failure_reason': f'invalid clinical design engine output: {error}',
                }
            )
            _write_receipt(workspace, receipt)
            return EngineExecution(run_receipt=receipt)
        if output.payload_sha256 != payload_sha256:
            receipt = EngineRunReceipt.model_validate(
                {
                    **common_receipt,
                    'status': RunStatus.FAILED,
                    'failure_reason': 'clinical design output is not bound to the submitted payload',
                }
            )
            _write_receipt(workspace, receipt)
            return EngineExecution(run_receipt=receipt)
        receipt = EngineRunReceipt.model_validate(
            {
                **common_receipt,
                'status': RunStatus.SUCCESS,
                'output_schema_id': CLINICAL_DESIGN_ENGINE_OUTPUT_VERSION,
                'output_sha256': sha256_json(output),
            }
        )
        output_bytes = canonical_json_bytes(output)
        _write_private(workspace / 'normalized-output.json', output_bytes)
        _write_receipt(workspace, receipt)
        return EngineExecution(
            run_receipt=receipt,
            output_schema_id=CLINICAL_DESIGN_ENGINE_OUTPUT_VERSION,
            canonical_output_json=output_bytes.decode('utf-8'),
        )
