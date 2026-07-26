from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from simreplay.canonical import sha256_json
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.engine import ProcessResult
from simreplay.modelbench_matrix import (
    ModelBenchMatrixControllerEvent,
    ModelBenchMatrixDefinition,
    ModelBenchMatrixSelection,
    ModelBenchMatrixSystem,
    build_modelbench_matrix_plan,
    execute_modelbench_matrix,
    load_modelbench_matrix_definition,
    modelbench_matrix_commands,
    modelbench_matrix_episode_selection_sha256,
    select_modelbench_matrix_episode_ids,
)
from simreplay.modelbench_results import initialize_modelbench_result_store
from simreplay.modelbench_schema import (
    ModelBenchEvaluationRecord,
    ModelBenchHarness,
    ModelBenchRunReceipt,
    ModelBenchRunStatus,
    ModelBenchSystemSpec,
)
from simreplay.modelbench_suite import (
    build_modelbench_conformance_suite,
    build_modelbench_development_suite,
)


def _descriptor():
    return development_simtrial_design_descriptor('0' * 64)


def _fake_simreplay_executable(tmp_path: Path) -> Path:
    executable = tmp_path / 'simreplay'
    executable.write_text('#!/bin/sh\nexit 99\n', encoding='utf-8')
    executable.chmod(0o700)
    return executable.resolve()


def _matrix_system(system_id: str, model: str, *, effort: str) -> ModelBenchMatrixSystem:
    return ModelBenchMatrixSystem(
        system_id=system_id,
        modelbench_run_arguments=(
            '--harness',
            'codex',
            '--model',
            model,
            '--system-id',
            system_id,
            '--reasoning-effort',
            effort,
            '--maximum-turns',
            '32',
            '--timeout-seconds',
            '900',
            '--allow-resolved-model',
            f'{model}-immutable',
        ),
    )


def _definition(*systems: ModelBenchMatrixSystem) -> ModelBenchMatrixDefinition:
    return ModelBenchMatrixDefinition(matrix_id='test-matrix', systems=systems)


def _stored_system(system: ModelBenchMatrixSystem) -> ModelBenchSystemSpec:
    arguments = system.modelbench_run_arguments

    def value(option: str) -> str:
        return arguments[arguments.index(option) + 1]

    return ModelBenchSystemSpec(
        system_id=system.system_id,
        harness=ModelBenchHarness.CODEX,
        harness_version='codex-cli 1.0.0',
        adapter_version='simreplay.modelbench-harness.v0.1',
        executable='/usr/local/bin/codex',
        requested_model=value('--model'),
        reasoning_effort=value('--reasoning-effort'),
        maximum_turns=int(value('--maximum-turns')),
        wall_timeout_seconds=int(value('--timeout-seconds')),
        tool_policy_sha256='1' * 64,
        harness_configuration_sha256='2' * 64,
        model_configuration_sha256='3' * 64,
        invocation_contract_sha256='4' * 64,
        allowed_resolved_models=(value('--allow-resolved-model'),),
    )


def _failed_record(suite, system: ModelBenchSystemSpec, episode_id: str) -> ModelBenchEvaluationRecord:
    entry = next(entry for entry in suite.episodes if entry.episode_id == episode_id)
    started = datetime(2026, 7, 14, 12, tzinfo=UTC)
    return ModelBenchEvaluationRecord(
        receipt=ModelBenchRunReceipt(
            run_id=f'{system.system_id}-{episode_id}',
            suite_id=suite.suite_id,
            suite_tier=suite.tier,
            suite_manifest_sha256=sha256_json(suite),
            episode_id=episode_id,
            episode_manifest_sha256=entry.clinical_manifest_sha256,
            public_package_sha256=entry.public_package_sha256,
            system_id=system.system_id,
            system_spec_sha256=sha256_json(system),
            requested_model=system.requested_model,
            status=ModelBenchRunStatus.HARNESS_FAILED,
            started_at=started,
            finished_at=started + timedelta(seconds=1),
            duration_seconds=1.0,
            exit_code=2,
            trace_sha256='5' * 64,
            stdout_sha256='6' * 64,
            stderr_sha256='7' * 64,
            applied_reward=-1.0,
            failure_reason='synthetic matrix-controller test record',
        )
    )


def test_frozen_system_arguments_preserve_reasoning_effort_and_reject_managed_or_secret_values(
    tmp_path: Path,
) -> None:
    system = _matrix_system('codex-gpt-test', 'gpt-test', effort='high')
    definition = _definition(system)
    path = tmp_path / 'systems.json'
    path.write_text(definition.model_dump_json(indent=2), encoding='utf-8')

    loaded = load_modelbench_matrix_definition(path)
    assert loaded == definition
    assert loaded.systems[0].modelbench_run_arguments == system.modelbench_run_arguments
    assert loaded.systems[0].reasoning_effort == 'high'

    with pytest.raises(ValidationError, match='controlled by'):
        ModelBenchMatrixSystem(
            system_id='bad-system',
            modelbench_run_arguments=(
                '--harness',
                'codex',
                '--model',
                'gpt-test',
                '--system-id',
                'bad-system',
                '--workspace',
                '/tmp/reused',
            ),
        )
    with pytest.raises(ValidationError, match='environment variable names, not values'):
        ModelBenchMatrixSystem(
            system_id='bad-worker-env',
            modelbench_run_arguments=(
                '--harness',
                'codex',
                '--model',
                'gpt-test',
                '--system-id',
                'bad-worker-env',
                '--worker-env',
                'sk-not-a-variable-name',
            ),
        )


def test_selection_uses_all_conformance_full_development_and_cluster_breadth_for_pilot() -> None:
    conformance = build_modelbench_conformance_suite(engine_descriptor=_descriptor()).manifest
    development = build_modelbench_development_suite(engine_descriptor=_descriptor()).manifest

    assert len(select_modelbench_matrix_episode_ids(conformance, ModelBenchMatrixSelection.CONFORMANCE)) == 5
    assert len(select_modelbench_matrix_episode_ids(development, ModelBenchMatrixSelection.FULL)) == 200
    pilot = select_modelbench_matrix_episode_ids(
        development,
        ModelBenchMatrixSelection.PILOT,
        pilot_episode_count=20,
    )
    entries = {entry.episode_id: entry for entry in development.episodes}
    expected_cluster_breadth = min(20, development.scientific_cluster_count)
    assert len(pilot) == 20
    assert len({entries[episode_id].scientific_cluster_id for episode_id in pilot}) == expected_cluster_breadth
    assert modelbench_matrix_episode_selection_sha256(
        development,
        ModelBenchMatrixSelection.PILOT,
        pilot_episode_count=20,
    ) != modelbench_matrix_episode_selection_sha256(
        development,
        ModelBenchMatrixSelection.PILOT,
        pilot_episode_count=21,
    )


def test_result_roots_are_scoped_by_complete_suite_and_system_argument_commitments(tmp_path: Path) -> None:
    system = _matrix_system('codex-suite-scope', 'gpt-test', effort='high')
    definition = _definition(system)
    controller = (tmp_path / 'controller').resolve()
    conformance = build_modelbench_conformance_suite(engine_descriptor=_descriptor()).manifest
    development = build_modelbench_development_suite(engine_descriptor=_descriptor()).manifest
    conformance_plan = build_modelbench_matrix_plan(
        definition,
        conformance,
        selection=ModelBenchMatrixSelection.CONFORMANCE,
        controller_directory=controller,
        image='simtrial:test',
    )
    development_plan = build_modelbench_matrix_plan(
        definition,
        development,
        selection=ModelBenchMatrixSelection.PILOT,
        controller_directory=controller,
        image='simtrial:test',
    )

    assert conformance_plan.systems[0].result_directory != development_plan.systems[0].result_directory
    assert conformance_plan.suite_manifest_sha256 in str(conformance_plan.systems[0].result_directory)
    assert development_plan.suite_manifest_sha256 in str(development_plan.systems[0].result_directory)
    assert conformance_plan.systems[0].system_arguments_sha256 in str(conformance_plan.systems[0].result_directory)
    assert development_plan.systems[0].system_arguments_sha256 in str(development_plan.systems[0].result_directory)


def test_argument_drift_does_not_reuse_a_completed_result_store(tmp_path: Path) -> None:
    suite = build_modelbench_conformance_suite(engine_descriptor=_descriptor()).manifest
    argument_changes = (
        (
            'executable',
            ('--executable', '/opt/codex-a'),
            ('--executable', '/opt/codex-b'),
        ),
        (
            'isolation',
            ('--isolation-contract', '/opt/modelbench/isolation-a.json'),
            ('--isolation-contract', '/opt/modelbench/isolation-b.json'),
        ),
        (
            'worker-environment',
            (
                '--isolation-contract',
                '/opt/modelbench/isolation.json',
                '--worker-env',
                'PROVIDER_TOKEN_A',
            ),
            (
                '--isolation-contract',
                '/opt/modelbench/isolation.json',
                '--worker-env',
                'PROVIDER_TOKEN_B',
            ),
        ),
    )
    for label, original_suffix, drifted_suffix in argument_changes:
        system_id = f'codex-argument-scope-{label}'
        base = _matrix_system(system_id, 'gpt-test', effort='high')
        original = ModelBenchMatrixSystem(
            system_id=system_id,
            modelbench_run_arguments=(*base.modelbench_run_arguments, *original_suffix),
        )
        controller = (tmp_path / label / 'controller').resolve()
        original_plan = build_modelbench_matrix_plan(
            _definition(original),
            suite,
            selection=ModelBenchMatrixSelection.CONFORMANCE,
            controller_directory=controller,
            image='simtrial:test',
        )
        original_system_plan = original_plan.systems[0]
        original_system_plan.result_directory.parent.mkdir(parents=True)
        stored_system = _stored_system(original)
        store = initialize_modelbench_result_store(
            original_system_plan.result_directory,
            suite,
            stored_system,
        )
        for episode_id in original_system_plan.selected_episode_ids:
            store.append(_failed_record(suite, stored_system, episode_id))

        drifted = ModelBenchMatrixSystem(
            system_id=original.system_id,
            modelbench_run_arguments=(*base.modelbench_run_arguments, *drifted_suffix),
        )
        drifted_plan = build_modelbench_matrix_plan(
            _definition(drifted),
            suite,
            selection=ModelBenchMatrixSelection.CONFORMANCE,
            controller_directory=controller,
            image='simtrial:test',
        )
        drifted_system_plan = drifted_plan.systems[0]

        assert drifted_system_plan.system_arguments_sha256 != original_system_plan.system_arguments_sha256
        assert drifted_system_plan.result_directory != original_system_plan.result_directory
        assert drifted_system_plan.recorded_episode_ids == ()
        assert drifted_system_plan.pending_episode_ids == original_system_plan.selected_episode_ids


def test_matrix_executes_systems_in_parallel_but_episodes_sequentially_and_resumes(tmp_path: Path) -> None:
    suite = build_modelbench_conformance_suite(engine_descriptor=_descriptor()).manifest
    systems = (
        _matrix_system('codex-alpha', 'gpt-alpha', effort='high'),
        _matrix_system('codex-beta', 'gpt-beta', effort='medium'),
    )
    definition = _definition(*systems)
    controller = (tmp_path / 'controller').resolve()
    plan = build_modelbench_matrix_plan(
        definition,
        suite,
        selection=ModelBenchMatrixSelection.CONFORMANCE,
        controller_directory=controller,
        image='simtrial:test',
        maximum_parallel_systems=2,
    )
    executable = _fake_simreplay_executable(tmp_path)
    frozen_arguments = {system.system_id: system.modelbench_run_arguments for system in systems}
    stored_systems = {system.system_id: _stored_system(system) for system in systems}
    captured: list[tuple[str, ...]] = []
    workspaces: set[Path] = set()
    active_by_system: dict[str, int] = {}
    maximum_active_by_system: dict[str, int] = {}
    active_total = 0
    maximum_active_total = 0
    lock = threading.Lock()

    def fake_process(argv, **_kwargs) -> ProcessResult:
        nonlocal active_total, maximum_active_total
        argv = tuple(argv)
        system_id = argv[argv.index('--system-id') + 1]
        episode_id = argv[argv.index('--episode') + 1]
        workspace = Path(argv[argv.index('--workspace') + 1])
        result_directory = Path(argv[argv.index('--result-dir') + 1])
        assert workspace.is_dir()
        assert not any(workspace.iterdir())
        with lock:
            assert workspace not in workspaces
            workspaces.add(workspace)
            captured.append(argv)
            active_by_system[system_id] = active_by_system.get(system_id, 0) + 1
            maximum_active_by_system[system_id] = max(
                maximum_active_by_system.get(system_id, 0), active_by_system[system_id]
            )
            active_total += 1
            maximum_active_total = max(maximum_active_total, active_total)
        time.sleep(0.01)
        stored_system = stored_systems[system_id]
        if not result_directory.exists():
            store = initialize_modelbench_result_store(result_directory, suite, stored_system)
        else:
            from simreplay.modelbench_results import open_modelbench_result_store

            store = open_modelbench_result_store(
                result_directory,
                expected_suite=suite,
                expected_system=stored_system,
            )
        store.append(_failed_record(suite, stored_system, episode_id))
        with lock:
            active_by_system[system_id] -= 1
            active_total -= 1
        return ProcessResult(
            argv=argv,
            exit_code=0,
            stdout=b'{"status":"pass"}\n',
            stderr=b'',
            timed_out=False,
            output_overflow=False,
        )

    summary = execute_modelbench_matrix(
        plan,
        simreplay_executable=executable,
        process_runner=fake_process,
        environment={'PATH': str(executable.parent)},
    )
    assert summary.complete_for_selection is True
    assert summary.attempted_count == 10
    assert summary.newly_recorded_count == 10
    assert summary.controller_failure_count == 0
    assert maximum_active_total == 2
    assert maximum_active_by_system == {'codex-alpha': 1, 'codex-beta': 1}
    assert len(workspaces) == 10
    for argv in captured:
        system_id = argv[argv.index('--system-id') + 1]
        exact = frozen_arguments[system_id]
        assert argv[6 : 6 + len(exact)] == exact
        assert argv.count('--reasoning-effort') == 1

    events = [
        ModelBenchMatrixControllerEvent.model_validate_json(line)
        for line in summary.controller_events.read_text(encoding='utf-8').splitlines()
    ]
    assert [event.sequence_number for event in events] == list(range(1, len(events) + 1))
    assert events[0].event == 'matrix_started'
    assert events[-1].event == 'matrix_finished'
    assert len([event for event in events if event.event == 'episode_finished']) == 10

    resumed_plan = build_modelbench_matrix_plan(
        definition,
        suite,
        selection=ModelBenchMatrixSelection.CONFORMANCE,
        controller_directory=controller,
        image='simtrial:test',
        maximum_parallel_systems=2,
    )
    assert resumed_plan.pending_run_count == 0
    assert modelbench_matrix_commands(resumed_plan, simreplay_executable=executable) == ()

    def must_not_run(*_args, **_kwargs):
        raise AssertionError('complete result stores must not be executed again')

    resumed = execute_modelbench_matrix(
        resumed_plan,
        simreplay_executable=executable,
        process_runner=must_not_run,
        environment={},
    )
    assert resumed.attempted_count == 0
    assert resumed.already_recorded_count == 10
    assert resumed.complete_for_selection is True


def test_controller_failure_stops_only_that_system_and_leaves_resume_point(tmp_path: Path) -> None:
    suite = build_modelbench_conformance_suite(engine_descriptor=_descriptor()).manifest
    system = _matrix_system('codex-fails', 'gpt-fails', effort='low')
    plan = build_modelbench_matrix_plan(
        _definition(system),
        suite,
        selection=ModelBenchMatrixSelection.CONFORMANCE,
        controller_directory=(tmp_path / 'controller').resolve(),
        image='simtrial:test',
    )
    executable = _fake_simreplay_executable(tmp_path)
    calls = 0

    def failed_process(argv, **_kwargs) -> ProcessResult:
        nonlocal calls
        calls += 1
        return ProcessResult(
            argv=tuple(argv),
            exit_code=2,
            stdout=b'',
            stderr=b'configuration failure',
            timed_out=False,
            output_overflow=False,
        )

    summary = execute_modelbench_matrix(
        plan,
        simreplay_executable=executable,
        process_runner=failed_process,
        environment={},
    )
    assert calls == 1
    assert summary.attempted_count == 1
    assert summary.newly_recorded_count == 0
    assert summary.controller_failure_count == 1
    assert summary.complete_for_selection is False
    events = summary.controller_events.read_text(encoding='utf-8')
    assert 'resume after correction' in events
    assert 'configuration failure' not in events  # raw stderr remains in its bounded log, not the receipt
