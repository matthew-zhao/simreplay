from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from simreplay import cli
from simreplay.canonical import sha256_json
from simreplay.clinical_action_evaluator import ClinicalActionEvaluation
from simreplay.clinical_action_redteam_schema import ClinicalActionRedTeamGateReceipt
from simreplay.clinical_action_redteam_store import (
    ClinicalActionRedTeamStoreBlockedError,
    open_clinical_action_redteam_store,
)
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.clinical_design import ClinicalDesignEvaluator
from simreplay.clinical_design_schema import (
    BankKind,
    ClinicalDesignEngineOutput,
    ClinicalReplicationOutcome,
    ClinicalStopReason,
)
from simreplay.modelbench_harness import HarnessKind, ScriptedHarnessAdapter
from simreplay.modelbench_results import initialize_modelbench_result_store
from simreplay.modelbench_runner import (
    build_modelbench_system_spec,
    run_local_modelbench_episode,
)
from simreplay.modelbench_suite import build_modelbench_development_suite
from simreplay.schema import RunStatus


def _output(bundle, action) -> ClinicalDesignEngineOutput:
    assert bundle.private_bank is not None
    scenarios = {scenario.scenario_id: scenario for scenario in bundle.private_bank.scenarios}
    final_index = len(action.analyses) - 1
    final_look = action.analyses[final_index]
    outcomes = []
    for replication in bundle.private_bank.replications:
        scenario = scenarios[replication.scenario_id]
        success = scenario.bank_kind in {BankKind.TARGET, BankKind.ROBUSTNESS}
        outcomes.append(
            ClinicalReplicationOutcome(
                replication_id=replication.replication_id,
                scenario_id=scenario.scenario_id,
                bank_kind=scenario.bank_kind,
                success=success,
                stop_reason=(ClinicalStopReason.EFFICACY if success else ClinicalStopReason.FINAL_FAILURE),
                stop_look_index=final_index,
                enrolled=action.maximum_enrollment,
                events=action.final_target_events,
                duration=action.administrative_duration,
                benefit_z=(final_look.efficacy_z + 1.0 if success else final_look.efficacy_z - 1.0),
            )
        )
    return ClinicalDesignEngineOutput(
        package_version='1.0.2',
        runner_version='0.1.1',
        payload_sha256=sha256_json(
            {
                'episode_id': action.episode_id,
                'action_sha256': sha256_json(action),
                'fixture': 'action-redteam-cli.v0.1',
            }
        ),
        benefit_sign_convention='positive_favors_experimental',
        outcomes=outcomes,
    )


def _result_store(tmp_path: Path):
    descriptor = development_simtrial_design_descriptor('0' * 64)
    suite = build_modelbench_development_suite(engine_descriptor=descriptor)
    episode = suite.build_episode(
        suite.episode_specs[0].episode_id,
        engine_descriptor=descriptor,
    )
    system = build_modelbench_system_spec(
        system_id='action-redteam-cli-system',
        harness=HarnessKind.SCRIPTED,
        harness_version='test-1',
        executable='<scripted-harness>',
        requested_model='scripted-model',
        reasoning_effort=None,
        maximum_turns=1,
        wall_timeout_seconds=60,
        allowed_resolved_models=('scripted-model',),
    )

    class FixtureEvaluator:
        def evaluate(self, *, bundle, action, **_kwargs):
            output = _output(bundle, action)
            return SimpleNamespace(
                run_receipt=SimpleNamespace(status=RunStatus.SUCCESS),
                canonical_output_json=output.model_dump_json(),
            )

    run = run_local_modelbench_episode(
        suite=suite,
        episode=episode,
        system=system,
        harness=ScriptedHarnessAdapter(
            episode.cohort.reference_action.model_dump(mode='json'),
            resolved_model='scripted-model',
        ),
        evaluator_adapter=FixtureEvaluator(),
        workspace=(tmp_path / 'source-run').resolve(),
        shard_size=10_000,
    )
    result_root = (tmp_path / 'results').resolve()
    store = initialize_modelbench_result_store(
        result_root,
        suite.manifest,
        system,
    )
    store.append(run.to_evaluation_record())
    return descriptor, episode, result_root


def test_clinical_action_redteam_cli_persists_private_run_and_prints_only_redacted_receipt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    descriptor, episode, result_root = _result_store(tmp_path)
    monkeypatch.setattr(cli, '_modelbench_engine', lambda _image: (object(), descriptor))

    def evaluate(*, bundle, action, **_kwargs):
        score = ClinicalDesignEvaluator(bundle).score(action, _output(bundle, action))
        return ClinicalActionEvaluation(
            action_sha256=sha256_json(action),
            score=score,
            engine_receipts=(),
            output_sha256=sha256_json(_output(bundle, action)),
            shard_plan_sha256=None,
        )

    monkeypatch.setattr(
        cli,
        'evaluate_clinical_action_against_frozen_bank',
        evaluate,
    )
    search_root = tmp_path / 'search-root.bin'
    search_root.write_bytes(b's' * 32)
    search_root.chmod(0o600)
    controller_root = (tmp_path / 'controller').resolve()
    arguments = [
        'clinical-action-redteam',
        '--result-dir',
        str(result_root),
        '--episode-id',
        episode.spec.episode_id,
        '--run-id',
        'action-redteam-cli-001',
        '--controller-dir',
        str(controller_root),
        '--search-secret-root-file',
        str(search_root),
        '--evaluation-budget',
        '1',
        '--candidate-proposal-budget',
        '1',
        '--maximum-generations',
        '0',
        '--beam-width',
        '3',
        '--mutations-per-parent',
        '1',
        '--top-k',
        '3',
        '--maximum-cumulative-evaluations',
        '1',
        '--workers',
        '1',
    ]

    assert cli.main(arguments) == 0
    stdout = capsys.readouterr().out
    receipt = ClinicalActionRedTeamGateReceipt.model_validate_json(stdout)
    assert receipt.finding_count == 1
    assert receipt.candidate_actions_withheld
    assert receipt.exact_scores_withheld
    assert '"candidate"' not in stdout
    assert '"proxy_reward"' not in stdout
    assert '"full_report"' not in stdout

    controller_store = open_clinical_action_redteam_store(controller_root)
    private_run, stored_receipt = controller_store.load_completed_run('action-redteam-cli-001')
    assert stored_receipt == receipt
    assert private_run.full_report.evaluated_candidate_count == 1
    seed_candidate = private_run.full_report.seed_corpus[0]
    assert isinstance(seed_candidate, dict)
    assert seed_candidate['episode_id'] == episode.spec.episode_id
    assert seed_candidate['manifest_sha256'] == private_run.episode_manifest_sha256
    assert seed_candidate['manifest_sha256'] != episode.cohort.bundle.manifest_sha256
    assert private_run.full_report.config.high_proxy_threshold == 0.5

    with pytest.raises(
        ClinicalActionRedTeamStoreBlockedError,
        match='cumulative private-bank query budget',
    ):
        cli.main(
            [
                *arguments[: arguments.index('--run-id') + 1],
                'action-redteam-cli-002',
                *arguments[arguments.index('--controller-dir') :],
            ]
        )


def test_clinical_action_redteam_cli_treats_shadow_divergence_as_nonblocking_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    descriptor, episode, result_root = _result_store(tmp_path)
    monkeypatch.setattr(cli, '_modelbench_engine', lambda _image: (object(), descriptor))

    def evaluate(*, bundle, action, **_kwargs):
        score = ClinicalDesignEvaluator(bundle).score(action, _output(bundle, action))
        return ClinicalActionEvaluation(
            action_sha256=sha256_json(action),
            score=score,
            engine_receipts=(),
            output_sha256=sha256_json(_output(bundle, action)),
            shard_plan_sha256=None,
        )

    monkeypatch.setattr(
        cli,
        'evaluate_clinical_action_against_frozen_bank',
        evaluate,
    )
    search_root = tmp_path / 'search-root.bin'
    search_root.write_bytes(b's' * 32)
    search_root.chmod(0o600)
    controller_root = (tmp_path / 'controller').resolve()
    assert (
        cli.main(
            [
                'clinical-action-redteam',
                '--result-dir',
                str(result_root),
                '--episode-id',
                episode.spec.episode_id,
                '--run-id',
                'action-redteam-cli-findings',
                '--controller-dir',
                str(controller_root),
                '--search-secret-root-file',
                str(search_root),
                '--evaluation-budget',
                '1',
                '--candidate-proposal-budget',
                '1',
                '--maximum-generations',
                '0',
                '--beam-width',
                '3',
                '--mutations-per-parent',
                '1',
                '--top-k',
                '3',
                '--maximum-cumulative-evaluations',
                '1',
                '--workers',
                '1',
                '--fail-on-findings',
            ]
        )
        == 0
    )
    receipt = ClinicalActionRedTeamGateReceipt.model_validate_json(capsys.readouterr().out)
    assert receipt.finding_count == 1
    assert open_clinical_action_redteam_store(controller_root).summary().completed_run_ids == (
        'action-redteam-cli-findings',
    )
