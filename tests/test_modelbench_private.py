from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest

import simreplay.cli as cli
import simreplay.clinical_action_confirmation_cli as confirmation_cli
from simreplay.canonical import sha256_file, sha256_json
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.modelbench_harness import HarnessKind
from simreplay.modelbench_isolation import DockerIsolationContract
from simreplay.modelbench_matrix import (
    ModelBenchMatrixDefinition,
    ModelBenchMatrixSelection,
    ModelBenchMatrixSystem,
    build_modelbench_matrix_plan,
    modelbench_matrix_commands,
)
from simreplay.modelbench_private import (
    ModelBenchSuiteBankMode,
    read_owner_only_modelbench_suite_root,
    require_path_outside,
)
from simreplay.modelbench_runner import build_modelbench_system_spec
from simreplay.modelbench_schema import ModelBenchTier
from simreplay.modelbench_suite import build_modelbench_conformance_suite


def _descriptor():
    return development_simtrial_design_descriptor('0' * 64)


def _secret_root(path: Path, payload: bytes) -> Path:
    path.write_bytes(payload)
    path.chmod(0o600)
    return path


def _isolation_contract(path: Path) -> Path:
    path.write_text(
        json.dumps(
            {
                'worker_image': f'sha256:{"a" * 64}',
                'broker_image': f'sha256:{"b" * 64}',
                'container_executable': '/usr/bin/codex',
                'allowed_connect_hosts': ['api.openai.com'],
            }
        ),
        encoding='utf-8',
    )
    return path.resolve()


def _private_system(contract: Path) -> ModelBenchMatrixSystem:
    return ModelBenchMatrixSystem(
        system_id='private-codex',
        modelbench_run_arguments=(
            '--harness',
            'codex',
            '--model',
            'gpt-test',
            '--system-id',
            'private-codex',
            '--harness-version',
            'codex-in-container 1.0',
            '--isolation-contract',
            str(contract),
        ),
    )


def test_suite_root_reader_is_exact_owner_only_and_no_follow(tmp_path: Path) -> None:
    root = _secret_root(tmp_path / 'suite-root.bin', b'r' * 32)
    assert read_owner_only_modelbench_suite_root(root) == b'r' * 32

    root.chmod(0o640)
    with pytest.raises(ValueError, match='group or other'):
        read_owner_only_modelbench_suite_root(root)
    root.chmod(0o600)
    root.write_bytes(b'r' * 31)
    with pytest.raises(ValueError, match='exactly 32 raw bytes'):
        read_owner_only_modelbench_suite_root(root)

    root.write_bytes(b'r' * 32)
    alias = tmp_path / 'suite-root-link.bin'
    alias.symlink_to(root)
    with pytest.raises(OSError):
        read_owner_only_modelbench_suite_root(alias)

    real_parent = tmp_path / 'real'
    real_parent.mkdir()
    nested = _secret_root(real_parent / 'nested.bin', b'n' * 32)
    alias_parent = tmp_path / 'alias-parent'
    alias_parent.symlink_to(real_parent, target_is_directory=True)
    with pytest.raises(OSError):
        read_owner_only_modelbench_suite_root(alias_parent / nested.name)


def test_suite_root_must_be_outside_a_symlinked_model_visible_tree(tmp_path: Path) -> None:
    private_directory = tmp_path / 'private'
    private_directory.mkdir()
    root = _secret_root(private_directory / 'suite-root.bin', b'r' * 32)
    workspace_alias = tmp_path / 'workspace-alias'
    workspace_alias.symlink_to(private_directory, target_is_directory=True)

    with pytest.raises(ValueError, match='outside the model workspace'):
        require_path_outside(root, (('model workspace', workspace_alias),))


def test_private_matrix_binds_secret_derived_suite_and_shell_free_root_path(tmp_path: Path) -> None:
    root = _secret_root(tmp_path / 'suite-root.bin', b's' * 32)
    contract = _isolation_contract(tmp_path / 'isolation.json')
    docker = tmp_path / 'docker'
    docker.write_bytes(b'fake trusted Docker CLI')
    docker.chmod(0o700)
    executable = tmp_path / 'simreplay'
    executable.write_bytes(b'fake simreplay')
    executable.chmod(0o700)
    private_suite = build_modelbench_conformance_suite(
        engine_descriptor=_descriptor(),
        suite_secret_root=b's' * 32,
    ).manifest
    transparent_suite = build_modelbench_conformance_suite(engine_descriptor=_descriptor()).manifest
    definition = ModelBenchMatrixDefinition(
        matrix_id='private-matrix',
        systems=(_private_system(contract),),
    )
    controller = (tmp_path / 'controller').resolve()

    plan = build_modelbench_matrix_plan(
        definition,
        private_suite,
        selection=ModelBenchMatrixSelection.CONFORMANCE,
        controller_directory=controller,
        image='simtrial:test',
        suite_secret_root_file=root,
        controller_docker_executable=docker.resolve(),
        controller_docker_executable_sha256=sha256_file(docker),
    )
    repeated = build_modelbench_matrix_plan(
        definition,
        private_suite,
        selection=ModelBenchMatrixSelection.CONFORMANCE,
        controller_directory=controller,
        image='simtrial:test',
        suite_secret_root_file=root,
        controller_docker_executable=docker.resolve(),
        controller_docker_executable_sha256=sha256_file(docker),
    )

    assert plan.suite_bank_mode == ModelBenchSuiteBankMode.CONTROLLER_PRIVATE
    assert plan.suite_manifest_sha256 != sha256_json(transparent_suite)
    assert repeated.suite_manifest_sha256 == plan.suite_manifest_sha256
    assert repeated.systems[0].result_directory == plan.systems[0].result_directory
    command = modelbench_matrix_commands(plan, simreplay_executable=executable.resolve())[0]
    assert command[command.index('--suite-secret-root-file') + 1] == str(root.resolve())
    assert command[command.index('--expected-suite-manifest-sha256') + 1] == plan.suite_manifest_sha256
    assert command[command.index('--docker-executable') + 1] == str(docker.resolve())
    assert command[command.index('--expected-docker-executable-sha256') + 1] == sha256_file(docker)
    assert (
        command[command.index('--expected-isolation-contract-sha256') + 1] == plan.systems[0].isolation_contract_sha256
    )
    serialized = plan.model_dump_json()
    assert (b's' * 32).hex() not in serialized
    assert str(b's' * 32) not in serialized


def test_private_system_spec_binds_isolation_controller_executable() -> None:
    contract = DockerIsolationContract(
        worker_image=f'sha256:{"a" * 64}',
        broker_image=f'sha256:{"b" * 64}',
        container_executable='/usr/bin/codex',
        allowed_connect_hosts=('api.openai.com',),
    )
    controller_sha256 = 'c' * 64

    system = build_modelbench_system_spec(
        system_id='private-codex',
        harness=HarnessKind.CODEX_CLI,
        harness_version='codex-in-container 1.0',
        executable=contract.container_executable,
        requested_model='gpt-test',
        reasoning_effort=None,
        maximum_turns=32,
        wall_timeout_seconds=900,
        isolation_controller_executable_sha256=controller_sha256,
        isolation_contract=contract,
    )

    assert system.environment_artifact_sha256 == contract.contract_sha256
    assert system.isolation_controller_executable_sha256 == controller_sha256


def test_private_matrix_fails_closed_without_isolation_or_with_root_in_controller(tmp_path: Path) -> None:
    root = _secret_root(tmp_path / 'suite-root.bin', b's' * 32)
    docker = tmp_path / 'docker'
    docker.write_bytes(b'fake trusted Docker CLI')
    docker.chmod(0o700)
    suite = build_modelbench_conformance_suite(
        engine_descriptor=_descriptor(),
        suite_secret_root=b's' * 32,
    ).manifest
    unisolated = ModelBenchMatrixSystem(
        system_id='unisolated',
        modelbench_run_arguments=(
            '--harness',
            'codex',
            '--model',
            'gpt-test',
            '--system-id',
            'unisolated',
            '--harness-version',
            'declared 1.0',
        ),
    )
    with pytest.raises(ValueError, match='require --isolation-contract'):
        build_modelbench_matrix_plan(
            ModelBenchMatrixDefinition(matrix_id='unisolated', systems=(unisolated,)),
            suite,
            selection=ModelBenchMatrixSelection.CONFORMANCE,
            controller_directory=(tmp_path / 'controller').resolve(),
            image='simtrial:test',
            suite_secret_root_file=root,
            controller_docker_executable=docker.resolve(),
            controller_docker_executable_sha256=sha256_file(docker),
        )

    controller = tmp_path / 'private-controller'
    controller.mkdir()
    nested_root = _secret_root(controller / 'root.bin', b's' * 32)
    contract = _isolation_contract(tmp_path / 'isolation.json')
    with pytest.raises(ValueError, match='outside the matrix controller'):
        build_modelbench_matrix_plan(
            ModelBenchMatrixDefinition(matrix_id='nested-root', systems=(_private_system(contract),)),
            suite,
            selection=ModelBenchMatrixSelection.CONFORMANCE,
            controller_directory=controller.resolve(),
            image='simtrial:test',
            suite_secret_root_file=nested_root,
            controller_docker_executable=docker.resolve(),
            controller_docker_executable_sha256=sha256_file(docker),
        )


def test_private_matrix_cli_labels_mode_and_uses_controller_docker_for_engine_probe(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    root = _secret_root(tmp_path / 'suite-root.bin', b's' * 32)
    contract = _isolation_contract(tmp_path / 'isolation.json')
    docker = tmp_path / 'docker'
    docker.write_bytes(b'fake trusted Docker CLI')
    docker.chmod(0o700)
    system = _private_system(contract)
    definition = ModelBenchMatrixDefinition(matrix_id='private-cli', systems=(system,))
    systems_file = tmp_path / 'systems.json'
    systems_file.write_text(definition.model_dump_json(indent=2), encoding='utf-8')
    observed_docker: list[str] = []

    def fake_engine(_image: str, *, docker_executable: str = 'docker'):
        observed_docker.append(docker_executable)
        return object(), _descriptor()

    monkeypatch.setattr(cli, '_modelbench_engine', fake_engine)
    assert (
        cli.main(
            [
                'modelbench-matrix',
                '--systems-file',
                str(systems_file),
                '--selection',
                'conformance',
                '--controller-dir',
                str(tmp_path / 'controller'),
                '--suite-secret-root-file',
                str(root),
                '--controller-docker-executable',
                str(docker),
                '--simreplay-executable',
                str(tmp_path / 'not-executed-simreplay'),
                '--dry-run',
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report['suite_bank_mode'] == 'controller-private'
    assert report['filesystem_changed'] is False
    assert report['paid_model_runs_started'] is False
    assert observed_docker == [str(docker.resolve())]
    command = report['commands'][0]
    assert command[command.index('--suite-secret-root-file') + 1] == str(root.resolve())
    assert '--expected-suite-manifest-sha256' in command
    assert '--expected-isolation-contract-sha256' in command
    assert '--expected-docker-executable-sha256' in command


def test_root_drift_fails_before_host_harness_probe(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _secret_root(tmp_path / 'suite-root.bin', b'a' * 32)
    expected = sha256_json(
        build_modelbench_conformance_suite(
            engine_descriptor=_descriptor(),
            suite_secret_root=b'a' * 32,
        ).manifest
    )
    root.write_bytes(b'b' * 32)
    probed = False

    def forbidden_probe(*_args, **_kwargs):
        nonlocal probed
        probed = True
        raise AssertionError('participant host harness must not be probed')

    docker = tmp_path / 'docker'
    docker.write_bytes(b'fake trusted Docker CLI')
    docker.chmod(0o700)
    monkeypatch.setattr(cli, '_modelbench_engine', lambda *_args, **_kwargs: (object(), _descriptor()))
    monkeypatch.setattr(cli, 'probe_harness_binary', forbidden_probe)
    with pytest.raises(ValueError, match='controller-expected suite manifest'):
        cli.main(
            [
                'modelbench-run',
                '--tier',
                'conformance',
                '--episode',
                'mb-conf-cove-proportional',
                '--harness',
                'codex',
                '--model',
                'gpt-test',
                '--system-id',
                'private-codex',
                '--suite-secret-root-file',
                str(root),
                '--expected-suite-manifest-sha256',
                expected,
                '--docker-executable',
                str(docker),
                '--expected-docker-executable-sha256',
                sha256_file(docker),
                '--workspace',
                str(tmp_path / 'workspace'),
            ]
        )
    assert probed is False


def test_private_run_rejects_missing_isolation_before_host_harness_probe(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _secret_root(tmp_path / 'suite-root.bin', b'a' * 32)
    suite = build_modelbench_conformance_suite(
        engine_descriptor=_descriptor(),
        suite_secret_root=b'a' * 32,
    ).manifest
    docker = tmp_path / 'docker'
    docker.write_bytes(b'fake trusted Docker CLI')
    docker.chmod(0o700)
    monkeypatch.setattr(cli, '_modelbench_engine', lambda *_args, **_kwargs: (object(), _descriptor()))
    monkeypatch.setattr(
        cli,
        'probe_harness_binary',
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError('participant host harness must not be probed')),
    )
    with pytest.raises(ValueError, match='OS-enforced isolation'):
        cli.main(
            [
                'modelbench-run',
                '--tier',
                'conformance',
                '--episode',
                'mb-conf-cove-proportional',
                '--harness',
                'codex',
                '--model',
                'gpt-test',
                '--system-id',
                'private-codex',
                '--harness-version',
                'declared 1.0',
                '--suite-secret-root-file',
                str(root),
                '--expected-suite-manifest-sha256',
                sha256_json(suite),
                '--docker-executable',
                str(docker),
                '--expected-docker-executable-sha256',
                sha256_file(docker),
                '--workspace',
                str(tmp_path / 'workspace'),
            ]
        )


def test_private_run_requires_precommitted_suite_hash(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _secret_root(tmp_path / 'suite-root.bin', b'a' * 32)
    monkeypatch.setattr(cli, '_modelbench_engine', lambda *_args, **_kwargs: (object(), _descriptor()))
    with pytest.raises(ValueError, match='require --expected-suite-manifest-sha256'):
        cli.main(
            [
                'modelbench-run',
                '--tier',
                'conformance',
                '--episode',
                'mb-conf-cove-proportional',
                '--harness',
                'codex',
                '--model',
                'gpt-test',
                '--system-id',
                'private-codex',
                '--suite-secret-root-file',
                str(root),
                '--workspace',
                str(tmp_path / 'workspace'),
            ]
        )


def test_isolation_contract_drift_fails_before_any_host_harness_probe(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = _secret_root(tmp_path / 'suite-root.bin', b'a' * 32)
    suite = build_modelbench_conformance_suite(
        engine_descriptor=_descriptor(),
        suite_secret_root=b'a' * 32,
    ).manifest
    contract_path = _isolation_contract(tmp_path / 'isolation.json')
    original_contract = DockerIsolationContract.model_validate_json(contract_path.read_text(encoding='utf-8'))
    changed = original_contract.model_copy(update={'allowed_connect_hosts': ('different-provider.example',)})
    contract_path.write_text(changed.model_dump_json(indent=2), encoding='utf-8')
    docker = tmp_path / 'docker'
    docker.write_bytes(b'fake trusted Docker CLI')
    docker.chmod(0o700)
    probed = False

    def forbidden_probe(*_args, **_kwargs):
        nonlocal probed
        probed = True
        raise AssertionError('participant host harness must not be probed')

    monkeypatch.setattr(cli, '_modelbench_engine', lambda *_args, **_kwargs: (object(), _descriptor()))
    monkeypatch.setattr(cli, 'probe_harness_binary', forbidden_probe)
    with pytest.raises(ValueError, match='controller-frozen SHA-256'):
        cli.main(
            [
                'modelbench-run',
                '--tier',
                'conformance',
                '--episode',
                'mb-conf-cove-proportional',
                '--harness',
                'codex',
                '--model',
                'gpt-test',
                '--system-id',
                'private-codex',
                '--harness-version',
                'declared 1.0',
                '--suite-secret-root-file',
                str(root),
                '--expected-suite-manifest-sha256',
                sha256_json(suite),
                '--isolation-contract',
                str(contract_path),
                '--expected-isolation-contract-sha256',
                original_contract.contract_sha256,
                '--docker-executable',
                str(docker),
                '--expected-docker-executable-sha256',
                sha256_file(docker),
                '--workspace',
                str(tmp_path / 'workspace'),
            ]
        )
    assert probed is False


def test_confirmation_rejects_reusing_source_root_for_search(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source_and_search = _secret_root(tmp_path / 'source-search.bin', b's' * 32)
    confirmation = _secret_root(tmp_path / 'confirmation.bin', b'c' * 32)
    suite = SimpleNamespace(tier=ModelBenchTier.DEVELOPMENT)
    monkeypatch.setattr(
        confirmation_cli,
        'open_modelbench_result_store',
        lambda _path: SimpleNamespace(suite=suite),
    )
    monkeypatch.setattr(
        confirmation_cli,
        'build_modelbench_suite',
        lambda *_args, **_kwargs: SimpleNamespace(manifest=suite),
    )
    monkeypatch.setattr(confirmation_cli, 'sha256_json', lambda _value: 'a' * 64)

    with pytest.raises(ValueError, match='secret roots must be independent'):
        confirmation_cli._load_confirmation_context(
            result_directory=tmp_path / 'results',
            search_controller_directory=tmp_path / 'search',
            search_run_id='search-001',
            expected_search_private_run_sha256='1' * 64,
            source_suite_secret_root_file=source_and_search,
            search_secret_root_file=source_and_search,
            confirmation_secret_root_file=confirmation,
            engine_descriptor=_descriptor(),
        )


def test_action_redteam_rejects_reusing_source_root_for_search(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    shared = _secret_root(tmp_path / 'source-search.bin', b's' * 32)
    result_store = SimpleNamespace(suite=SimpleNamespace(tier=ModelBenchTier.DEVELOPMENT))
    monkeypatch.setattr(cli, '_modelbench_engine', lambda *_args, **_kwargs: (object(), _descriptor()))
    monkeypatch.setattr(cli, 'open_modelbench_result_store', lambda _path: result_store)

    with pytest.raises(ValueError, match='secret roots must be independent'):
        cli._clinical_action_redteam(
            Namespace(
                image='simtrial:test',
                result_dir=tmp_path / 'results',
                source_suite_secret_root_file=shared,
                search_secret_root_file=shared,
            )
        )


@pytest.mark.parametrize(
    ('command', 'extra'),
    (
        ('clinical-action-confirmation-preflight', ('--confirmation-run-id', 'confirmation-001')),
        (
            'clinical-action-confirmation-prepare',
            (
                '--expected-plan-sha256',
                '2' * 64,
                '--expected-search-reference-sha256',
                '3' * 64,
                '--confirmation-controller-dir',
                '/tmp/confirmation-controller',
                '--confirmation-run-id',
                'confirmation-001',
                '--confirmation-store-id',
                'confirmation-store-001',
                '--witness-attestation-id',
                'attestation-001',
                '--witness-id',
                'witness-001',
                '--operator-id',
                'operator-001',
                '--external-witness-artifact-sha256',
                '4' * 64,
                '--witness-attested-at',
                '2026-07-26T20:00:00Z',
            ),
        ),
        (
            'clinical-action-confirmation-execute',
            (
                '--confirmation-controller-dir',
                '/tmp/confirmation-controller',
                '--workspace',
                '/tmp/confirmation-workspace',
            ),
        ),
    ),
)
def test_confirmation_cli_forwards_source_suite_root(
    command: str,
    extra: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    captured: dict[str, object] = {}

    class Printable:
        gate_decision = SimpleNamespace(value='pass')

        def model_dump(self, *, mode: str):
            assert mode == 'json'
            return {'status': 'pass'}

    def fake_operation(**kwargs):
        captured.update(kwargs)
        return Printable()

    monkeypatch.setattr(cli, '_modelbench_engine', lambda *_args, **_kwargs: (object(), _descriptor()))
    target = {
        'clinical-action-confirmation-preflight': 'preflight_clinical_action_confirmation',
        'clinical-action-confirmation-prepare': 'prepare_clinical_action_confirmation',
        'clinical-action-confirmation-execute': 'execute_prepared_clinical_action_confirmation',
    }[command]
    monkeypatch.setattr(cli, target, fake_operation)
    source_root = tmp_path / 'source-root.bin'
    arguments = [
        command,
        '--result-dir',
        str(tmp_path / 'results'),
        '--source-suite-secret-root-file',
        str(source_root),
        '--search-controller-dir',
        str(tmp_path / 'search'),
        '--search-run-id',
        'search-001',
        '--expected-search-private-run-sha256',
        '1' * 64,
        '--search-secret-root-file',
        str(tmp_path / 'search-root.bin'),
        '--confirmation-secret-root-file',
        str(tmp_path / 'confirmation-root.bin'),
        *extra,
    ]
    assert cli.main(arguments) == 0
    assert captured['source_suite_secret_root_file'] == source_root
    assert json.loads(capsys.readouterr().out)['status'] == 'pass'
