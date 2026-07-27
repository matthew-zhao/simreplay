"""Deterministic 5+20 operational rehearsal for the design-partner pilot.

The rehearsal deliberately uses two public-information-only baseline policies.
It exercises suite construction, action validation, simulator execution, result
storage, and the feasibility gate without pretending to be a model benchmark.
"""

from __future__ import annotations

import enum
import math
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from simreplay.canonical import canonical_json_bytes, sha256_json
from simreplay.clinical_action_evaluator import ClinicalEvaluationAdapter
from simreplay.modelbench_baselines import (
    BaselinePolicy,
    ModelBenchBaselineId,
    minimum_resource_policy,
    public_conservative_policy,
    strip_private_clinical_bundle,
)
from simreplay.modelbench_harness import HarnessKind, ScriptedHarnessAdapter
from simreplay.modelbench_matrix import (
    ModelBenchMatrixSelection,
    modelbench_matrix_episode_selection_sha256,
    select_modelbench_matrix_episode_ids,
)
from simreplay.modelbench_results import (
    ModelBenchResultStore,
    initialize_modelbench_result_store,
    open_modelbench_result_store,
)
from simreplay.modelbench_runner import (
    build_modelbench_system_spec,
    run_local_modelbench_episode,
)
from simreplay.modelbench_schema import (
    ModelBenchEvaluationRecord,
    ModelBenchRunStatus,
    ModelBenchSystemSpec,
    ModelBenchTier,
)
from simreplay.modelbench_suite import GeneratedModelBenchSuite, build_modelbench_suite
from simreplay.schema import SHA256_PATTERN, EngineDescriptor, StrictModel

PILOT_DRESS_REHEARSAL_VERSION = 'simreplay.pilot-dress-rehearsal.v0.1'
PILOT_DRESS_REHEARSAL_REPORT_FILENAME = 'pilot-dress-rehearsal-report.json'
_BASELINE_HARNESS_VERSION = 'simreplay.public-baseline-harness.v0.1'


class PilotDressRehearsalStage(str, enum.Enum):
    CONFORMANCE = 'conformance'
    FEASIBILITY = 'feasibility'


class PilotDressRehearsalSystemResult(StrictModel):
    """One baseline's selected-case accounting for one rehearsal stage."""

    schema_version: Literal['simreplay.pilot-dress-rehearsal.v0.1'] = PILOT_DRESS_REHEARSAL_VERSION
    stage: PilotDressRehearsalStage
    system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    policy_id: ModelBenchBaselineId
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    selected_episode_count: int = Field(gt=0)
    received_count: int = Field(ge=0)
    valid_count: int = Field(ge=0)
    invalid_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    selected_completion_rate: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    selected_validity_rate: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    mean_reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    mean_conservative_reward: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    record_set_sha256: str = Field(pattern=SHA256_PATTERN)
    result_directory: str = Field(min_length=1)

    @model_validator(mode='after')
    def validate_accounting(self) -> Self:
        if self.received_count > self.selected_episode_count:
            raise ValueError('received count cannot exceed selected episode count')
        if self.valid_count + self.invalid_count + self.failed_count != self.received_count:
            raise ValueError('selected result status counts do not match received count')
        expected_completion = self.received_count / self.selected_episode_count
        expected_validity = self.valid_count / self.selected_episode_count
        if not math.isclose(self.selected_completion_rate, expected_completion, abs_tol=1e-12):
            raise ValueError('selected completion rate does not match its counts')
        if not math.isclose(self.selected_validity_rate, expected_validity, abs_tol=1e-12):
            raise ValueError('selected validity rate does not match its counts')
        return self


class PilotDressRehearsalStageResult(StrictModel):
    """Frozen selection and both baseline results for one stage."""

    schema_version: Literal['simreplay.pilot-dress-rehearsal.v0.1'] = PILOT_DRESS_REHEARSAL_VERSION
    stage: PilotDressRehearsalStage
    suite_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_selection_sha256: str = Field(pattern=SHA256_PATTERN)
    selected_episode_ids: tuple[str, ...] = Field(min_length=1)
    systems: tuple[PilotDressRehearsalSystemResult, PilotDressRehearsalSystemResult]
    candidate_minus_reference_mean_reward: float = Field(ge=-2.0, le=2.0, allow_inf_nan=False)
    minimum_required_validity_rate: float = Field(default=0.95, ge=0.0, le=1.0, allow_inf_nan=False)
    gate_passed: bool

    @model_validator(mode='after')
    def validate_stage(self) -> Self:
        if any(result.stage != self.stage for result in self.systems):
            raise ValueError('system result stage does not match its stage container')
        if len({result.system_id for result in self.systems}) != 2:
            raise ValueError('dress rehearsal requires two distinct baseline systems')
        expected = self.systems[1].mean_reward - self.systems[0].mean_reward
        if not math.isclose(self.candidate_minus_reference_mean_reward, expected, abs_tol=1e-12):
            raise ValueError('paired mean reward difference is not candidate minus reference')
        expected_gate = all(
            result.selected_validity_rate >= self.minimum_required_validity_rate
            and result.received_count == len(self.selected_episode_ids)
            for result in self.systems
        )
        if self.gate_passed != expected_gate:
            raise ValueError('stage gate does not match the frozen completion and validity rule')
        return self


class PilotDressRehearsalReport(StrictModel):
    """Private development receipt for the deterministic operational rehearsal."""

    schema_version: Literal['simreplay.pilot-dress-rehearsal.v0.1'] = PILOT_DRESS_REHEARSAL_VERSION
    operation: Literal['pilot_dress_rehearsal'] = 'pilot_dress_rehearsal'
    status: Literal['pass', 'fail']
    engine: EngineDescriptor
    engine_descriptor_sha256: str = Field(pattern=SHA256_PATTERN)
    conformance: PilotDressRehearsalStageResult
    feasibility: PilotDressRehearsalStageResult
    overall_gate_passed: bool
    official_score_eligible: Literal[False] = False
    interpretation: Literal[
        'Deterministic public-baseline rehearsal; not a model benchmark or clinical validation.'
    ] = 'Deterministic public-baseline rehearsal; not a model benchmark or clinical validation.'

    @model_validator(mode='after')
    def validate_report(self) -> Self:
        if self.engine_descriptor_sha256 != sha256_json(self.engine):
            raise ValueError('engine descriptor digest does not match the embedded descriptor')
        expected = self.conformance.gate_passed and self.feasibility.gate_passed
        if self.overall_gate_passed != expected:
            raise ValueError('overall gate does not match both stage gates')
        if self.status != ('pass' if expected else 'fail'):
            raise ValueError('report status does not match the overall gate')
        return self


_POLICIES: tuple[tuple[str, ModelBenchBaselineId, BaselinePolicy], ...] = (
    (
        'public-conservative-baseline',
        ModelBenchBaselineId.PUBLIC_CONSERVATIVE,
        public_conservative_policy,
    ),
    (
        'minimum-resource-baseline',
        ModelBenchBaselineId.MINIMUM_RESOURCE,
        minimum_resource_policy,
    ),
)


def run_pilot_dress_rehearsal(
    *,
    output_directory: Path,
    evaluator_adapter: ClinicalEvaluationAdapter,
    engine_descriptor: EngineDescriptor,
    feasibility_episode_count: int = 20,
    shard_size: int = 128,
    maximum_workers: int = 4,
) -> PilotDressRehearsalReport:
    """Execute exactly five conformance cases and a cluster-balanced feasibility slice."""

    if feasibility_episode_count != 20:
        raise ValueError('the frozen design-partner rehearsal requires exactly 20 feasibility episodes')
    if shard_size < 1 or not 1 <= maximum_workers <= 16:
        raise ValueError('positive shard size and one to sixteen workers are required')
    root = _prepare_output_root(output_directory)
    systems = {system_id: _baseline_system(system_id, policy_id) for system_id, policy_id, _policy in _POLICIES}

    conformance_suite = build_modelbench_suite(
        ModelBenchTier.CONFORMANCE,
        engine_descriptor=engine_descriptor,
    )
    conformance = _run_stage(
        root=root,
        stage=PilotDressRehearsalStage.CONFORMANCE,
        suite=conformance_suite,
        selection=ModelBenchMatrixSelection.CONFORMANCE,
        selected_episode_ids=select_modelbench_matrix_episode_ids(
            conformance_suite.manifest,
            ModelBenchMatrixSelection.CONFORMANCE,
        ),
        systems=systems,
        evaluator_adapter=evaluator_adapter,
        engine_descriptor=engine_descriptor,
        shard_size=shard_size,
        maximum_workers=maximum_workers,
    )

    development_suite = build_modelbench_suite(
        ModelBenchTier.DEVELOPMENT,
        engine_descriptor=engine_descriptor,
    )
    feasibility_ids = select_modelbench_matrix_episode_ids(
        development_suite.manifest,
        ModelBenchMatrixSelection.PILOT,
        pilot_episode_count=feasibility_episode_count,
    )
    feasibility = _run_stage(
        root=root,
        stage=PilotDressRehearsalStage.FEASIBILITY,
        suite=development_suite,
        selection=ModelBenchMatrixSelection.PILOT,
        selected_episode_ids=feasibility_ids,
        systems=systems,
        evaluator_adapter=evaluator_adapter,
        engine_descriptor=engine_descriptor,
        shard_size=shard_size,
        maximum_workers=maximum_workers,
    )

    passed = conformance.gate_passed and feasibility.gate_passed
    report = PilotDressRehearsalReport(
        status='pass' if passed else 'fail',
        engine=engine_descriptor,
        engine_descriptor_sha256=sha256_json(engine_descriptor),
        conformance=conformance,
        feasibility=feasibility,
        overall_gate_passed=passed,
    )
    _write_report_once(root, report)
    return report


def _run_stage(
    *,
    root: Path,
    stage: PilotDressRehearsalStage,
    suite: GeneratedModelBenchSuite,
    selection: ModelBenchMatrixSelection,
    selected_episode_ids: tuple[str, ...],
    systems: Mapping[str, ModelBenchSystemSpec],
    evaluator_adapter: ClinicalEvaluationAdapter,
    engine_descriptor: EngineDescriptor,
    shard_size: int,
    maximum_workers: int,
) -> PilotDressRehearsalStageResult:
    system_results = []
    for system_id, policy_id, policy in _POLICIES:
        system = systems[system_id]
        result_store = _result_store(root, stage, suite, system)
        selected_set = frozenset(selected_episode_ids)
        existing = {
            record.receipt.episode_id
            for record in result_store.load_records()
            if record.receipt.episode_id in selected_set
        }
        for episode_id in selected_episode_ids:
            if episode_id in existing:
                continue
            episode = suite.build_episode(episode_id, engine_descriptor=engine_descriptor)
            public_bundle = strip_private_clinical_bundle(episode.cohort.bundle)
            baseline = policy(public_bundle)
            if baseline.metadata.policy_id != policy_id:
                raise RuntimeError('baseline policy identity drifted during the rehearsal')
            harness = ScriptedHarnessAdapter(
                baseline.action.model_dump(mode='json'),
                resolved_model=system.requested_model,
            )
            workspace = _next_attempt_workspace(root, stage, system_id, episode_id)
            result = run_local_modelbench_episode(
                suite=suite,
                episode=episode,
                system=system,
                harness=harness,
                evaluator_adapter=evaluator_adapter,
                workspace=workspace,
                shard_size=shard_size,
                maximum_workers=maximum_workers,
            )
            result_store.append(result.to_evaluation_record())
        system_results.append(
            _summarize_selected(
                stage=stage,
                policy_id=policy_id,
                selected_episode_ids=selected_episode_ids,
                store=result_store,
            )
        )

    reference, candidate = system_results
    gate_passed = all(
        result.received_count == len(selected_episode_ids) and result.selected_validity_rate >= 0.95
        for result in system_results
    )
    return PilotDressRehearsalStageResult(
        stage=stage,
        suite_id=suite.manifest.suite_id,
        suite_manifest_sha256=sha256_json(suite.manifest),
        episode_selection_sha256=modelbench_matrix_episode_selection_sha256(
            suite.manifest,
            selection,
            pilot_episode_count=len(selected_episode_ids),
        ),
        selected_episode_ids=selected_episode_ids,
        systems=(reference, candidate),
        candidate_minus_reference_mean_reward=candidate.mean_reward - reference.mean_reward,
        gate_passed=gate_passed,
    )


def _baseline_system(
    system_id: str,
    policy_id: ModelBenchBaselineId,
) -> ModelBenchSystemSpec:
    requested_model = f'simreplay-{policy_id.value}-v0.1'
    return build_modelbench_system_spec(
        system_id=system_id,
        harness=HarnessKind.SCRIPTED,
        harness_version=_BASELINE_HARNESS_VERSION,
        executable='<scripted-harness>',
        requested_model=requested_model,
        reasoning_effort=None,
        maximum_turns=1,
        maximum_turns_enforced=True,
        wall_timeout_seconds=60,
    )


def _result_store(
    root: Path,
    stage: PilotDressRehearsalStage,
    suite: GeneratedModelBenchSuite,
    system: ModelBenchSystemSpec,
) -> ModelBenchResultStore:
    result_directory = root / 'results' / stage.value / system.system_id
    result_directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if result_directory.exists():
        return open_modelbench_result_store(
            result_directory,
            expected_suite=suite.manifest,
            expected_system=system,
        )
    return initialize_modelbench_result_store(
        result_directory,
        suite.manifest,
        system,
    )


def _next_attempt_workspace(
    root: Path,
    stage: PilotDressRehearsalStage,
    system_id: str,
    episode_id: str,
) -> Path:
    episode_root = root / 'workspaces' / stage.value / system_id / episode_id
    episode_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    attempt = 1
    while (episode_root / f'attempt-{attempt:03d}').exists():
        attempt += 1
    return (episode_root / f'attempt-{attempt:03d}').resolve()


def _summarize_selected(
    *,
    stage: PilotDressRehearsalStage,
    policy_id: ModelBenchBaselineId,
    selected_episode_ids: tuple[str, ...],
    store: ModelBenchResultStore,
) -> PilotDressRehearsalSystemResult:
    selected_set = frozenset(selected_episode_ids)
    records = tuple(record for record in store.load_records() if record.receipt.episode_id in selected_set)
    by_episode = {record.receipt.episode_id: record for record in records}
    if len(by_episode) != len(records):
        raise ValueError('selected rehearsal results contain duplicate episode IDs')
    ordered = tuple(by_episode[episode_id] for episode_id in selected_episode_ids if episode_id in by_episode)
    valid = sum(record.receipt.status == ModelBenchRunStatus.SUCCESS for record in ordered)
    invalid = sum(record.receipt.status == ModelBenchRunStatus.INVALID_SUBMISSION for record in ordered)
    failed = len(ordered) - valid - invalid
    rewards = tuple(_record_reward(record) for record in ordered)
    conservative = tuple(
        record.clinical_score.conservative_reward
        for record in ordered
        if record.receipt.status == ModelBenchRunStatus.SUCCESS and record.clinical_score is not None
    )
    return PilotDressRehearsalSystemResult(
        stage=stage,
        system_id=store.system.system_id,
        policy_id=policy_id,
        system_spec_sha256=sha256_json(store.system),
        selected_episode_count=len(selected_episode_ids),
        received_count=len(ordered),
        valid_count=valid,
        invalid_count=invalid,
        failed_count=failed,
        selected_completion_rate=len(ordered) / len(selected_episode_ids),
        selected_validity_rate=valid / len(selected_episode_ids),
        mean_reward=sum(rewards) / len(selected_episode_ids),
        mean_conservative_reward=(sum(conservative) / len(conservative) if conservative else None),
        record_set_sha256=sha256_json(
            {
                'selected_episode_ids': selected_episode_ids,
                'records': [record.model_dump(mode='json') for record in ordered],
            }
        ),
        result_directory=str(store.root),
    )


def _record_reward(record: ModelBenchEvaluationRecord) -> float:
    if record.receipt.status != ModelBenchRunStatus.SUCCESS:
        return -1.0
    if record.clinical_score is None:
        raise ValueError('successful ModelBench record lost its typed clinical score')
    return record.clinical_score.reward


def _prepare_output_root(path: Path) -> Path:
    root = path.expanduser().absolute()
    if not root.is_absolute():
        raise ValueError('pilot dress rehearsal output directory must be absolute')
    if root.is_symlink():
        raise ValueError('pilot dress rehearsal output directory cannot be a symlink')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not root.is_dir():
        raise ValueError('pilot dress rehearsal output path must be a directory')
    os.chmod(root, 0o700)
    report_path = root / PILOT_DRESS_REHEARSAL_REPORT_FILENAME
    if report_path.exists():
        raise ValueError('pilot dress rehearsal is already complete in this output directory')
    return root


def _write_report_once(
    root: Path,
    report: PilotDressRehearsalReport,
) -> None:
    payload = canonical_json_bytes(report) + b'\n'
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    root_descriptor = os.open(
        root,
        os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0),
    )
    file_descriptor: int | None = None
    try:
        file_descriptor = os.open(
            PILOT_DRESS_REHEARSAL_REPORT_FILENAME,
            flags,
            0o600,
            dir_fd=root_descriptor,
        )
        offset = 0
        while offset < len(payload):
            written = os.write(file_descriptor, payload[offset:])
            if written <= 0:  # pragma: no cover - defensive filesystem failure
                raise OSError('pilot dress rehearsal report write made no progress')
            offset += written
        os.fsync(file_descriptor)
        os.fchmod(file_descriptor, 0o400)
    finally:
        if file_descriptor is not None:
            os.close(file_descriptor)
        os.close(root_descriptor)
