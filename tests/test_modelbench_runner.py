from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from simreplay.canonical import sha256_bytes
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.clinical_design_schema import (
    BankKind,
    ClinicalDesignEngineOutput,
    ClinicalReplicationOutcome,
    ClinicalStopReason,
)
from simreplay.modelbench_clinical import build_modelbench_clinical_episode
from simreplay.modelbench_harness import HarnessKind, ScriptedHarnessAdapter
from simreplay.modelbench_isolation import DockerIsolationContract
from simreplay.modelbench_runner import (
    build_modelbench_system_spec,
    probe_harness_binary,
    run_local_modelbench_episode,
)
from simreplay.modelbench_schema import ModelBenchNetworkPolicy, ModelBenchRunStatus
from simreplay.modelbench_suite import build_modelbench_conformance_suite
from simreplay.schema import RunStatus


def _descriptor():
    return development_simtrial_design_descriptor('0' * 64)


def _suite_and_episode():
    suite = build_modelbench_conformance_suite(engine_descriptor=_descriptor())
    spec = suite.episode_specs[0]
    episode = build_modelbench_clinical_episode(spec, engine_descriptor=_descriptor())
    return suite, episode


def _system():
    return build_modelbench_system_spec(
        system_id='scripted-reference-system',
        harness=HarnessKind.SCRIPTED,
        harness_version='test-1',
        executable='<scripted-harness>',
        requested_model='scripted-reference-model',
        reasoning_effort=None,
        maximum_turns=1,
        wall_timeout_seconds=60,
        allowed_resolved_models=('scripted-policy-v1', 'scripted-model'),
    )


def test_harness_binary_identity_is_measured_from_the_executable(tmp_path: Path) -> None:
    executable = tmp_path / 'fixture-harness'
    contents = b'#!/bin/sh\nprintf "fixture-harness 1.2.3\\n"\n'
    executable.write_bytes(contents)
    executable.chmod(0o700)

    identity = probe_harness_binary(str(executable), cwd=tmp_path)

    assert identity.executable == str(executable.resolve())
    assert identity.reported_version == 'fixture-harness 1.2.3'
    assert identity.executable_sha256 == sha256_bytes(contents)


def test_local_system_spec_does_not_claim_enforced_network_isolation() -> None:
    assert _system().network_policy == ModelBenchNetworkPolicy.UNRESTRICTED
    assert _system().maximum_turns_enforced is False


def test_isolated_system_spec_binds_allowlist_contract() -> None:
    contract = DockerIsolationContract(
        worker_image=f'sha256:{"a" * 64}',
        broker_image=f'sha256:{"b" * 64}',
        container_executable='/usr/bin/codex',
        allowed_connect_hosts=('api.openai.com',),
    )
    system = build_modelbench_system_spec(
        system_id='isolated-codex-system',
        harness=HarnessKind.CODEX_CLI,
        harness_version='test-1',
        executable='/host/bin/codex',
        requested_model='gpt-test',
        reasoning_effort=None,
        maximum_turns=1,
        wall_timeout_seconds=60,
        isolation_contract=contract,
    )

    assert system.network_policy == ModelBenchNetworkPolicy.ALLOWLISTED
    assert system.environment_artifact_sha256 == contract.contract_sha256


class PerfectFakeEvaluator:
    def evaluate(self, *, bundle, action, **_kwargs):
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
                    benefit_z=final_look.efficacy_z + 1.0 if success else 0.0,
                )
            )
        output = ClinicalDesignEngineOutput(
            package_version='1.0.2',
            runner_version='0.1.1',
            payload_sha256='1' * 64,
            benefit_sign_convention='positive_favors_experimental',
            outcomes=outcomes,
        )
        return SimpleNamespace(
            run_receipt=SimpleNamespace(status=RunStatus.SUCCESS),
            canonical_output_json=output.model_dump_json(),
        )


def test_scripted_model_runs_through_validation_simulator_and_reward(tmp_path: Path) -> None:
    suite, episode = _suite_and_episode()
    harness = ScriptedHarnessAdapter(
        episode.cohort.reference_action.model_dump(mode='json'),
        resolved_model='scripted-policy-v1',
    )

    result = run_local_modelbench_episode(
        suite=suite,
        episode=episode,
        system=_system(),
        harness=harness,
        evaluator_adapter=PerfectFakeEvaluator(),
        workspace=(tmp_path / 'run').resolve(),
    )

    assert result.receipt.status == ModelBenchRunStatus.SUCCESS
    assert result.receipt.resolved_model == 'scripted-policy-v1'
    assert result.receipt.applied_reward > 0.0
    assert result.action == episode.cohort.reference_action
    assert result.score is not None
    record = result.to_evaluation_record()
    assert record.clinical_action == result.action
    assert record.clinical_score == result.score
    record.validate_against(suite.manifest, _system())
    assert result.receipt.official_score_eligible is False
    assert sorted(path.name for path in (tmp_path / 'run' / 'public').iterdir()) == [
        'TASK.md',
        'action.schema.json',
        'clinical-manifest.json',
        'prompt.json',
        'source-dossier.json',
    ]


def test_local_runner_accepts_a_controller_frozen_unique_run_id(tmp_path: Path) -> None:
    suite, episode = _suite_and_episode()
    harness = ScriptedHarnessAdapter(
        episode.cohort.reference_action.model_dump(mode='json'),
        resolved_model='scripted-policy-v1',
    )

    result = run_local_modelbench_episode(
        suite=suite,
        episode=episode,
        system=_system(),
        harness=harness,
        evaluator_adapter=PerfectFakeEvaluator(),
        workspace=(tmp_path / 'run-id-override').resolve(),
        run_id_override='nuisance-system-a-pair-00-exact-repeat',
    )

    assert result.receipt.run_id == 'nuisance-system-a-pair-00-exact-repeat'
    assert result.receipt.status == ModelBenchRunStatus.SUCCESS


def test_schema_invalid_model_action_receives_frozen_penalty_without_simulation(tmp_path: Path) -> None:
    suite, episode = _suite_and_episode()
    harness = ScriptedHarnessAdapter({'episode_id': episode.spec.episode_id, 'not': 'the action schema'})

    result = run_local_modelbench_episode(
        suite=suite,
        episode=episode,
        system=_system(),
        harness=harness,
        evaluator_adapter=PerfectFakeEvaluator(),
        workspace=(tmp_path / 'invalid').resolve(),
    )

    assert result.receipt.status == ModelBenchRunStatus.INVALID_SUBMISSION
    assert result.receipt.applied_reward == -1.0
    assert result.receipt.raw_submission_sha256 is not None
    assert result.receipt.validated_action_sha256 is None
    assert result.score is None


def test_non_json_terminal_response_is_an_invalid_submission(tmp_path: Path) -> None:
    suite, episode = _suite_and_episode()
    harness = ScriptedHarnessAdapter('this is not JSON')

    result = run_local_modelbench_episode(
        suite=suite,
        episode=episode,
        system=_system(),
        harness=harness,
        evaluator_adapter=PerfectFakeEvaluator(),
        workspace=(tmp_path / 'non-json').resolve(),
    )

    assert result.receipt.status == ModelBenchRunStatus.INVALID_SUBMISSION
    assert result.receipt.applied_reward == -1.0
    assert result.harness_result.raw_submission == 'this is not JSON'


def test_unapproved_model_alias_resolution_is_failed_before_scoring(tmp_path: Path) -> None:
    suite, episode = _suite_and_episode()
    harness = ScriptedHarnessAdapter(
        episode.cohort.reference_action.model_dump(mode='json'),
        resolved_model='unexpected-provider-route',
    )

    result = run_local_modelbench_episode(
        suite=suite,
        episode=episode,
        system=_system(),
        harness=harness,
        evaluator_adapter=PerfectFakeEvaluator(),
        workspace=(tmp_path / 'model-mismatch').resolve(),
    )

    assert result.receipt.status == ModelBenchRunStatus.HARNESS_FAILED
    assert result.receipt.applied_reward == -1.0
    assert result.score is None
    assert result.receipt.failure_reason is not None
    assert 'disallowed model' in result.receipt.failure_reason
