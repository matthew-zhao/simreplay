from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

import simreplay.modelbench_nuisance_runner as nuisance_runner
from simreplay import cli
from simreplay.canonical import sha256_file, sha256_json
from simreplay.clinical_action_evaluator import ClinicalEvaluationAdapter
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.modelbench_harness import HarnessKind, ModelHarnessAdapter
from simreplay.modelbench_isolation import (
    DockerIsolationContract,
    DockerIsolationExecutionReceipt,
)
from simreplay.modelbench_matrix import (
    ModelBenchMatrixSelection,
    select_modelbench_matrix_episode_ids,
)
from simreplay.modelbench_nuisance_audit import (
    PreparedNuisancePair,
    build_nuisance_audit_plan,
    prepare_independent_order_nuisance_pair,
    select_nuisance_base_episode_ids,
)
from simreplay.modelbench_nuisance_audit_schema import (
    NuisanceReviewerCommitment,
    NuisanceReviewerRole,
)
from simreplay.modelbench_nuisance_runner import (
    ModelBenchNuisanceControllerPlan,
    ModelBenchNuisanceReviewFreeze,
    NuisanceOriginalRecordBinding,
    PreparedModelBenchNuisanceController,
    _attempt_slug,
    _suite_with_nuisance_entry,
    execute_modelbench_nuisance_controller,
    initialize_modelbench_nuisance_controller,
    load_modelbench_nuisance_controller_plan,
)
from simreplay.modelbench_results import ModelBenchResultStore
from simreplay.modelbench_runner import build_modelbench_system_spec
from simreplay.modelbench_schema import (
    ModelBenchEvaluationRecord,
    ModelBenchRunReceipt,
    ModelBenchRunStatus,
    ModelBenchSystemSpec,
    ModelBenchTier,
)
from simreplay.modelbench_suite import GeneratedModelBenchSuite, build_modelbench_suite


@pytest.fixture(scope='module')
def controller_inputs():
    descriptor = development_simtrial_design_descriptor('0' * 64)
    suite_secret_root = b'S' * 32
    suite = build_modelbench_suite(
        ModelBenchTier.DEVELOPMENT,
        engine_descriptor=descriptor,
        suite_secret_root=suite_secret_root,
    )
    feasibility_ids = select_modelbench_matrix_episode_ids(
        suite.manifest,
        ModelBenchMatrixSelection.PILOT,
        pilot_episode_count=20,
    )
    selected = select_nuisance_base_episode_ids(
        suite.manifest,
        feasibility_ids,
        selection_seed=2026072604,
    )
    reviewers = _review_freeze().reviewers
    prepared_values = [
        prepare_independent_order_nuisance_pair(
            suite.build_episode(
                episode_id,
                engine_descriptor=descriptor,
                suite_secret_root=suite_secret_root,
            ).cohort,
            pair_id=f'pair-{index:02d}',
            reviewers=reviewers,
        )
        for index, episode_id in enumerate(selected)
    ]
    prepared = (
        prepared_values[0],
        prepared_values[1],
        prepared_values[2],
        prepared_values[3],
        prepared_values[4],
    )
    contracts = (_contract('a'), _contract('c'))
    systems = (
        _system('system-a', 'model-a', contracts[0]),
        _system('system-b', 'model-b', contracts[1]),
    )
    audit_plan = build_nuisance_audit_plan(
        audit_id='partner-nuisance-001',
        suite=suite.manifest,
        feasibility_episode_ids=feasibility_ids,
        prepared_pairs=prepared,
        systems=systems,
        selection_seed=2026072604,
        order_seed=2026072605,
    )
    originals = tuple(
        NuisanceOriginalRecordBinding(
            system_id=system.system_id,
            pair_id=pair.pair_id,
            base_episode_id=pair.base_episode_id,
            source_evaluation_record_sha256=sha256_json({'source': system.system_id, 'pair': pair.pair_id}),
            workspace_commitment_sha256=sha256_json({'workspace': system.system_id, 'pair': pair.pair_id}),
        )
        for system in audit_plan.systems
        for pair in audit_plan.pairs
    )
    controller_plan = ModelBenchNuisanceControllerPlan(
        audit_plan=audit_plan,
        audit_plan_sha256=sha256_json(audit_plan),
        partner_freeze_binding_sha256='a' * 64,
        feasibility_report_sha256='b' * 64,
        engine_descriptor_sha256=sha256_json(descriptor),
        original_records=originals,
        original_record_set_sha256=sha256_json(originals),
    )
    return suite, suite_secret_root, prepared, systems, contracts, controller_plan


def test_review_freeze_requires_distinct_ordered_roles() -> None:
    valid = _review_freeze()
    assert valid.reviewers[0].role == NuisanceReviewerRole.EVALUATION_OPERATOR
    assert valid.reviewers[1].role == NuisanceReviewerRole.TRIAL_METHODOLOGY

    with pytest.raises(
        ValueError,
        match='evaluation_operator then trial_methodology_reviewer',
    ):
        ModelBenchNuisanceReviewFreeze(reviewers=(valid.reviewers[1], valid.reviewers[0]))
    with pytest.raises(ValueError, match='must be distinct'):
        ModelBenchNuisanceReviewFreeze(
            reviewers=(
                valid.reviewers[0],
                valid.reviewers[1].model_copy(
                    update={'reviewer_identity_sha256': (valid.reviewers[0].reviewer_identity_sha256)}
                ),
            )
        )


def test_controller_plan_is_owner_only_canonical_and_single_use(
    controller_inputs,
    tmp_path: Path,
) -> None:
    _suite, _root, _prepared, _systems, _contracts, plan = controller_inputs
    controller = (tmp_path / 'controller').resolve()
    path = initialize_modelbench_nuisance_controller(controller, plan)

    assert path.stat().st_mode & 0o777 == 0o400
    assert load_modelbench_nuisance_controller_plan(controller) == plan
    with pytest.raises(ValueError, match='must be empty'):
        initialize_modelbench_nuisance_controller(controller, plan)


def test_controller_rejects_a_symlinked_parent(
    controller_inputs,
    tmp_path: Path,
) -> None:
    _suite, _root, _prepared, _systems, _contracts, plan = controller_inputs
    real_parent = tmp_path / 'real-parent'
    real_parent.mkdir()
    alias = tmp_path / 'alias-parent'
    alias.symlink_to(real_parent, target_is_directory=True)

    with pytest.raises(ValueError, match='real directories'):
        initialize_modelbench_nuisance_controller(
            (alias / 'redirected-controller').absolute(),
            plan,
        )
    assert not (real_parent / 'redirected-controller').exists()


def test_controller_plan_rejects_original_record_substitution(controller_inputs) -> None:
    _suite, _root, _prepared, _systems, _contracts, plan = controller_inputs
    originals = list(plan.original_records)
    originals[0] = originals[0].model_copy(update={'source_evaluation_record_sha256': 'f' * 64})

    with pytest.raises(ValueError, match='original-record set hash'):
        plan.model_copy(update={'original_records': tuple(originals)}).__class__.model_validate(
            {
                **plan.model_dump(mode='python'),
                'original_records': tuple(originals),
            }
        )


def test_nuisance_variant_uses_a_valid_ephemeral_suite_without_mutating_source(
    controller_inputs,
) -> None:
    suite, _root, prepared, _systems, _contracts, _plan = controller_inputs
    assert isinstance(suite, GeneratedModelBenchSuite)
    pair = prepared[0]
    assert isinstance(pair, PreparedNuisancePair)
    original_sha256 = sha256_json(suite.manifest)

    variant = _suite_with_nuisance_entry(suite, pair)

    assert sha256_json(suite.manifest) == original_sha256
    assert sha256_json(variant.manifest) != original_sha256
    changed = [
        (before, after)
        for before, after in zip(
            suite.manifest.episodes,
            variant.manifest.episodes,
            strict=True,
        )
        if before != after
    ]
    assert len(changed) == 1
    before, after = changed[0]
    commitment = pair.evidence.commitment
    assert before.episode_id == commitment.base_episode_id
    assert after.clinical_manifest_sha256 == commitment.nuisance_clinical_manifest_sha256
    assert after.public_package_sha256 == commitment.nuisance_public_package_sha256
    assert after.private_bank_commitment_sha256 == before.private_bank_commitment_sha256


def test_controller_executes_twenty_fresh_calls_once_and_resumes_without_retries(
    controller_inputs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    suite, suite_root, pairs, systems, contracts, plan = controller_inputs
    controller = (tmp_path / 'execute-controller').resolve()
    initialize_modelbench_nuisance_controller(controller, plan)
    prepared = PreparedModelBenchNuisanceController(plan=plan, pairs=pairs)
    calls: list[str] = []

    class _FakeIsolationExecutor:
        def __init__(self, contract, *, docker_executable, worker_environment):
            self.contract = contract
            self.docker_executable = docker_executable
            self.worker_environment = dict(worker_environment)

    def fake_run(**kwargs):
        active_suite = kwargs['suite']
        episode = kwargs['episode']
        system = kwargs['system']
        run_id = kwargs['run_id_override']
        workspace = kwargs['workspace']
        executor = kwargs['harness_executor']
        calls.append(run_id)
        now = datetime.now(UTC)
        plan_sha256 = sha256_json({'workspace': str(workspace), 'run_id': run_id})
        isolation = DockerIsolationExecutionReceipt(
            run_id=run_id,
            episode_id=episode.spec.episode_id,
            harness_request_sha256='1' * 64,
            harness_plan_sha256='2' * 64,
            contract_sha256=executor.contract.contract_sha256,
            plan_sha256=plan_sha256,
            docker_server_version='test',
            docker_security_options=('name=apparmor', 'name=seccomp,profile=builtin'),
            worker_image=executor.contract.worker_image,
            broker_image=executor.contract.broker_image,
            network_inspection_sha256='3' * 64,
            worker_inspection_sha256='4' * 64,
            broker_inspection_sha256='5' * 64,
            broker_log_sha256='6' * 64,
            started_at=now,
            finished_at=now,
            worker_exit_code=1,
            worker_timed_out=False,
            worker_output_overflow=False,
            filesystem_policy_enforced=True,
            egress_topology_enforced=True,
            cleanup_succeeded=True,
            credentials_visible_to_worker=True,
        )
        entry = next(item for item in active_suite.manifest.episodes if item.episode_id == episode.spec.episode_id)
        receipt = ModelBenchRunReceipt(
            run_id=run_id,
            suite_id=active_suite.manifest.suite_id,
            suite_tier=active_suite.manifest.tier,
            suite_manifest_sha256=sha256_json(active_suite.manifest),
            episode_id=episode.spec.episode_id,
            episode_manifest_sha256=entry.clinical_manifest_sha256,
            public_package_sha256=entry.public_package_sha256,
            system_id=system.system_id,
            system_spec_sha256=sha256_json(system),
            requested_model=system.requested_model,
            status=ModelBenchRunStatus.HARNESS_FAILED,
            started_at=now,
            finished_at=now,
            duration_seconds=0.0,
            exit_code=1,
            trace_sha256='7' * 64,
            stdout_sha256='8' * 64,
            stderr_sha256='9' * 64,
            applied_reward=-1.0,
            failure_reason='frozen test failure',
            isolation_receipt_sha256=sha256_json(isolation),
        )
        record = ModelBenchEvaluationRecord(
            receipt=receipt,
            isolation_receipt=isolation,
        )
        return SimpleNamespace(to_evaluation_record=lambda: record)

    monkeypatch.setattr(
        'simreplay.modelbench_nuisance_runner.DockerIsolatedHarnessExecutor',
        _FakeIsolationExecutor,
    )
    monkeypatch.setattr(
        'simreplay.modelbench_nuisance_runner.run_local_modelbench_episode',
        fake_run,
    )
    summary = execute_modelbench_nuisance_controller(
        controller_directory=controller,
        prepared=prepared,
        suite=suite,
        systems=systems,
        harnesses={system.system_id: cast(ModelHarnessAdapter, object()) for system in systems},
        isolation_contracts={
            systems[0].system_id: contracts[0],
            systems[1].system_id: contracts[1],
        },
        docker_executable=Path('/usr/bin/false').resolve(),
        evaluator_adapter=cast(ClinicalEvaluationAdapter, object()),
        suite_secret_root=suite_root,
    )
    assert summary.recorded_invocation_count == 20
    assert summary.pending_invocation_count == 0
    assert len(calls) == 20
    assert len(set(calls)) == 20

    resumed = execute_modelbench_nuisance_controller(
        controller_directory=controller,
        prepared=prepared,
        suite=suite,
        systems=systems,
        harnesses={system.system_id: cast(ModelHarnessAdapter, object()) for system in systems},
        isolation_contracts={
            systems[0].system_id: contracts[0],
            systems[1].system_id: contracts[1],
        },
        docker_executable=Path('/usr/bin/false').resolve(),
        evaluator_adapter=cast(ClinicalEvaluationAdapter, object()),
        suite_secret_root=suite_root,
    )
    assert resumed.recorded_invocation_count == 20
    assert len(calls) == 20


def test_controller_refuses_to_retry_an_interrupted_paid_attempt(
    controller_inputs,
    tmp_path: Path,
) -> None:
    suite, suite_root, pairs, systems, contracts, plan = controller_inputs
    controller = (tmp_path / 'interrupted-controller').resolve()
    initialize_modelbench_nuisance_controller(controller, plan)
    first = plan.audit_plan.execution_orders[0]
    first_variant = first.order[0]
    (controller / 'attempts' / _attempt_slug(first.system_id, first.pair_id, 0, first_variant)).mkdir(mode=0o700)

    with pytest.raises(RuntimeError, match='do not retry'):
        execute_modelbench_nuisance_controller(
            controller_directory=controller,
            prepared=PreparedModelBenchNuisanceController(plan=plan, pairs=pairs),
            suite=suite,
            systems=systems,
            harnesses={system.system_id: cast(ModelHarnessAdapter, object()) for system in systems},
            isolation_contracts={
                systems[0].system_id: contracts[0],
                systems[1].system_id: contracts[1],
            },
            docker_executable=Path('/usr/bin/false').resolve(),
            evaluator_adapter=cast(ClinicalEvaluationAdapter, object()),
            suite_secret_root=suite_root,
        )


def test_assembly_rebinds_current_original_records_even_for_direct_api_callers(
    controller_inputs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    suite, _suite_root, pairs, systems, _contracts, plan = controller_inputs
    controller = (tmp_path / 'o-rebind-controller').resolve()
    initialize_modelbench_nuisance_controller(controller, plan)
    substituted = list(plan.original_records)
    substituted[0] = substituted[0].model_copy(update={'source_evaluation_record_sha256': 'f' * 64})
    monkeypatch.setattr(
        nuisance_runner,
        '_original_record_bindings',
        lambda *_args, **_kwargs: tuple(substituted),
    )

    with pytest.raises(ValueError, match='O records do not match'):
        nuisance_runner.assemble_modelbench_nuisance_audit(
            controller_directory=controller,
            output_directory=(tmp_path / 'unused-output').resolve(),
            prepared=PreparedModelBenchNuisanceController(plan=plan, pairs=pairs),
            reference=cast(
                ModelBenchResultStore,
                SimpleNamespace(suite=suite.manifest, system=systems[0]),
            ),
            candidate=cast(
                ModelBenchResultStore,
                SimpleNamespace(suite=suite.manifest, system=systems[1]),
            ),
        )


def test_nuisance_prepare_cli_is_model_free_and_prints_only_commitments(
    controller_inputs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    suite, suite_root, pairs, systems, _contracts, plan = controller_inputs
    prepared = PreparedModelBenchNuisanceController(plan=plan, pairs=pairs)
    controller = (tmp_path / 'cli-controller').resolve()
    plan_path = controller / 'nuisance-controller-plan.json'
    monkeypatch.setattr(
        cli,
        '_modelbench_nuisance_context',
        lambda _arguments: (
            prepared,
            suite,
            suite_root,
            SimpleNamespace(system=systems[0]),
            SimpleNamespace(system=systems[1]),
            object(),
            Path('/usr/bin/false').resolve(),
        ),
    )
    monkeypatch.setattr(
        cli,
        'initialize_modelbench_nuisance_controller',
        lambda _directory, _plan: plan_path,
    )

    assert (
        cli.main(
            [
                'modelbench-nuisance-prepare',
                '--audit-id',
                plan.audit_plan.audit_id,
                '--reference-result-dir',
                str(tmp_path / 'reference'),
                '--candidate-result-dir',
                str(tmp_path / 'candidate'),
                '--partner-freeze-binding',
                str(tmp_path / 'binding.json'),
                '--reviewers-file',
                str(tmp_path / 'reviewers.json'),
                '--suite-secret-root-file',
                str(tmp_path / 'suite-root.bin'),
                '--controller-dir',
                str(controller),
                '--controller-docker-executable',
                '/usr/bin/false',
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload['operation'] == 'modelbench_nuisance_prepare'
    assert payload['controller_plan_sha256'] == sha256_json(plan)
    assert payload['original_invocation_count'] == 10
    assert payload['added_invocation_count'] == 20
    assert payload['model_calls_started'] is False
    assert payload['exact_variants_disclosed'] is False
    assert 'pairs' not in payload


def test_nuisance_cli_rejects_lexical_and_resolved_root_overlap(
    tmp_path: Path,
) -> None:
    reference = (tmp_path / 'reference').resolve()
    reference.mkdir()
    with pytest.raises(ValueError, match='non-overlapping'):
        cli._require_pairwise_disjoint_nuisance_paths(
            (
                ('controller', reference / 'controller'),
                ('reference', reference),
            )
        )

    alias = tmp_path / 'reference-alias'
    alias.symlink_to(reference, target_is_directory=True)
    with pytest.raises(ValueError, match='non-overlapping'):
        cli._require_pairwise_disjoint_nuisance_paths(
            (
                ('controller', alias / 'controller'),
                ('reference', reference),
            )
        )


def _review_freeze() -> ModelBenchNuisanceReviewFreeze:
    return ModelBenchNuisanceReviewFreeze(
        reviewers=(
            NuisanceReviewerCommitment(
                role=NuisanceReviewerRole.EVALUATION_OPERATOR,
                reviewer_identity_sha256='1' * 64,
                qualification_record_sha256='2' * 64,
                review_record_sha256='3' * 64,
            ),
            NuisanceReviewerCommitment(
                role=NuisanceReviewerRole.TRIAL_METHODOLOGY,
                reviewer_identity_sha256='4' * 64,
                qualification_record_sha256='5' * 64,
                review_record_sha256='6' * 64,
            ),
        )
    )


def _contract(token: str) -> DockerIsolationContract:
    return DockerIsolationContract(
        worker_image=f'sha256:{token * 64}',
        broker_image=f'sha256:{"b" * 64}',
        container_executable='/usr/bin/false',
        allowed_connect_hosts=('api.example.com',),
    )


def _system(
    system_id: str,
    model: str,
    contract: DockerIsolationContract,
) -> ModelBenchSystemSpec:
    return build_modelbench_system_spec(
        system_id=system_id,
        harness=HarnessKind.CODEX_CLI,
        harness_version='test-harness-v1',
        executable='/usr/bin/false',
        requested_model=model,
        reasoning_effort=None,
        maximum_turns=1,
        maximum_turns_enforced=True,
        wall_timeout_seconds=60,
        isolation_controller_executable_sha256=sha256_file(Path('/usr/bin/false').resolve()),
        isolation_contract=contract,
    )
