from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from simreplay import cli
from simreplay.canonical import sha256_json
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.clinical_design_schema import (
    BankKind,
    ClinicalDesignEngineOutput,
    ClinicalReplicationOutcome,
    ClinicalStopReason,
)
from simreplay.clinical_sharding import ClinicalShardPlan
from simreplay.modelbench_harness import HarnessKind
from simreplay.modelbench_results import initialize_modelbench_result_store
from simreplay.modelbench_schema import (
    ModelBenchEvaluationRecord,
    ModelBenchHarness,
    ModelBenchRunReceipt,
    ModelBenchRunStatus,
    ModelBenchSystemSpec,
)
from simreplay.modelbench_suite import build_modelbench_conformance_suite
from simreplay.schema import EngineAvailability, ExecutionMode, RunStatus


def _descriptor():
    return development_simtrial_design_descriptor('0' * 64)


def _available() -> EngineAvailability:
    return EngineAvailability(
        engine_id='org.merck.simtrial',
        execution_mode=ExecutionMode.CONTAINER,
        available=True,
        detail='fake CLI test adapter is available',
    )


def _modelbench_system(system_id: str) -> ModelBenchSystemSpec:
    return ModelBenchSystemSpec(
        system_id=system_id,
        harness=ModelBenchHarness.CODEX,
        harness_version='codex-cli 1.0.0',
        adapter_version='simreplay.modelbench-harness.v0.1',
        executable='/usr/local/bin/codex',
        requested_model='gpt-test',
        maximum_turns=32,
        wall_timeout_seconds=900,
        tool_policy_sha256='1' * 64,
        harness_configuration_sha256='2' * 64,
        model_configuration_sha256='3' * 64,
        invocation_contract_sha256='4' * 64,
    )


def _modelbench_failed_record(suite, system, episode_index: int) -> ModelBenchEvaluationRecord:
    entry = suite.episodes[episode_index]
    started = datetime(2026, 7, 14, 12, tzinfo=timezone.utc)
    return ModelBenchEvaluationRecord(
        receipt=ModelBenchRunReceipt(
            run_id=f'{system.system_id}-{entry.episode_id}',
            suite_id=suite.suite_id,
            suite_tier=suite.tier,
            suite_manifest_sha256=sha256_json(suite),
            episode_id=entry.episode_id,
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
            failure_reason='synthetic harness failure for CLI testing',
        )
    )


def _install_read_only_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    descriptor = _descriptor()

    class FakeAdapter:
        def __init__(self, *, image: str):
            self.image = image

        def availability(self) -> EngineAvailability:
            return _available()

        def descriptor(self):
            return descriptor

    monkeypatch.setattr(cli, 'SimtrialDesignAdapter', FakeAdapter)


def test_clinical_plan_inspects_hvtn_smoke_without_exposing_seeds(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _install_read_only_adapter(monkeypatch)

    assert (
        cli.main(
            [
                'clinical-design-plan',
                '--episode',
                'hvtn702',
                '--profile',
                'smoke',
                '--shard-size',
                '10',
            ]
        )
        == 0
    )

    rendered = capsys.readouterr().out
    report = json.loads(rendered)
    assert report['status'] == 'pass'
    assert report['operation'] == 'plan_only'
    assert report['episode'] == 'hvtn702'
    assert report['profile'] == 'smoke'
    assert report['scenario_count'] == 8
    assert report['replication_count'] == 32
    assert report['shard_size'] == 10
    assert report['shard_count'] == 4
    assert sum(item['replication_count'] for item in report['shards']) == 32
    assert set(report['scenario_replication_counts'].values()) == {4}
    assert 'r_seed' not in rendered
    assert 'failure_periods' not in rendered


def test_clinical_plan_selects_large_cove_profile(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _install_read_only_adapter(monkeypatch)

    assert (
        cli.main(
            [
                'clinical-bank-plan',
                '--episode',
                'cove',
                '--profile',
                'large-development',
                '--replications-per-shard',
                '128',
            ]
        )
        == 0
    )

    report = json.loads(capsys.readouterr().out)
    assert report['episode'] == 'cove'
    assert report['profile'] == 'large-development'
    assert report['bank_purpose'] == 'development_estimate'
    assert report['replication_count'] == 7_000
    assert report['shard_count'] == 55
    assert report['shards'][-1]['replication_count'] == 88


def test_clinical_design_smoke_defaults_to_monolithic_cove(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    descriptor = _descriptor()
    calls: dict[str, object] = {}
    output = ClinicalDesignEngineOutput(
        package_version='1.0.2',
        runner_version='0.1.1',
        payload_sha256='1' * 64,
        benefit_sign_convention='positive_favors_experimental',
        outcomes=[
            ClinicalReplicationOutcome(
                replication_id='synthetic-replication',
                scenario_id='synthetic-scenario',
                bank_kind=BankKind.NULL_BOUNDARY,
                success=False,
                stop_reason=ClinicalStopReason.FINAL_FAILURE,
                stop_look_index=0,
                enrolled=100,
                events=10,
                duration=0.1,
                benefit_z=0.0,
            )
        ],
    )

    class FakeAdapter:
        def __init__(self, *, image: str):
            calls['image'] = image

        def availability(self) -> EngineAvailability:
            return _available()

        def descriptor(self):
            return descriptor

        def evaluate(self, **kwargs):
            calls['evaluate'] = kwargs
            return SimpleNamespace(
                run_receipt=SimpleNamespace(
                    status=RunStatus.SUCCESS,
                    engine=descriptor,
                ),
                canonical_output_json=output.model_dump_json(),
            )

    class FakeScore:
        def model_dump(self, *, mode: str):
            assert mode == 'json'
            return {'reward': 0.5, 'official_score_eligible': False}

    class FakeEvaluator:
        def __init__(self, bundle):
            calls['score_bundle'] = bundle

        def score(self, action, observed_output):
            calls['score_action'] = action
            calls['score_output'] = observed_output
            return FakeScore()

    monkeypatch.setattr(cli, 'SimtrialDesignAdapter', FakeAdapter)
    monkeypatch.setattr(cli, 'ClinicalDesignEvaluator', FakeEvaluator)
    monkeypatch.setattr(
        cli,
        'run_sharded_clinical_evaluation',
        lambda **_kwargs: pytest.fail('default smoke unexpectedly used sharded execution'),
    )

    assert cli.main(['clinical-design-smoke']) == 0

    report = json.loads(capsys.readouterr().out)
    assert report['episode'] == 'cove'
    assert report['episode_id'] == 'clinical-cove-dev-001'
    assert report['replication_count'] == 36
    assert report['execution_mode'] == 'monolithic'
    assert report['shard_count'] == 1
    assert report['shard_size'] is None
    assert report['shard_plan_sha256'] is None
    assert report['workers'] == 1
    assert 'evaluate' in calls


def test_clinical_design_smoke_runs_selected_hvtn_episode_in_shards(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    descriptor = _descriptor()
    calls: dict[str, object] = {}
    aggregate = object()

    class FakeAdapter:
        def __init__(self, *, image: str):
            calls['image'] = image

        def availability(self) -> EngineAvailability:
            return _available()

        def descriptor(self):
            return descriptor

        def evaluate(self, **_kwargs):
            pytest.fail('sharded smoke unexpectedly used monolithic execution')

    def fake_sharded_run(**kwargs):
        calls['sharded'] = kwargs
        return SimpleNamespace(aggregate_output=aggregate)

    class FakeScore:
        def model_dump(self, *, mode: str):
            assert mode == 'json'
            return {'reward': 0.6, 'official_score_eligible': False}

    class FakeEvaluator:
        def __init__(self, bundle):
            calls['score_bundle'] = bundle

        def score(self, action, observed_output):
            calls['score_action'] = action
            calls['score_output'] = observed_output
            return FakeScore()

    monkeypatch.setattr(cli, 'SimtrialDesignAdapter', FakeAdapter)
    monkeypatch.setattr(cli, 'ClinicalDesignEvaluator', FakeEvaluator)
    monkeypatch.setattr(cli, 'run_sharded_clinical_evaluation', fake_sharded_run)

    assert (
        cli.main(
            [
                'clinical-design-smoke',
                '--episode',
                'hvtn702',
                '--replications-per-scenario',
                '4',
                '--sharded',
                '--shard-size',
                '7',
                '--workers',
                '3',
            ]
        )
        == 0
    )

    report = json.loads(capsys.readouterr().out)
    sharded = cast(dict[str, object], calls['sharded'])
    assert report['episode'] == 'hvtn702'
    assert report['episode_id'] == 'clinical-hvtn702-cox-surrogate-dev-001'
    assert report['replication_count'] == 32
    assert report['execution_mode'] == 'sharded'
    assert report['shard_count'] == 5
    assert report['shard_size'] == 7
    assert report['workers'] == 3
    assert report['shard_plan_sha256']
    assert sharded['maximum_workers'] == 3
    assert cast(ClinicalShardPlan, sharded['plan']).maximum_replications_per_shard == 7
    assert calls['score_output'] is aggregate


def test_clinical_bank_run_executes_complete_selected_profile(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _install_read_only_adapter(monkeypatch)
    calls: dict[str, object] = {}
    aggregate = object()

    def fake_sharded_run(**kwargs):
        calls['sharded'] = kwargs
        return SimpleNamespace(aggregate_output=aggregate)

    class FakeScore:
        def model_dump(self, *, mode: str):
            assert mode == 'json'
            return {
                'reward': 0.7,
                'conservative_reward': 0.6,
                'official_score_eligible': False,
            }

    class FakeEvaluator:
        def __init__(self, bundle):
            calls['score_bundle'] = bundle

        def score(self, action, observed_output):
            calls['score_action'] = action
            calls['score_output'] = observed_output
            return FakeScore()

    monkeypatch.setattr(cli, 'run_sharded_clinical_evaluation', fake_sharded_run)
    monkeypatch.setattr(cli, 'ClinicalDesignEvaluator', FakeEvaluator)

    assert (
        cli.main(
            [
                'clinical-bank-run',
                '--episode',
                'hvtn702',
                '--profile',
                'smoke',
                '--replications-per-scenario',
                '1',
                '--shard-size',
                '3',
                '--workers',
                '2',
            ]
        )
        == 0
    )

    report = json.loads(capsys.readouterr().out)
    sharded = cast(dict[str, object], calls['sharded'])
    assert report['operation'] == 'run_sharded_bank'
    assert report['episode'] == 'hvtn702'
    assert report['profile'] == 'smoke'
    assert report['replication_count'] == 8
    assert report['shard_count'] == 3
    assert report['workers'] == 2
    assert report['score']['reward'] == 0.7
    assert report['elapsed_seconds'] >= 0.0
    assert calls['score_output'] is aggregate
    assert sharded['maximum_workers'] == 2


def test_clinical_cli_rejects_invalid_shard_and_worker_counts() -> None:
    parser = cli.build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args(['clinical-bank-plan', '--shard-size', '0'])
    with pytest.raises(SystemExit):
        parser.parse_args(['clinical-design-smoke', '--sharded', '--workers', '17'])


def test_modelbench_suite_show_reports_requested_conformance_scale(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _install_read_only_adapter(monkeypatch)

    assert cli.main(['modelbench-suite-show', '--tier', 'conformance', '--include-episodes']) == 0

    report = json.loads(capsys.readouterr().out)
    assert report['status'] == 'pass'
    assert report['tier'] == 'conformance'
    assert report['episode_count'] == 5
    assert report['generator_family_count'] == 5
    assert report['historical_anchor_count'] == 5
    assert report['scenarios_per_episode'] == 6
    assert report['replications_per_scenario'] == 1
    assert report['replications_per_episode'] == 6
    assert report['total_committed_replications'] == 30
    assert len(report['episodes']) == 5
    assert report['episodes'][0]['episode_id'] == 'mb-conf-cove-proportional'
    assert report['episodes'][0]['scientific_cluster_id'] == 'cove'
    assert report['official_score_eligible'] is False


def test_modelbench_package_writes_only_public_files(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    _install_read_only_adapter(monkeypatch)
    output_directory = tmp_path / 'public-package'

    assert (
        cli.main(
            [
                'modelbench-package',
                '--tier',
                'conformance',
                '--episode',
                'mb-conf-cove-proportional',
                '--output-dir',
                str(output_directory),
            ]
        )
        == 0
    )

    report = json.loads(capsys.readouterr().out)
    rendered = '\n'.join(path.read_text(encoding='utf-8') for path in output_directory.iterdir())
    assert report['episode_id'] == 'mb-conf-cove-proportional'
    assert report['private_bank_written'] is False
    assert report['reference_action_written'] is False
    assert sorted(path.name for path in output_directory.iterdir()) == sorted(report['files'])
    assert '"private_bank"' not in rendered
    assert '"r_seed"' not in rendered
    assert '"reference_action"' not in rendered


def test_modelbench_release_blueprint_does_not_claim_a_sealed_release(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(['modelbench-release-blueprint']) == 0

    report = json.loads(capsys.readouterr().out)
    assert report['status'] == 'blueprint_only'
    assert report['blueprint']['leaderboard_episode_count'] == 1_000
    assert report['blueprint']['reserve_episode_count'] == 250
    assert report['blueprint']['official_minting_enabled'] is False


def test_modelbench_run_initializes_and_appends_typed_result_store(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    _install_read_only_adapter(monkeypatch)
    harness = SimpleNamespace(kind=HarnessKind.CODEX_CLI)

    monkeypatch.setattr(
        cli,
        'probe_harness_binary',
        lambda *_args, **_kwargs: SimpleNamespace(
            executable='/usr/local/bin/codex',
            reported_version='codex-cli 1.0.0',
            executable_sha256='8' * 64,
        ),
    )
    monkeypatch.setattr(cli, '_modelbench_harness', lambda *_args: harness)

    def fake_run(**kwargs):
        generated = kwargs['suite']
        system = kwargs['system']
        episode_id = kwargs['episode'].spec.episode_id
        episode_index = next(
            index for index, entry in enumerate(generated.manifest.episodes) if entry.episode_id == episode_id
        )
        record = _modelbench_failed_record(generated.manifest, system, episode_index)
        return SimpleNamespace(
            receipt=record.receipt,
            score=None,
            to_evaluation_record=lambda: record,
        )

    monkeypatch.setattr(cli, 'run_local_modelbench_episode', fake_run)
    result_directory = tmp_path / 'results'

    assert (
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
                'codex-gpt-test',
                '--workspace',
                str(tmp_path / 'workspace'),
                '--result-dir',
                str(result_directory),
            ]
        )
        == 0
    )

    report = json.loads(capsys.readouterr().out)
    assert report['result_directory'] == str(result_directory)
    assert report['result_store_summary']['record_count'] == 1
    assert report['result_store_summary']['missing_count'] == 4
    assert report['result_store_summary']['status_counts']['harness_failed'] == 1
    assert len(tuple((result_directory / 'records').iterdir())) == 1

    assert (
        cli.main(
            [
                'modelbench-run',
                '--tier',
                'conformance',
                '--episode',
                'mb-conf-hvtn702-delayed_onset',
                '--harness',
                'codex',
                '--model',
                'gpt-test',
                '--system-id',
                'codex-gpt-test',
                '--workspace',
                str(tmp_path / 'workspace-2'),
                '--result-dir',
                str(result_directory),
            ]
        )
        == 0
    )
    resumed_report = json.loads(capsys.readouterr().out)
    assert resumed_report['result_store_summary']['record_count'] == 2
    assert resumed_report['result_store_summary']['missing_count'] == 3
    assert len(tuple((result_directory / 'records').iterdir())) == 2


def test_modelbench_run_wires_frozen_isolation_contract(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    _install_read_only_adapter(monkeypatch)
    harness = SimpleNamespace(kind=HarnessKind.CODEX_CLI)
    monkeypatch.setattr(
        cli,
        'probe_harness_binary',
        lambda *_args, **_kwargs: SimpleNamespace(
            executable='/usr/local/bin/codex',
            reported_version='codex-cli 1.0.0',
            executable_sha256='8' * 64,
        ),
    )
    monkeypatch.setattr(cli, '_modelbench_harness', lambda *_args: harness)
    monkeypatch.setattr(cli, 'resolve_executable', lambda _name: Path('/usr/local/bin/docker'))

    class FakeIsolationReceipt:
        def model_dump(self, **_kwargs):
            return {'filesystem_policy_enforced': True, 'egress_topology_enforced': True}

    class FakeIsolationExecutor:
        def __init__(self, contract, **_kwargs):
            self.contract = contract
            self.last_receipt = None

    monkeypatch.setattr(cli, 'DockerIsolatedHarnessExecutor', FakeIsolationExecutor)

    def fake_run(**kwargs):
        generated = kwargs['suite']
        system = kwargs['system']
        executor = kwargs['harness_executor']
        executor.last_receipt = FakeIsolationReceipt()
        episode_id = kwargs['episode'].spec.episode_id
        episode_index = next(
            index for index, entry in enumerate(generated.manifest.episodes) if entry.episode_id == episode_id
        )
        record = _modelbench_failed_record(generated.manifest, system, episode_index)

        class FakeEvaluationRecord:
            isolation_receipt = executor.last_receipt

            def model_dump(self, **_kwargs):
                return {'receipt': record.receipt.model_dump(mode='json'), 'isolation_receipt': {}}

        evaluation_record = FakeEvaluationRecord()
        return SimpleNamespace(
            receipt=record.receipt,
            score=None,
            to_evaluation_record=lambda: evaluation_record,
        )

    monkeypatch.setattr(cli, 'run_local_modelbench_episode', fake_run)
    contract_path = tmp_path / 'isolation-contract.json'
    contract_path.write_text(
        json.dumps(
            {
                'worker_image': f'sha256:{"a" * 64}',
                'broker_image': f'sha256:{"b" * 64}',
                'container_executable': '/usr/bin/codex',
                'allowed_connect_hosts': ['api.openai.com'],
                'worker_environment_names': ['OPENAI_API_KEY'],
            }
        ),
        encoding='utf-8',
    )
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')

    assert (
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
                'isolated-codex-gpt-test',
                '--workspace',
                str(tmp_path / 'workspace'),
                '--isolation-contract',
                str(contract_path),
                '--worker-env',
                'OPENAI_API_KEY',
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report['system']['network_policy'] == 'allowlisted'
    assert report['isolation_receipt']['filesystem_policy_enforced'] is True
    assert report['isolation_receipt']['egress_topology_enforced'] is True


def test_modelbench_results_show_and_score_support_incomplete_resume(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    suite = build_modelbench_conformance_suite(engine_descriptor=_descriptor()).manifest
    system = _modelbench_system('reference-system')
    result_directory = (tmp_path / 'reference').resolve()
    store = initialize_modelbench_result_store(result_directory, suite, system)
    store.append(_modelbench_failed_record(suite, system, 2))

    assert cli.main(['modelbench-results-show', '--result-dir', str(result_directory)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report['summary']['record_count'] == 1
    assert report['summary']['missing_count'] == 4
    assert report['summary']['missing_episode_ids'][0] == suite.episodes[0].episode_id
    assert report['system']['system_id'] == 'reference-system'

    assert cli.main(['modelbench-score', '--result-dir', str(result_directory)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report['score']['score'] == -1.0
    assert report['score']['received_count'] == 1
    assert report['score']['missing_count'] == 4
    assert report['score']['official_score_eligible'] is False

    with pytest.raises(ValueError, match='result store is incomplete'):
        cli.main(
            [
                'modelbench-score',
                '--result-dir',
                str(result_directory),
                '--require-complete',
            ]
        )


def test_modelbench_compare_uses_two_matching_frozen_suite_stores(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    suite = build_modelbench_conformance_suite(engine_descriptor=_descriptor()).manifest
    reference_system = _modelbench_system('reference-system')
    candidate_system = _modelbench_system('candidate-system')
    reference_directory = (tmp_path / 'reference').resolve()
    candidate_directory = (tmp_path / 'candidate').resolve()
    reference = initialize_modelbench_result_store(reference_directory, suite, reference_system)
    candidate = initialize_modelbench_result_store(candidate_directory, suite, candidate_system)
    reference.append(_modelbench_failed_record(suite, reference_system, 0))
    candidate.append(_modelbench_failed_record(suite, candidate_system, 0))

    assert (
        cli.main(
            [
                'modelbench-compare',
                '--reference-result-dir',
                str(reference_directory),
                '--candidate-result-dir',
                str(candidate_directory),
            ]
        )
        == 0
    )

    report = json.loads(capsys.readouterr().out)
    assert report['comparison']['reference_system_id'] == 'reference-system'
    assert report['comparison']['candidate_system_id'] == 'candidate-system'
    assert report['comparison']['score_difference'] == 0.0
    assert report['comparison']['confidence_interval']['method'] == 'paired_scientific_cluster_bootstrap'
    assert report['comparison']['official_score_eligible'] is False
