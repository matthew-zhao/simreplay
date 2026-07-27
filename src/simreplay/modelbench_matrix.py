"""Resumable local matrix scheduling for transparent or controller-private tiers.

The controller deliberately delegates every scientific run to the existing
``simreplay modelbench-run`` command.  It only owns scheduling, fresh workspace
allocation, bounded controller logs, and append-only progress receipts.
"""

from __future__ import annotations

import enum
import fcntl
import os
import re
import stat
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from simreplay.canonical import canonical_json_bytes, sha256_bytes, sha256_file, sha256_json
from simreplay.engine import ProcessResult, run_process
from simreplay.modelbench_isolation import DockerIsolationContract
from simreplay.modelbench_private import (
    ModelBenchSuiteBankMode,
    read_owner_only_modelbench_suite_root,
    require_path_outside,
)
from simreplay.modelbench_results import ModelBenchResultStore, open_modelbench_result_store
from simreplay.modelbench_schema import (
    ModelBenchHarness,
    ModelBenchSuiteManifest,
    ModelBenchTier,
)
from simreplay.schema import SHA256_PATTERN, StrictModel

MODELBENCH_MATRIX_DEFINITION_VERSION = 'simreplay.modelbench-matrix-definition.v0.1'
MODELBENCH_MATRIX_PLAN_VERSION = 'simreplay.modelbench-matrix-plan.v0.2'
MODELBENCH_MATRIX_EVENT_VERSION = 'simreplay.modelbench-matrix-controller-event.v0.2'
MODELBENCH_MATRIX_SUMMARY_VERSION = 'simreplay.modelbench-matrix-summary.v0.2'
MODELBENCH_MATRIX_PILOT_SELECTION_VERSION = 'simreplay.modelbench-matrix-pilot-selection.v0.1'

_DEFINITION_MAXIMUM_BYTES = 1024 * 1024
_SUBPROCESS_MAXIMUM_OUTPUT_BYTES = 16 * 1024 * 1024
_ENVIRONMENT_NAME = re.compile(r'^[A-Z_][A-Z0-9_]*$')
_SAFE_ID = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')

_REQUIRED_SINGLE_ARGUMENTS = frozenset({'--harness', '--model', '--system-id'})
_OPTIONAL_SINGLE_ARGUMENTS = frozenset(
    {
        '--harness-version',
        '--executable',
        '--isolation-contract',
        '--docker-executable',
        '--reasoning-effort',
        '--maximum-turns',
        '--timeout-seconds',
        '--shard-size',
        '--workers',
    }
)
_REPEATABLE_ARGUMENTS = frozenset({'--worker-env', '--allow-resolved-model'})
_ALLOWED_SYSTEM_ARGUMENTS = _REQUIRED_SINGLE_ARGUMENTS | _OPTIONAL_SINGLE_ARGUMENTS | _REPEATABLE_ARGUMENTS
_CONTROLLER_MANAGED_ARGUMENTS = frozenset({'--tier', '--episode', '--workspace', '--result-dir', '--image'})
_PRIVATE_CONTROLLER_ARGUMENTS = frozenset(
    {
        '--suite-secret-root-file',
        '--expected-suite-manifest-sha256',
        '--expected-docker-executable-sha256',
        '--expected-isolation-contract-sha256',
    }
)


class ModelBenchMatrixSelection(str, enum.Enum):
    """Published transparent run sizes understood by the controller."""

    CONFORMANCE = 'conformance'
    PILOT = 'pilot'
    FULL = 'full'


class ModelBenchMatrixSystem(StrictModel):
    """One exact, credential-free ``modelbench-run`` argument declaration.

    Authentication remains ambient operator state or named isolated-worker
    environment variables.  Values for those variables are never represented
    in this schema.
    """

    system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    modelbench_run_arguments: tuple[str, ...] = Field(min_length=6, max_length=128)

    @model_validator(mode='after')
    def validate_arguments(self) -> Self:
        parsed = _parse_system_arguments(self.modelbench_run_arguments)
        if parsed['--system-id'] != [self.system_id]:
            raise ValueError('matrix system ID must exactly match its --system-id argument')
        return self

    @property
    def harness(self) -> str:
        return _single_system_argument(self.modelbench_run_arguments, '--harness')

    @property
    def requested_model(self) -> str:
        return _single_system_argument(self.modelbench_run_arguments, '--model')

    @property
    def reasoning_effort(self) -> str | None:
        return _optional_system_argument(self.modelbench_run_arguments, '--reasoning-effort')


class ModelBenchMatrixDefinition(StrictModel):
    """Content-hashable ordered list of systems to compare."""

    schema_version: Literal['simreplay.modelbench-matrix-definition.v0.1'] = MODELBENCH_MATRIX_DEFINITION_VERSION
    matrix_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    systems: tuple[ModelBenchMatrixSystem, ...] = Field(min_length=1, max_length=64)

    @model_validator(mode='after')
    def validate_systems(self) -> Self:
        system_ids = [system.system_id for system in self.systems]
        if len(system_ids) != len(set(system_ids)):
            raise ValueError('ModelBench matrix system IDs must be unique')
        arguments = [system.modelbench_run_arguments for system in self.systems]
        if len(arguments) != len(set(arguments)):
            raise ValueError('ModelBench matrix system argument declarations must be unique')
        return self


class ModelBenchMatrixSystemPlan(StrictModel):
    system: ModelBenchMatrixSystem
    system_arguments_sha256: str = Field(pattern=SHA256_PATTERN)
    isolation_contract_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    result_directory: Path
    selected_episode_ids: tuple[str, ...] = Field(min_length=1)
    recorded_episode_ids: tuple[str, ...]
    pending_episode_ids: tuple[str, ...]

    @model_validator(mode='after')
    def validate_progress(self) -> Self:
        if not self.result_directory.is_absolute():
            raise ValueError('ModelBench matrix result directories must be absolute')
        if self.system_arguments_sha256 != sha256_json(self.system.modelbench_run_arguments):
            raise ValueError('ModelBench matrix system argument hash does not match its frozen arguments')
        selected = set(self.selected_episode_ids)
        recorded = set(self.recorded_episode_ids)
        pending = set(self.pending_episode_ids)
        if recorded & pending or recorded | pending != selected:
            raise ValueError('recorded and pending matrix episodes must partition the selection')
        if tuple(item for item in self.selected_episode_ids if item in recorded) != self.recorded_episode_ids:
            raise ValueError('recorded matrix episodes must retain suite order')
        if tuple(item for item in self.selected_episode_ids if item in pending) != self.pending_episode_ids:
            raise ValueError('pending matrix episodes must retain suite order')
        return self


class ModelBenchMatrixPlan(StrictModel):
    schema_version: Literal['simreplay.modelbench-matrix-plan.v0.2'] = MODELBENCH_MATRIX_PLAN_VERSION
    matrix_definition: ModelBenchMatrixDefinition
    matrix_definition_sha256: str = Field(pattern=SHA256_PATTERN)
    selection: ModelBenchMatrixSelection
    pilot_episode_count: int = Field(ge=1, le=200)
    pilot_selection_version: Literal['simreplay.modelbench-matrix-pilot-selection.v0.1'] = (
        MODELBENCH_MATRIX_PILOT_SELECTION_VERSION
    )
    episode_selection_sha256: str = Field(pattern=SHA256_PATTERN)
    suite: ModelBenchSuiteManifest
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    suite_bank_mode: ModelBenchSuiteBankMode = ModelBenchSuiteBankMode.TRANSPARENT
    suite_secret_root_file: Path | None = None
    suite_bank_configuration_sha256: str = Field(pattern=SHA256_PATTERN)
    controller_docker_executable: Path | None = None
    controller_docker_executable_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    image: str = Field(min_length=1)
    controller_directory: Path
    maximum_parallel_systems: int = Field(ge=1, le=16)
    systems: tuple[ModelBenchMatrixSystemPlan, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_plan(self) -> Self:
        if self.matrix_definition_sha256 != sha256_json(self.matrix_definition):
            raise ValueError('ModelBench matrix definition hash does not match its content')
        if self.suite_manifest_sha256 != sha256_json(self.suite):
            raise ValueError('ModelBench matrix suite hash does not match its manifest')
        if self.suite_bank_configuration_sha256 != modelbench_suite_bank_configuration_sha256(
            self.suite,
            mode=self.suite_bank_mode,
            suite_secret_root_file=self.suite_secret_root_file,
            controller_docker_executable=self.controller_docker_executable,
            controller_docker_executable_sha256=self.controller_docker_executable_sha256,
        ):
            raise ValueError('ModelBench matrix suite-bank configuration hash does not match its metadata')
        if self.suite_bank_mode == ModelBenchSuiteBankMode.TRANSPARENT:
            if (
                self.suite_secret_root_file is not None
                or self.controller_docker_executable is not None
                or self.controller_docker_executable_sha256 is not None
            ):
                raise ValueError('transparent ModelBench matrices cannot bind private controller files')
            if any(system.isolation_contract_sha256 is not None for system in self.systems):
                raise ValueError('transparent ModelBench plans cannot claim private isolation bindings')
        else:
            if self.suite_secret_root_file is None or not self.suite_secret_root_file.is_absolute():
                raise ValueError('controller-private ModelBench matrices require an absolute suite-root path')
            if self.controller_docker_executable is None or not self.controller_docker_executable.is_absolute():
                raise ValueError('controller-private ModelBench matrices require an absolute Docker executable')
            if self.controller_docker_executable_sha256 is None:
                raise ValueError('controller-private ModelBench matrices require a Docker executable hash')
            if any(system.isolation_contract_sha256 is None for system in self.systems):
                raise ValueError('controller-private ModelBench systems require isolation-contract commitments')
        if not self.controller_directory.is_absolute():
            raise ValueError('ModelBench matrix controller directory must be absolute')
        expected_ids = tuple(system.system_id for system in self.matrix_definition.systems)
        actual_ids = tuple(system.system.system_id for system in self.systems)
        if actual_ids != expected_ids:
            raise ValueError('ModelBench matrix plan must retain the frozen system order')
        expected_result_directories = tuple(
            _matrix_system_result_directory(
                self.controller_directory,
                self.suite,
                system,
            )
            for system in self.matrix_definition.systems
        )
        actual_result_directories = tuple(system.result_directory for system in self.systems)
        if actual_result_directories != expected_result_directories:
            raise ValueError('ModelBench matrix result directories must bind the suite and exact system arguments')
        expected_selection = select_modelbench_matrix_episode_ids(
            self.suite,
            self.selection,
            pilot_episode_count=self.pilot_episode_count,
        )
        if any(system.selected_episode_ids != expected_selection for system in self.systems):
            raise ValueError('ModelBench matrix system plans do not match the frozen episode selection')
        if self.episode_selection_sha256 != modelbench_matrix_episode_selection_sha256(
            self.suite,
            self.selection,
            pilot_episode_count=self.pilot_episode_count,
        ):
            raise ValueError('ModelBench matrix episode selection hash does not match its content')
        return self

    @property
    def selected_episode_ids(self) -> tuple[str, ...]:
        return self.systems[0].selected_episode_ids

    @property
    def pending_run_count(self) -> int:
        return sum(len(system.pending_episode_ids) for system in self.systems)


class ModelBenchMatrixControllerEvent(StrictModel):
    """One append-only, credential-free local controller event."""

    schema_version: Literal['simreplay.modelbench-matrix-controller-event.v0.2'] = MODELBENCH_MATRIX_EVENT_VERSION
    controller_run_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    sequence_number: int = Field(gt=0)
    occurred_at: datetime
    event: Literal[
        'matrix_started',
        'episode_started',
        'episode_finished',
        'system_finished',
        'matrix_finished',
    ]
    matrix_definition_sha256: str = Field(pattern=SHA256_PATTERN)
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    suite_bank_mode: ModelBenchSuiteBankMode
    suite_bank_configuration_sha256: str = Field(pattern=SHA256_PATTERN)
    selection: ModelBenchMatrixSelection
    episode_selection_sha256: str = Field(pattern=SHA256_PATTERN)
    system_id: str | None = Field(default=None, pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    system_arguments_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    isolation_contract_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    episode_id: str | None = Field(default=None, pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    attempt_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')
    result_directory: Path | None = None
    workspace: Path | None = None
    argv: tuple[str, ...] | None = None
    stdout_log: Path | None = None
    stderr_log: Path | None = None
    stdout_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    stderr_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    exit_code: int | None = None
    timed_out: bool | None = None
    output_overflow: bool | None = None
    duration_seconds: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    recorded_episode_count: int | None = Field(default=None, ge=0)
    pending_episode_count: int | None = Field(default=None, ge=0)
    controller_failure: str | None = Field(default=None, min_length=1, max_length=2048)

    @model_validator(mode='after')
    def validate_event_shape(self) -> Self:
        if self.occurred_at.tzinfo is None or self.occurred_at.utcoffset() is None:
            raise ValueError('ModelBench matrix event timestamps must be timezone-aware')
        path_values = (self.result_directory, self.workspace, self.stdout_log, self.stderr_log)
        if any(path is not None and not path.is_absolute() for path in path_values):
            raise ValueError('ModelBench matrix event paths must be absolute')
        if self.event in {'episode_started', 'episode_finished'}:
            required = (self.system_id, self.system_arguments_sha256, self.episode_id, self.attempt_id, self.argv)
            if any(value is None for value in required):
                raise ValueError('episode controller events require system, episode, attempt, and argv bindings')
        if self.event == 'episode_finished':
            logs = (self.stdout_log, self.stderr_log, self.stdout_sha256, self.stderr_sha256, self.duration_seconds)
            if any(value is None for value in logs):
                raise ValueError('finished episode controller events require bounded log receipts')
        return self


class ModelBenchMatrixExecutionSummary(StrictModel):
    schema_version: Literal['simreplay.modelbench-matrix-summary.v0.2'] = MODELBENCH_MATRIX_SUMMARY_VERSION
    controller_run_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    matrix_definition_sha256: str = Field(pattern=SHA256_PATTERN)
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    suite_bank_mode: ModelBenchSuiteBankMode
    suite_bank_configuration_sha256: str = Field(pattern=SHA256_PATTERN)
    selection: ModelBenchMatrixSelection
    episode_selection_sha256: str = Field(pattern=SHA256_PATTERN)
    selected_episode_count: int = Field(gt=0)
    system_count: int = Field(gt=0)
    already_recorded_count: int = Field(ge=0)
    attempted_count: int = Field(ge=0)
    newly_recorded_count: int = Field(ge=0)
    controller_failure_count: int = Field(ge=0)
    complete_for_selection: bool
    controller_events: Path
    official_score_eligible: Literal[False] = False


ProcessRunner = Callable[..., ProcessResult]


def load_modelbench_matrix_definition(path: Path) -> ModelBenchMatrixDefinition:
    """Load a bounded, no-follow system declaration from disk."""

    payload = _read_bounded_regular_file(path, maximum_bytes=_DEFINITION_MAXIMUM_BYTES)
    try:
        return ModelBenchMatrixDefinition.model_validate_json(payload)
    except Exception as error:
        raise ValueError('invalid ModelBench matrix system definition') from error


def select_modelbench_matrix_episode_ids(
    suite: ModelBenchSuiteManifest,
    selection: ModelBenchMatrixSelection,
    *,
    pilot_episode_count: int = 20,
) -> tuple[str, ...]:
    """Select a deterministic transparent suite slice.

    The pilot round-robins over scientific clusters in manifest order before
    taking a second member from any cluster.  This maximizes anchor breadth for
    a short paid run without pretending that a pilot is a full suite score.
    """

    if not 1 <= pilot_episode_count <= 200:
        raise ValueError('ModelBench pilot episode count must be between one and 200')
    if selection == ModelBenchMatrixSelection.CONFORMANCE:
        if suite.tier != ModelBenchTier.CONFORMANCE:
            raise ValueError('conformance matrix selection requires a conformance suite')
        return tuple(entry.episode_id for entry in suite.episodes)
    if suite.tier != ModelBenchTier.DEVELOPMENT:
        raise ValueError('pilot and full matrix selections require a development suite')
    if selection == ModelBenchMatrixSelection.FULL:
        return tuple(entry.episode_id for entry in suite.episodes)
    if pilot_episode_count > suite.episode_count:
        raise ValueError('ModelBench pilot cannot exceed its development suite')

    by_cluster: OrderedDict[str, list[str]] = OrderedDict()
    for entry in suite.episodes:
        by_cluster.setdefault(entry.scientific_cluster_id, []).append(entry.episode_id)
    selected: list[str] = []
    depth = 0
    while len(selected) < pilot_episode_count:
        added = False
        for episodes in by_cluster.values():
            if depth < len(episodes):
                selected.append(episodes[depth])
                added = True
                if len(selected) == pilot_episode_count:
                    return tuple(selected)
        if not added:  # pragma: no cover - suite schema and count bound make this unreachable
            raise RuntimeError('ModelBench pilot selection exhausted its suite unexpectedly')
        depth += 1
    return tuple(selected)


def modelbench_matrix_episode_selection_sha256(
    suite: ModelBenchSuiteManifest,
    selection: ModelBenchMatrixSelection,
    *,
    pilot_episode_count: int = 20,
) -> str:
    """Commit the suite slice and the versioned pilot-selection rule."""

    episode_ids = select_modelbench_matrix_episode_ids(
        suite,
        selection,
        pilot_episode_count=pilot_episode_count,
    )
    return sha256_json(
        {
            'schema_version': MODELBENCH_MATRIX_PILOT_SELECTION_VERSION,
            'suite_manifest_sha256': sha256_json(suite),
            'selection': selection.value,
            'pilot_episode_count': pilot_episode_count if selection == ModelBenchMatrixSelection.PILOT else None,
            'episode_ids': episode_ids,
        }
    )


def modelbench_suite_bank_configuration_sha256(
    suite: ModelBenchSuiteManifest,
    *,
    mode: ModelBenchSuiteBankMode,
    suite_secret_root_file: Path | None,
    controller_docker_executable: Path | None,
    controller_docker_executable_sha256: str | None,
) -> str:
    """Commit private-mode metadata without hashing or persisting secret bytes."""

    return sha256_json(
        {
            'schema_version': 'simreplay.modelbench-suite-bank-configuration.v0.1',
            'suite_manifest_sha256': sha256_json(suite),
            'mode': mode.value,
            'suite_secret_root_file': (str(suite_secret_root_file) if suite_secret_root_file is not None else None),
            'controller_docker_executable': (
                str(controller_docker_executable) if controller_docker_executable is not None else None
            ),
            'controller_docker_executable_sha256': controller_docker_executable_sha256,
        }
    )


def build_modelbench_matrix_plan(
    definition: ModelBenchMatrixDefinition,
    suite: ModelBenchSuiteManifest,
    *,
    selection: ModelBenchMatrixSelection,
    controller_directory: Path,
    image: str,
    pilot_episode_count: int = 20,
    maximum_parallel_systems: int = 1,
    suite_secret_root_file: Path | None = None,
    controller_docker_executable: Path | None = None,
    controller_docker_executable_sha256: str | None = None,
) -> ModelBenchMatrixPlan:
    """Build a read-only plan, validating any existing result stores for resume."""

    if not 1 <= maximum_parallel_systems <= 16:
        raise ValueError('ModelBench matrix parallel system count must be between one and sixteen')
    controller_directory = _absolute_without_final_resolution(controller_directory)
    if suite_secret_root_file is None:
        suite_bank_mode = ModelBenchSuiteBankMode.TRANSPARENT
        if controller_docker_executable is not None or controller_docker_executable_sha256 is not None:
            raise ValueError('controller Docker bindings require a controller-private suite root')
        suite_root_path = None
    else:
        suite_bank_mode = ModelBenchSuiteBankMode.CONTROLLER_PRIVATE
        suite_root_path = _absolute_without_final_resolution(suite_secret_root_file)
        read_owner_only_modelbench_suite_root(suite_root_path)
        require_path_outside(
            suite_root_path,
            (('matrix controller directory', controller_directory),),
        )
        if controller_docker_executable is None or controller_docker_executable_sha256 is None:
            raise ValueError('controller-private ModelBench matrices require a frozen controller Docker executable')
        controller_docker_executable = _absolute_without_final_resolution(controller_docker_executable)
        _validate_controller_docker_executable(
            controller_docker_executable,
            expected_sha256=controller_docker_executable_sha256,
        )
    selected = select_modelbench_matrix_episode_ids(
        suite,
        selection,
        pilot_episode_count=pilot_episode_count,
    )
    systems: list[ModelBenchMatrixSystemPlan] = []
    for system in definition.systems:
        isolation_contract_sha256 = (
            _private_system_isolation_contract_sha256(system)
            if suite_bank_mode == ModelBenchSuiteBankMode.CONTROLLER_PRIVATE
            else None
        )
        system_arguments_sha256 = sha256_json(system.modelbench_run_arguments)
        result_directory = _matrix_system_result_directory(controller_directory, suite, system)
        recorded = _recorded_selected_episodes(
            result_directory,
            suite,
            system,
            selected,
            expected_isolation_contract_sha256=isolation_contract_sha256,
            expected_isolation_controller_executable_sha256=controller_docker_executable_sha256,
        )
        recorded_set = set(recorded)
        pending = tuple(episode_id for episode_id in selected if episode_id not in recorded_set)
        systems.append(
            ModelBenchMatrixSystemPlan(
                system=system,
                system_arguments_sha256=system_arguments_sha256,
                isolation_contract_sha256=isolation_contract_sha256,
                result_directory=result_directory,
                selected_episode_ids=selected,
                recorded_episode_ids=recorded,
                pending_episode_ids=pending,
            )
        )
    return ModelBenchMatrixPlan(
        matrix_definition=definition,
        matrix_definition_sha256=sha256_json(definition),
        selection=selection,
        pilot_episode_count=pilot_episode_count,
        episode_selection_sha256=modelbench_matrix_episode_selection_sha256(
            suite,
            selection,
            pilot_episode_count=pilot_episode_count,
        ),
        suite=suite,
        suite_manifest_sha256=sha256_json(suite),
        suite_bank_mode=suite_bank_mode,
        suite_secret_root_file=suite_root_path,
        suite_bank_configuration_sha256=modelbench_suite_bank_configuration_sha256(
            suite,
            mode=suite_bank_mode,
            suite_secret_root_file=suite_root_path,
            controller_docker_executable=controller_docker_executable,
            controller_docker_executable_sha256=controller_docker_executable_sha256,
        ),
        controller_docker_executable=controller_docker_executable,
        controller_docker_executable_sha256=controller_docker_executable_sha256,
        image=image,
        controller_directory=controller_directory,
        maximum_parallel_systems=maximum_parallel_systems,
        systems=tuple(systems),
    )


def modelbench_matrix_commands(
    plan: ModelBenchMatrixPlan,
    *,
    simreplay_executable: Path,
) -> tuple[tuple[str, ...], ...]:
    """Render the exact pending shell-free commands without allocating workspaces."""

    executable = _absolute_without_final_resolution(simreplay_executable)
    commands: list[tuple[str, ...]] = []
    for system_plan in plan.systems:
        for episode_id in system_plan.pending_episode_ids:
            placeholder = plan.controller_directory / 'runs' / '<fresh-controller-run>' / 'workspaces'
            workspace = placeholder / system_plan.system.system_id / f'{episode_id}.<fresh-attempt>'
            commands.append(
                _modelbench_run_argv(
                    executable,
                    plan,
                    system_plan,
                    episode_id=episode_id,
                    workspace=workspace,
                )
            )
    return tuple(commands)


def execute_modelbench_matrix(
    plan: ModelBenchMatrixPlan,
    *,
    simreplay_executable: Path,
    controller_timeout_seconds: float = 7200.0,
    process_runner: ProcessRunner = run_process,
    environment: Mapping[str, str] | None = None,
) -> ModelBenchMatrixExecutionSummary:
    """Execute missing episodes, parallelizing systems but never a result store.

    A nonzero controller subprocess stops that system immediately.  The caller
    can correct the problem and invoke the same matrix again; validated result
    stores determine the resume point.  Harness-level failures are still valid
    episode records and are therefore not retried by the controller.
    """

    if controller_timeout_seconds <= 0:
        raise ValueError('ModelBench matrix controller timeout must be positive')
    executable = _absolute_without_final_resolution(simreplay_executable)
    if not executable.is_file() or executable.is_symlink():
        raise ValueError('ModelBench matrix simreplay executable must be a regular, non-symlink file')
    environment = dict(os.environ if environment is None else environment)
    controller = _prepare_controller_directory(plan.controller_directory)
    with _exclusive_controller_lock(controller):
        _prepare_existing_or_new_directory(
            controller / 'results' / f'{plan.suite.suite_id}.{plan.suite_manifest_sha256}',
            label='suite result directory',
        )
        refreshed = build_modelbench_matrix_plan(
            plan.matrix_definition,
            plan.suite,
            selection=plan.selection,
            controller_directory=controller,
            image=plan.image,
            pilot_episode_count=plan.pilot_episode_count,
            maximum_parallel_systems=plan.maximum_parallel_systems,
            suite_secret_root_file=plan.suite_secret_root_file,
            controller_docker_executable=plan.controller_docker_executable,
            controller_docker_executable_sha256=plan.controller_docker_executable_sha256,
        )
        controller_run_id = uuid.uuid4().hex
        run_root = _make_exclusive_directory(controller / 'runs', controller_run_id)
        workspaces_root = _make_exclusive_directory(run_root, 'workspaces')
        logs_root = _make_exclusive_directory(run_root, 'logs')
        event_writer = _ControllerEventWriter(
            run_root / 'events.jsonl',
            controller_run_id=controller_run_id,
            plan=refreshed,
        )
        event_writer.write(
            event='matrix_started',
            recorded_episode_count=sum(len(system.recorded_episode_ids) for system in refreshed.systems),
            pending_episode_count=refreshed.pending_run_count,
        )

        summaries: list[_SystemExecution] = []
        try:
            with ThreadPoolExecutor(max_workers=refreshed.maximum_parallel_systems) as executor:
                futures = [
                    executor.submit(
                        _execute_system,
                        refreshed,
                        system_plan,
                        executable=executable,
                        workspaces_root=workspaces_root,
                        logs_root=logs_root,
                        event_writer=event_writer,
                        controller_timeout_seconds=controller_timeout_seconds,
                        process_runner=process_runner,
                        environment=environment,
                    )
                    for system_plan in refreshed.systems
                ]
                for future in as_completed(futures):
                    summaries.append(future.result())
            attempted_count = sum(summary.attempted_count for summary in summaries)
            newly_recorded_count = sum(summary.newly_recorded_count for summary in summaries)
            controller_failure_count = sum(summary.controller_failure_count for summary in summaries)
            final_plan = build_modelbench_matrix_plan(
                refreshed.matrix_definition,
                refreshed.suite,
                selection=refreshed.selection,
                controller_directory=controller,
                image=refreshed.image,
                pilot_episode_count=refreshed.pilot_episode_count,
                maximum_parallel_systems=refreshed.maximum_parallel_systems,
                suite_secret_root_file=refreshed.suite_secret_root_file,
                controller_docker_executable=refreshed.controller_docker_executable,
                controller_docker_executable_sha256=refreshed.controller_docker_executable_sha256,
            )
            complete = final_plan.pending_run_count == 0
            event_writer.write(
                event='matrix_finished',
                recorded_episode_count=sum(len(system.recorded_episode_ids) for system in final_plan.systems),
                pending_episode_count=final_plan.pending_run_count,
                controller_failure=(
                    f'{controller_failure_count} controller subprocesses failed; resume after correction'
                    if controller_failure_count
                    else None
                ),
            )
            return ModelBenchMatrixExecutionSummary(
                controller_run_id=controller_run_id,
                matrix_definition_sha256=refreshed.matrix_definition_sha256,
                suite_manifest_sha256=refreshed.suite_manifest_sha256,
                suite_bank_mode=refreshed.suite_bank_mode,
                suite_bank_configuration_sha256=refreshed.suite_bank_configuration_sha256,
                selection=refreshed.selection,
                episode_selection_sha256=refreshed.episode_selection_sha256,
                selected_episode_count=len(refreshed.selected_episode_ids),
                system_count=len(refreshed.systems),
                already_recorded_count=sum(len(system.recorded_episode_ids) for system in refreshed.systems),
                attempted_count=attempted_count,
                newly_recorded_count=newly_recorded_count,
                controller_failure_count=controller_failure_count,
                complete_for_selection=complete,
                controller_events=event_writer.path,
            )
        finally:
            event_writer.close()


class _SystemExecution(StrictModel):
    attempted_count: int = Field(ge=0)
    newly_recorded_count: int = Field(ge=0)
    controller_failure_count: int = Field(ge=0)


def _execute_system(
    plan: ModelBenchMatrixPlan,
    system_plan: ModelBenchMatrixSystemPlan,
    *,
    executable: Path,
    workspaces_root: Path,
    logs_root: Path,
    event_writer: _ControllerEventWriter,
    controller_timeout_seconds: float,
    process_runner: ProcessRunner,
    environment: Mapping[str, str],
) -> _SystemExecution:
    system_workspace_root = _make_exclusive_directory(workspaces_root, system_plan.system.system_id)
    system_log_root = _make_exclusive_directory(logs_root, system_plan.system.system_id)
    attempted = 0
    newly_recorded = 0
    failures = 0
    for episode_id in system_plan.pending_episode_ids:
        attempt_id = uuid.uuid4().hex
        workspace = _make_exclusive_directory(
            system_workspace_root,
            f'{episode_id}.{attempt_id}',
        )
        argv = _modelbench_run_argv(
            executable,
            plan,
            system_plan,
            episode_id=episode_id,
            workspace=workspace,
        )
        stdout_path = system_log_root / f'{episode_id}.{attempt_id}.stdout.log'
        stderr_path = system_log_root / f'{episode_id}.{attempt_id}.stderr.log'
        event_writer.write(
            event='episode_started',
            system_plan=system_plan,
            episode_id=episode_id,
            attempt_id=attempt_id,
            workspace=workspace,
            argv=argv,
        )
        started = time.monotonic()
        controller_failure: str | None = None
        try:
            process = process_runner(
                argv,
                cwd=plan.controller_directory,
                timeout_seconds=controller_timeout_seconds,
                environment=environment,
                maximum_output_bytes=_SUBPROCESS_MAXIMUM_OUTPUT_BYTES,
            )
        except Exception as error:  # controller errors must remain retryable, not synthetic score records
            process = ProcessResult(
                argv=argv,
                exit_code=None,
                stdout=b'',
                stderr=str(error).encode('utf-8', errors='replace')[:_SUBPROCESS_MAXIMUM_OUTPUT_BYTES],
                timed_out=False,
                output_overflow=False,
            )
            controller_failure = _bounded_controller_failure(error)
        duration = time.monotonic() - started
        _write_exclusive_file(stdout_path, process.stdout)
        _write_exclusive_file(stderr_path, process.stderr)
        attempted += 1

        if controller_failure is None:
            if process.timed_out:
                controller_failure = 'modelbench-run exceeded the controller timeout'
            elif process.output_overflow:
                controller_failure = 'modelbench-run exceeded the controller log bound'
            elif process.exit_code != 0:
                controller_failure = f'modelbench-run exited with status {process.exit_code}'
            else:
                try:
                    recorded = _recorded_selected_episodes(
                        system_plan.result_directory,
                        plan.suite,
                        system_plan.system,
                        system_plan.selected_episode_ids,
                        expected_isolation_contract_sha256=system_plan.isolation_contract_sha256,
                        expected_isolation_controller_executable_sha256=(plan.controller_docker_executable_sha256),
                    )
                    if episode_id not in recorded:
                        raise RuntimeError('successful modelbench-run did not append its episode record')
                except Exception as error:
                    controller_failure = _bounded_controller_failure(error)
        if controller_failure is None:
            newly_recorded += 1
        else:
            failures += 1

        event_writer.write(
            event='episode_finished',
            system_plan=system_plan,
            episode_id=episode_id,
            attempt_id=attempt_id,
            workspace=workspace,
            argv=argv,
            stdout_log=stdout_path,
            stderr_log=stderr_path,
            stdout_sha256=sha256_bytes(process.stdout),
            stderr_sha256=sha256_bytes(process.stderr),
            exit_code=process.exit_code,
            timed_out=process.timed_out,
            output_overflow=process.output_overflow,
            duration_seconds=duration,
            controller_failure=controller_failure,
        )
        if controller_failure is not None:
            break

    final_recorded = _recorded_selected_episodes(
        system_plan.result_directory,
        plan.suite,
        system_plan.system,
        system_plan.selected_episode_ids,
        expected_isolation_contract_sha256=system_plan.isolation_contract_sha256,
        expected_isolation_controller_executable_sha256=plan.controller_docker_executable_sha256,
    )
    event_writer.write(
        event='system_finished',
        system_plan=system_plan,
        recorded_episode_count=len(final_recorded),
        pending_episode_count=len(system_plan.selected_episode_ids) - len(final_recorded),
        controller_failure=(
            'system stopped after a controller failure; rerun the same matrix to resume' if failures else None
        ),
    )
    return _SystemExecution(
        attempted_count=attempted,
        newly_recorded_count=newly_recorded,
        controller_failure_count=failures,
    )


class _ControllerEventWriter:
    def __init__(self, path: Path, *, controller_run_id: str, plan: ModelBenchMatrixPlan):
        self.path = path
        self._controller_run_id = controller_run_id
        self._plan = plan
        self._lock = threading.Lock()
        self._sequence = 0
        self._descriptor = _open_exclusive_file(path)

    def write(
        self,
        *,
        event: str,
        system_plan: ModelBenchMatrixSystemPlan | None = None,
        **values: object,
    ) -> None:
        with self._lock:
            if self._descriptor is None:
                raise RuntimeError('ModelBench matrix event writer is closed')
            self._sequence += 1
            typed = ModelBenchMatrixControllerEvent.model_validate(
                {
                    'controller_run_id': self._controller_run_id,
                    'sequence_number': self._sequence,
                    'occurred_at': datetime.now(UTC),
                    'event': event,
                    'matrix_definition_sha256': self._plan.matrix_definition_sha256,
                    'suite_manifest_sha256': self._plan.suite_manifest_sha256,
                    'suite_bank_mode': self._plan.suite_bank_mode,
                    'suite_bank_configuration_sha256': self._plan.suite_bank_configuration_sha256,
                    'selection': self._plan.selection,
                    'episode_selection_sha256': self._plan.episode_selection_sha256,
                    'system_id': system_plan.system.system_id if system_plan is not None else None,
                    'system_arguments_sha256': (
                        system_plan.system_arguments_sha256 if system_plan is not None else None
                    ),
                    'isolation_contract_sha256': (
                        system_plan.isolation_contract_sha256 if system_plan is not None else None
                    ),
                    'result_directory': system_plan.result_directory if system_plan is not None else None,
                    **values,
                }
            )
            _write_all(self._descriptor, canonical_json_bytes(typed) + b'\n')
            os.fsync(self._descriptor)

    def close(self) -> None:
        with self._lock:
            if self._descriptor is not None:
                os.fsync(self._descriptor)
                os.close(self._descriptor)
                self._descriptor = None


def _modelbench_run_argv(
    executable: Path,
    plan: ModelBenchMatrixPlan,
    system_plan: ModelBenchMatrixSystemPlan,
    *,
    episode_id: str,
    workspace: Path,
) -> tuple[str, ...]:
    tier = 'conformance' if plan.selection == ModelBenchMatrixSelection.CONFORMANCE else 'development'
    managed = [
        str(executable),
        'modelbench-run',
        '--tier',
        tier,
        '--episode',
        episode_id,
        *system_plan.system.modelbench_run_arguments,
        '--workspace',
        str(workspace),
        '--result-dir',
        str(system_plan.result_directory),
        '--image',
        plan.image,
        '--expected-suite-manifest-sha256',
        plan.suite_manifest_sha256,
    ]
    if plan.suite_bank_mode == ModelBenchSuiteBankMode.CONTROLLER_PRIVATE:
        assert plan.suite_secret_root_file is not None
        assert plan.controller_docker_executable is not None
        assert plan.controller_docker_executable_sha256 is not None
        assert system_plan.isolation_contract_sha256 is not None
        managed.extend(
            (
                '--suite-secret-root-file',
                str(plan.suite_secret_root_file),
                '--docker-executable',
                str(plan.controller_docker_executable),
                '--expected-docker-executable-sha256',
                plan.controller_docker_executable_sha256,
                '--expected-isolation-contract-sha256',
                system_plan.isolation_contract_sha256,
            )
        )
    return tuple(managed)


def _recorded_selected_episodes(
    result_directory: Path,
    suite: ModelBenchSuiteManifest,
    system: ModelBenchMatrixSystem,
    selected: Sequence[str],
    *,
    expected_isolation_contract_sha256: str | None = None,
    expected_isolation_controller_executable_sha256: str | None = None,
) -> tuple[str, ...]:
    if not result_directory.exists():
        return ()
    if result_directory.is_symlink() or not result_directory.is_dir():
        raise ValueError('ModelBench matrix result path must be a real directory')
    if not any(result_directory.iterdir()):
        return ()
    store = open_modelbench_result_store(result_directory, expected_suite=suite)
    _validate_store_system(
        store,
        system,
        expected_isolation_contract_sha256=expected_isolation_contract_sha256,
        expected_isolation_controller_executable_sha256=(expected_isolation_controller_executable_sha256),
    )
    recorded = {record.receipt.episode_id for record in store.load_records()}
    return tuple(episode_id for episode_id in selected if episode_id in recorded)


def _validate_store_system(
    store: ModelBenchResultStore,
    system: ModelBenchMatrixSystem,
    *,
    expected_isolation_contract_sha256: str | None = None,
    expected_isolation_controller_executable_sha256: str | None = None,
) -> None:
    parsed = _parse_system_arguments(system.modelbench_run_arguments)
    expected_harness = {
        'codex': ModelBenchHarness.CODEX,
        'claude-code': ModelBenchHarness.CLAUDE_CODE,
        'cursor': ModelBenchHarness.CURSOR,
    }[parsed['--harness'][0]]
    stored = store.system
    if stored.system_id != system.system_id:
        raise ValueError('ModelBench matrix result store belongs to another system ID')
    if stored.harness != expected_harness or stored.requested_model != parsed['--model'][0]:
        raise ValueError('ModelBench matrix result store belongs to another harness or model')
    expected_effort = parsed.get('--reasoning-effort', [None])[0]
    if stored.reasoning_effort != expected_effort:
        raise ValueError('ModelBench matrix result store reasoning effort differs from the frozen arguments')
    if stored.maximum_turns != int(parsed.get('--maximum-turns', ['32'])[0]):
        raise ValueError('ModelBench matrix result store maximum turns differ from the frozen arguments')
    if stored.wall_timeout_seconds != int(parsed.get('--timeout-seconds', ['900'])[0]):
        raise ValueError('ModelBench matrix result store timeout differs from the frozen arguments')
    if stored.allowed_resolved_models != tuple(parsed.get('--allow-resolved-model', [])):
        raise ValueError('ModelBench matrix result store model aliases differ from the frozen arguments')
    declared_version = parsed.get('--harness-version')
    if declared_version is not None and stored.harness_version != declared_version[0]:
        raise ValueError('ModelBench matrix result store harness version differs from the frozen arguments')
    if (
        expected_isolation_contract_sha256 is not None
        and stored.environment_artifact_sha256 != expected_isolation_contract_sha256
    ):
        raise ValueError('ModelBench matrix result store isolation contract differs from the frozen private plan')
    if (
        expected_isolation_controller_executable_sha256 is not None
        and stored.isolation_controller_executable_sha256 != expected_isolation_controller_executable_sha256
    ):
        raise ValueError('ModelBench matrix result store isolation controller differs from the frozen private plan')


def _parse_system_arguments(arguments: Sequence[str]) -> dict[str, list[str]]:
    if any(not value or '\x00' in value or '\n' in value or '\r' in value for value in arguments):
        raise ValueError('ModelBench matrix arguments must be nonempty single-line strings')
    parsed: dict[str, list[str]] = {}
    index = 0
    while index < len(arguments):
        option = arguments[index]
        if option in _CONTROLLER_MANAGED_ARGUMENTS | _PRIVATE_CONTROLLER_ARGUMENTS:
            raise ValueError(f'{option} is controlled by the ModelBench matrix scheduler')
        if option not in _ALLOWED_SYSTEM_ARGUMENTS:
            raise ValueError(f'unsupported ModelBench matrix system argument: {option}')
        if index + 1 >= len(arguments):
            raise ValueError(f'ModelBench matrix argument is missing its value: {option}')
        value = arguments[index + 1]
        if value.startswith('--'):
            raise ValueError(f'ModelBench matrix argument is missing its value: {option}')
        if option not in _REPEATABLE_ARGUMENTS and option in parsed:
            raise ValueError(f'ModelBench matrix argument may appear only once: {option}')
        parsed.setdefault(option, []).append(value)
        index += 2
    missing = sorted(_REQUIRED_SINGLE_ARGUMENTS.difference(parsed))
    if missing:
        raise ValueError(f'ModelBench matrix system arguments are missing required options: {missing!r}')
    if parsed['--harness'][0] not in {'codex', 'claude-code', 'cursor'}:
        raise ValueError('unsupported ModelBench matrix harness')
    for option in ('--maximum-turns', '--timeout-seconds', '--shard-size', '--workers'):
        if option in parsed:
            try:
                numeric = int(parsed[option][0])
            except ValueError as error:
                raise ValueError(f'ModelBench matrix {option} must be a positive integer') from error
            if numeric < 1:
                raise ValueError(f'ModelBench matrix {option} must be a positive integer')
    if '--workers' in parsed and int(parsed['--workers'][0]) > 16:
        raise ValueError('ModelBench matrix --workers cannot exceed sixteen')
    worker_environment_names = parsed.get('--worker-env', [])
    if len(worker_environment_names) != len(set(worker_environment_names)):
        raise ValueError('ModelBench matrix worker environment names must be unique')
    if any(_ENVIRONMENT_NAME.fullmatch(name) is None for name in worker_environment_names):
        raise ValueError('ModelBench matrix --worker-env values must be environment variable names, not values')
    aliases = parsed.get('--allow-resolved-model', [])
    if len(aliases) != len(set(aliases)):
        raise ValueError('ModelBench matrix allowed resolved model IDs must be unique')
    isolation_path = parsed.get('--isolation-contract')
    if isolation_path is not None and not Path(isolation_path[0]).is_absolute():
        raise ValueError('ModelBench matrix isolation contract paths must be absolute')
    return parsed


def _private_system_isolation_contract_sha256(system: ModelBenchMatrixSystem) -> str:
    parsed = _parse_system_arguments(system.modelbench_run_arguments)
    if '--isolation-contract' not in parsed:
        raise ValueError('controller-private ModelBench systems require --isolation-contract')
    if '--harness-version' not in parsed:
        raise ValueError(
            'controller-private ModelBench systems require a frozen --harness-version; '
            'host harness probing is forbidden'
        )
    if '--executable' in parsed or '--docker-executable' in parsed:
        raise ValueError(
            'controller-private ModelBench system files cannot select host executables; '
            'the isolation contract and controller select them'
        )
    contract_path = Path(parsed['--isolation-contract'][0])
    payload = _read_bounded_regular_file(contract_path, maximum_bytes=_DEFINITION_MAXIMUM_BYTES)
    try:
        contract = DockerIsolationContract.model_validate_json(payload)
    except Exception as error:
        raise ValueError('invalid controller-private ModelBench isolation contract') from error
    worker_environment = tuple(sorted(parsed.get('--worker-env', [])))
    if worker_environment != contract.worker_environment_names:
        raise ValueError('controller-private ModelBench worker environment names differ from the isolation contract')
    return contract.contract_sha256


def _validate_controller_docker_executable(path: Path, *, expected_sha256: str) -> None:
    try:
        metadata = path.stat(follow_symlinks=False)
    except OSError as error:
        raise ValueError('controller Docker executable must be a real file') from error
    if not stat.S_ISREG(metadata.st_mode) or path.is_symlink():
        raise ValueError('controller Docker executable must be a regular, non-symlink file')
    if sha256_file(path) != expected_sha256:
        raise ValueError('controller Docker executable does not match its frozen SHA-256')


def _single_system_argument(arguments: Sequence[str], option: str) -> str:
    return _parse_system_arguments(arguments)[option][0]


def _optional_system_argument(arguments: Sequence[str], option: str) -> str | None:
    values = _parse_system_arguments(arguments).get(option)
    return values[0] if values else None


def _matrix_system_result_directory(
    controller_directory: Path,
    suite: ModelBenchSuiteManifest,
    system: ModelBenchMatrixSystem,
) -> Path:
    suite_directory = controller_directory / 'results' / f'{suite.suite_id}.{sha256_json(suite)}'
    arguments_sha256 = sha256_json(system.modelbench_run_arguments)
    return suite_directory / f'{system.system_id}.{arguments_sha256}'


def _prepare_controller_directory(path: Path) -> Path:
    path = _absolute_without_final_resolution(path)
    if path.is_symlink():
        raise ValueError('ModelBench matrix controller directory cannot be a symlink')
    if not path.exists():
        parent = path.parent
        if parent.is_symlink() or not parent.is_dir():
            raise ValueError('ModelBench matrix controller parent must be a real directory')
        _validate_owned_directory(parent, label='controller parent directory')
        try:
            path.mkdir(mode=0o700)
        except FileExistsError as error:
            raise ValueError('ModelBench matrix controller directory changed during creation') from error
    _validate_owned_directory(path, label='controller directory')
    for name in ('results', 'runs'):
        child = path / name
        if child.is_symlink():
            raise ValueError(f'ModelBench matrix {name} directory cannot be a symlink')
        child.mkdir(mode=0o700, exist_ok=True)
        _validate_owned_directory(child, label=f'{name} directory')
    return path


def _prepare_existing_or_new_directory(path: Path, *, label: str) -> Path:
    if path.is_symlink():
        raise ValueError(f'ModelBench matrix {label} cannot be a symlink')
    path.mkdir(mode=0o700, exist_ok=True)
    _validate_owned_directory(path, label=label)
    return path


def _validate_owned_directory(path: Path, *, label: str) -> None:
    metadata = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError(f'ModelBench matrix {label} must be a directory')
    if hasattr(os, 'getuid') and metadata.st_uid != os.getuid():
        raise ValueError(f'ModelBench matrix {label} must be owned by the current user')
    if metadata.st_mode & 0o022:
        raise ValueError(f'ModelBench matrix {label} cannot be group/world-writable')


class _exclusive_controller_lock:
    def __init__(self, controller: Path):
        self._path = controller / 'controller.lock'
        self._descriptor: int | None = None

    def __enter__(self) -> None:
        flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
        try:
            descriptor = os.open(self._path, flags, 0o600)
        except OSError as error:
            raise ValueError('ModelBench matrix controller lock must be a real file') from error
        metadata = os.fstat(descriptor)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_mode & 0o077
            or (hasattr(os, 'getuid') and metadata.st_uid != os.getuid())
        ):
            os.close(descriptor)
            raise ValueError('ModelBench matrix controller lock must be an owner-only regular file')
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            os.close(descriptor)
            raise RuntimeError('another ModelBench matrix controller is active in this directory') from error
        self._descriptor = descriptor

    def __exit__(self, *_args: object) -> None:
        if self._descriptor is not None:
            fcntl.flock(self._descriptor, fcntl.LOCK_UN)
            os.close(self._descriptor)
            self._descriptor = None


def _make_exclusive_directory(parent: Path, name: str) -> Path:
    if _SAFE_ID.fullmatch(name) is None:
        raise ValueError('unsafe ModelBench matrix directory name')
    path = parent / name
    try:
        path.mkdir(mode=0o700)
    except FileExistsError as error:
        raise ValueError('ModelBench matrix fresh directory already exists') from error
    _validate_owned_directory(path, label='fresh run directory')
    return path


def _open_exclusive_file(path: Path) -> int:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    return os.open(path, flags, 0o600)


def _write_exclusive_file(path: Path, payload: bytes) -> None:
    descriptor = _open_exclusive_file(path)
    try:
        _write_all(descriptor, payload)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_all(descriptor: int, payload: bytes) -> None:
    offset = 0
    while offset < len(payload):
        written = os.write(descriptor, payload[offset:])
        if written <= 0:  # pragma: no cover - defensive OS contract check
            raise OSError('short write while persisting a ModelBench matrix controller artifact')
        offset += written


def _read_bounded_regular_file(path: Path, *, maximum_bytes: int) -> bytes:
    path = path.expanduser()
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise ValueError('ModelBench matrix definition must be a real file') from error
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError('ModelBench matrix definition must be a regular file')
        if metadata.st_size > maximum_bytes:
            raise ValueError('ModelBench matrix definition exceeds its size limit')
        chunks: list[bytes] = []
        remaining = maximum_bytes + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(64 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b''.join(chunks)
        if len(payload) > maximum_bytes:
            raise ValueError('ModelBench matrix definition exceeds its size limit')
        return payload
    finally:
        os.close(descriptor)


def _absolute_without_final_resolution(path: Path) -> Path:
    return path.expanduser().absolute()


def _bounded_controller_failure(error: Exception) -> str:
    detail = ' '.join(str(error).split()) or error.__class__.__name__
    return detail[:2048]
