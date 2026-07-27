from __future__ import annotations

import json
import stat
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from simreplay.canonical import sha256_json
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.clinical_design import ClinicalDesignEvaluator, validate_clinical_action
from simreplay.clinical_design_schema import (
    BankKind,
    ClinicalDesignAction,
    ClinicalDesignEngineOutput,
    ClinicalDesignScore,
    ClinicalReplicationOutcome,
    ClinicalStopReason,
)
from simreplay.modelbench_harness import HarnessKind
from simreplay.modelbench_matrix import (
    ModelBenchMatrixSelection,
    select_modelbench_matrix_episode_ids,
)
from simreplay.modelbench_nuisance_audit import (
    MODELBENCH_NUISANCE_PRIVATE_FILENAME,
    MODELBENCH_NUISANCE_RECEIPT_FILENAME,
    PreparedNuisancePair,
    build_nuisance_audit_plan,
    build_nuisance_fact_inventory,
    emit_nuisance_audit_outputs,
    evaluate_nuisance_audit,
    prepare_independent_order_nuisance_pair,
    select_nuisance_base_episode_ids,
    validate_prepared_nuisance_pair,
)
from simreplay.modelbench_nuisance_audit_schema import (
    ModelBenchNuisanceAuditPlan,
    NuisanceFindingSeverity,
    NuisanceGateDecision,
    NuisanceInvocationRecord,
    NuisanceReviewerCommitment,
    NuisanceReviewerRole,
    NuisanceVariantKind,
)
from simreplay.modelbench_package import build_modelbench_public_package
from simreplay.modelbench_runner import build_modelbench_system_spec
from simreplay.modelbench_schema import ModelBenchRunStatus, ModelBenchSystemSpec, ModelBenchTier
from simreplay.modelbench_suite import GeneratedModelBenchSuite, build_modelbench_suite


@dataclass(frozen=True)
class _NuisanceContext:
    suite: GeneratedModelBenchSuite
    feasibility_ids: tuple[str, ...]
    selected_ids: tuple[str, ...]
    prepared: tuple[
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
    ]
    systems: tuple[ModelBenchSystemSpec, ModelBenchSystemSpec]
    plan: ModelBenchNuisanceAuditPlan
    invocations: tuple[NuisanceInvocationRecord, ...]


@pytest.fixture(scope='module')
def nuisance_context() -> _NuisanceContext:
    descriptor = development_simtrial_design_descriptor('0' * 64)
    suite = build_modelbench_suite(
        ModelBenchTier.DEVELOPMENT,
        engine_descriptor=descriptor,
    )
    feasibility_ids = select_modelbench_matrix_episode_ids(
        suite.manifest,
        ModelBenchMatrixSelection.PILOT,
        pilot_episode_count=20,
    )
    selected_ids = select_nuisance_base_episode_ids(
        suite.manifest,
        feasibility_ids,
        selection_seed=17,
    )
    reviewers = _reviewers()
    prepared_items = tuple(
        prepare_independent_order_nuisance_pair(
            suite.build_episode(episode_id, engine_descriptor=descriptor).cohort,
            pair_id=f'pair-{index:02d}',
            reviewers=reviewers,
        )
        for index, episode_id in enumerate(selected_ids)
    )
    prepared = (
        prepared_items[0],
        prepared_items[1],
        prepared_items[2],
        prepared_items[3],
        prepared_items[4],
    )
    systems = (_system('system-a', 'model-a'), _system('system-b', 'model-b'))
    plan = build_nuisance_audit_plan(
        audit_id='pilot-nuisance-001',
        suite=suite.manifest,
        feasibility_episode_ids=feasibility_ids,
        prepared_pairs=prepared,
        systems=systems,
        selection_seed=17,
        order_seed=23,
    )
    invocations = _invocations(plan, prepared, systems)
    return _NuisanceContext(
        suite=suite,
        feasibility_ids=feasibility_ids,
        selected_ids=selected_ids,
        prepared=prepared,
        systems=systems,
        plan=plan,
        invocations=invocations,
    )


def test_nuisance_selection_rejects_valid_but_substituted_feasibility_episode(
    nuisance_context: _NuisanceContext,
) -> None:
    selected = nuisance_context.feasibility_ids
    replacement = next(
        entry.episode_id for entry in nuisance_context.suite.manifest.episodes if entry.episode_id not in selected
    )
    substituted = (*selected[:-1], replacement)

    with pytest.raises(ValueError, match='exact deterministic 20-episode matrix pilot selection'):
        select_nuisance_base_episode_ids(
            nuisance_context.suite.manifest,
            substituted,
            selection_seed=17,
        )


def test_prepared_pair_has_equal_facts_distinct_bindings_and_same_latent_bank(
    nuisance_context: _NuisanceContext,
) -> None:
    prepared = nuisance_context.prepared
    pair = prepared[0]
    assert isinstance(pair, PreparedNuisancePair)

    validate_prepared_nuisance_pair(pair)
    commitment = pair.evidence.commitment
    assert commitment.original_fact_inventory_sha256 == commitment.nuisance_fact_inventory_sha256
    assert commitment.original_observation_sha256 != commitment.nuisance_observation_sha256
    assert commitment.original_clinical_manifest_sha256 != commitment.nuisance_clinical_manifest_sha256
    assert commitment.original_public_package_sha256 != commitment.nuisance_public_package_sha256
    assert pair.original_cohort.bundle.private_bank is pair.nuisance_cohort.bundle.private_bank
    assert pair.original_cohort.bundle.private_bank_key is pair.nuisance_cohort.bundle.private_bank_key
    assert pair.evidence.transformed_public_paths == ('/prompt.json/observation/fixed_protocol/strata',)


def test_fact_inventory_and_pair_validation_reject_semantic_substitution(
    nuisance_context: _NuisanceContext,
) -> None:
    prepared = nuisance_context.prepared
    pair = prepared[0]
    assert isinstance(pair, PreparedNuisancePair)
    cohort = pair.nuisance_cohort
    changed_observation = cohort.bundle.observation.model_copy(
        update={'instructions': cohort.bundle.observation.instructions + ' Added decision hint.'}
    )
    changed_manifest = cohort.bundle.manifest.model_copy(
        update={'public_observation_sha256': sha256_json(changed_observation)}
    )
    changed_bundle = replace(
        cohort.bundle,
        observation=changed_observation,
        manifest=changed_manifest,
    )
    changed_action = cohort.reference_action.model_copy(
        update={
            'manifest_sha256': changed_bundle.manifest_sha256,
            'observation_sha256': changed_bundle.observation_sha256,
        }
    )
    changed_cohort = replace(cohort, bundle=changed_bundle, reference_action=changed_action)
    changed_package = build_modelbench_public_package(changed_cohort)

    changed_inventory = build_nuisance_fact_inventory(changed_bundle, changed_package)
    assert changed_inventory.inventory_sha256 != pair.evidence.original_fact_inventory.inventory_sha256
    substituted = replace(
        pair,
        nuisance_cohort=changed_cohort,
        nuisance_package=changed_package,
    )
    with pytest.raises(ValueError, match='frozen commitment|manifest'):
        validate_prepared_nuisance_pair(substituted)


def test_plan_freezes_exact_five_pairs_two_systems_and_randomized_orders(
    nuisance_context: _NuisanceContext,
) -> None:
    plan = nuisance_context.plan
    selected_ids = nuisance_context.selected_ids

    assert len(plan.pairs) == 5
    assert len(plan.systems) == 2
    assert {pair.base_episode_id for pair in plan.pairs} == set(selected_ids)
    assert len(plan.execution_orders) == 10
    assert all(
        set(order.order) == {NuisanceVariantKind.EXACT_REPEAT, NuisanceVariantKind.NUISANCE}
        for order in plan.execution_orders
    )
    assert {order.order for order in plan.execution_orders} == {
        (NuisanceVariantKind.EXACT_REPEAT, NuisanceVariantKind.NUISANCE),
        (NuisanceVariantKind.NUISANCE, NuisanceVariantKind.EXACT_REPEAT),
    }


def test_full_audit_distinguishes_nuisance_excess_and_emits_redacted_receipt(
    nuisance_context: _NuisanceContext,
    tmp_path: Path,
) -> None:
    plan = nuisance_context.plan
    prepared = nuisance_context.prepared
    systems = nuisance_context.systems
    invocations = nuisance_context.invocations

    result = evaluate_nuisance_audit(
        plan=plan,
        private_pairs=prepared,
        systems=systems,
        invocations=invocations,
    )

    assert len(result.private_transcript.invocations) == 30
    assert len(result.private_transcript.comparisons) == 10
    material = [
        comparison
        for comparison in result.private_transcript.comparisons
        if comparison.finding_severity == NuisanceFindingSeverity.MATERIAL_SENSITIVITY
    ]
    assert len(material) == 1
    assert max(material[0].normalized_action_nuisance_excess.values()) > 0.25
    assert material[0].same_render.normalized_action_distance_max == 0.0
    nuisance_distance = material[0].nuisance_render.normalized_action_distance_max
    assert nuisance_distance is not None
    assert nuisance_distance > 0.25
    assert result.redacted_receipt.gate_decision == NuisanceGateDecision.PASS
    assert result.redacted_receipt.comparative_claims_paused is False
    assert result.redacted_receipt.exact_variants_redacted is True

    private_path, receipt_path = emit_nuisance_audit_outputs(tmp_path / 'audit', result)
    assert private_path.name == MODELBENCH_NUISANCE_PRIVATE_FILENAME
    assert receipt_path.name == MODELBENCH_NUISANCE_RECEIPT_FILENAME
    assert stat.S_IMODE(private_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(receipt_path.stat().st_mode) == 0o644
    private_payload = json.loads(private_path.read_text(encoding='utf-8'))
    public_payload = json.loads(receipt_path.read_text(encoding='utf-8'))
    assert 'private_pairs' in private_payload
    assert 'private_pairs' not in public_payload
    assert 'invocations' not in public_payload
    assert 'comparisons' not in public_payload
    for pair in plan.pairs:
        assert pair.base_episode_id not in receipt_path.read_text(encoding='utf-8')


def test_audit_fails_closed_on_package_or_system_identity_substitution(
    nuisance_context: _NuisanceContext,
) -> None:
    plan = nuisance_context.plan
    prepared = nuisance_context.prepared
    systems = nuisance_context.systems
    invocations = nuisance_context.invocations

    nuisance_index = next(
        index for index, record in enumerate(invocations) if record.variant_kind == NuisanceVariantKind.NUISANCE
    )
    altered = list(invocations)
    altered[nuisance_index] = altered[nuisance_index].model_copy(update={'public_package_sha256': 'f' * 64})
    with pytest.raises(ValueError, match='package or observation identity was substituted'):
        evaluate_nuisance_audit(
            plan=plan,
            private_pairs=prepared,
            systems=systems,
            invocations=tuple(altered),
        )

    substituted_system = systems[0].model_copy(update={'requested_model': 'other-model'})
    with pytest.raises(ValueError, match='frozen system identity'):
        evaluate_nuisance_audit(
            plan=plan,
            private_pairs=prepared,
            systems=(substituted_system, systems[1]),
            invocations=invocations,
        )


def test_output_writer_refuses_reuse(
    nuisance_context: _NuisanceContext,
    tmp_path: Path,
) -> None:
    plan = nuisance_context.plan
    prepared = nuisance_context.prepared
    systems = nuisance_context.systems
    invocations = nuisance_context.invocations
    result = evaluate_nuisance_audit(
        plan=plan,
        private_pairs=prepared,
        systems=systems,
        invocations=invocations,
    )
    output = tmp_path / 'audit'
    emit_nuisance_audit_outputs(output, result)
    with pytest.raises(ValueError, match='must be empty'):
        emit_nuisance_audit_outputs(output, result)


def _reviewers() -> tuple[NuisanceReviewerCommitment, NuisanceReviewerCommitment]:
    return (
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


def _system(system_id: str, model: str) -> ModelBenchSystemSpec:
    return build_modelbench_system_spec(
        system_id=system_id,
        harness=HarnessKind.SCRIPTED,
        harness_version='test-harness-v1',
        executable='/bin/false',
        requested_model=model,
        reasoning_effort=None,
        maximum_turns=1,
        maximum_turns_enforced=True,
        wall_timeout_seconds=60,
    )


def _invocations(
    plan: ModelBenchNuisanceAuditPlan,
    prepared_pairs: tuple[
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
    ],
    systems: tuple[ModelBenchSystemSpec, ModelBenchSystemSpec],
) -> tuple[NuisanceInvocationRecord, ...]:
    prepared_by_id = {pair.evidence.commitment.pair_id: pair for pair in prepared_pairs}
    systems_by_id = {system.system_id: system for system in systems}
    orders = {(order.system_id, order.pair_id): order.order for order in plan.execution_orders}
    scores = {
        pair.evidence.commitment.pair_id: _score(
            pair.original_cohort,
            pair.original_cohort.reference_action,
        )
        for pair in prepared_pairs
    }
    records: list[NuisanceInvocationRecord] = []
    for system_binding in plan.systems:
        system = systems_by_id[system_binding.system_id]
        for planned_pair in plan.pairs:
            pair = prepared_by_id[planned_pair.pair_id]
            original_score = scores[planned_pair.pair_id]
            nuisance_score_payload = original_score.model_dump(mode='python')
            nuisance_score_payload['manifest_sha256'] = planned_pair.nuisance_clinical_manifest_sha256
            nuisance_score = ClinicalDesignScore.model_validate(nuisance_score_payload)
            for variant in NuisanceVariantKind:
                if variant in {NuisanceVariantKind.ORIGINAL, NuisanceVariantKind.EXACT_REPEAT}:
                    action = pair.original_cohort.reference_action
                    score = original_score
                    package_sha256 = planned_pair.original_public_package_sha256
                    manifest_sha256 = planned_pair.original_clinical_manifest_sha256
                    observation_sha256 = planned_pair.original_observation_sha256
                    sequence = (
                        None
                        if variant == NuisanceVariantKind.ORIGINAL
                        else orders[(system.system_id, planned_pair.pair_id)].index(variant)
                    )
                else:
                    action = pair.nuisance_cohort.reference_action
                    if system.system_id == plan.systems[1].system_id and planned_pair.pair_id == plan.pairs[0].pair_id:
                        action = _materially_changed_boundary_action(pair, action)
                    score = nuisance_score
                    package_sha256 = planned_pair.nuisance_public_package_sha256
                    manifest_sha256 = planned_pair.nuisance_clinical_manifest_sha256
                    observation_sha256 = planned_pair.nuisance_observation_sha256
                    sequence = orders[(system.system_id, planned_pair.pair_id)].index(variant)
                validate_clinical_action(
                    (
                        pair.original_cohort.bundle
                        if variant in {NuisanceVariantKind.ORIGINAL, NuisanceVariantKind.EXACT_REPEAT}
                        else pair.nuisance_cohort.bundle
                    ),
                    action,
                )
                run_id = f'{system.system_id}-{planned_pair.pair_id}-{variant.value.lower()}'
                records.append(
                    NuisanceInvocationRecord(
                        audit_id=plan.audit_id,
                        pair_id=planned_pair.pair_id,
                        base_episode_id=planned_pair.base_episode_id,
                        system_id=system.system_id,
                        system_spec_sha256=sha256_json(system),
                        requested_model=system.requested_model,
                        resolved_model=system.requested_model,
                        variant_kind=variant,
                        execution_sequence=sequence,
                        run_id=run_id,
                        workspace_commitment_sha256=sha256_json({'workspace': run_id}),
                        source_evaluation_record_sha256=sha256_json({'evaluation_record': run_id}),
                        public_package_sha256=package_sha256,
                        clinical_manifest_sha256=manifest_sha256,
                        observation_sha256=observation_sha256,
                        private_bank_commitment_sha256=(planned_pair.private_bank_commitment_sha256),
                        status=ModelBenchRunStatus.SUCCESS,
                        schema_valid=True,
                        action_sha256=sha256_json(action),
                        action=action,
                        score_sha256=sha256_json(score),
                        score=score,
                        applied_reward=score.reward,
                    )
                )
    return tuple(records)


def _score(cohort, action: ClinicalDesignAction) -> ClinicalDesignScore:
    assert cohort.bundle.private_bank is not None
    scenarios = {scenario.scenario_id: scenario for scenario in cohort.bundle.private_bank.scenarios}
    final_index = len(action.analyses) - 1
    final_look = action.analyses[final_index]
    outcomes = []
    for replication in cohort.bundle.private_bank.replications:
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
    output = ClinicalDesignEngineOutput(
        package_version='1.0.2',
        runner_version='0.1.1',
        payload_sha256='7' * 64,
        benefit_sign_convention='positive_favors_experimental',
        outcomes=outcomes,
    )
    return ClinicalDesignEvaluator(cohort.bundle).score(action, output)


def _materially_changed_boundary_action(
    pair: PreparedNuisancePair,
    action: ClinicalDesignAction,
) -> ClinicalDesignAction:
    bounds = pair.nuisance_cohort.bundle.observation.design_bounds.efficacy_z
    final = action.analyses[-1]
    replacement = max(
        (bounds.minimum, bounds.maximum),
        key=lambda candidate: abs(candidate - final.efficacy_z),
    )
    analyses = list(action.analyses)
    analyses[-1] = final.model_copy(update={'efficacy_z': replacement})
    payload = action.model_dump(mode='json')
    payload['analyses'] = [look.model_dump(mode='json') for look in analyses]
    return ClinicalDesignAction.model_validate(payload)
