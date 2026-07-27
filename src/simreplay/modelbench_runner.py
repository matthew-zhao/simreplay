"""Local model-in-the-loop execution for transparent ModelBench V1 tiers."""

from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from simreplay.canonical import sha256_bytes, sha256_file, sha256_json
from simreplay.clinical_action_evaluator import (
    ClinicalEvaluationAdapter,
    evaluate_clinical_action_against_frozen_bank,
)
from simreplay.clinical_design_schema import (
    ClinicalDesignAction,
    ClinicalDesignScore,
)
from simreplay.engine import deterministic_environment, resolve_executable, run_process
from simreplay.modelbench_clinical import ModelBenchClinicalEpisode
from simreplay.modelbench_harness import (
    MODELBENCH_HARNESS_SCHEMA_VERSION,
    HarnessExecutionPlan,
    HarnessExecutor,
    HarnessKind,
    HarnessProcessOutput,
    HarnessRunRequest,
    HarnessRunResult,
    HarnessRunStatus,
    ModelHarnessAdapter,
)
from simreplay.modelbench_ingress import validate_raw_modelbench_clinical_action
from simreplay.modelbench_isolation import (
    DockerIsolatedHarnessExecutor,
    DockerIsolationContract,
    DockerIsolationExecutionReceipt,
)
from simreplay.modelbench_package import (
    MODELBENCH_HARNESS_PROMPT,
    ModelBenchPublicPackage,
    build_modelbench_public_package,
    write_modelbench_public_package,
)
from simreplay.modelbench_schema import (
    ModelBenchComparisonTrack,
    ModelBenchEvaluationRecord,
    ModelBenchHarness,
    ModelBenchNetworkPolicy,
    ModelBenchRunReceipt,
    ModelBenchRunStatus,
    ModelBenchSystemSpec,
    ModelBenchTier,
    ModelBenchTokenUsage,
)
from simreplay.modelbench_suite import GeneratedModelBenchSuite, modelbench_system_protocol


@dataclass(frozen=True)
class ModelBenchEpisodeRun:
    receipt: ModelBenchRunReceipt
    harness_result: HarnessRunResult
    public_package: ModelBenchPublicPackage
    action: ClinicalDesignAction | None = None
    score: ClinicalDesignScore | None = None
    isolation_receipt: DockerIsolationExecutionReceipt | None = None

    def to_evaluation_record(self) -> ModelBenchEvaluationRecord:
        """Return the typed score-bound record accepted by suite aggregation."""

        return ModelBenchEvaluationRecord(
            receipt=self.receipt,
            clinical_action=self.action,
            clinical_score=self.score,
            isolation_receipt=self.isolation_receipt,
        )


@dataclass(frozen=True)
class HarnessBinaryIdentity:
    """Measured local harness identity, rather than a caller-supplied label."""

    executable: str
    reported_version: str
    executable_sha256: str | None


def probe_harness_binary(executable: str, *, cwd: Path) -> HarnessBinaryIdentity:
    """Resolve, hash, and query one local harness executable before a run."""

    resolved = resolve_executable(executable)
    if resolved is None:
        raise FileNotFoundError(f'ModelBench harness executable is unavailable: {executable}')
    if not resolved.is_file():
        raise ValueError('ModelBench harness executable must resolve to a regular file')
    process = run_process(
        (str(resolved), '--version'),
        cwd=cwd,
        timeout_seconds=15.0,
        environment=deterministic_environment(),
        maximum_output_bytes=64 * 1024,
    )
    if process.exit_code != 0 or process.timed_out or process.output_overflow:
        raise RuntimeError('ModelBench could not measure the harness version')
    version_text = (process.stdout or process.stderr).decode('utf-8', errors='replace')
    reported_version = ' '.join(version_text.split())
    if not reported_version or len(reported_version) > 512:
        raise ValueError('ModelBench harness returned an invalid version string')
    return HarnessBinaryIdentity(
        executable=str(resolved),
        reported_version=reported_version,
        executable_sha256=sha256_file(resolved),
    )


def build_modelbench_system_spec(
    *,
    system_id: str,
    harness: HarnessKind,
    harness_version: str,
    executable: str,
    requested_model: str,
    reasoning_effort: str | None,
    maximum_turns: int,
    maximum_turns_enforced: bool = False,
    wall_timeout_seconds: int,
    comparison_track: ModelBenchComparisonTrack = ModelBenchComparisonTrack.SYSTEM,
    fixed_runner_id: str | None = None,
    allowed_resolved_models: tuple[str, ...] = (),
    harness_executable_sha256: str | None = None,
    environment_artifact_sha256: str | None = None,
    isolation_controller_executable_sha256: str | None = None,
    isolation_contract: DockerIsolationContract | None = None,
) -> ModelBenchSystemSpec:
    mapped_harness = _schema_harness(harness)
    if isolation_contract is None:
        tool_policy = {
            'policy_version': 'simreplay.modelbench-tool-policy.v0.1',
            'harness_requested_read_only_mode': True,
            'public_workspace_is_process_cwd': True,
            'host_filesystem_confinement_enforced': False,
            'clean_home_enforced': False,
            'os_egress_filter_enforced': False,
            'agent_web_tools_requested_disabled': True,
            'underlying_provider_transport_is_not_counted_as_agent_network_access': True,
            'trust_boundary': 'transparent_local_development_only',
        }
        network_policy = ModelBenchNetworkPolicy.UNRESTRICTED
    else:
        if (
            environment_artifact_sha256 is not None
            and environment_artifact_sha256 != isolation_contract.contract_sha256
        ):
            raise ValueError('isolated system environment artifact must be the isolation contract hash')
        environment_artifact_sha256 = isolation_contract.contract_sha256
        tool_policy = {
            'policy_version': 'simreplay.modelbench-tool-policy.v0.1',
            'harness_requested_read_only_mode': True,
            'public_workspace_is_process_cwd': True,
            'host_filesystem_confinement_enforced': True,
            'clean_home_enforced': True,
            'os_egress_filter_enforced': True,
            'agent_web_tools_requested_disabled': True,
            'underlying_provider_transport_is_not_counted_as_agent_network_access': False,
            'trust_boundary': 'docker_isolated_transparent_development',
            'isolation_contract_sha256': isolation_contract.contract_sha256,
            'credential_boundary': isolation_contract.credential_boundary,
            'official_score_eligible': isolation_contract.official_score_eligible,
        }
        network_policy = ModelBenchNetworkPolicy.ALLOWLISTED
    harness_configuration = {
        'harness': harness.value,
        'harness_version': harness_version,
        'adapter_version': MODELBENCH_HARNESS_SCHEMA_VERSION,
        'executable': executable,
        'maximum_turns': maximum_turns,
        'maximum_turns_enforced': maximum_turns_enforced,
        'wall_timeout_seconds': wall_timeout_seconds,
    }
    model_configuration = {
        'requested_model': requested_model,
        'reasoning_effort': reasoning_effort,
        'allowed_resolved_models': allowed_resolved_models,
        'allow_model_fallback': False,
    }
    return ModelBenchSystemSpec(
        system_id=system_id,
        comparison_track=comparison_track,
        harness=mapped_harness,
        harness_version=harness_version,
        adapter_version=MODELBENCH_HARNESS_SCHEMA_VERSION,
        executable=executable,
        requested_model=requested_model,
        reasoning_effort=reasoning_effort,
        maximum_turns=maximum_turns,
        maximum_turns_enforced=maximum_turns_enforced,
        wall_timeout_seconds=wall_timeout_seconds,
        # The default host executor remains explicitly unrestricted. An
        # allowlisted claim is made only when the frozen Docker contract is
        # supplied and the caller uses its matching executor.
        network_policy=network_policy,
        fixed_runner_id=fixed_runner_id,
        tool_policy_sha256=sha256_json(tool_policy),
        harness_configuration_sha256=sha256_json(harness_configuration),
        model_configuration_sha256=sha256_json(model_configuration),
        invocation_contract_sha256=sha256_json(modelbench_system_protocol()),
        harness_executable_sha256=harness_executable_sha256,
        environment_artifact_sha256=environment_artifact_sha256,
        isolation_controller_executable_sha256=isolation_controller_executable_sha256,
        allowed_resolved_models=allowed_resolved_models,
    )


def run_local_modelbench_episode(
    *,
    suite: GeneratedModelBenchSuite,
    episode: ModelBenchClinicalEpisode,
    system: ModelBenchSystemSpec,
    harness: ModelHarnessAdapter,
    evaluator_adapter: ClinicalEvaluationAdapter,
    workspace: Path,
    harness_executor: HarnessExecutor | None = None,
    run_id_override: str | None = None,
    shard_size: int = 128,
    maximum_workers: int = 4,
) -> ModelBenchEpisodeRun:
    """Run one local episode through a real or scripted model harness.

    The default executor shares the host process domain; the optional Docker
    executor adds a container boundary. Neither local path can issue a sealed score.
    """

    if suite.manifest.tier not in {ModelBenchTier.CONFORMANCE, ModelBenchTier.DEVELOPMENT}:
        raise ValueError('the local ModelBench runner cannot execute a sealed suite')
    if episode.spec.tier != suite.manifest.tier:
        raise ValueError('ModelBench episode tier does not match its suite')
    suite.spec_for_episode(episode.spec.episode_id)
    if system.harness != _schema_harness(harness.kind):
        raise ValueError('active harness adapter does not match the frozen system specification')
    if system.network_policy == ModelBenchNetworkPolicy.ALLOWLISTED:
        if not isinstance(harness_executor, DockerIsolatedHarnessExecutor):
            raise ValueError('allowlisted ModelBench systems require the Docker isolated harness executor')
        if system.environment_artifact_sha256 != harness_executor.contract.contract_sha256:
            raise ValueError('active Docker isolation contract does not match the frozen system specification')
    elif isinstance(harness_executor, DockerIsolatedHarnessExecutor):
        raise ValueError('Docker isolated execution requires an allowlisted frozen system specification')
    if shard_size < 1 or not 1 <= maximum_workers <= 16:
        raise ValueError('positive shard size and one to sixteen workers are required')
    _prepare_empty_root(workspace)
    public_workspace = workspace / 'public'
    evaluator_workspace = workspace / 'evaluator'
    package = build_modelbench_public_package(episode.cohort)
    entry = next(entry for entry in suite.manifest.episodes if entry.episode_id == episode.spec.episode_id)
    if package.package_sha256 != entry.public_package_sha256:
        raise ValueError('ModelBench public package does not match its suite commitment')
    if episode.cohort.bundle.manifest_sha256 != entry.clinical_manifest_sha256:
        raise ValueError('ModelBench clinical bundle does not match its suite commitment')
    write_modelbench_public_package(package, public_workspace)

    run_id = run_id_override or f'{system.system_id}-{episode.spec.episode_id}'
    request = HarnessRunRequest(
        run_id=run_id,
        episode_id=episode.spec.episode_id,
        workspace=public_workspace,
        prompt=MODELBENCH_HARNESS_PROMPT,
        action_schema_path=public_workspace / 'action.schema.json',
        submission_path=public_workspace / 'submission.json',
        requested_model=system.requested_model,
        reasoning_effort=system.reasoning_effort,
        maximum_turns=system.maximum_turns,
        timeout_seconds=float(system.wall_timeout_seconds),
    )
    plan = harness.build_plan(request)
    if plan.argv[0] != system.executable:
        raise ValueError('active harness executable does not match the frozen system specification')

    started_at = datetime.now(UTC)
    started_clock = time.monotonic()
    observed_process: list[HarnessProcessOutput] = []

    def recording_executor(
        plan: HarnessExecutionPlan,
        request: HarnessRunRequest,
    ) -> HarnessProcessOutput:
        executor = harness_executor or execute_harness_process
        process_output = executor(plan, request)
        observed_process.append(process_output)
        return process_output

    harness_result = harness.run(request, recording_executor)
    isolation_receipt = (
        harness_executor.last_receipt if isinstance(harness_executor, DockerIsolatedHarnessExecutor) else None
    )
    if system.network_policy == ModelBenchNetworkPolicy.ALLOWLISTED and isolation_receipt is None:
        raise RuntimeError('allowlisted ModelBench execution did not produce an isolation receipt')
    resolved_model = harness_result.model.resolved_model
    if (
        harness_result.status == HarnessRunStatus.SUCCESS
        and resolved_model is not None
        and resolved_model != system.requested_model
        and resolved_model not in system.allowed_resolved_models
    ):
        harness_result = harness_result.model_copy(
            update={
                'status': HarnessRunStatus.FAILED,
                'raw_submission': None,
                'action': None,
                'failure_reason': (
                    f'harness resolved disallowed model {resolved_model!r}; '
                    'predeclare intentional alias routing in allowed_resolved_models'
                ),
            }
        )
    if not observed_process:
        observed_process.append(
            HarnessProcessOutput(
                exit_code=harness_result.exit_code,
                stdout=harness_result.raw_submission or '',
                submission_text=harness_result.raw_submission,
            )
        )
    process_output = observed_process[-1]
    common = _receipt_common(
        suite=suite,
        episode=episode,
        system=system,
        package=package,
        harness_result=harness_result,
        process_output=process_output,
        started_at=started_at,
        isolation_receipt=isolation_receipt,
    )

    if harness_result.status != HarnessRunStatus.SUCCESS:
        status = _failed_harness_status(harness_result)
        raw_hash = (
            sha256_bytes(harness_result.raw_submission.encode('utf-8'))
            if harness_result.raw_submission is not None
            else None
        )
        receipt = ModelBenchRunReceipt.model_validate(
            {
                **common,
                'status': status,
                'raw_submission_sha256': raw_hash,
                'applied_reward': -1.0,
                'failure_reason': harness_result.failure_reason or 'model harness failed',
                'finished_at': datetime.now(UTC),
                'duration_seconds': time.monotonic() - started_clock,
            }
        )
        receipt.validate_against(suite.manifest, system)
        return ModelBenchEpisodeRun(
            receipt=receipt,
            harness_result=harness_result,
            public_package=package,
            isolation_receipt=isolation_receipt,
        )

    assert harness_result.action is not None
    assert harness_result.raw_submission is not None
    raw_submission_sha256 = sha256_bytes(harness_result.raw_submission.encode('utf-8'))
    try:
        action = validate_raw_modelbench_clinical_action(
            raw_submission=harness_result.raw_submission,
            bundle=episode.cohort.bundle,
            adapter_action=harness_result.action,
        )
    except ValueError as error:
        receipt = ModelBenchRunReceipt.model_validate(
            {
                **common,
                'status': ModelBenchRunStatus.INVALID_SUBMISSION,
                'raw_submission_sha256': raw_submission_sha256,
                'applied_reward': -1.0,
                'failure_reason': _bounded_error(error),
                'finished_at': datetime.now(UTC),
                'duration_seconds': time.monotonic() - started_clock,
            }
        )
        receipt.validate_against(suite.manifest, system)
        return ModelBenchEpisodeRun(
            receipt=receipt,
            harness_result=harness_result,
            public_package=package,
            isolation_receipt=isolation_receipt,
        )

    action_sha256 = sha256_json(action)
    try:
        evaluation = evaluate_clinical_action_against_frozen_bank(
            run_id=run_id,
            bundle=episode.cohort.bundle,
            action=action,
            evaluator_adapter=evaluator_adapter,
            workspace=evaluator_workspace,
            shard_size=shard_size,
            maximum_workers=maximum_workers,
        )
        score = evaluation.score
    except Exception as error:
        receipt = ModelBenchRunReceipt.model_validate(
            {
                **common,
                'status': ModelBenchRunStatus.EVALUATOR_FAILED,
                'raw_submission_sha256': raw_submission_sha256,
                'validated_action_sha256': action_sha256,
                'applied_reward': -1.0,
                'failure_reason': _bounded_error(error),
                'finished_at': datetime.now(UTC),
                'duration_seconds': time.monotonic() - started_clock,
            }
        )
        receipt.validate_against(suite.manifest, system)
        return ModelBenchEpisodeRun(
            receipt=receipt,
            harness_result=harness_result,
            public_package=package,
            action=action,
            isolation_receipt=isolation_receipt,
        )

    receipt = ModelBenchRunReceipt.model_validate(
        {
            **common,
            'status': ModelBenchRunStatus.SUCCESS,
            'raw_submission_sha256': raw_submission_sha256,
            'validated_action_sha256': action_sha256,
            'score_sha256': sha256_json(score),
            'applied_reward': score.reward,
            'finished_at': datetime.now(UTC),
            'duration_seconds': time.monotonic() - started_clock,
        }
    )
    receipt.validate_against(suite.manifest, system)
    return ModelBenchEpisodeRun(
        receipt=receipt,
        harness_result=harness_result,
        public_package=package,
        action=action,
        score=score,
        isolation_receipt=isolation_receipt,
    )


def execute_harness_process(
    plan: HarnessExecutionPlan,
    request: HarnessRunRequest,
) -> HarnessProcessOutput:
    """Bounded shell-free local executor used by the transparent development tier."""

    process = run_process(
        plan.argv,
        cwd=plan.cwd,
        timeout_seconds=request.timeout_seconds,
        environment=deterministic_environment(),
        maximum_output_bytes=request.maximum_output_bytes,
    )
    submission_text = _read_submission(plan.submission_path, request.maximum_output_bytes)
    return HarnessProcessOutput(
        exit_code=process.exit_code,
        stdout=process.stdout.decode('utf-8', errors='replace'),
        stderr=process.stderr.decode('utf-8', errors='replace'),
        timed_out=process.timed_out,
        output_overflow=process.output_overflow,
        submission_text=submission_text,
    )


def _receipt_common(
    *,
    suite: GeneratedModelBenchSuite,
    episode: ModelBenchClinicalEpisode,
    system: ModelBenchSystemSpec,
    package: ModelBenchPublicPackage,
    harness_result: HarnessRunResult,
    process_output: HarnessProcessOutput,
    started_at: datetime,
    isolation_receipt: DockerIsolationExecutionReceipt | None,
) -> dict[str, object]:
    trace = {
        'harness_result': harness_result.model_dump(mode='json'),
        'process_stdout_sha256': sha256_bytes(process_output.stdout.encode('utf-8')),
        'process_stderr_sha256': sha256_bytes(process_output.stderr.encode('utf-8')),
        'isolation_receipt_sha256': sha256_json(isolation_receipt) if isolation_receipt is not None else None,
    }
    return {
        'run_id': harness_result.run_id,
        'suite_id': suite.manifest.suite_id,
        'suite_tier': suite.manifest.tier,
        'suite_manifest_sha256': sha256_json(suite.manifest),
        'episode_id': episode.spec.episode_id,
        'episode_manifest_sha256': episode.cohort.bundle.manifest_sha256,
        'public_package_sha256': package.package_sha256,
        'system_id': system.system_id,
        'system_spec_sha256': sha256_json(system),
        'requested_model': system.requested_model,
        'resolved_model': harness_result.model.resolved_model,
        'started_at': started_at,
        'exit_code': harness_result.exit_code,
        'trace_sha256': sha256_json(trace),
        'stdout_sha256': sha256_bytes(process_output.stdout.encode('utf-8')),
        'stderr_sha256': sha256_bytes(process_output.stderr.encode('utf-8')),
        'token_usage': _token_usage(harness_result),
        'isolation_receipt_sha256': sha256_json(isolation_receipt) if isolation_receipt is not None else None,
    }


def _failed_harness_status(result: HarnessRunResult) -> ModelBenchRunStatus:
    if result.status == HarnessRunStatus.TIMED_OUT:
        return ModelBenchRunStatus.TIMED_OUT
    if result.status == HarnessRunStatus.INVALID_OUTPUT and result.exit_code == 0 and result.raw_submission is not None:
        return ModelBenchRunStatus.INVALID_SUBMISSION
    return ModelBenchRunStatus.HARNESS_FAILED


def _schema_harness(kind: HarnessKind) -> ModelBenchHarness:
    return {
        HarnessKind.CODEX_CLI: ModelBenchHarness.CODEX,
        HarnessKind.CLAUDE_CODE: ModelBenchHarness.CLAUDE_CODE,
        HarnessKind.CURSOR_AGENT: ModelBenchHarness.CURSOR,
        HarnessKind.SCRIPTED: ModelBenchHarness.CUSTOM_COMMAND,
    }[kind]


def _token_usage(result: HarnessRunResult) -> ModelBenchTokenUsage:
    usage = result.usage or {}

    def integer(*names: str) -> int | None:
        for name in names:
            value = usage.get(name)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                return value
        return None

    return ModelBenchTokenUsage(
        input_tokens=integer('input_tokens', 'inputTokens'),
        output_tokens=integer('output_tokens', 'outputTokens'),
        cached_input_tokens=integer('cached_input_tokens', 'cache_read_input_tokens'),
    )


def _read_submission(path: Path, maximum_bytes: int) -> str | None:
    if not path.exists():
        return None
    if path.is_symlink():
        raise ValueError('harness submission cannot be a symlink')
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError('harness submission must be a regular file')
    if metadata.st_size > maximum_bytes:
        raise ValueError('harness submission exceeded its output limit')
    return path.read_text(encoding='utf-8')


def _prepare_empty_root(workspace: Path) -> None:
    workspace = Path(workspace)
    if not workspace.is_absolute():
        raise ValueError('ModelBench run workspace must be absolute')
    if workspace.is_symlink():
        raise ValueError('ModelBench run workspace cannot be a symlink')
    workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = workspace.lstat()
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError('ModelBench run workspace must be a directory')
    if hasattr(os, 'geteuid') and metadata.st_uid != os.geteuid():
        raise PermissionError('ModelBench run workspace must be owned by the current user')
    os.chmod(workspace, 0o700)
    if any(workspace.iterdir()):
        raise ValueError('ModelBench run workspace must be empty')


def _bounded_error(error: Exception) -> str:
    detail = ' '.join(str(error).split())
    return (detail or type(error).__name__)[:1_000]
