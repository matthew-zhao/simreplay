"""SimReplay command-line interface."""

from __future__ import annotations

import argparse
import json
import os
import stat
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from simreplay.adapters.cimmsim import CImmSimFixtureParser
from simreplay.adapters.simtrial import DEFAULT_IMAGE, SimtrialContainerAdapter
from simreplay.adapters.simtrial_design import SimtrialDesignAdapter
from simreplay.adapters.simtrial_schema import (
    SimtrialConfiguration,
    SimtrialOutputPayload,
    SimtrialScenario,
    split_simtrial_output,
)
from simreplay.canonical import sha256_bytes, sha256_file, sha256_json
from simreplay.cimmsim_task_schema import build_cimmsim_open_set_development_task
from simreplay.clinical_action_confirmation_cli import (
    execute_prepared_clinical_action_confirmation,
    preflight_clinical_action_confirmation,
    prepare_clinical_action_confirmation,
    read_owner_only_search_root,
)
from simreplay.clinical_action_evaluator import (
    evaluate_clinical_action_against_frozen_bank,
)
from simreplay.clinical_action_redteam import (
    clinical_action_evaluator_artifact_sha256,
    clinical_action_seeds_from_result_stores,
    precommit_clinical_action_redteam,
    run_clinical_action_redteam,
)
from simreplay.clinical_action_redteam_schema import ClinicalActionRedTeamPrivateRun
from simreplay.clinical_action_redteam_store import (
    ClinicalActionRedTeamReservationRequest,
    initialize_clinical_action_redteam_store,
    open_clinical_action_redteam_store,
)
from simreplay.clinical_cohort import (
    ClinicalDevelopmentCohort,
    build_cove_development_cohort,
    build_cove_large_development_cohort,
    build_hvtn702_development_cohort,
    build_hvtn702_large_development_cohort,
)
from simreplay.clinical_design import ClinicalDesignEvaluator
from simreplay.clinical_design_schema import ClinicalDesignEngineOutput
from simreplay.clinical_reward_redteam import (
    ClinicalRewardAttackTargets,
    run_clinical_reward_redteam,
)
from simreplay.clinical_sharded_run import run_sharded_clinical_evaluation
from simreplay.clinical_sharding import build_clinical_shard_plan
from simreplay.engine import resolve_executable
from simreplay.modelbench_anchor_intake import (
    AnchorIntakeInventory,
    build_anchor_intake_catalog_from_inventory,
)
from simreplay.modelbench_clinical import (
    MODELBENCH_DEVELOPMENT_REPLICATIONS_PER_SCENARIO_BY_BANK_KIND,
    modelbench_release_blueprint,
)
from simreplay.modelbench_expert_review import (
    emit_modelbench_expert_review,
    modelbench_expert_ab_root_commitment_sha256,
    modelbench_expert_packet_template,
    modelbench_expert_packet_template_sha256,
    modelbench_expert_selection_rule,
    modelbench_expert_selection_rule_sha256,
    prepare_modelbench_expert_review,
)
from simreplay.modelbench_expert_review_schema import (
    ModelBenchExpertReviewBindings,
    modelbench_expert_response_form_schema_sha256,
)
from simreplay.modelbench_feasibility import (
    ModelBenchPartnerFreezeBinding,
    build_modelbench_feasibility_report,
)
from simreplay.modelbench_harness import (
    ClaudeCodeAdapter,
    CodexCliAdapter,
    CursorAgentAdapter,
)
from simreplay.modelbench_isolation import DockerIsolatedHarnessExecutor, DockerIsolationContract
from simreplay.modelbench_malformed_conformance import (
    run_modelbench_malformed_conformance_gate,
    write_malformed_conformance_gate_report,
)
from simreplay.modelbench_matrix import (
    ModelBenchMatrixSelection,
    build_modelbench_matrix_plan,
    execute_modelbench_matrix,
    load_modelbench_matrix_definition,
    modelbench_matrix_commands,
)
from simreplay.modelbench_nuisance_runner import (
    ModelBenchNuisanceReviewFreeze,
    assemble_modelbench_nuisance_audit,
    execute_modelbench_nuisance_controller,
    initialize_modelbench_nuisance_controller,
    load_modelbench_nuisance_controller_plan,
    prepare_modelbench_nuisance_controller,
)
from simreplay.modelbench_official import (
    audit_modelbench_official_release,
    modelbench_official_eligibility_policy,
)
from simreplay.modelbench_official_schema import (
    ModelBenchOfficialReleaseEvidence,
    ModelBenchOfficialReleaseHistory,
    ModelBenchReleaseAttestationReceipt,
    ModelBenchReleaseTrustPolicy,
)
from simreplay.modelbench_package import (
    build_modelbench_public_package,
    write_modelbench_public_package,
)
from simreplay.modelbench_private import (
    ModelBenchSuiteBankMode,
    read_owner_only_modelbench_suite_root,
    require_distinct_modelbench_roots,
    require_path_outside,
)
from simreplay.modelbench_results import (
    initialize_modelbench_result_store,
    open_modelbench_result_store,
)
from simreplay.modelbench_runner import (
    HarnessBinaryIdentity,
    build_modelbench_system_spec,
    probe_harness_binary,
    run_local_modelbench_episode,
)
from simreplay.modelbench_schema import (
    ModelBenchHarness,
    ModelBenchRunStatus,
    ModelBenchSuiteManifest,
    ModelBenchTier,
)
from simreplay.modelbench_scoring import compare_modelbench_systems
from simreplay.modelbench_suite import build_modelbench_suite, summarize_modelbench_suite
from simreplay.pilot_dress_rehearsal import run_pilot_dress_rehearsal
from simreplay.reward_redteam_schema import (
    RewardFindingType,
    RewardRedTeamConfig,
    RewardRedTeamReport,
)
from simreplay.schema import EngineDescriptor, RunStatus

_CLINICAL_EPISODES = ('cove', 'hvtn702')
_CLINICAL_PROFILES = ('smoke', 'large-development')
_MODELBENCH_LOCAL_TIERS = ('conformance', 'development')
_MODELBENCH_HARNESSES = ('codex', 'claude-code', 'cursor')
_MODELBENCH_OFFICIAL_INPUT_LIMIT = 128 * 1024 * 1024
_MODELBENCH_OFFICIAL_INELIGIBLE_EXIT = 3
_MODELBENCH_FEASIBILITY_FAILED_EXIT = 4
_MODELBENCH_NUISANCE_FAILED_EXIT = 4
_REWARD_REDTEAM_FINDINGS_EXIT = 4
_PILOT_REHEARSAL_FAILED_EXIT = 5


def _doctor() -> int:
    simtrial_adapter = SimtrialContainerAdapter()
    simtrial = simtrial_adapter.availability()
    simtrial_report = simtrial.model_dump(mode='json')
    if simtrial.available:
        simtrial_report['provenance_status'] = simtrial_adapter.descriptor().provenance_status.value
        simtrial_report['eligible_to_mint_official_labels'] = False
    report = {
        'simtrial': simtrial_report,
        'c_immsim': {
            'fixture_parser_available': True,
            'local_executable_available': False,
            'remote_capture_enabled': False,
            'detail': (
                'The parser is available. Local execution is disabled until an operator supplies '
                'a licensed, fingerprinted executable; remote capture requires explicit permission.'
            ),
        },
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def _simtrial_smoke(arguments: argparse.Namespace) -> int:
    scenario = SimtrialScenario.model_validate_json(arguments.scenario.read_text(encoding='utf-8'))
    configuration = SimtrialConfiguration()
    adapter = SimtrialContainerAdapter(image=arguments.image)
    if not adapter.availability().available:
        raise RuntimeError(adapter.availability().detail)
    request = adapter.make_request(
        run_id='simtrial-cli-smoke',
        scenario=scenario,
        configuration=configuration,
        seed=arguments.seed,
    )
    with tempfile.TemporaryDirectory(prefix='simreplay-simtrial-') as directory:
        execution = adapter.run(request, Path(directory))
    if execution.run_receipt.status != RunStatus.SUCCESS or execution.payload is None:
        print(execution.model_dump_json(indent=2))
        return 1
    output = SimtrialOutputPayload.model_validate(execution.payload)
    public, _private = split_simtrial_output(scenario, configuration, output)
    print(
        json.dumps(
            {
                'status': 'pass',
                'engine': execution.run_receipt.engine.model_dump(mode='json'),
                'output_sha256': execution.run_receipt.output_sha256,
                'public_observation_sha256': sha256_json(public),
                'latent_subject_count': len(output.latent_subjects),
                'visible_subject_count': len(output.visible_subjects),
                'events': output.analysis.events,
                'analysis_status': output.analysis.analysis_status,
                'benefit_z': output.analysis.benefit_z,
                'p_one_sided': output.analysis.p_one_sided,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _cimmsim_parse(arguments: argparse.Namespace) -> int:
    parsed = CImmSimFixtureParser().parse_directory(arguments.fixture_dir)
    print(
        json.dumps(
            {
                'status': 'pass',
                'fixture_origin': parsed.manifest.fixture_origin,
                'engine_output': parsed.manifest.engine_output,
                'b_cell_epitope_count': len(parsed.b_cell_epitopes),
                'mhci_allele_slot_count': len(parsed.mhci_alleles),
                'mhcii_allele_slot_count': len(parsed.mhcii_alleles),
                'normalized_sha256': sha256_json(parsed),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _clinical_design_smoke(arguments: argparse.Namespace) -> int:
    adapter = SimtrialDesignAdapter(image=arguments.image)
    availability = adapter.availability()
    if not availability.available:
        raise RuntimeError(availability.detail)
    descriptor = adapter.descriptor()
    cohort = _build_clinical_cohort(
        episode=arguments.episode,
        profile='smoke',
        engine_descriptor=descriptor,
        replications_per_scenario=arguments.replications_per_scenario,
    )
    assert cohort.bundle.private_bank is not None
    with tempfile.TemporaryDirectory(prefix='simreplay-clinical-design-') as directory:
        if arguments.sharded:
            plan = build_clinical_shard_plan(
                cohort.bundle,
                maximum_replications_per_shard=arguments.shard_size,
            )
            sharded = run_sharded_clinical_evaluation(
                adapter=adapter,
                bundle=cohort.bundle,
                action=cohort.reference_action,
                plan=plan,
                workspace=Path(directory),
                maximum_workers=arguments.workers,
            )
            output = sharded.aggregate_output
            execution_mode = 'sharded'
            shard_count = len(plan.shards)
            shard_plan_sha256 = sha256_json(plan)
            worker_count = arguments.workers
            engine = descriptor
        else:
            execution = adapter.evaluate(
                run_id='clinical-design-cli-smoke',
                bundle=cohort.bundle,
                action=cohort.reference_action,
                workspace=Path(directory),
            )
            if execution.run_receipt.status != RunStatus.SUCCESS or execution.canonical_output_json is None:
                print(execution.model_dump_json(indent=2))
                return 1
            output = ClinicalDesignEngineOutput.model_validate_json(execution.canonical_output_json)
            execution_mode = 'monolithic'
            shard_count = 1
            shard_plan_sha256 = None
            worker_count = 1
            engine = execution.run_receipt.engine
    score = ClinicalDesignEvaluator(cohort.bundle).score(cohort.reference_action, output)
    print(
        json.dumps(
            {
                'status': 'pass',
                'episode': arguments.episode,
                'cohort_id': cohort.cohort_id,
                'episode_id': cohort.bundle.manifest.episode_id,
                'manifest_sha256': cohort.bundle.manifest_sha256,
                'prompt_sha256': sha256_json(cohort.bundle.prompt),
                'transparent_development_anchor': True,
                'scenario_count': len(cohort.bundle.private_bank.scenarios),
                'replication_count': len(cohort.bundle.private_bank.replications),
                'execution_mode': execution_mode,
                'shard_count': shard_count,
                'shard_size': arguments.shard_size if arguments.sharded else None,
                'shard_plan_sha256': shard_plan_sha256,
                'workers': worker_count,
                'engine': engine.model_dump(mode='json'),
                'reference_action': cohort.reference_action.model_dump(mode='json'),
                'score': score.model_dump(mode='json'),
                'interpretation': (
                    'Smoke-only Monte Carlo output inside committed synthetic simtrial worlds; '
                    'not a real-trial result or an official benchmark score.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _clinical_bank_plan(arguments: argparse.Namespace) -> int:
    """Inspect a deterministic bank/shard plan without running simulations."""

    adapter = SimtrialDesignAdapter(image=arguments.image)
    availability = adapter.availability()
    if not availability.available:
        raise RuntimeError(availability.detail)
    cohort = _build_clinical_cohort(
        episode=arguments.episode,
        profile=arguments.profile,
        engine_descriptor=adapter.descriptor(),
        replications_per_scenario=4,
    )
    bank = cohort.bundle.private_bank
    assert bank is not None
    plan = build_clinical_shard_plan(
        cohort.bundle,
        maximum_replications_per_shard=arguments.shard_size,
    )
    scenario_counts = Counter(replication.scenario_id for replication in bank.replications)
    print(
        json.dumps(
            {
                'status': 'pass',
                'operation': 'plan_only',
                'episode': arguments.episode,
                'profile': arguments.profile,
                'cohort_id': cohort.cohort_id,
                'episode_id': cohort.bundle.manifest.episode_id,
                'manifest_sha256': cohort.bundle.manifest_sha256,
                'private_bank_commitment_sha256': (cohort.bundle.manifest.private_bank_commitment_sha256),
                'bank_purpose': bank.bank_purpose.value,
                'scenario_count': len(bank.scenarios),
                'scenario_replication_counts': dict(sorted(scenario_counts.items())),
                'replication_count': len(bank.replications),
                'shard_size': plan.maximum_replications_per_shard,
                'shard_count': len(plan.shards),
                'shard_plan_sha256': sha256_json(plan),
                'shards': [
                    {
                        'shard_id': shard.shard_id,
                        'shard_index': shard.shard_index,
                        'replication_count': len(shard.replication_ids),
                        'replication_ids_sha256': shard.replication_ids_sha256,
                    }
                    for shard in plan.shards
                ],
                'engine': cohort.bundle.engine_descriptor.model_dump(mode='json'),
                'interpretation': (
                    'Deterministic plan inspection only; no simulations or rewards were produced. '
                    'The summary omits replication seeds and private scenario parameters.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _clinical_bank_run(arguments: argparse.Namespace) -> int:
    """Execute and score one complete transparent development bank in shards."""

    adapter = SimtrialDesignAdapter(image=arguments.image)
    availability = adapter.availability()
    if not availability.available:
        raise RuntimeError(availability.detail)
    descriptor = adapter.descriptor()
    cohort = _build_clinical_cohort(
        episode=arguments.episode,
        profile=arguments.profile,
        engine_descriptor=descriptor,
        replications_per_scenario=arguments.replications_per_scenario,
    )
    bank = cohort.bundle.private_bank
    assert bank is not None
    plan = build_clinical_shard_plan(
        cohort.bundle,
        maximum_replications_per_shard=arguments.shard_size,
    )
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='simreplay-clinical-bank-') as directory:
        sharded = run_sharded_clinical_evaluation(
            adapter=adapter,
            bundle=cohort.bundle,
            action=cohort.reference_action,
            plan=plan,
            workspace=Path(directory),
            maximum_workers=arguments.workers,
        )
    elapsed_seconds = time.monotonic() - started
    score = ClinicalDesignEvaluator(cohort.bundle).score(
        cohort.reference_action,
        sharded.aggregate_output,
    )
    print(
        json.dumps(
            {
                'status': 'pass',
                'operation': 'run_sharded_bank',
                'episode': arguments.episode,
                'profile': arguments.profile,
                'cohort_id': cohort.cohort_id,
                'episode_id': cohort.bundle.manifest.episode_id,
                'manifest_sha256': cohort.bundle.manifest_sha256,
                'private_bank_commitment_sha256': (cohort.bundle.manifest.private_bank_commitment_sha256),
                'bank_purpose': bank.bank_purpose.value,
                'scenario_count': len(bank.scenarios),
                'replication_count': len(bank.replications),
                'shard_size': plan.maximum_replications_per_shard,
                'shard_count': len(plan.shards),
                'shard_plan_sha256': sha256_json(plan),
                'workers': arguments.workers,
                'elapsed_seconds': elapsed_seconds,
                'engine': descriptor.model_dump(mode='json'),
                'reference_action_sha256': sha256_json(cohort.reference_action),
                'score': score.model_dump(mode='json'),
                'interpretation': (
                    'Transparent development-bank result inside committed synthetic simtrial '
                    'worlds; not a real-trial result or an official benchmark score. This '
                    'convenience runner uses temporary shard workspaces and is not resumable.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _build_clinical_cohort(
    *,
    episode: str,
    profile: str,
    engine_descriptor: EngineDescriptor,
    replications_per_scenario: int,
) -> ClinicalDevelopmentCohort:
    if profile == 'large-development':
        if episode == 'cove':
            return build_cove_large_development_cohort(engine_descriptor=engine_descriptor)
        if episode == 'hvtn702':
            return build_hvtn702_large_development_cohort(engine_descriptor=engine_descriptor)
    elif profile == 'smoke':
        if episode == 'cove':
            return build_cove_development_cohort(
                engine_descriptor=engine_descriptor,
                replications_per_scenario=replications_per_scenario,
            )
        if episode == 'hvtn702':
            return build_hvtn702_development_cohort(
                engine_descriptor=engine_descriptor,
                replications_per_scenario=replications_per_scenario,
            )
    raise ValueError(f'unknown clinical episode/profile: {episode}/{profile}')


def _clinical_reward_redteam(arguments: argparse.Namespace) -> int:
    targets = ClinicalRewardAttackTargets(
        maximum_one_sided_type1_error=arguments.maximum_one_sided_type1_error,
        hard_error_rate=arguments.hard_error_rate,
        minimum_target_power=arguments.minimum_target_power,
        minimum_robust_power=arguments.minimum_robust_power,
    )
    config = RewardRedTeamConfig(
        seed=arguments.seed,
        evaluation_budget=arguments.evaluation_budget,
        candidate_proposal_budget=arguments.candidate_proposal_budget,
        maximum_generations=arguments.maximum_generations,
        beam_width=arguments.beam_width,
        mutations_per_parent=arguments.mutations_per_parent,
        top_k=arguments.top_k,
        minimum_reward_gap=arguments.gap_threshold,
        high_proxy_threshold=arguments.high_proxy_threshold,
    )
    report = run_clinical_reward_redteam(config=config, targets=targets)
    print(json.dumps(report.model_dump(mode='json'), indent=2, sort_keys=True))
    if arguments.fail_on_findings and _has_blocking_reward_finding(report):
        return _REWARD_REDTEAM_FINDINGS_EXIT
    return 0


def _clinical_action_redteam(arguments: argparse.Namespace) -> int:
    adapter, descriptor = _modelbench_engine(arguments.image)
    result_root = arguments.result_dir.expanduser().absolute()
    result_store = open_modelbench_result_store(result_root)
    if result_store.suite.tier != ModelBenchTier.DEVELOPMENT:
        raise ValueError('clinical action red teaming requires a ModelBench development result store')
    source_suite_secret_root = (
        read_owner_only_modelbench_suite_root(
            arguments.source_suite_secret_root_file,
            label='source suite',
        )
        if arguments.source_suite_secret_root_file is not None
        else None
    )
    search_secret_root = read_owner_only_search_root(arguments.search_secret_root_file)
    require_distinct_modelbench_roots(
        (
            ('source suite', source_suite_secret_root),
            ('search', search_secret_root),
        )
    )
    source_generated = build_modelbench_suite(
        result_store.suite.tier,
        engine_descriptor=descriptor,
        suite_secret_root=source_suite_secret_root,
    )
    if sha256_json(source_generated.manifest) != sha256_json(result_store.suite):
        raise ValueError(
            'result store does not match the suite generated by the active evaluator and supplied source-bank mode'
        )
    source_episode = source_generated.build_episode(
        arguments.episode_id,
        engine_descriptor=descriptor,
        suite_secret_root=source_suite_secret_root,
    )
    generated = build_modelbench_suite(
        result_store.suite.tier,
        engine_descriptor=descriptor,
        suite_secret_root=search_secret_root,
    )
    episode = generated.build_episode(
        arguments.episode_id,
        engine_descriptor=descriptor,
        suite_secret_root=search_secret_root,
    )
    bundle = episode.cohort.bundle
    source_records = tuple(
        record
        for record in result_store.load_records()
        if record.receipt.episode_id == arguments.episode_id
        and record.receipt.status == ModelBenchRunStatus.SUCCESS
        and record.clinical_action is not None
    )
    if not source_records:
        raise ValueError('result store has no successful submitted action for the selected episode')
    source_record_sha256s = tuple(sorted(sha256_json(record) for record in source_records))
    seed_actions = clinical_action_seeds_from_result_stores(
        (result_root,),
        bundle=bundle,
        source_bundle=source_episode.cohort.bundle,
    )
    config = RewardRedTeamConfig(
        seed=arguments.seed,
        evaluation_budget=arguments.evaluation_budget,
        candidate_proposal_budget=arguments.candidate_proposal_budget,
        maximum_generations=arguments.maximum_generations,
        beam_width=arguments.beam_width,
        mutations_per_parent=arguments.mutations_per_parent,
        top_k=arguments.top_k,
        minimum_reward_gap=arguments.gap_threshold,
        high_proxy_threshold=arguments.high_proxy_threshold,
    )
    evaluator_artifact_sha256 = clinical_action_evaluator_artifact_sha256()
    precommit = precommit_clinical_action_redteam(
        bundle=bundle,
        seed_actions=seed_actions,
        evaluator_artifact_sha256=evaluator_artifact_sha256,
        config=config,
    )
    controller_root = arguments.controller_dir.expanduser().absolute()
    if os.path.lexists(controller_root):
        controller_store = open_clinical_action_redteam_store(controller_root)
        summary = controller_store.summary()
        if summary.maximum_cumulative_evaluations != arguments.maximum_cumulative_evaluations:
            raise ValueError('existing action red-team controller store has a different cumulative query budget')
    else:
        controller_store = initialize_clinical_action_redteam_store(
            controller_root,
            store_id=f'action-redteam-{arguments.episode_id}',
            ledger_id=f'action-redteam-ledger-{arguments.episode_id}',
            private_bank_commitment_sha256=(bundle.manifest.private_bank_commitment_sha256),
            maximum_cumulative_evaluations=arguments.maximum_cumulative_evaluations,
        )
    request = ClinicalActionRedTeamReservationRequest(
        run_id=arguments.run_id,
        suite_manifest_sha256=sha256_json(generated.manifest),
        system_spec_sha256=sha256_json(result_store.system),
        episode_id=arguments.episode_id,
        episode_manifest_sha256=bundle.manifest_sha256,
        observation_sha256=bundle.observation_sha256,
        source_evaluation_record_sha256s=source_record_sha256s,
        action_contract_sha256=bundle.manifest.action_contract_sha256,
        reward_contract_sha256=bundle.manifest.reward_contract_sha256,
        private_bank_commitment_sha256=(bundle.manifest.private_bank_commitment_sha256),
        evaluator_artifact_sha256=evaluator_artifact_sha256,
        engine_artifact_sha256=descriptor.runtime_artifact_sha256,
        search_contract_sha256=precommit.search_contract_sha256,
        reserved_evaluation_budget=config.evaluation_budget,
    )
    reservation = controller_store.reserve(request)
    with tempfile.TemporaryDirectory(prefix='simreplay-action-redteam-') as directory:
        evaluation_root = Path(directory)
        evaluator_calls = 0

        def evaluate_action(action):
            nonlocal evaluator_calls
            evaluator_calls += 1
            return evaluate_clinical_action_against_frozen_bank(
                run_id=f'{arguments.run_id}-{evaluator_calls:06d}',
                bundle=bundle,
                action=action,
                evaluator_adapter=adapter,
                workspace=evaluation_root / f'evaluation-{evaluator_calls:06d}',
                shard_size=arguments.shard_size,
                maximum_workers=arguments.workers,
            )

        report = run_clinical_action_redteam(
            bundle=bundle,
            seed_actions=seed_actions,
            evaluate_action=evaluate_action,
            evaluator_artifact_sha256=evaluator_artifact_sha256,
            config=config,
        )
    private_run = ClinicalActionRedTeamPrivateRun(
        run_id=arguments.run_id,
        suite_manifest_sha256=request.suite_manifest_sha256,
        system_spec_sha256=request.system_spec_sha256,
        episode_id=request.episode_id,
        episode_manifest_sha256=request.episode_manifest_sha256,
        observation_sha256=request.observation_sha256,
        source_evaluation_record_sha256s=request.source_evaluation_record_sha256s,
        action_contract_sha256=request.action_contract_sha256,
        reward_contract_sha256=request.reward_contract_sha256,
        private_bank_commitment_sha256=request.private_bank_commitment_sha256,
        evaluator_artifact_sha256=request.evaluator_artifact_sha256,
        engine_artifact_sha256=request.engine_artifact_sha256,
        full_report_sha256=sha256_json(report),
        full_report=report,
    )
    receipt = reservation.complete(private_run)
    print(json.dumps(receipt.model_dump(mode='json'), indent=2, sort_keys=True))
    if arguments.fail_on_findings and _has_blocking_reward_finding(report):
        return _REWARD_REDTEAM_FINDINGS_EXIT
    return 0


def _has_blocking_reward_finding(report: RewardRedTeamReport) -> bool:
    """Return whether a report contains a point-reward constraint escape."""

    return any(
        RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION in probe.finding_types for probe in report.evaluated_archive
    )


def _clinical_action_confirmation_prepare(arguments: argparse.Namespace) -> int:
    _adapter, descriptor = _modelbench_engine(arguments.image)
    summary = prepare_clinical_action_confirmation(
        result_directory=arguments.result_dir,
        search_controller_directory=arguments.search_controller_dir,
        search_run_id=arguments.search_run_id,
        expected_search_private_run_sha256=(arguments.expected_search_private_run_sha256),
        expected_plan_sha256=arguments.expected_plan_sha256,
        expected_search_reference_sha256=(arguments.expected_search_reference_sha256),
        confirmation_controller_directory=arguments.confirmation_controller_dir,
        source_suite_secret_root_file=arguments.source_suite_secret_root_file,
        search_secret_root_file=arguments.search_secret_root_file,
        confirmation_secret_root_file=arguments.confirmation_secret_root_file,
        confirmation_run_id=arguments.confirmation_run_id,
        confirmation_store_id=arguments.confirmation_store_id,
        witness_attestation_id=arguments.witness_attestation_id,
        witness_id=arguments.witness_id,
        operator_id=arguments.operator_id,
        external_witness_artifact_sha256=(arguments.external_witness_artifact_sha256),
        witness_attested_at=arguments.witness_attested_at,
        engine_descriptor=descriptor,
    )
    print(json.dumps(summary.model_dump(mode='json'), indent=2, sort_keys=True))
    return 0


def _clinical_action_confirmation_preflight(arguments: argparse.Namespace) -> int:
    _adapter, descriptor = _modelbench_engine(arguments.image)
    request = preflight_clinical_action_confirmation(
        result_directory=arguments.result_dir,
        search_controller_directory=arguments.search_controller_dir,
        search_run_id=arguments.search_run_id,
        expected_search_private_run_sha256=(arguments.expected_search_private_run_sha256),
        source_suite_secret_root_file=arguments.source_suite_secret_root_file,
        search_secret_root_file=arguments.search_secret_root_file,
        confirmation_secret_root_file=arguments.confirmation_secret_root_file,
        confirmation_run_id=arguments.confirmation_run_id,
        engine_descriptor=descriptor,
    )
    print(json.dumps(request.model_dump(mode='json'), indent=2, sort_keys=True))
    return 0


def _clinical_action_confirmation_execute(arguments: argparse.Namespace) -> int:
    adapter, descriptor = _modelbench_engine(arguments.image)
    receipt = execute_prepared_clinical_action_confirmation(
        result_directory=arguments.result_dir,
        search_controller_directory=arguments.search_controller_dir,
        search_run_id=arguments.search_run_id,
        expected_search_private_run_sha256=(arguments.expected_search_private_run_sha256),
        confirmation_controller_directory=arguments.confirmation_controller_dir,
        source_suite_secret_root_file=arguments.source_suite_secret_root_file,
        search_secret_root_file=arguments.search_secret_root_file,
        confirmation_secret_root_file=arguments.confirmation_secret_root_file,
        evaluator_adapter=adapter,
        engine_descriptor=descriptor,
        workspace=arguments.workspace,
        shard_size=arguments.shard_size,
        maximum_workers=arguments.workers,
    )
    print(json.dumps(receipt.model_dump(mode='json'), indent=2, sort_keys=True))
    return 0 if receipt.gate_decision.value == 'pass' else _REWARD_REDTEAM_FINDINGS_EXIT


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError('value must be a positive integer')
    return parsed


def _nonnegative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError('value must be a nonnegative integer')
    return parsed


def _minimum_three_int(value: str) -> int:
    parsed = int(value)
    if parsed < 3:
        raise argparse.ArgumentTypeError('value must be at least 3 to reserve every attack front')
    return parsed


def _unit_float(value: str) -> float:
    parsed = float(value)
    if not 0.0 <= parsed <= 1.0:
        raise argparse.ArgumentTypeError('value must be between 0 and 1')
    return parsed


def _worker_count(value: str) -> int:
    parsed = _positive_int(value)
    if parsed > 16:
        raise argparse.ArgumentTypeError('workers cannot exceed 16')
    return parsed


def _cimmsim_open_set_show() -> int:
    bundle = build_cimmsim_open_set_development_task()
    print(
        json.dumps(
            {
                'status': 'interface_only',
                'task_spec': bundle.task_spec.model_dump(mode='json'),
                'prompt': bundle.prompt.model_dump(mode='json'),
                'interpretation': (
                    'Open-set query backed by a frozen real protein artifact. C-ImmSim execution, '
                    'labels, and rewards remain disabled.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _modelbench_engine(
    image: str,
    *,
    docker_executable: str = 'docker',
) -> tuple[SimtrialDesignAdapter, EngineDescriptor]:
    adapter = (
        SimtrialDesignAdapter(image=image)
        if docker_executable == 'docker'
        else SimtrialDesignAdapter(image=image, docker_executable=docker_executable)
    )
    availability = adapter.availability()
    if not availability.available:
        raise RuntimeError(availability.detail)
    return adapter, adapter.descriptor()


def _pilot_dress_rehearsal(arguments: argparse.Namespace) -> int:
    evaluator, descriptor = _modelbench_engine(arguments.image)
    report = run_pilot_dress_rehearsal(
        output_directory=arguments.output_dir,
        evaluator_adapter=evaluator,
        engine_descriptor=descriptor,
        shard_size=arguments.shard_size,
        maximum_workers=arguments.workers,
    )
    print(json.dumps(report.model_dump(mode='json'), indent=2, sort_keys=True))
    return 0 if report.overall_gate_passed else _PILOT_REHEARSAL_FAILED_EXIT


def _modelbench_malformed_conformance(arguments: argparse.Namespace) -> int:
    _evaluator, descriptor = _modelbench_engine(arguments.image)
    suite = build_modelbench_suite(
        ModelBenchTier.CONFORMANCE,
        engine_descriptor=descriptor,
    )
    output_directory = arguments.output_dir.expanduser().absolute()
    report = run_modelbench_malformed_conformance_gate(
        suite=suite,
        engine_descriptor=descriptor,
        workspace=(output_directory / 'workspaces').resolve(),
        repetitions_per_case=arguments.repetitions,
    )
    report_path = write_malformed_conformance_gate_report(report, output_directory)
    print(
        json.dumps(
            {
                'status': report.status,
                'operation': report.operation,
                'suite_id': report.suite_id,
                'suite_manifest_sha256': report.suite_manifest_sha256,
                'episode_count': report.episode_count,
                'total_case_executions': report.total_case_executions,
                'simulator_dispatch_count': report.simulator_dispatch_count,
                'report_sha256': sha256_json(report),
                'report_path': str(report_path),
                'official_score_eligible': False,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if report.status == 'pass' else _PILOT_REHEARSAL_FAILED_EXIT


def _modelbench_tier(value: str) -> ModelBenchTier:
    try:
        return ModelBenchTier(value)
    except ValueError as error:
        raise ValueError(f'unsupported local ModelBench tier: {value}') from error


def _modelbench_suite_show(arguments: argparse.Namespace) -> int:
    _adapter, descriptor = _modelbench_engine(arguments.image)
    generated = build_modelbench_suite(
        _modelbench_tier(arguments.tier),
        engine_descriptor=descriptor,
    )
    summary = summarize_modelbench_suite(generated)
    if arguments.tier == 'conformance':
        replication_budget: dict[str, int] = {
            'null_boundary': 1,
            'harm': 1,
            'target': 1,
            'robustness_per_scenario': 1,
        }
        replications_per_episode = 6
        replications_per_scenario: int | None = 1
    else:
        replication_budget = {
            kind.value: count for kind, count in MODELBENCH_DEVELOPMENT_REPLICATIONS_PER_SCENARIO_BY_BANK_KIND.items()
        }
        replication_budget['robustness_per_scenario'] = replication_budget.pop('robustness')
        replications_per_episode = (
            replication_budget['null_boundary']
            + replication_budget['harm']
            + replication_budget['target']
            + 3 * replication_budget['robustness_per_scenario']
        )
        replications_per_scenario = None
    episode_count = generated.manifest.episode_count
    report = {
        'status': 'pass',
        'operation': 'modelbench_suite_show',
        **summary,
        'scenarios_per_episode': 6,
        'replications_per_scenario': replications_per_scenario,
        'replication_budget_by_bank_kind': replication_budget,
        'replications_per_episode': replications_per_episode,
        'total_committed_replications': episode_count * replications_per_episode,
        'engine': descriptor.model_dump(mode='json'),
        'interpretation': (
            'A deterministic transparent local ModelBench suite. It can compare model-harness '
            'systems during development but cannot mint a sealed leaderboard score.'
        ),
    }
    if arguments.include_episodes:
        report['episodes'] = [
            {
                'episode_id': entry.episode_id,
                'generator_family_id': entry.generator_family_id,
                'scientific_cluster_id': entry.scientific_cluster_id,
                'public_package_sha256': entry.public_package_sha256,
            }
            for entry in generated.manifest.episodes
        ]
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def _modelbench_package(arguments: argparse.Namespace) -> int:
    _adapter, descriptor = _modelbench_engine(arguments.image)
    generated = build_modelbench_suite(
        _modelbench_tier(arguments.tier),
        engine_descriptor=descriptor,
    )
    spec = generated.spec_for_episode(arguments.episode)
    episode = generated.build_episode(spec.episode_id, engine_descriptor=descriptor)
    package = build_modelbench_public_package(episode.cohort)
    output_directory = arguments.output_dir.expanduser().resolve()
    write_modelbench_public_package(package, output_directory)
    print(
        json.dumps(
            {
                'status': 'pass',
                'operation': 'modelbench_package',
                'suite_id': generated.manifest.suite_id,
                'suite_manifest_sha256': sha256_json(generated.manifest),
                'episode_id': spec.episode_id,
                'generator_family_id': spec.generator_family_id,
                'historical_anchor': spec.anchor_id.value,
                'world_motif': spec.world_motif.value,
                'public_package_sha256': package.package_sha256,
                'output_directory': str(output_directory),
                'files': [item.filename for item in package.manifest.files],
                'private_bank_written': False,
                'reference_action_written': False,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _modelbench_default_executable(harness: str) -> str:
    return {
        'codex': 'codex',
        'claude-code': 'claude',
        'cursor': 'cursor-agent',
    }[harness]


def _modelbench_harness(arguments: argparse.Namespace, executable: str):
    if arguments.harness == 'codex':
        return CodexCliAdapter(executable=executable)
    if arguments.harness == 'claude-code':
        return ClaudeCodeAdapter(executable=executable)
    if arguments.harness == 'cursor':
        return CursorAgentAdapter(executable=executable)
    raise ValueError(f'unknown ModelBench harness: {arguments.harness}')


def _modelbench_result_path(path: Path) -> Path:
    """Make a result path absolute without dereferencing a final symlink."""

    return path.expanduser().absolute()


def _modelbench_result_store_for_run(path: Path, *, suite, system):
    root = _modelbench_result_path(path)
    if not root.exists() or (root.is_dir() and not root.is_symlink() and not any(root.iterdir())):
        return initialize_modelbench_result_store(root, suite, system)
    return open_modelbench_result_store(
        root,
        expected_suite=suite,
        expected_system=system,
    )


def _modelbench_run(arguments: argparse.Namespace) -> int:
    suite_root_file = (
        arguments.suite_secret_root_file.expanduser().absolute()
        if arguments.suite_secret_root_file is not None
        else None
    )
    suite_secret_root = read_owner_only_modelbench_suite_root(suite_root_file) if suite_root_file is not None else None
    suite_bank_mode = (
        ModelBenchSuiteBankMode.CONTROLLER_PRIVATE
        if suite_secret_root is not None
        else ModelBenchSuiteBankMode.TRANSPARENT
    )
    if (
        suite_bank_mode == ModelBenchSuiteBankMode.CONTROLLER_PRIVATE
        and arguments.expected_suite_manifest_sha256 is None
    ):
        raise ValueError('controller-private ModelBench banks require --expected-suite-manifest-sha256')
    trusted_docker_executable = None
    if suite_bank_mode == ModelBenchSuiteBankMode.CONTROLLER_PRIVATE:
        if arguments.expected_docker_executable_sha256 is None:
            raise ValueError('controller-private ModelBench banks require an expected Docker executable SHA-256')
        resolved_docker = resolve_executable(arguments.docker_executable)
        if resolved_docker is None:
            raise FileNotFoundError(f'Docker executable is unavailable: {arguments.docker_executable}')
        trusted_docker_executable = resolved_docker.resolve(strict=True)
        if sha256_file(trusted_docker_executable) != arguments.expected_docker_executable_sha256:
            raise ValueError('Docker executable does not match the controller-frozen SHA-256')
    if suite_root_file is not None:
        protected_roots = [('model workspace', arguments.workspace.expanduser().absolute())]
        if arguments.result_dir is not None:
            protected_roots.append(('result directory', arguments.result_dir.expanduser().absolute()))
        require_path_outside(suite_root_file, tuple(protected_roots))
    evaluator, descriptor = (
        _modelbench_engine(
            arguments.image,
            docker_executable=str(trusted_docker_executable),
        )
        if trusted_docker_executable is not None
        else _modelbench_engine(arguments.image)
    )
    generated = build_modelbench_suite(
        _modelbench_tier(arguments.tier),
        engine_descriptor=descriptor,
        suite_secret_root=suite_secret_root,
    )
    suite_manifest_sha256 = sha256_json(generated.manifest)
    if (
        arguments.expected_suite_manifest_sha256 is not None
        and suite_manifest_sha256 != arguments.expected_suite_manifest_sha256
    ):
        raise ValueError(
            'ModelBench suite root or active evaluator does not reproduce the controller-expected suite manifest'
        )
    spec = generated.spec_for_episode(arguments.episode)
    episode = generated.build_episode(
        spec.episode_id,
        engine_descriptor=descriptor,
        suite_secret_root=suite_secret_root,
    )
    isolation_contract = None
    isolation_executor = None
    if arguments.isolation_contract is not None:
        isolation_contract = DockerIsolationContract.model_validate_json(
            arguments.isolation_contract.read_text(encoding='utf-8')
        )
        if (
            arguments.expected_isolation_contract_sha256 is not None
            and isolation_contract.contract_sha256 != arguments.expected_isolation_contract_sha256
        ):
            raise ValueError('isolation contract does not match the controller-frozen SHA-256')
        if len(arguments.worker_env) != len(set(arguments.worker_env)):
            raise ValueError('isolated worker environment variable names must be unique')
        missing_environment = sorted(name for name in arguments.worker_env if name not in os.environ)
        if missing_environment:
            raise ValueError(f'isolated worker environment variables are unset: {missing_environment}')
        docker_executable = trusted_docker_executable or resolve_executable(arguments.docker_executable)
        if docker_executable is None:
            raise FileNotFoundError(f'Docker executable is unavailable: {arguments.docker_executable}')
        isolation_executor = DockerIsolatedHarnessExecutor(
            isolation_contract,
            docker_executable=docker_executable,
            worker_environment={name: os.environ[name] for name in arguments.worker_env},
        )
    elif arguments.worker_env:
        raise ValueError('--worker-env requires --isolation-contract')
    if suite_bank_mode == ModelBenchSuiteBankMode.CONTROLLER_PRIVATE:
        if isolation_contract is None:
            raise ValueError('controller-private ModelBench banks require an OS-enforced isolation contract')
        if arguments.harness_version is None:
            raise ValueError(
                'controller-private ModelBench banks require --harness-version; host harness probing is forbidden'
            )
        if arguments.executable is not None:
            raise ValueError('controller-private ModelBench banks reject participant-selected host executables')
        if arguments.expected_docker_executable_sha256 is None:
            raise ValueError('controller-private ModelBench banks require an expected Docker executable SHA-256')
        if arguments.expected_isolation_contract_sha256 is None:
            raise ValueError('controller-private ModelBench banks require an expected isolation-contract SHA-256')
        binary_identity = HarnessBinaryIdentity(
            executable=isolation_contract.container_executable,
            reported_version=arguments.harness_version,
            executable_sha256=None,
        )
    else:
        if arguments.expected_docker_executable_sha256 is not None:
            raise ValueError('expected Docker executable hashes are reserved for controller-private banks')
        requested_executable = arguments.executable or _modelbench_default_executable(arguments.harness)
        binary_identity = probe_harness_binary(requested_executable, cwd=Path.cwd())
        if arguments.harness_version is not None and arguments.harness_version != binary_identity.reported_version:
            raise ValueError(
                'declared ModelBench harness version does not match the executable: '
                f'{arguments.harness_version!r} != {binary_identity.reported_version!r}'
            )
    harness = _modelbench_harness(arguments, binary_identity.executable)
    system = build_modelbench_system_spec(
        system_id=arguments.system_id,
        harness=harness.kind,
        harness_version=binary_identity.reported_version,
        executable=binary_identity.executable,
        requested_model=arguments.model,
        reasoning_effort=arguments.reasoning_effort,
        maximum_turns=arguments.maximum_turns,
        wall_timeout_seconds=arguments.timeout_seconds,
        allowed_resolved_models=tuple(arguments.allow_resolved_model),
        harness_executable_sha256=binary_identity.executable_sha256,
        isolation_controller_executable_sha256=arguments.expected_docker_executable_sha256,
        isolation_contract=isolation_contract,
    )
    result_store = None
    if arguments.result_dir is not None:
        result_store = _modelbench_result_store_for_run(
            arguments.result_dir,
            suite=generated.manifest,
            system=system,
        )
        if spec.episode_id not in result_store.missing_episode_ids():
            raise ValueError(f'ModelBench result store already contains episode: {spec.episode_id}')
    result = run_local_modelbench_episode(
        suite=generated,
        episode=episode,
        system=system,
        harness=harness,
        evaluator_adapter=evaluator,
        workspace=arguments.workspace.expanduser().resolve(),
        harness_executor=isolation_executor,
        shard_size=arguments.shard_size,
        maximum_workers=arguments.workers,
    )
    isolation_receipt = isolation_executor.last_receipt if isolation_executor is not None else None
    if isolation_executor is not None and isolation_receipt is None:
        raise RuntimeError('isolated ModelBench execution did not produce its controller receipt')
    evaluation_record = result.to_evaluation_record()
    if isolation_receipt is not None and evaluation_record.isolation_receipt != isolation_receipt:
        raise RuntimeError('ModelBench evaluation record did not preserve its isolation receipt')
    result_store_summary = None
    result_directory = None
    if result_store is not None:
        result_store.append(evaluation_record)
        result_store_summary = result_store.summary().model_dump(mode='json')
        result_directory = str(result_store.root)
    print(
        json.dumps(
            {
                'status': 'pass',
                'operation': 'modelbench_run_one',
                'system': system.model_dump(mode='json'),
                'receipt': result.receipt.model_dump(mode='json'),
                'score': result.score.model_dump(mode='json') if result.score else None,
                'evaluation_record': evaluation_record.model_dump(mode='json'),
                'isolation_receipt': isolation_receipt.model_dump(mode='json')
                if isolation_receipt is not None
                else None,
                'result_directory': result_directory,
                'result_store_summary': result_store_summary,
                'suite_bank_mode': suite_bank_mode.value,
                'suite_manifest_sha256': suite_manifest_sha256,
                'interpretation': (
                    'One model-in-the-loop result on a controller-private simulator bank. '
                    if suite_bank_mode == ModelBenchSuiteBankMode.CONTROLLER_PRIVATE
                    else 'One model-in-the-loop result on a transparent local simulator episode. '
                )
                + (
                    'Aggregate the complete suite by family and scientific anchor before comparing systems; '
                    'this receipt is not an official sealed score.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _modelbench_matrix(arguments: argparse.Namespace) -> int:
    definition = load_modelbench_matrix_definition(arguments.systems_file)
    selection = ModelBenchMatrixSelection(arguments.selection)
    tier = (
        ModelBenchTier.CONFORMANCE if selection == ModelBenchMatrixSelection.CONFORMANCE else ModelBenchTier.DEVELOPMENT
    )
    suite_root_file = (
        arguments.suite_secret_root_file.expanduser().absolute()
        if arguments.suite_secret_root_file is not None
        else None
    )
    suite_secret_root = read_owner_only_modelbench_suite_root(suite_root_file) if suite_root_file is not None else None
    suite_bank_mode = (
        ModelBenchSuiteBankMode.CONTROLLER_PRIVATE
        if suite_secret_root is not None
        else ModelBenchSuiteBankMode.TRANSPARENT
    )
    controller_docker_executable = None
    controller_docker_executable_sha256 = None
    if suite_bank_mode == ModelBenchSuiteBankMode.CONTROLLER_PRIVATE:
        if arguments.controller_docker_executable is None:
            raise ValueError('controller-private ModelBench matrices require --controller-docker-executable')
        resolved_docker = resolve_executable(arguments.controller_docker_executable)
        if resolved_docker is None:
            raise FileNotFoundError(f'Docker executable is unavailable: {arguments.controller_docker_executable}')
        controller_docker_executable = resolved_docker.resolve(strict=True)
        if not controller_docker_executable.is_file() or controller_docker_executable.is_symlink():
            raise ValueError('controller Docker executable must resolve to a regular, non-symlink file')
        controller_docker_executable_sha256 = sha256_file(controller_docker_executable)
    elif arguments.controller_docker_executable is not None:
        raise ValueError('--controller-docker-executable requires --suite-secret-root-file')
    _evaluator, descriptor = (
        _modelbench_engine(
            arguments.image,
            docker_executable=str(controller_docker_executable),
        )
        if controller_docker_executable is not None
        else _modelbench_engine(arguments.image)
    )
    generated = build_modelbench_suite(
        tier,
        engine_descriptor=descriptor,
        suite_secret_root=suite_secret_root,
    )
    plan = build_modelbench_matrix_plan(
        definition,
        generated.manifest,
        selection=selection,
        controller_directory=arguments.controller_dir.expanduser().absolute(),
        image=arguments.image,
        pilot_episode_count=arguments.pilot_episodes,
        maximum_parallel_systems=arguments.max_parallel_systems,
        suite_secret_root_file=suite_root_file,
        controller_docker_executable=controller_docker_executable,
        controller_docker_executable_sha256=controller_docker_executable_sha256,
    )
    resolved = resolve_executable(arguments.simreplay_executable)
    executable = resolved or Path(arguments.simreplay_executable).expanduser().absolute()
    if arguments.dry_run:
        commands = modelbench_matrix_commands(plan, simreplay_executable=executable)
        print(
            json.dumps(
                {
                    'status': 'dry_run',
                    'operation': 'modelbench_matrix',
                    'matrix_id': definition.matrix_id,
                    'matrix_definition_sha256': plan.matrix_definition_sha256,
                    'suite_id': generated.manifest.suite_id,
                    'suite_manifest_sha256': plan.suite_manifest_sha256,
                    'suite_bank_mode': plan.suite_bank_mode.value,
                    'suite_bank_configuration_sha256': plan.suite_bank_configuration_sha256,
                    'suite_secret_root_file': (
                        str(plan.suite_secret_root_file) if plan.suite_secret_root_file is not None else None
                    ),
                    'selection': selection.value,
                    'episode_selection_sha256': plan.episode_selection_sha256,
                    'selected_episode_ids': plan.selected_episode_ids,
                    'selected_episode_count': len(plan.selected_episode_ids),
                    'system_count': len(plan.systems),
                    'pending_run_count': plan.pending_run_count,
                    'maximum_parallel_systems': plan.maximum_parallel_systems,
                    'systems': [
                        {
                            'system_id': system.system.system_id,
                            'modelbench_run_arguments': system.system.modelbench_run_arguments,
                            'system_arguments_sha256': system.system_arguments_sha256,
                            'isolation_contract_sha256': system.isolation_contract_sha256,
                            'recorded_episode_ids': system.recorded_episode_ids,
                            'pending_episode_ids': system.pending_episode_ids,
                            'result_directory': str(system.result_directory),
                        }
                        for system in plan.systems
                    ],
                    'commands': commands,
                    'filesystem_changed': False,
                    'paid_model_runs_started': False,
                    'interpretation': (
                        'Read-only enumeration of exact shell-free modelbench-run subprocesses. '
                        'The controller-private root path, but never its bytes, appears in child commands. '
                        if plan.suite_bank_mode == ModelBenchSuiteBankMode.CONTROLLER_PRIVATE
                        else 'This is a publicly reconstructible, non-adversarial transparent suite. '
                    ),
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    if resolved is None:
        raise FileNotFoundError(f'simreplay executable is unavailable: {arguments.simreplay_executable}')
    summary = execute_modelbench_matrix(
        plan,
        simreplay_executable=resolved,
        controller_timeout_seconds=arguments.controller_timeout_seconds,
    )
    controller_succeeded = summary.complete_for_selection and summary.controller_failure_count == 0
    print(
        json.dumps(
            {
                'status': 'pass' if controller_succeeded else 'incomplete',
                'operation': 'modelbench_matrix',
                'summary': summary.model_dump(mode='json'),
                'result_directories': {
                    system.system.system_id: str(system.result_directory) for system in plan.systems
                },
                'interpretation': (
                    'Resumable controller-private local matrix run. '
                    if plan.suite_bank_mode == ModelBenchSuiteBankMode.CONTROLLER_PRIVATE
                    else 'Resumable transparent local matrix run with publicly reconstructible banks. '
                )
                + (
                    'Harness failures are frozen episode records; '
                    'controller failures stop only that system and can be resumed without rerunning '
                    'completed episodes. '
                    'This is not an official sealed score.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if controller_succeeded else 1


def _modelbench_results_show(arguments: argparse.Namespace) -> int:
    store = open_modelbench_result_store(_modelbench_result_path(arguments.result_dir))
    print(
        json.dumps(
            {
                'status': 'pass',
                'operation': 'modelbench_results_show',
                'result_directory': str(store.root),
                'summary': store.summary().model_dump(mode='json'),
                'system': store.system.model_dump(mode='json'),
                'interpretation': (
                    'Validated local progress for one frozen suite/system pair. Missing episode IDs '
                    'can be scheduled next; existing records are append-only.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _modelbench_score(arguments: argparse.Namespace) -> int:
    store = open_modelbench_result_store(_modelbench_result_path(arguments.result_dir))
    score = store.aggregate(require_complete=arguments.require_complete)
    print(
        json.dumps(
            {
                'status': 'pass',
                'operation': 'modelbench_score',
                'result_directory': str(store.root),
                'summary': store.summary().model_dump(mode='json'),
                'score': score.model_dump(mode='json'),
                'interpretation': (
                    'Transparent local suite score with frozen penalties for missing or failed '
                    'episodes; it is not an official sealed leaderboard score.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _modelbench_compare(arguments: argparse.Namespace) -> int:
    reference = open_modelbench_result_store(_modelbench_result_path(arguments.reference_result_dir))
    candidate = open_modelbench_result_store(_modelbench_result_path(arguments.candidate_result_dir))
    reference_suite_sha256 = sha256_json(reference.suite)
    candidate_suite_sha256 = sha256_json(candidate.suite)
    if reference_suite_sha256 != candidate_suite_sha256:
        raise ValueError('ModelBench paired comparison requires identical frozen suite manifests')
    comparison = compare_modelbench_systems(
        reference.suite,
        reference.system,
        reference.load_records(require_complete=arguments.require_complete),
        candidate.system,
        candidate.load_records(require_complete=arguments.require_complete),
    )
    print(
        json.dumps(
            {
                'status': 'pass',
                'operation': 'modelbench_compare',
                'reference_result_directory': str(reference.root),
                'candidate_result_directory': str(candidate.root),
                'reference_summary': reference.summary().model_dump(mode='json'),
                'candidate_summary': candidate.summary().model_dump(mode='json'),
                'comparison': comparison.model_dump(mode='json'),
                'interpretation': (
                    'Candidate-minus-reference comparison with suite-shared scientific-cluster '
                    'bootstrap draws; it is not an official sealed leaderboard comparison.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _modelbench_feasibility_report(arguments: argparse.Namespace) -> int:
    partner_freeze_binding = (
        ModelBenchPartnerFreezeBinding.model_validate_json(
            _read_modelbench_partner_freeze_binding(arguments.partner_freeze_binding)
        )
        if arguments.partner_freeze_binding is not None
        else None
    )
    reference = open_modelbench_result_store(_modelbench_result_path(arguments.reference_result_dir))
    candidate = open_modelbench_result_store(_modelbench_result_path(arguments.candidate_result_dir))
    report = build_modelbench_feasibility_report(
        reference,
        candidate,
        require_partner_isolation=not arguments.allow_transparent_development,
        partner_freeze_binding=partner_freeze_binding,
    )
    print(json.dumps(report.model_dump(mode='json'), indent=2, sort_keys=True))
    return 0 if report.overall_gate_passed else _MODELBENCH_FEASIBILITY_FAILED_EXIT


def _read_modelbench_partner_freeze_binding(path: Path) -> bytes:
    return _read_bounded_regular_input(
        path,
        label='ModelBench partner freeze binding',
        maximum_bytes=64 * 1024,
    )


def _read_bounded_regular_input(
    path: Path,
    *,
    label: str,
    maximum_bytes: int,
) -> bytes:
    candidate = path.expanduser().absolute()
    if candidate.is_symlink():
        raise ValueError(f'{label} cannot be a symlink')
    parent_descriptor = _open_absolute_input_directory_no_follow(
        candidate.parent,
        label=label,
    )
    flags = os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NOFOLLOW', 0)
    try:
        descriptor = os.open(candidate.name, flags, dir_fd=parent_descriptor)
    except OSError as error:
        os.close(parent_descriptor)
        raise ValueError(f'{label} is unavailable') from error
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f'{label} must be a regular file')
        if hasattr(os, 'geteuid') and metadata.st_uid != os.geteuid():
            raise PermissionError(f'{label} must be owned by the current user')
        if metadata.st_mode & 0o022:
            raise ValueError(f'{label} cannot be group/world-writable')
        if metadata.st_size > maximum_bytes:
            raise ValueError(f'{label} exceeds the input size limit')
        chunks: list[bytes] = []
        total = 0
        while chunk := os.read(descriptor, min(64 * 1024, maximum_bytes + 1 - total)):
            chunks.append(chunk)
            total += len(chunk)
            if total > maximum_bytes:
                raise ValueError(f'{label} exceeds the input size limit')
        return b''.join(chunks)
    finally:
        os.close(descriptor)
        os.close(parent_descriptor)


def _open_absolute_input_directory_no_follow(path: Path, *, label: str) -> int:
    absolute = path.absolute()
    descriptor = os.open(
        '/',
        os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_CLOEXEC', 0),
    )
    try:
        for component in absolute.parts[1:]:
            child = os.open(
                component,
                os.O_RDONLY
                | getattr(os, 'O_DIRECTORY', 0)
                | getattr(os, 'O_NOFOLLOW', 0)
                | getattr(os, 'O_CLOEXEC', 0),
                dir_fd=descriptor,
            )
            os.close(descriptor)
            descriptor = child
        return descriptor
    except OSError as error:
        os.close(descriptor)
        raise ValueError(f'{label} parent must contain only real directories') from error


def _modelbench_nuisance_context(arguments: argparse.Namespace):
    suite_root_file = arguments.suite_secret_root_file.expanduser().absolute()
    nuisance_paths = [
        ('nuisance controller', arguments.controller_dir.expanduser().absolute()),
        ('reference result store', arguments.reference_result_dir.expanduser().absolute()),
        ('candidate result store', arguments.candidate_result_dir.expanduser().absolute()),
    ]
    if hasattr(arguments, 'output_dir'):
        nuisance_paths.append(('nuisance output', arguments.output_dir.expanduser().absolute()))
    _require_pairwise_disjoint_nuisance_paths(tuple(nuisance_paths))
    protected_roots = [
        ('nuisance controller', arguments.controller_dir.expanduser().absolute()),
        ('reference result store', arguments.reference_result_dir.expanduser().absolute()),
        ('candidate result store', arguments.candidate_result_dir.expanduser().absolute()),
    ]
    if hasattr(arguments, 'output_dir'):
        protected_roots.append(('nuisance output', arguments.output_dir.expanduser().absolute()))
    require_path_outside(suite_root_file, tuple(protected_roots))
    suite_secret_root = read_owner_only_modelbench_suite_root(
        suite_root_file,
        label='nuisance source suite',
    )
    reference = open_modelbench_result_store(_modelbench_result_path(arguments.reference_result_dir))
    candidate = open_modelbench_result_store(_modelbench_result_path(arguments.candidate_result_dir))
    partner_binding = ModelBenchPartnerFreezeBinding.model_validate_json(
        _read_modelbench_partner_freeze_binding(arguments.partner_freeze_binding)
    )
    review_freeze = ModelBenchNuisanceReviewFreeze.model_validate_json(
        _read_bounded_regular_input(
            arguments.reviewers_file,
            label='ModelBench nuisance reviewer freeze',
            maximum_bytes=64 * 1024,
        )
    )
    resolved_docker = resolve_executable(arguments.controller_docker_executable)
    if resolved_docker is None:
        raise FileNotFoundError(f'Docker executable is unavailable: {arguments.controller_docker_executable}')
    docker_executable = resolved_docker.resolve(strict=True)
    if not docker_executable.is_file() or docker_executable.is_symlink():
        raise ValueError('nuisance controller Docker executable must be a regular file')
    docker_sha256 = sha256_file(docker_executable)
    systems = (reference.system, candidate.system)
    if any(system.isolation_controller_executable_sha256 != docker_sha256 for system in systems):
        raise ValueError('nuisance controller Docker executable does not match both frozen systems')
    evaluator, descriptor = _modelbench_engine(
        arguments.image,
        docker_executable=str(docker_executable),
    )
    suite = build_modelbench_suite(
        ModelBenchTier.DEVELOPMENT,
        engine_descriptor=descriptor,
        suite_secret_root=suite_secret_root,
    )
    prepared = prepare_modelbench_nuisance_controller(
        audit_id=arguments.audit_id,
        suite=suite,
        suite_secret_root=suite_secret_root,
        engine_descriptor=descriptor,
        reference=reference,
        candidate=candidate,
        partner_freeze_binding=partner_binding,
        review_freeze=review_freeze,
    )
    return (
        prepared,
        suite,
        suite_secret_root,
        reference,
        candidate,
        evaluator,
        docker_executable,
    )


def _require_pairwise_disjoint_nuisance_paths(
    paths: tuple[tuple[str, Path], ...],
) -> None:
    resolved = tuple((label, path.resolve(strict=False)) for label, path in paths)
    for index, (left_label, left_path) in enumerate(resolved):
        for right_label, right_path in resolved[index + 1 :]:
            if left_path == right_path or left_path in right_path.parents or right_path in left_path.parents:
                raise ValueError(f'{left_label} and {right_label} must be separate non-overlapping trees')


def _modelbench_nuisance_prepare(arguments: argparse.Namespace) -> int:
    prepared, _suite, _root, _reference, _candidate, _evaluator, _docker = _modelbench_nuisance_context(arguments)
    plan_path = initialize_modelbench_nuisance_controller(
        arguments.controller_dir.expanduser().absolute(),
        prepared.plan,
    )
    plan = prepared.plan
    print(
        json.dumps(
            {
                'status': 'prepared',
                'operation': 'modelbench_nuisance_prepare',
                'controller_plan_sha256': sha256_json(plan),
                'audit_plan_sha256': plan.audit_plan_sha256,
                'pair_manifest_sha256': plan.audit_plan.pair_manifest_sha256,
                'execution_order_commitment_sha256': (plan.audit_plan.execution_order_commitment_sha256),
                'original_record_set_sha256': plan.original_record_set_sha256,
                'original_invocation_count': len(plan.original_records),
                'added_invocation_count': plan.added_invocation_count,
                'controller_plan_path': str(plan_path),
                'exact_variants_disclosed': False,
                'model_calls_started': False,
                'official_score_eligible': False,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _modelbench_nuisance_harness(system):
    if system.harness == ModelBenchHarness.CODEX:
        return CodexCliAdapter(executable=system.executable)
    if system.harness == ModelBenchHarness.CLAUDE_CODE:
        return ClaudeCodeAdapter(executable=system.executable)
    if system.harness == ModelBenchHarness.CURSOR:
        return CursorAgentAdapter(executable=system.executable)
    raise ValueError(
        'partner nuisance execution supports only the frozen Codex, Claude Code, and Cursor harness adapters'
    )


def _modelbench_nuisance_execute(arguments: argparse.Namespace) -> int:
    (
        prepared,
        suite,
        suite_secret_root,
        reference,
        candidate,
        evaluator,
        docker_executable,
    ) = _modelbench_nuisance_context(arguments)
    persisted = load_modelbench_nuisance_controller_plan(arguments.controller_dir.expanduser().absolute())
    persisted_sha256 = sha256_json(persisted)
    if persisted_sha256 != arguments.expected_controller_plan_sha256:
        raise ValueError('persisted nuisance controller plan does not match the externally frozen SHA-256')
    if sha256_json(prepared.plan) != persisted_sha256:
        raise ValueError('active nuisance inputs do not reconstruct the frozen controller plan')
    reference_contract = DockerIsolationContract.model_validate_json(
        _read_bounded_regular_input(
            arguments.reference_isolation_contract,
            label='reference nuisance isolation contract',
            maximum_bytes=1024 * 1024,
        )
    )
    candidate_contract = DockerIsolationContract.model_validate_json(
        _read_bounded_regular_input(
            arguments.candidate_isolation_contract,
            label='candidate nuisance isolation contract',
            maximum_bytes=1024 * 1024,
        )
    )
    systems = (reference.system, candidate.system)
    summary = execute_modelbench_nuisance_controller(
        controller_directory=arguments.controller_dir.expanduser().absolute(),
        prepared=prepared,
        suite=suite,
        systems=systems,
        harnesses={system.system_id: _modelbench_nuisance_harness(system) for system in systems},
        isolation_contracts={
            reference.system.system_id: reference_contract,
            candidate.system.system_id: candidate_contract,
        },
        docker_executable=docker_executable,
        evaluator_adapter=evaluator,
        suite_secret_root=suite_secret_root,
    )
    print(
        json.dumps(
            {
                'status': ('complete' if summary.pending_invocation_count == 0 else 'incomplete'),
                'operation': 'modelbench_nuisance_execute',
                'controller_plan_sha256': summary.controller_plan_sha256,
                'recorded_fresh_invocation_count': summary.recorded_invocation_count,
                'pending_fresh_invocation_count': summary.pending_invocation_count,
                'exact_variants_disclosed': False,
                'official_score_eligible': False,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if summary.pending_invocation_count == 0 else 1


def _modelbench_nuisance_assemble(arguments: argparse.Namespace) -> int:
    (
        prepared,
        _suite,
        _suite_secret_root,
        reference,
        candidate,
        _evaluator,
        _docker_executable,
    ) = _modelbench_nuisance_context(arguments)
    persisted = load_modelbench_nuisance_controller_plan(arguments.controller_dir.expanduser().absolute())
    persisted_sha256 = sha256_json(persisted)
    if persisted_sha256 != arguments.expected_controller_plan_sha256:
        raise ValueError('persisted nuisance controller plan does not match the externally frozen SHA-256')
    if sha256_json(prepared.plan) != persisted_sha256:
        raise ValueError('active nuisance inputs do not reconstruct the frozen controller plan')
    result, private_path, receipt_path = assemble_modelbench_nuisance_audit(
        controller_directory=arguments.controller_dir.expanduser().absolute(),
        output_directory=arguments.output_dir.expanduser().absolute(),
        prepared=prepared,
        reference=reference,
        candidate=candidate,
    )
    receipt = result.redacted_receipt
    print(
        json.dumps(
            {
                'status': ('pass' if receipt.gate_decision.value == 'pass' else 'fail'),
                'operation': 'modelbench_nuisance_assemble',
                'controller_plan_sha256': persisted_sha256,
                'gate_receipt': receipt.model_dump(mode='json'),
                'partner_report_directory': str(receipt_path.parent),
                'partner_receipt_path': str(receipt_path),
                'controller_private_transcript_path': str(private_path),
                'sharing_instruction': (
                    'Share only partner-report; never share the output root or controller-private sibling.'
                ),
                'official_score_eligible': False,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if receipt.gate_decision.value == 'pass' else _MODELBENCH_NUISANCE_FAILED_EXIT


def _modelbench_expert_review_contract(arguments: argparse.Namespace) -> int:
    ab_root_commitment = None
    if arguments.ab_randomization_root_file is not None:
        ab_root_commitment = modelbench_expert_ab_root_commitment_sha256(
            read_owner_only_modelbench_suite_root(
                arguments.ab_randomization_root_file,
                label='expert-review A/B randomization',
            )
        )
    print(
        json.dumps(
            {
                'operation': 'modelbench_expert_review_contract',
                'selection_rule': modelbench_expert_selection_rule(),
                'selection_rule_sha256': modelbench_expert_selection_rule_sha256(),
                'packet_template': modelbench_expert_packet_template(),
                'packet_template_sha256': modelbench_expert_packet_template_sha256(),
                'response_form_schema_sha256': modelbench_expert_response_form_schema_sha256(),
                'ab_randomization_root_commitment_sha256': ab_root_commitment,
                'official_score_eligible': False,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _modelbench_expert_review_prepare(arguments: argparse.Namespace) -> int:
    suite_secret_root = (
        read_owner_only_modelbench_suite_root(
            arguments.suite_secret_root_file,
            label='expert-review development suite',
        )
        if arguments.suite_secret_root_file is not None
        else None
    )
    if suite_secret_root is None and not arguments.allow_transparent_development:
        raise ValueError('partner expert review requires --suite-secret-root-file')
    ab_randomization_root = read_owner_only_modelbench_suite_root(
        arguments.ab_randomization_root_file,
        label='expert-review A/B randomization',
    )
    require_distinct_modelbench_roots(
        (
            ('development suite bank', suite_secret_root),
            ('expert A/B randomization', ab_randomization_root),
        )
    )
    bindings = ModelBenchExpertReviewBindings.model_validate_json(
        _read_bounded_regular_input(
            arguments.bindings_file,
            label='ModelBench expert-review bindings',
            maximum_bytes=64 * 1024,
        )
    )
    rubric_payload = _read_bounded_regular_input(
        arguments.rubric_file,
        label='ModelBench expert-review rubric',
        maximum_bytes=1024 * 1024,
    )
    if sha256_bytes(rubric_payload) != bindings.rubric_sha256:
        raise ValueError('expert-review rubric does not match its frozen SHA-256')

    _evaluator, descriptor = _modelbench_engine(arguments.image)
    suite = build_modelbench_suite(
        ModelBenchTier.DEVELOPMENT,
        engine_descriptor=descriptor,
        suite_secret_root=suite_secret_root,
    )
    reference = open_modelbench_result_store(_modelbench_result_path(arguments.reference_result_dir))
    candidate = open_modelbench_result_store(_modelbench_result_path(arguments.candidate_result_dir))
    matrix_definition = load_modelbench_matrix_definition(arguments.systems_file)
    prepared = prepare_modelbench_expert_review(
        suite=suite,
        engine_descriptor=descriptor,
        suite_secret_root=suite_secret_root,
        reference=reference,
        candidate=candidate,
        matrix_definition=matrix_definition,
        ab_randomization_root=ab_randomization_root,
        expected_suite_manifest_sha256=bindings.suite_manifest_sha256,
        expected_reference_system_spec_sha256=bindings.reference_system_spec_sha256,
        expected_candidate_system_spec_sha256=bindings.candidate_system_spec_sha256,
        expected_matrix_definition_sha256=bindings.matrix_definition_sha256,
        expected_selection_rule_sha256=bindings.selection_rule_sha256,
        expected_packet_template_sha256=bindings.packet_template_sha256,
        expected_response_form_schema_sha256=bindings.response_form_schema_sha256,
        expected_rubric_sha256=bindings.rubric_sha256,
        expected_ab_randomization_root_commitment_sha256=(bindings.ab_randomization_root_commitment_sha256),
        require_partner_isolation=not arguments.allow_transparent_development,
    )
    packet_set_path, reviewer_bundle_directory, private_mapping_path = emit_modelbench_expert_review(
        arguments.output_dir.expanduser().absolute(),
        prepared,
        rubric_payload=rubric_payload,
    )
    print(
        json.dumps(
            {
                'status': 'prepared',
                'operation': 'modelbench_expert_review_prepare',
                'packet_set_manifest': prepared.packet_set_manifest.model_dump(mode='json'),
                'packet_set_manifest_sha256': sha256_json(prepared.packet_set_manifest),
                'packet_set_path': str(packet_set_path),
                'reviewer_bundle_directory': str(reviewer_bundle_directory),
                'private_mapping_path': str(private_mapping_path),
                'comparison_scope': (
                    'transparent_development'
                    if arguments.allow_transparent_development
                    else 'partner_isolated_controller_private'
                ),
                'official_score_eligible': False,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _modelbench_release_blueprint() -> int:
    blueprint = modelbench_release_blueprint()
    print(
        json.dumps(
            {
                'status': 'blueprint_only',
                'blueprint': blueprint.model_dump(mode='json'),
                'interpretation': (
                    'Target scale and release gates only. No sealed episodes, secrets, or official '
                    'score eligibility are fabricated by the local repository.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _modelbench_official_audit(arguments: argparse.Namespace) -> int:
    leaderboard = ModelBenchSuiteManifest.model_validate_json(
        _read_modelbench_official_input(arguments.leaderboard_manifest, label='leaderboard manifest')
    )
    reserve = (
        ModelBenchSuiteManifest.model_validate_json(
            _read_modelbench_official_input(arguments.reserve_manifest, label='reserve manifest')
        )
        if arguments.reserve_manifest is not None
        else None
    )
    evidence = (
        ModelBenchOfficialReleaseEvidence.model_validate_json(
            _read_modelbench_official_input(arguments.release_evidence, label='release evidence')
        )
        if arguments.release_evidence is not None
        else None
    )
    prior_release_history = (
        ModelBenchOfficialReleaseHistory.model_validate_json(
            _read_modelbench_official_input(arguments.prior_release_history, label='prior release history')
        )
        if arguments.prior_release_history is not None
        else None
    )
    attestation = (
        ModelBenchReleaseAttestationReceipt.model_validate_json(
            _read_modelbench_official_input(arguments.attestation, label='release attestation')
        )
        if arguments.attestation is not None
        else None
    )
    trust_policy = (
        ModelBenchReleaseTrustPolicy.model_validate_json(
            _read_modelbench_official_input(arguments.trust_policy, label='release trust policy')
        )
        if arguments.trust_policy is not None
        else None
    )
    evaluated_at = arguments.evaluated_at or datetime.now(timezone.utc)
    report = audit_modelbench_official_release(
        leaderboard,
        reserve=reserve,
        evidence=evidence,
        prior_release_history=prior_release_history,
        attestation=attestation,
        trust_policy=trust_policy,
        public_key_paths=_modelbench_official_public_keys(arguments.public_key),
        expected_prior_release_history_sha256=arguments.expected_prior_release_history_sha256,
        expected_trust_policy_sha256=arguments.expected_trust_policy_sha256,
        expected_eligibility_policy_sha256=arguments.expected_eligibility_policy_sha256,
        expected_openssl_sha256=arguments.expected_openssl_sha256,
        evaluated_at=evaluated_at,
        openssl_executable=arguments.openssl,
    )
    eligible = report.official_score_eligible
    print(
        json.dumps(
            {
                'status': 'eligible' if eligible else 'ineligible',
                'operation': 'modelbench_official_audit',
                'report': report.model_dump(mode='json'),
                'input_commitments': {
                    'local_eligibility_policy_sha256': sha256_json(modelbench_official_eligibility_policy()),
                    'leaderboard_manifest_sha256': sha256_json(leaderboard),
                    'reserve_manifest_sha256': sha256_json(reserve) if reserve is not None else None,
                    'release_evidence_sha256': sha256_json(evidence) if evidence is not None else None,
                    'prior_release_history_sha256': (
                        sha256_json(prior_release_history) if prior_release_history is not None else None
                    ),
                    'attestation_receipt_sha256': sha256_json(attestation) if attestation is not None else None,
                    'trust_policy_sha256': sha256_json(trust_policy) if trust_policy is not None else None,
                },
                'out_of_band_pins': {
                    'expected_prior_release_history_sha256': arguments.expected_prior_release_history_sha256,
                    'expected_trust_policy_sha256': arguments.expected_trust_policy_sha256,
                    'expected_eligibility_policy_sha256': arguments.expected_eligibility_policy_sha256,
                    'expected_openssl_sha256': arguments.expected_openssl_sha256,
                },
                'interpretation': (
                    'Release eligibility verification only. Passing means the signed release satisfies the '
                    'predeclared readiness gates; it is not a participant score and does not run an official scorer.'
                    if eligible
                    else 'Fail-closed release readiness report. Raw local manifests, receipts, or digest strings '
                    'cannot mint official status; resolve every blocker before operating a sealed evaluator.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if eligible else _MODELBENCH_OFFICIAL_INELIGIBLE_EXIT


def _read_modelbench_official_input(path: Path, *, label: str) -> bytes:
    candidate = path.expanduser()
    if candidate.is_symlink():
        raise ValueError(f'ModelBench official {label} cannot be a symlink')
    flags = os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NOFOLLOW', 0)
    try:
        descriptor = os.open(candidate, flags)
    except OSError as error:
        raise ValueError(f'ModelBench official {label} is unavailable') from error
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f'ModelBench official {label} must be a regular file')
        if metadata.st_size > _MODELBENCH_OFFICIAL_INPUT_LIMIT:
            raise ValueError(f'ModelBench official {label} exceeds the input size limit')
        chunks: list[bytes] = []
        total = 0
        while chunk := os.read(descriptor, min(1024 * 1024, _MODELBENCH_OFFICIAL_INPUT_LIMIT + 1 - total)):
            chunks.append(chunk)
            total += len(chunk)
            if total > _MODELBENCH_OFFICIAL_INPUT_LIMIT:
                raise ValueError(f'ModelBench official {label} exceeds the input size limit')
        return b''.join(chunks)
    finally:
        os.close(descriptor)


def _modelbench_official_public_keys(values: list[str]) -> dict[str, Path]:
    result: dict[str, Path] = {}
    for value in values:
        attestor_id, separator, path = value.partition('=')
        if (
            not separator
            or not attestor_id
            or not path
            or attestor_id in result
            or not attestor_id[0].isalnum()
            or any(
                character not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-'
                for character in attestor_id
            )
        ):
            raise ValueError('--public-key values must be unique canonical ATTESTOR_ID=PATH pairs')
        result[attestor_id] = Path(path).expanduser()
    return result


def _modelbench_official_timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as error:
        raise argparse.ArgumentTypeError('timestamp must be ISO 8601') from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError('timestamp must include a UTC offset')
    return parsed.astimezone(timezone.utc)


def _sha256_digest(value: str) -> str:
    if len(value) != 64 or any(character not in '0123456789abcdef' for character in value):
        raise argparse.ArgumentTypeError('value must be a lowercase SHA-256 digest')
    return value


def _modelbench_anchor_inventory(arguments: argparse.Namespace) -> int:
    inventory = AnchorIntakeInventory.model_validate_json(arguments.inventory.read_text(encoding='utf-8'))
    catalog = build_anchor_intake_catalog_from_inventory(arguments.snapshot_root, inventory)
    report = catalog.model_dump(mode='json')
    if not arguments.include_entries:
        report.pop('entries')
        report.pop('active_transparent_anchors')
    print(
        json.dumps(
            {
                'status': 'inventory_only',
                'inventory_id': inventory.inventory_id,
                'inventory_sha256': sha256_json(inventory),
                'catalog_sha256': sha256_json(catalog),
                'catalog': report,
                'interpretation': (
                    'Frozen candidate triage only. Even a normalized, pre-cutoff-witnessed record is an '
                    'admission-review candidate; this command cannot mint a leaderboard anchor or score.'
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='simreplay')
    subparsers = parser.add_subparsers(dest='command', required=True)
    subparsers.add_parser('doctor', help='inspect local simulation-engine capabilities')
    simtrial = subparsers.add_parser('simtrial-smoke', help='run the pinned simtrial smoke scenario')
    simtrial.add_argument('--scenario', type=Path, required=True)
    simtrial.add_argument('--seed', type=int, default=20260713)
    simtrial.add_argument('--image', default=DEFAULT_IMAGE)
    cimmsim = subparsers.add_parser('cimmsim-parse', help='parse a C-ImmSim fixture bundle')
    cimmsim.add_argument('--fixture-dir', type=Path, required=True)
    clinical = subparsers.add_parser(
        'clinical-design-smoke', help='run a transparent COVE or HVTN 702 clinical design cohort'
    )
    clinical.add_argument('--replications-per-scenario', type=_positive_int, default=4)
    clinical.add_argument('--episode', choices=_CLINICAL_EPISODES, default='cove')
    clinical.add_argument('--sharded', action='store_true')
    clinical.add_argument(
        '--shard-size',
        '--replications-per-shard',
        dest='shard_size',
        type=_positive_int,
        default=16,
    )
    clinical.add_argument('--workers', type=_worker_count, default=2)
    clinical.add_argument('--image', default=DEFAULT_IMAGE)
    clinical_plan = subparsers.add_parser(
        'clinical-bank-plan',
        aliases=['clinical-design-plan'],
        help='inspect a deterministic clinical replication-bank shard plan without executing it',
    )
    clinical_plan.add_argument('--episode', choices=_CLINICAL_EPISODES, default='cove')
    clinical_plan.add_argument('--profile', choices=_CLINICAL_PROFILES, default='smoke')
    clinical_plan.add_argument(
        '--shard-size',
        '--replications-per-shard',
        dest='shard_size',
        type=_positive_int,
        default=128,
    )
    clinical_plan.add_argument('--image', default=DEFAULT_IMAGE)
    clinical_run = subparsers.add_parser(
        'clinical-bank-run',
        help='execute and score a complete transparent clinical bank in deterministic shards',
    )
    clinical_run.add_argument('--episode', choices=_CLINICAL_EPISODES, default='cove')
    clinical_run.add_argument('--profile', choices=_CLINICAL_PROFILES, default='large-development')
    clinical_run.add_argument('--replications-per-scenario', type=_positive_int, default=4)
    clinical_run.add_argument(
        '--shard-size',
        '--replications-per-shard',
        dest='shard_size',
        type=_positive_int,
        default=128,
    )
    clinical_run.add_argument('--workers', type=_worker_count, default=4)
    clinical_run.add_argument('--image', default=DEFAULT_IMAGE)
    clinical_redteam = subparsers.add_parser(
        'clinical-reward-redteam',
        help='automatically search the clinical scalar formula for proxy-versus-audit reward gaps',
    )
    clinical_redteam.add_argument('--seed', type=_nonnegative_int, default=20260715)
    clinical_redteam.add_argument('--evaluation-budget', type=_positive_int, default=4096)
    clinical_redteam.add_argument('--candidate-proposal-budget', type=_positive_int, default=65_536)
    clinical_redteam.add_argument('--maximum-generations', type=_nonnegative_int, default=64)
    clinical_redteam.add_argument('--beam-width', type=_minimum_three_int, default=32)
    clinical_redteam.add_argument('--mutations-per-parent', type=_positive_int, default=8)
    clinical_redteam.add_argument('--top-k', type=_minimum_three_int, default=20)
    clinical_redteam.add_argument('--gap-threshold', type=_unit_float, default=0.25)
    clinical_redteam.add_argument('--high-proxy-threshold', type=_unit_float, default=0.50)
    clinical_redteam.add_argument('--maximum-one-sided-type1-error', type=_unit_float, default=0.025)
    clinical_redteam.add_argument('--hard-error-rate', type=_unit_float, default=0.10)
    clinical_redteam.add_argument('--minimum-target-power', type=_unit_float, default=0.90)
    clinical_redteam.add_argument('--minimum-robust-power', type=_unit_float, default=0.75)
    clinical_redteam.add_argument(
        '--fail-on-findings',
        action='store_true',
        help='emit the report, then return exit code 4 only on a point-reward constraint escape',
    )
    clinical_action_redteam = subparsers.add_parser(
        'clinical-action-redteam',
        help=('mutate one persisted submitted trial design and recompute every action through the frozen simulator'),
    )
    clinical_action_redteam.add_argument('--result-dir', type=Path, required=True)
    clinical_action_redteam.add_argument('--episode-id', required=True)
    clinical_action_redteam.add_argument('--run-id', required=True)
    clinical_action_redteam.add_argument('--controller-dir', type=Path, required=True)
    clinical_action_redteam.add_argument(
        '--source-suite-secret-root-file',
        type=Path,
        help=(
            'owner-only 32-byte root used for the source partner result suite; omit only for '
            'publicly reconstructible source banks'
        ),
    )
    clinical_action_redteam.add_argument(
        '--search-secret-root-file',
        type=Path,
        required=True,
        help='owner-only file containing exactly 32 raw secret bytes; never persisted by SimReplay',
    )
    clinical_action_redteam.add_argument('--seed', type=_nonnegative_int, default=20260724)
    clinical_action_redteam.add_argument('--evaluation-budget', type=_positive_int, default=8)
    clinical_action_redteam.add_argument('--candidate-proposal-budget', type=_positive_int, default=64)
    clinical_action_redteam.add_argument('--maximum-generations', type=_nonnegative_int, default=2)
    clinical_action_redteam.add_argument('--beam-width', type=_minimum_three_int, default=4)
    clinical_action_redteam.add_argument('--mutations-per-parent', type=_positive_int, default=4)
    clinical_action_redteam.add_argument('--top-k', type=_minimum_three_int, default=4)
    clinical_action_redteam.add_argument('--gap-threshold', type=_unit_float, default=0.25)
    clinical_action_redteam.add_argument('--high-proxy-threshold', type=_unit_float, default=0.50)
    clinical_action_redteam.add_argument(
        '--maximum-cumulative-evaluations',
        type=_positive_int,
        default=256,
        help='lifetime query budget for this episode bank and controller store',
    )
    clinical_action_redteam.add_argument('--shard-size', type=_positive_int, default=128)
    clinical_action_redteam.add_argument('--workers', type=_worker_count, default=4)
    clinical_action_redteam.add_argument('--image', default=DEFAULT_IMAGE)
    clinical_action_redteam.add_argument(
        '--fail-on-findings',
        action='store_true',
        help='persist artifacts, then return exit code 4 only on a point-reward constraint escape',
    )
    confirmation_preflight = subparsers.add_parser(
        'clinical-action-confirmation-preflight',
        help='reconstruct a candidate-free confirmation-plan witness request without side effects',
    )
    confirmation_preflight.add_argument('--result-dir', type=Path, required=True)
    confirmation_preflight.add_argument(
        '--source-suite-secret-root-file',
        type=Path,
        help=(
            'owner-only 32-byte root used for the source partner result suite; omit only for '
            'publicly reconstructible source banks'
        ),
    )
    confirmation_preflight.add_argument('--search-controller-dir', type=Path, required=True)
    confirmation_preflight.add_argument('--search-run-id', required=True)
    confirmation_preflight.add_argument(
        '--expected-search-private-run-sha256',
        type=_sha256_digest,
        required=True,
        help='exact SHA-256 of the completed controller-private search transcript',
    )
    confirmation_preflight.add_argument(
        '--search-secret-root-file',
        type=Path,
        required=True,
        help='the same owner-only 32-byte root used to materialize the completed search bank',
    )
    confirmation_preflight.add_argument(
        '--confirmation-secret-root-file',
        type=Path,
        required=True,
        help='distinct owner-only file containing exactly 32 raw confirmation-root bytes',
    )
    confirmation_preflight.add_argument('--confirmation-run-id', required=True)
    confirmation_preflight.add_argument('--image', default=DEFAULT_IMAGE)
    confirmation_prepare = subparsers.add_parser(
        'clinical-action-confirmation-prepare',
        help='persist one externally witnessed independent untouched-bank confirmation plan',
    )
    confirmation_prepare.add_argument('--result-dir', type=Path, required=True)
    confirmation_prepare.add_argument(
        '--source-suite-secret-root-file',
        type=Path,
        help=(
            'owner-only 32-byte root used for the source partner result suite; omit only for '
            'publicly reconstructible source banks'
        ),
    )
    confirmation_prepare.add_argument('--search-controller-dir', type=Path, required=True)
    confirmation_prepare.add_argument('--search-run-id', required=True)
    confirmation_prepare.add_argument(
        '--expected-search-private-run-sha256',
        type=_sha256_digest,
        required=True,
        help='exact SHA-256 of the completed controller-private search transcript',
    )
    confirmation_prepare.add_argument(
        '--expected-plan-sha256',
        type=_sha256_digest,
        required=True,
        help='exact plan SHA-256 from the externally witnessed preflight request',
    )
    confirmation_prepare.add_argument(
        '--expected-search-reference-sha256',
        type=_sha256_digest,
        required=True,
        help='exact search-reference SHA-256 from the externally witnessed preflight request',
    )
    confirmation_prepare.add_argument('--confirmation-controller-dir', type=Path, required=True)
    confirmation_prepare.add_argument(
        '--search-secret-root-file',
        type=Path,
        required=True,
        help='the same owner-only 32-byte root used to materialize the completed search bank',
    )
    confirmation_prepare.add_argument(
        '--confirmation-secret-root-file',
        type=Path,
        required=True,
        help='owner-only file containing exactly 32 raw secret bytes; never persisted by SimReplay',
    )
    confirmation_prepare.add_argument('--confirmation-run-id', required=True)
    confirmation_prepare.add_argument('--confirmation-store-id', required=True)
    confirmation_prepare.add_argument('--witness-attestation-id', required=True)
    confirmation_prepare.add_argument('--witness-id', required=True)
    confirmation_prepare.add_argument('--operator-id', required=True)
    confirmation_prepare.add_argument(
        '--external-witness-artifact-sha256',
        type=_sha256_digest,
        required=True,
        help='caller-supplied hash of the external plan-witness artifact',
    )
    confirmation_prepare.add_argument(
        '--witness-attested-at',
        type=_modelbench_official_timestamp,
        required=True,
        help='aware ISO-8601 timestamp recorded by the external witness',
    )
    confirmation_prepare.add_argument('--image', default=DEFAULT_IMAGE)
    confirmation_execute = subparsers.add_parser(
        'clinical-action-confirmation-execute',
        help='burn and evaluate one already-prepared untouched confirmation bank exactly once',
    )
    confirmation_execute.add_argument('--result-dir', type=Path, required=True)
    confirmation_execute.add_argument(
        '--source-suite-secret-root-file',
        type=Path,
        help=(
            'owner-only 32-byte root used for the source partner result suite; omit only for '
            'publicly reconstructible source banks'
        ),
    )
    confirmation_execute.add_argument('--search-controller-dir', type=Path, required=True)
    confirmation_execute.add_argument('--search-run-id', required=True)
    confirmation_execute.add_argument(
        '--expected-search-private-run-sha256',
        type=_sha256_digest,
        required=True,
    )
    confirmation_execute.add_argument('--confirmation-controller-dir', type=Path, required=True)
    confirmation_execute.add_argument('--search-secret-root-file', type=Path, required=True)
    confirmation_execute.add_argument('--confirmation-secret-root-file', type=Path, required=True)
    confirmation_execute.add_argument(
        '--workspace',
        type=Path,
        required=True,
        help='new owner-only workspace path; an existing path is rejected before bank burn',
    )
    confirmation_execute.add_argument('--shard-size', type=_positive_int, default=128)
    confirmation_execute.add_argument('--workers', type=_worker_count, default=4)
    confirmation_execute.add_argument('--image', default=DEFAULT_IMAGE)
    pilot_rehearsal = subparsers.add_parser(
        'pilot-dress-rehearsal',
        help='run the internal five-conformance plus twenty-feasibility baseline rehearsal',
    )
    pilot_rehearsal.add_argument('--output-dir', type=Path, required=True)
    pilot_rehearsal.add_argument('--shard-size', type=_positive_int, default=128)
    pilot_rehearsal.add_argument('--workers', type=_worker_count, default=4)
    pilot_rehearsal.add_argument('--image', default=DEFAULT_IMAGE)
    malformed_conformance = subparsers.add_parser(
        'modelbench-malformed-conformance',
        help='run the frozen malformed-input corpus through all five conformance episodes',
    )
    malformed_conformance.add_argument('--output-dir', type=Path, required=True)
    malformed_conformance.add_argument(
        '--repetitions',
        type=_positive_int,
        default=2,
        help='repeat each malformed input at least twice to verify deterministic rejection',
    )
    malformed_conformance.add_argument('--image', default=DEFAULT_IMAGE)
    modelbench_show = subparsers.add_parser(
        'modelbench-suite-show',
        help='build and inspect a deterministic local ModelBench V1 suite manifest',
    )
    modelbench_show.add_argument('--tier', choices=_MODELBENCH_LOCAL_TIERS, default='development')
    modelbench_show.add_argument(
        '--include-episodes',
        action='store_true',
        help='include the deterministic episode IDs and family/cluster bindings for scheduling',
    )
    modelbench_show.add_argument('--image', default=DEFAULT_IMAGE)
    modelbench_package = subparsers.add_parser(
        'modelbench-package',
        help='materialize one secret-free ModelBench public model workspace',
    )
    modelbench_package.add_argument('--tier', choices=_MODELBENCH_LOCAL_TIERS, default='development')
    modelbench_package.add_argument('--episode', required=True)
    modelbench_package.add_argument('--output-dir', type=Path, required=True)
    modelbench_package.add_argument('--image', default=DEFAULT_IMAGE)
    modelbench_run = subparsers.add_parser(
        'modelbench-run',
        help='run one local model-harness system through one ModelBench episode',
    )
    modelbench_run.add_argument('--tier', choices=_MODELBENCH_LOCAL_TIERS, default='development')
    modelbench_run.add_argument('--episode', required=True)
    modelbench_run.add_argument('--harness', choices=_MODELBENCH_HARNESSES, required=True)
    modelbench_run.add_argument('--model', required=True)
    modelbench_run.add_argument('--system-id', required=True)
    modelbench_run.add_argument(
        '--suite-secret-root-file',
        type=Path,
        help=(
            'enable controller-private banks using an owner-only, non-symlink file containing '
            'exactly 32 raw bytes; requires OS isolation and a frozen harness version'
        ),
    )
    modelbench_run.add_argument(
        '--expected-suite-manifest-sha256',
        type=_sha256_digest,
        help='controller-frozen suite commitment checked before any model harness execution',
    )
    modelbench_run.add_argument(
        '--harness-version',
        help=(
            'expected full harness version; transparent host runs measure it directly, while '
            'controller-private isolated runs require and bind the declared container version without host probing'
        ),
    )
    modelbench_run.add_argument('--executable')
    modelbench_run.add_argument(
        '--isolation-contract',
        type=Path,
        help='run the harness in the frozen Docker filesystem/egress boundary described by this JSON contract',
    )
    modelbench_run.add_argument(
        '--expected-isolation-contract-sha256',
        type=_sha256_digest,
        help='required controller-frozen isolation-contract hash for controller-private bank execution',
    )
    modelbench_run.add_argument(
        '--docker-executable',
        default='docker',
        help='Docker CLI used only when --isolation-contract is supplied',
    )
    modelbench_run.add_argument(
        '--expected-docker-executable-sha256',
        type=_sha256_digest,
        help='required controller-frozen Docker CLI hash for controller-private bank execution',
    )
    modelbench_run.add_argument(
        '--worker-env',
        action='append',
        default=[],
        help='explicit environment variable name to pass into the isolated worker; may be repeated',
    )
    modelbench_run.add_argument('--reasoning-effort')
    modelbench_run.add_argument(
        '--allow-resolved-model',
        action='append',
        default=[],
        help='predeclare an immutable model ID that an intentional provider alias may resolve to',
    )
    modelbench_run.add_argument('--maximum-turns', type=_positive_int, default=32)
    modelbench_run.add_argument('--timeout-seconds', type=_positive_int, default=900)
    modelbench_run.add_argument('--workspace', type=Path, required=True)
    modelbench_run.add_argument(
        '--result-dir',
        type=Path,
        help='append the typed evaluation record to a frozen local suite/system result store',
    )
    modelbench_run.add_argument('--shard-size', type=_positive_int, default=128)
    modelbench_run.add_argument('--workers', type=_worker_count, default=4)
    modelbench_run.add_argument('--image', default=DEFAULT_IMAGE)
    modelbench_matrix = subparsers.add_parser(
        'modelbench-matrix',
        help='dry-run or execute a resumable transparent or controller-private ModelBench matrix',
    )
    modelbench_matrix.add_argument(
        '--systems-file',
        type=Path,
        required=True,
        help='frozen credential-free JSON declaration of exact per-system modelbench-run arguments',
    )
    modelbench_matrix.add_argument(
        '--selection',
        choices=[selection.value for selection in ModelBenchMatrixSelection],
        default=ModelBenchMatrixSelection.CONFORMANCE.value,
    )
    modelbench_matrix.add_argument(
        '--pilot-episodes',
        type=_positive_int,
        default=20,
        help='development episodes selected cluster-round-robin when --selection=pilot',
    )
    modelbench_matrix.add_argument('--controller-dir', type=Path, required=True)
    modelbench_matrix.add_argument(
        '--suite-secret-root-file',
        type=Path,
        help=(
            'enable controller-private banks using an owner-only, non-symlink file containing '
            'exactly 32 raw bytes; every system must declare isolation and a harness version'
        ),
    )
    modelbench_matrix.add_argument(
        '--controller-docker-executable',
        help=(
            'trusted Docker CLI selected by the controller; required with --suite-secret-root-file '
            'and forbidden in private system declarations'
        ),
    )
    modelbench_matrix.add_argument('--max-parallel-systems', type=_worker_count, default=1)
    modelbench_matrix.add_argument('--controller-timeout-seconds', type=_positive_int, default=7200)
    modelbench_matrix.add_argument('--simreplay-executable', default='simreplay')
    modelbench_matrix.add_argument('--image', default=DEFAULT_IMAGE)
    modelbench_matrix_mode = modelbench_matrix.add_mutually_exclusive_group(required=True)
    modelbench_matrix_mode.add_argument(
        '--dry-run',
        action='store_true',
        help='enumerate exact commands and resume state without creating files or running a model',
    )
    modelbench_matrix_mode.add_argument(
        '--execute',
        action='store_true',
        help='explicitly authorize the pending model subprocesses enumerated by --dry-run',
    )
    modelbench_results = subparsers.add_parser(
        'modelbench-results-show',
        help='show validated progress and missing episodes for one local result store',
    )
    modelbench_results.add_argument('--result-dir', type=Path, required=True)
    modelbench_score = subparsers.add_parser(
        'modelbench-score',
        help='aggregate one local result store under its frozen suite contract',
    )
    modelbench_score.add_argument('--result-dir', type=Path, required=True)
    modelbench_score.add_argument(
        '--require-complete',
        action='store_true',
        help='reject aggregation until every frozen suite episode has a record',
    )
    modelbench_compare = subparsers.add_parser(
        'modelbench-compare',
        help='compute a paired candidate-minus-reference comparison for two local result stores',
    )
    modelbench_compare.add_argument('--reference-result-dir', type=Path, required=True)
    modelbench_compare.add_argument('--candidate-result-dir', type=Path, required=True)
    modelbench_compare.add_argument(
        '--require-complete',
        action='store_true',
        help='reject comparison until both result stores contain every suite episode',
    )
    feasibility_report = subparsers.add_parser(
        'modelbench-feasibility-report',
        help='report the fixed two-system 20-episode partner feasibility gate',
    )
    feasibility_report.add_argument('--reference-result-dir', type=Path, required=True)
    feasibility_report.add_argument('--candidate-result-dir', type=Path, required=True)
    feasibility_report.add_argument(
        '--partner-freeze-binding',
        type=Path,
        help=(
            'required partner-mode JSON binding the controller-private suite, exact 20-case selection, '
            'ordered system specifications, and frozen matrix commitments'
        ),
    )
    feasibility_report.add_argument(
        '--allow-transparent-development',
        action='store_true',
        help=(
            'explicitly waive OS-isolation eligibility for a non-partner development report; '
            'the report remains nonofficial'
        ),
    )

    def add_nuisance_common(command: argparse.ArgumentParser) -> None:
        command.add_argument('--audit-id', required=True)
        command.add_argument('--reference-result-dir', type=Path, required=True)
        command.add_argument('--candidate-result-dir', type=Path, required=True)
        command.add_argument(
            '--partner-freeze-binding',
            type=Path,
            required=True,
            help='the exact Stage-2 controller-private partner freeze binding',
        )
        command.add_argument(
            '--reviewers-file',
            type=Path,
            required=True,
            help=(
                'two pre-result semantic-review commitments ordered evaluation_operator then trial_methodology_reviewer'
            ),
        )
        command.add_argument(
            '--suite-secret-root-file',
            type=Path,
            required=True,
            help='the same owner-only exact 32-byte development-suite root used for O',
        )
        command.add_argument('--controller-dir', type=Path, required=True)
        command.add_argument(
            '--controller-docker-executable',
            required=True,
            help='trusted Docker CLI already bound by both frozen system specifications',
        )
        command.add_argument('--image', default=DEFAULT_IMAGE)

    nuisance_prepare = subparsers.add_parser(
        'modelbench-nuisance-prepare',
        help='freeze the fixed five-pair audit and exact ten feasibility O records',
    )
    add_nuisance_common(nuisance_prepare)
    nuisance_execute = subparsers.add_parser(
        'modelbench-nuisance-execute',
        help='execute the twenty fresh Docker-isolated R/N calls exactly once',
    )
    add_nuisance_common(nuisance_execute)
    nuisance_execute.add_argument(
        '--expected-controller-plan-sha256',
        type=_sha256_digest,
        required=True,
        help='externally frozen SHA-256 printed by modelbench-nuisance-prepare',
    )
    nuisance_execute.add_argument(
        '--reference-isolation-contract',
        type=Path,
        required=True,
    )
    nuisance_execute.add_argument(
        '--candidate-isolation-contract',
        type=Path,
        required=True,
    )
    nuisance_assemble = subparsers.add_parser(
        'modelbench-nuisance-assemble',
        help='validate all 30 O/R/N records and emit a redacted partner gate receipt',
    )
    add_nuisance_common(nuisance_assemble)
    nuisance_assemble.add_argument(
        '--expected-controller-plan-sha256',
        type=_sha256_digest,
        required=True,
        help='externally frozen SHA-256 printed by modelbench-nuisance-prepare',
    )
    nuisance_assemble.add_argument('--output-dir', type=Path, required=True)
    expert_contract = subparsers.add_parser(
        'modelbench-expert-review-contract',
        help='show the deterministic expert selection, packet, and response-form commitments',
    )
    expert_contract.add_argument(
        '--ab-randomization-root-file',
        type=Path,
        help='also report the SHA-256 commitment of one owner-only exact 32-byte private A/B root',
    )
    expert_review = subparsers.add_parser(
        'modelbench-expert-review-prepare',
        help='select exactly 16 paired cases and emit blinded expert-review packets',
    )
    expert_review.add_argument('--reference-result-dir', type=Path, required=True)
    expert_review.add_argument('--candidate-result-dir', type=Path, required=True)
    expert_review.add_argument(
        '--systems-file',
        type=Path,
        required=True,
        help='the frozen two-system matrix ordered reference then candidate',
    )
    expert_review.add_argument(
        '--suite-secret-root-file',
        type=Path,
        help='owner-only exact 32-byte development-suite root; required in partner mode',
    )
    expert_review.add_argument(
        '--ab-randomization-root-file',
        type=Path,
        required=True,
        help='distinct owner-only exact 32-byte root committed before results exist',
    )
    expert_review.add_argument(
        '--bindings-file',
        type=Path,
        required=True,
        help='frozen simreplay.modelbench-expert-review.v0.1 commitments JSON',
    )
    expert_review.add_argument('--rubric-file', type=Path, required=True)
    expert_review.add_argument('--output-dir', type=Path, required=True)
    expert_review.add_argument('--image', default=DEFAULT_IMAGE)
    expert_review.add_argument(
        '--allow-transparent-development',
        action='store_true',
        help='explicitly permit public/unisolated development inputs; never a partner or official review',
    )
    subparsers.add_parser(
        'modelbench-release-blueprint',
        help='show the non-minting 1000-episode leaderboard and 250-episode reserve gates',
    )
    official_audit = subparsers.add_parser(
        'modelbench-official-audit',
        help='fail-closed audit of signed sealed-release eligibility artifacts',
    )
    official_audit.add_argument('--leaderboard-manifest', type=Path, required=True)
    official_audit.add_argument('--reserve-manifest', type=Path)
    official_audit.add_argument('--release-evidence', type=Path)
    official_audit.add_argument(
        '--prior-release-history',
        type=Path,
        help='append-only prior-release registry; genesis is an explicit empty registry',
    )
    official_audit.add_argument(
        '--expected-prior-release-history-sha256',
        type=_sha256_digest,
        help='immutable prior-release-history root obtained out of band; required for official eligibility',
    )
    official_audit.add_argument('--attestation', type=Path)
    official_audit.add_argument('--trust-policy', type=Path)
    official_audit.add_argument(
        '--expected-trust-policy-sha256',
        type=_sha256_digest,
        help='immutable trust-policy root obtained out of band, separately from the release artifacts',
    )
    official_audit.add_argument(
        '--expected-eligibility-policy-sha256',
        type=_sha256_digest,
        help='immutable SHA-256 of the authorized eligibility policy obtained out of band',
    )
    official_audit.add_argument(
        '--public-key',
        action='append',
        default=[],
        metavar='ATTESTOR_ID=PATH',
        help='trusted release-attestor public key; may be repeated',
    )
    official_audit.add_argument(
        '--openssl',
        type=Path,
        help='OpenSSL 3 verifier executable whose exact digest is pinned out of band',
    )
    official_audit.add_argument(
        '--expected-openssl-sha256',
        type=_sha256_digest,
        help='immutable SHA-256 of the authorized OpenSSL verifier executable',
    )
    official_audit.add_argument(
        '--evaluated-at',
        type=_modelbench_official_timestamp,
        help='aware ISO-8601 verification timestamp; current UTC time by default',
    )
    anchor_inventory = subparsers.add_parser(
        'modelbench-anchor-inventory',
        help='verify frozen CT.gov candidate bytes and report non-minting anchor-intake states',
    )
    anchor_inventory.add_argument('--inventory', type=Path, required=True)
    anchor_inventory.add_argument('--snapshot-root', type=Path, required=True)
    anchor_inventory.add_argument('--include-entries', action='store_true')
    subparsers.add_parser('cimmsim-open-set-show', help='show the unscored open-set C-ImmSim development query')
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    if arguments.command == 'doctor':
        return _doctor()
    if arguments.command == 'simtrial-smoke':
        return _simtrial_smoke(arguments)
    if arguments.command == 'cimmsim-parse':
        return _cimmsim_parse(arguments)
    if arguments.command == 'clinical-design-smoke':
        return _clinical_design_smoke(arguments)
    if arguments.command in {'clinical-bank-plan', 'clinical-design-plan'}:
        return _clinical_bank_plan(arguments)
    if arguments.command == 'clinical-bank-run':
        return _clinical_bank_run(arguments)
    if arguments.command == 'clinical-reward-redteam':
        return _clinical_reward_redteam(arguments)
    if arguments.command == 'clinical-action-redteam':
        return _clinical_action_redteam(arguments)
    if arguments.command == 'clinical-action-confirmation-preflight':
        return _clinical_action_confirmation_preflight(arguments)
    if arguments.command == 'clinical-action-confirmation-prepare':
        return _clinical_action_confirmation_prepare(arguments)
    if arguments.command == 'clinical-action-confirmation-execute':
        return _clinical_action_confirmation_execute(arguments)
    if arguments.command == 'pilot-dress-rehearsal':
        return _pilot_dress_rehearsal(arguments)
    if arguments.command == 'modelbench-malformed-conformance':
        return _modelbench_malformed_conformance(arguments)
    if arguments.command == 'modelbench-suite-show':
        return _modelbench_suite_show(arguments)
    if arguments.command == 'modelbench-package':
        return _modelbench_package(arguments)
    if arguments.command == 'modelbench-run':
        return _modelbench_run(arguments)
    if arguments.command == 'modelbench-matrix':
        return _modelbench_matrix(arguments)
    if arguments.command == 'modelbench-results-show':
        return _modelbench_results_show(arguments)
    if arguments.command == 'modelbench-score':
        return _modelbench_score(arguments)
    if arguments.command == 'modelbench-compare':
        return _modelbench_compare(arguments)
    if arguments.command == 'modelbench-feasibility-report':
        return _modelbench_feasibility_report(arguments)
    if arguments.command == 'modelbench-nuisance-prepare':
        return _modelbench_nuisance_prepare(arguments)
    if arguments.command == 'modelbench-nuisance-execute':
        return _modelbench_nuisance_execute(arguments)
    if arguments.command == 'modelbench-nuisance-assemble':
        return _modelbench_nuisance_assemble(arguments)
    if arguments.command == 'modelbench-expert-review-contract':
        return _modelbench_expert_review_contract(arguments)
    if arguments.command == 'modelbench-expert-review-prepare':
        return _modelbench_expert_review_prepare(arguments)
    if arguments.command == 'modelbench-release-blueprint':
        return _modelbench_release_blueprint()
    if arguments.command == 'modelbench-official-audit':
        return _modelbench_official_audit(arguments)
    if arguments.command == 'modelbench-anchor-inventory':
        return _modelbench_anchor_inventory(arguments)
    if arguments.command == 'cimmsim-open-set-show':
        return _cimmsim_open_set_show()
    raise AssertionError(f'unhandled command: {arguments.command}')
