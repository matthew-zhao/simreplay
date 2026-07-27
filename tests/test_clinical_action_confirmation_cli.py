from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

import simreplay.cli as cli_module
import simreplay.clinical_action_confirmation_cli as confirmation_cli_module
from simreplay.clinical_action_confirmation_cli import (
    _read_owner_only_confirmation_root,
    execute_prepared_clinical_action_confirmation,
    prepare_clinical_action_confirmation,
    read_owner_only_search_root,
)
from simreplay.clinical_action_evaluator import ClinicalEvaluationAdapter
from simreplay.modelbench_schema import ModelBenchTier
from simreplay.schema import (
    EngineDescriptor,
    EngineDomain,
    ExecutionMode,
)

_HASH = 'a' * 64


def _engine() -> EngineDescriptor:
    return EngineDescriptor(
        engine_id='example.engine',
        engine_version='1.0',
        domain=EngineDomain.CLINICAL_TRIAL,
        adapter_id='simreplay.example',
        adapter_version='0.1',
        execution_mode=ExecutionMode.CONTAINER,
        source_url='https://example.test/engine',
        license_id='Example-1.0',
        license_url='https://example.test/license',
        engine_artifact_sha256=_HASH,
        runtime_artifact_sha256=_HASH,
    )


class _Printable:
    def __init__(
        self,
        payload: dict[str, object],
        *,
        gate_decision: str = 'pass',
    ):
        self.payload = payload
        self.gate_decision = SimpleNamespace(value=gate_decision)

    def model_dump(self, *, mode: str) -> dict[str, object]:
        assert mode == 'json'
        return self.payload


def test_confirmation_secret_root_requires_exact_owner_only_raw_bytes(
    tmp_path: Path,
) -> None:
    root = tmp_path / 'confirmation-root.bin'
    root.write_bytes(b's' * 32)
    root.chmod(0o600)

    assert _read_owner_only_confirmation_root(root) == b's' * 32
    assert read_owner_only_search_root(root) == b's' * 32

    root.chmod(0o640)
    with pytest.raises(ValueError, match='group or other'):
        _read_owner_only_confirmation_root(root)

    root.chmod(0o600)
    root.write_bytes(b's' * 31)
    with pytest.raises(ValueError, match='exactly 32 raw bytes'):
        _read_owner_only_confirmation_root(root)

    link = tmp_path / 'confirmation-root-link.bin'
    link.symlink_to(root)
    with pytest.raises(OSError):
        _read_owner_only_confirmation_root(link)


def test_confirmation_workspace_target_is_new_and_no_follow(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / 'confirmation-workspace'
    assert confirmation_cli_module.validate_clinical_action_confirmation_workspace_target(workspace) == workspace
    assert not workspace.exists()

    workspace.mkdir()
    with pytest.raises(ValueError, match='must not already exist'):
        confirmation_cli_module.validate_clinical_action_confirmation_workspace_target(workspace)

    real_parent = tmp_path / 'real-parent'
    real_parent.mkdir()
    symlink_parent = tmp_path / 'symlink-parent'
    symlink_parent.symlink_to(real_parent, target_is_directory=True)
    with pytest.raises(OSError):
        confirmation_cli_module.validate_clinical_action_confirmation_workspace_target(
            symlink_parent / 'redirected-workspace'
        )


def test_confirmation_rejects_reusing_the_search_secret_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    shared_root = tmp_path / 'shared-root.bin'
    shared_root.write_bytes(b's' * 32)
    shared_root.chmod(0o600)
    suite = SimpleNamespace(tier=ModelBenchTier.DEVELOPMENT)
    monkeypatch.setattr(
        confirmation_cli_module,
        'open_modelbench_result_store',
        lambda _path: SimpleNamespace(suite=suite),
    )
    monkeypatch.setattr(
        confirmation_cli_module,
        'build_modelbench_suite',
        lambda *_args, **_kwargs: SimpleNamespace(manifest=suite),
    )
    monkeypatch.setattr(confirmation_cli_module, 'sha256_json', lambda _value: _HASH)

    with pytest.raises(ValueError, match='secret roots must be independent'):
        confirmation_cli_module._load_confirmation_context(
            result_directory=tmp_path / 'results',
            search_controller_directory=tmp_path / 'search',
            search_run_id='search-001',
            expected_search_private_run_sha256='1' * 64,
            search_secret_root_file=shared_root,
            confirmation_secret_root_file=shared_root,
            engine_descriptor=_engine(),
        )


def test_execute_validates_reconstructed_plan_before_workspace_or_bank_burn(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = SimpleNamespace(
        summary=lambda: SimpleNamespace(lifecycle_state='prepared'),
        load_plan=lambda: object(),
    )
    monkeypatch.setattr(
        confirmation_cli_module,
        'open_clinical_action_confirmation_store',
        lambda _path: store,
    )
    monkeypatch.setattr(
        confirmation_cli_module,
        '_load_confirmation_context',
        lambda **_kwargs: object(),
    )
    monkeypatch.setattr(
        confirmation_cli_module,
        '_validate_reconstructed_plan',
        lambda **_kwargs: (_ for _ in ()).throw(ValueError('reconstructed plan mismatch')),
    )
    workspace_created = False
    simulator_dispatched = False

    def record_workspace(_path):
        nonlocal workspace_created
        workspace_created = True

    def record_dispatch(**_kwargs):
        nonlocal simulator_dispatched
        simulator_dispatched = True

    monkeypatch.setattr(
        confirmation_cli_module,
        'validate_clinical_action_confirmation_workspace_target',
        record_workspace,
    )
    monkeypatch.setattr(
        confirmation_cli_module,
        'execute_clinical_action_confirmation_once',
        record_dispatch,
    )

    with pytest.raises(ValueError, match='reconstructed plan mismatch'):
        execute_prepared_clinical_action_confirmation(
            result_directory=tmp_path / 'results',
            search_controller_directory=tmp_path / 'search',
            search_run_id='search-001',
            expected_search_private_run_sha256='1' * 64,
            confirmation_controller_directory=tmp_path / 'confirmation',
            search_secret_root_file=tmp_path / 'search-root.bin',
            confirmation_secret_root_file=tmp_path / 'root.bin',
            evaluator_adapter=cast(ClinicalEvaluationAdapter, object()),
            engine_descriptor=_engine(),
            workspace=tmp_path / 'workspace',
        )

    assert not workspace_created
    assert not simulator_dispatched


def test_prepare_cli_requires_exact_hash_and_prints_only_summary(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    captured: dict[str, object] = {}

    def fake_prepare(**kwargs):
        captured.update(kwargs)
        return _Printable(
            {
                'lifecycle_state': 'prepared',
                'selected_candidate_count': 3,
                'official_score_eligible': False,
            }
        )

    monkeypatch.setattr(cli_module, '_modelbench_engine', lambda _image: (object(), _engine()))
    monkeypatch.setattr(
        cli_module,
        'prepare_clinical_action_confirmation',
        fake_prepare,
    )
    status = cli_module.main(
        [
            'clinical-action-confirmation-prepare',
            '--result-dir',
            str(tmp_path / 'results'),
            '--search-controller-dir',
            str(tmp_path / 'search'),
            '--search-run-id',
            'search-001',
            '--expected-search-private-run-sha256',
            '1' * 64,
            '--expected-plan-sha256',
            '3' * 64,
            '--expected-search-reference-sha256',
            '4' * 64,
            '--confirmation-controller-dir',
            str(tmp_path / 'confirmation'),
            '--search-secret-root-file',
            str(tmp_path / 'search-root.bin'),
            '--confirmation-secret-root-file',
            str(tmp_path / 'root.bin'),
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
            '2' * 64,
            '--witness-attested-at',
            '2026-07-26T20:00:00Z',
        ]
    )

    assert status == 0
    assert captured['expected_search_private_run_sha256'] == '1' * 64
    assert captured['expected_plan_sha256'] == '3' * 64
    assert captured['expected_search_reference_sha256'] == '4' * 64
    assert captured['external_witness_artifact_sha256'] == '2' * 64
    assert captured['search_secret_root_file'] == tmp_path / 'search-root.bin'
    assert captured['witness_attested_at'] == datetime(2026, 7, 26, 20, 0, tzinfo=UTC)
    payload = json.loads(capsys.readouterr().out)
    assert payload['lifecycle_state'] == 'prepared'
    assert 'candidate_hash' not in json.dumps(payload)


def test_preflight_cli_prints_candidate_free_read_only_witness_request(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    captured: dict[str, object] = {}

    def fake_preflight(**kwargs):
        captured.update(kwargs)
        return _Printable(
            {
                'operation': 'read_only_confirmation_plan_preflight',
                'side_effects': 'none_no_persistence_no_bank_consumption_no_simulator_queries',
                'plan_sha256': '3' * 64,
                'search_reference_sha256': '4' * 64,
                'selected_candidate_count': 4,
                'candidate_actions_withheld': True,
                'candidate_hashes_withheld': True,
                'official_score_eligible': False,
            }
        )

    monkeypatch.setattr(cli_module, '_modelbench_engine', lambda _image: (object(), _engine()))
    monkeypatch.setattr(
        cli_module,
        'preflight_clinical_action_confirmation',
        fake_preflight,
    )
    status = cli_module.main(
        [
            'clinical-action-confirmation-preflight',
            '--result-dir',
            str(tmp_path / 'results'),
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
            '--confirmation-run-id',
            'confirmation-001',
        ]
    )

    assert status == 0
    assert captured['confirmation_run_id'] == 'confirmation-001'
    payload = json.loads(capsys.readouterr().out)
    assert payload['plan_sha256'] == '3' * 64
    assert payload['search_reference_sha256'] == '4' * 64
    assert payload['candidate_actions_withheld'] is True
    assert payload['candidate_hashes_withheld'] is True
    serialized = json.dumps(payload)
    assert 'candidate_sha256' not in serialized
    assert '"selections"' not in serialized
    assert '"action"' not in serialized


def test_preflight_cli_rejects_frontier_prefix_override_before_dispatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    dispatched = False

    def record_dispatch(**_kwargs):
        nonlocal dispatched
        dispatched = True
        raise AssertionError('removed frontier-prefix option must not dispatch')

    monkeypatch.setattr(
        cli_module,
        'preflight_clinical_action_confirmation',
        record_dispatch,
    )
    with pytest.raises(SystemExit):
        cli_module.main(
            [
                'clinical-action-confirmation-preflight',
                '--result-dir',
                str(tmp_path / 'results'),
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
                '--confirmation-run-id',
                'confirmation-001',
                '--frontier-confirmation-count',
                '1',
            ]
        )

    assert not dispatched
    assert not (tmp_path / 'confirmation-controller').exists()


def test_prepare_rejects_witnessed_plan_drift_before_store_creation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store_created = False

    monkeypatch.setattr(
        confirmation_cli_module,
        '_reconstruct_confirmation_plan',
        lambda **_kwargs: (object(), object(), object()),
    )
    monkeypatch.setattr(confirmation_cli_module, 'sha256_json', lambda _value: '3' * 64)

    def record_store_creation(*_args, **_kwargs):
        nonlocal store_created
        store_created = True
        raise AssertionError('store must not be created after witnessed plan drift')

    monkeypatch.setattr(
        confirmation_cli_module,
        'initialize_clinical_action_confirmation_store',
        record_store_creation,
    )

    with pytest.raises(ValueError, match='externally witnessed expected plan'):
        prepare_clinical_action_confirmation(
            result_directory=tmp_path / 'results',
            search_controller_directory=tmp_path / 'search',
            search_run_id='search-001',
            expected_search_private_run_sha256='1' * 64,
            expected_plan_sha256='4' * 64,
            expected_search_reference_sha256='5' * 64,
            confirmation_controller_directory=tmp_path / 'confirmation',
            search_secret_root_file=tmp_path / 'search-root.bin',
            confirmation_secret_root_file=tmp_path / 'confirmation-root.bin',
            confirmation_run_id='confirmation-001',
            confirmation_store_id='confirmation-store-001',
            witness_attestation_id='attestation-001',
            witness_id='witness-001',
            operator_id='operator-001',
            external_witness_artifact_sha256='2' * 64,
            witness_attested_at=datetime(2026, 7, 26, 20, 0, tzinfo=UTC),
            engine_descriptor=_engine(),
        )

    assert not store_created
    assert not (tmp_path / 'confirmation').exists()


def test_execute_cli_returns_nonzero_on_gate_failure_and_prints_redacted_receipt(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    captured: dict[str, object] = {}

    def fake_execute(**kwargs):
        captured.update(kwargs)
        return _Printable(
            {
                'gate_decision': 'fail',
                'selected_candidate_count': 2,
                'evaluated_candidate_count': 2,
                'confirmed_candidate_count': 1,
                'candidate_hashes_withheld': True,
                'exact_scores_withheld': True,
                'official_score_eligible': False,
            },
            gate_decision='fail',
        )

    monkeypatch.setattr(cli_module, '_modelbench_engine', lambda _image: (object(), _engine()))
    monkeypatch.setattr(
        cli_module,
        'execute_prepared_clinical_action_confirmation',
        fake_execute,
    )
    status = cli_module.main(
        [
            'clinical-action-confirmation-execute',
            '--result-dir',
            str(tmp_path / 'results'),
            '--search-controller-dir',
            str(tmp_path / 'search'),
            '--search-run-id',
            'search-001',
            '--expected-search-private-run-sha256',
            '1' * 64,
            '--confirmation-controller-dir',
            str(tmp_path / 'confirmation'),
            '--search-secret-root-file',
            str(tmp_path / 'search-root.bin'),
            '--confirmation-secret-root-file',
            str(tmp_path / 'root.bin'),
            '--workspace',
            str(tmp_path / 'workspace'),
        ]
    )

    assert status == 4
    assert captured['search_run_id'] == 'search-001'
    payload = json.loads(capsys.readouterr().out)
    assert payload['gate_decision'] == 'fail'
    assert payload['candidate_hashes_withheld'] is True
    assert 'candidate_sha256' not in json.dumps(payload)


def test_prepare_cli_rejects_noncanonical_expected_hash(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        cli_module.main(
            [
                'clinical-action-confirmation-prepare',
                '--result-dir',
                str(tmp_path / 'results'),
                '--search-controller-dir',
                str(tmp_path / 'search'),
                '--search-run-id',
                'search-001',
                '--expected-search-private-run-sha256',
                'A' * 64,
                '--expected-plan-sha256',
                '3' * 64,
                '--expected-search-reference-sha256',
                '4' * 64,
                '--confirmation-controller-dir',
                str(tmp_path / 'confirmation'),
                '--search-secret-root-file',
                str(tmp_path / 'search-root.bin'),
                '--confirmation-secret-root-file',
                str(tmp_path / 'root.bin'),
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
                '2' * 64,
                '--witness-attested-at',
                '2026-07-26T20:00:00Z',
            ]
        )
