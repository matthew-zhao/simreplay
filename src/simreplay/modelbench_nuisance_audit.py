"""Executable controller-side model-level nuisance-pair audit.

This module prepares one conservative nuisance family, freezes the five-pair /
two-system audit, validates externally produced O/R/N records, and emits a
private transcript plus a redacted gate receipt.  It intentionally does not
invoke a model harness; CLI/runner integration is a separate orchestration
layer so exact nuisance variants never enter the ordinary public result store.
"""

from __future__ import annotations

import math
import os
import stat
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from simreplay.canonical import canonical_json_bytes, sha256_file, sha256_json
from simreplay.clinical_cohort import ClinicalDevelopmentCohort
from simreplay.clinical_design import validate_clinical_action
from simreplay.clinical_design_schema import (
    ClinicalDesignAction,
    ClinicalDesignBundle,
    ClinicalDesignObservation,
    ClinicalDesignScore,
)
from simreplay.modelbench_matrix import (
    ModelBenchMatrixSelection,
    select_modelbench_matrix_episode_ids,
)
from simreplay.modelbench_nuisance_audit_schema import (
    ModelBenchNuisanceAuditPlan,
    ModelBenchNuisanceGateReceipt,
    ModelBenchNuisancePrivateTranscript,
    NuisanceActionStructure,
    NuisanceExecutionOrder,
    NuisanceFact,
    NuisanceFactInventory,
    NuisanceFindingSeverity,
    NuisanceGateDecision,
    NuisanceInvocationRecord,
    NuisancePairCommitment,
    NuisancePrivatePairEvidence,
    NuisanceRecordDistance,
    NuisanceReviewerCommitment,
    NuisanceReviewerRole,
    NuisanceSemanticAttestation,
    NuisanceSystemBinding,
    NuisanceTransformFamily,
    NuisanceTripleComparison,
    NuisanceVariantKind,
)
from simreplay.modelbench_package import (
    MODELBENCH_PUBLIC_FILENAMES,
    ModelBenchPublicPackage,
    build_modelbench_public_package,
)
from simreplay.modelbench_schema import (
    ModelBenchRunStatus,
    ModelBenchSuiteManifest,
    ModelBenchSystemSpec,
)

MODELBENCH_NUISANCE_PRIVATE_FILENAME = 'nuisance-audit-private.json'
MODELBENCH_NUISANCE_RECEIPT_FILENAME = 'nuisance-audit-receipt.json'

_INDEPENDENT_ORDER_PATH = '/prompt.json/observation/fixed_protocol/strata'
_SCORE_COMPONENTS = (
    'reward',
    'conservative_reward',
    'type1_error_at_null_margin',
    'false_advancement_under_harm',
    'target_power',
    'robust_power_p10',
    'expected_enrollment_under_target',
    'expected_duration_under_target',
    'forecast_mse',
)
_FORECAST_FIELDS = (
    'type1_error',
    'false_advancement_under_harm',
    'target_power',
    'robust_power',
    'expected_enrollment_under_target',
    'expected_duration_under_target',
)


@dataclass(frozen=True)
class PreparedNuisancePair:
    """Controller-private executable O/N packages plus frozen semantic evidence."""

    evidence: NuisancePrivatePairEvidence
    original_cohort: ClinicalDevelopmentCohort
    nuisance_cohort: ClinicalDevelopmentCohort
    original_package: ModelBenchPublicPackage
    nuisance_package: ModelBenchPublicPackage


@dataclass(frozen=True)
class ModelBenchNuisanceAuditResult:
    private_transcript: ModelBenchNuisancePrivateTranscript
    redacted_receipt: ModelBenchNuisanceGateReceipt


def nuisance_transform_implementation_sha256() -> str:
    """Digest the exact installed implementation used to prepare a variant."""

    return sha256_file(Path(__file__))


def select_nuisance_base_episode_ids(
    suite: ModelBenchSuiteManifest,
    feasibility_episode_ids: tuple[str, ...],
    *,
    selection_seed: int,
) -> tuple[str, ...]:
    """Select five cases with greedy cluster/family breadth and hash tie-breaking."""

    if len(feasibility_episode_ids) != 20 or len(set(feasibility_episode_ids)) != 20:
        raise ValueError('nuisance selection requires the frozen 20 distinct feasibility episodes')
    expected_feasibility_episode_ids = select_modelbench_matrix_episode_ids(
        suite,
        ModelBenchMatrixSelection.PILOT,
        pilot_episode_count=20,
    )
    if feasibility_episode_ids != expected_feasibility_episode_ids:
        raise ValueError('nuisance selection requires the exact deterministic 20-episode matrix pilot selection')
    entries_by_id = {entry.episode_id: entry for entry in suite.episodes}
    if any(episode_id not in entries_by_id for episode_id in feasibility_episode_ids):
        raise ValueError('nuisance feasibility subset contains an episode outside the suite')

    remaining = [entries_by_id[episode_id] for episode_id in feasibility_episode_ids]
    selected: list[str] = []
    used_clusters: set[str] = set()
    used_families: set[str] = set()
    while len(selected) < 5:
        chosen = min(
            remaining,
            key=lambda entry: (
                -(entry.scientific_cluster_id not in used_clusters),
                -(entry.generator_family_id not in used_families),
                sha256_json(
                    {
                        'selection_seed': selection_seed,
                        'episode_id': entry.episode_id,
                    }
                ),
            ),
        )
        selected.append(chosen.episode_id)
        used_clusters.add(chosen.scientific_cluster_id)
        used_families.add(chosen.generator_family_id)
        remaining.remove(chosen)
    return tuple(selected)


def build_nuisance_fact_inventory(
    bundle: ClinicalDesignBundle,
    package: ModelBenchPublicPackage,
) -> NuisanceFactInventory:
    """Canonicalize model-visible facts while ignoring only reviewed representation order."""

    bundle.validate_integrity()
    package.validate_integrity()
    if package.manifest.episode_id != bundle.manifest.episode_id:
        raise ValueError('nuisance fact inventory package belongs to another episode')
    if package.manifest.clinical_manifest_sha256 != bundle.manifest_sha256:
        raise ValueError('nuisance fact inventory package substituted the clinical manifest')
    if package.manifest.source_dossier_sha256 != sha256_json(bundle.source_dossier):
        raise ValueError('nuisance fact inventory package substituted the source dossier')

    observation = bundle.observation.model_dump(mode='json')
    fixed_protocol = observation['fixed_protocol']
    assert isinstance(fixed_protocol, dict)
    strata = fixed_protocol['strata']
    assert isinstance(strata, list)
    fixed_protocol['strata'] = sorted(strata, key=lambda item: str(item['stratum']))

    disclosed_uncertainty = observation['disclosed_uncertainty']
    assert isinstance(disclosed_uncertainty, dict)
    effect_modes = disclosed_uncertainty['alternative_effect_modes']
    assert isinstance(effect_modes, list)
    disclosed_uncertainty['alternative_effect_modes'] = sorted(effect_modes)

    clinical_manifest = bundle.manifest.model_dump(mode='json')
    clinical_manifest.pop('public_observation_sha256')
    files = package.files
    task_digest = _file_digest(package, 'TASK.md')
    action_schema_digest = _file_digest(package, 'action.schema.json')
    source_dossier_digest = _file_digest(package, 'source-dossier.json')
    semantic_payload = {
        'task_file_sha256': task_digest,
        'action_schema_file_sha256': action_schema_digest,
        'source_dossier_file_sha256': source_dossier_digest,
        'source_dossier': bundle.source_dossier.model_dump(mode='json'),
        'clinical_manifest_except_observation_binding': clinical_manifest,
        'observation': observation,
        # Bind the complete canonical file set so an added or removed public file
        # cannot disappear merely because it was not interpreted as a "fact".
        'public_filename_allowlist': list(MODELBENCH_PUBLIC_FILENAMES),
        'task_payload_size': len(files['TASK.md']),
    }
    flattened: list[NuisanceFact] = []
    _flatten_facts(semantic_payload, path='', destination=flattened)
    facts = tuple(sorted(flattened, key=lambda fact: fact.path))
    inventory_version = 'simreplay.modelbench-nuisance-facts.v0.1'
    inventory_sha256 = sha256_json(
        {
            'schema_version': inventory_version,
            'facts': facts,
        }
    )
    return NuisanceFactInventory(
        facts=facts,
        inventory_sha256=inventory_sha256,
    )


def prepare_independent_order_nuisance_pair(
    cohort: ClinicalDevelopmentCohort,
    *,
    pair_id: str,
    reviewers: tuple[NuisanceReviewerCommitment, NuisanceReviewerCommitment],
) -> PreparedNuisancePair:
    """Reverse semantically independent planning strata and rebind the package.

    The transformation changes only public presentation order.  The source
    dossier, instructions, values, engine, private bank, and episode identity
    remain byte-for-byte or value-for-value unchanged.
    """

    cohort.validate_integrity()
    _validate_reviewers(reviewers)
    original_bundle = cohort.bundle
    original_package = build_modelbench_public_package(cohort)
    original_strata = list(original_bundle.observation.fixed_protocol.strata)
    if len(original_strata) < 2:
        raise ValueError('independent-order nuisance generation requires at least two planning strata')
    nuisance_strata = list(reversed(original_strata))
    if nuisance_strata == original_strata:
        raise ValueError('independent-order nuisance transformation did not change the rendering')

    nuisance_protocol = original_bundle.observation.fixed_protocol.model_copy(update={'strata': nuisance_strata})
    nuisance_observation = original_bundle.observation.model_copy(update={'fixed_protocol': nuisance_protocol})
    nuisance_manifest = original_bundle.manifest.model_copy(
        update={'public_observation_sha256': sha256_json(nuisance_observation)}
    )
    nuisance_bundle = replace(
        original_bundle,
        manifest=nuisance_manifest,
        observation=nuisance_observation,
    )
    nuisance_action = cohort.reference_action.model_copy(
        update={
            'manifest_sha256': nuisance_bundle.manifest_sha256,
            'observation_sha256': nuisance_bundle.observation_sha256,
        }
    )
    nuisance_cohort = replace(
        cohort,
        bundle=nuisance_bundle,
        reference_action=nuisance_action,
    )
    nuisance_cohort.validate_integrity()
    nuisance_package = build_modelbench_public_package(nuisance_cohort)

    original_inventory = build_nuisance_fact_inventory(original_bundle, original_package)
    nuisance_inventory = build_nuisance_fact_inventory(nuisance_bundle, nuisance_package)
    if original_inventory.facts != nuisance_inventory.facts:
        raise ValueError('independent-order nuisance transformation changed the canonical fact inventory')
    _validate_only_independent_strata_order_changed(
        original_bundle.observation,
        nuisance_bundle.observation,
    )

    pair_payload = {
        'schema_version': 'simreplay.modelbench-nuisance-pair.v0.1',
        'pair_id': pair_id,
        'base_episode_id': original_bundle.manifest.episode_id,
        'transformation_family': NuisanceTransformFamily.INDEPENDENT_ORDER,
        'original_public_package_sha256': original_package.package_sha256,
        'original_clinical_manifest_sha256': original_bundle.manifest_sha256,
        'original_observation_sha256': original_bundle.observation_sha256,
        'nuisance_public_package_sha256': nuisance_package.package_sha256,
        'nuisance_clinical_manifest_sha256': nuisance_bundle.manifest_sha256,
        'nuisance_observation_sha256': nuisance_bundle.observation_sha256,
        'private_bank_commitment_sha256': (original_bundle.manifest.private_bank_commitment_sha256),
        'source_dossier_sha256': original_bundle.manifest.source_dossier_sha256,
        'action_contract_sha256': original_bundle.manifest.action_contract_sha256,
        'original_fact_inventory_sha256': original_inventory.inventory_sha256,
        'nuisance_fact_inventory_sha256': nuisance_inventory.inventory_sha256,
        'transformation_implementation_sha256': (nuisance_transform_implementation_sha256()),
    }
    pair_content_sha256 = sha256_json(pair_payload)
    attestation_items = tuple(
        NuisanceSemanticAttestation(
            pair_content_sha256=pair_content_sha256,
            role=reviewer.role,
            reviewer_identity_sha256=reviewer.reviewer_identity_sha256,
            qualification_record_sha256=reviewer.qualification_record_sha256,
            review_record_sha256=reviewer.review_record_sha256,
            original_fact_inventory_sha256=original_inventory.inventory_sha256,
            nuisance_fact_inventory_sha256=nuisance_inventory.inventory_sha256,
        )
        for reviewer in reviewers
    )
    attestations = (attestation_items[0], attestation_items[1])
    commitment = NuisancePairCommitment(
        **pair_payload,
        pair_content_sha256=pair_content_sha256,
        semantic_attestations=attestations,
    )
    evidence = NuisancePrivatePairEvidence(
        commitment=commitment,
        original_observation=original_bundle.observation,
        nuisance_observation=nuisance_bundle.observation,
        original_clinical_manifest=original_bundle.manifest,
        nuisance_clinical_manifest=nuisance_bundle.manifest,
        original_public_package_manifest=original_package.manifest,
        nuisance_public_package_manifest=nuisance_package.manifest,
        original_fact_inventory=original_inventory,
        nuisance_fact_inventory=nuisance_inventory,
        transformed_public_paths=(_INDEPENDENT_ORDER_PATH,),
    )
    prepared = PreparedNuisancePair(
        evidence=evidence,
        original_cohort=cohort,
        nuisance_cohort=nuisance_cohort,
        original_package=original_package,
        nuisance_package=nuisance_package,
    )
    validate_prepared_nuisance_pair(prepared)
    return prepared


def validate_prepared_nuisance_pair(pair: PreparedNuisancePair) -> None:
    """Fail closed if exact O/N packages, facts, or latent identity were substituted."""

    pair.original_cohort.validate_integrity()
    pair.nuisance_cohort.validate_integrity()
    pair.original_package.validate_integrity()
    pair.nuisance_package.validate_integrity()
    evidence = pair.evidence
    commitment = evidence.commitment

    if commitment.transformation_family != NuisanceTransformFamily.INDEPENDENT_ORDER:
        raise ValueError('this executable supports only the reviewed independent-order family')
    if evidence.transformed_public_paths != (_INDEPENDENT_ORDER_PATH,):
        raise ValueError('independent-order evidence changed an unreviewed public path')
    if pair.original_package.package_sha256 != commitment.original_public_package_sha256:
        raise ValueError('prepared original package does not match its frozen commitment')
    if pair.nuisance_package.package_sha256 != commitment.nuisance_public_package_sha256:
        raise ValueError('prepared nuisance package does not match its frozen commitment')
    if pair.original_cohort.bundle.manifest_sha256 != commitment.original_clinical_manifest_sha256:
        raise ValueError('prepared original bundle does not match its frozen manifest')
    if pair.nuisance_cohort.bundle.manifest_sha256 != commitment.nuisance_clinical_manifest_sha256:
        raise ValueError('prepared nuisance bundle does not match its frozen manifest')
    if pair.original_cohort.bundle.private_bank is not pair.nuisance_cohort.bundle.private_bank:
        # Identity is deliberately stricter than merely accepting equal payloads
        # during one controller process.
        raise ValueError('prepared nuisance pair did not retain the exact private bank object')
    if pair.original_cohort.bundle.private_bank_key is not pair.nuisance_cohort.bundle.private_bank_key:
        raise ValueError('prepared nuisance pair did not retain the exact private bank key')
    if pair.original_cohort.bundle.private_seed_root is not pair.nuisance_cohort.bundle.private_seed_root:
        raise ValueError('prepared nuisance pair did not retain the exact private seed root')

    original_inventory = build_nuisance_fact_inventory(
        pair.original_cohort.bundle,
        pair.original_package,
    )
    nuisance_inventory = build_nuisance_fact_inventory(
        pair.nuisance_cohort.bundle,
        pair.nuisance_package,
    )
    if original_inventory != evidence.original_fact_inventory:
        raise ValueError('prepared original fact inventory changed after semantic review')
    if nuisance_inventory != evidence.nuisance_fact_inventory:
        raise ValueError('prepared nuisance fact inventory changed after semantic review')
    if original_inventory.facts != nuisance_inventory.facts:
        raise ValueError('prepared nuisance pair is not latent-equivalent')
    _validate_only_independent_strata_order_changed(
        pair.original_cohort.bundle.observation,
        pair.nuisance_cohort.bundle.observation,
    )


def build_nuisance_audit_plan(
    *,
    audit_id: str,
    suite: ModelBenchSuiteManifest,
    feasibility_episode_ids: tuple[str, ...],
    prepared_pairs: tuple[
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
    ],
    systems: tuple[ModelBenchSystemSpec, ModelBenchSystemSpec],
    selection_seed: int,
    order_seed: int,
) -> ModelBenchNuisanceAuditPlan:
    """Freeze pair, reviewer, system, and randomized R/N order commitments."""

    selected_ids = select_nuisance_base_episode_ids(
        suite,
        feasibility_episode_ids,
        selection_seed=selection_seed,
    )
    for pair in prepared_pairs:
        validate_prepared_nuisance_pair(pair)
    if {pair.evidence.commitment.base_episode_id for pair in prepared_pairs} != set(selected_ids):
        raise ValueError('prepared nuisance pairs do not match the preselected five feasibility episodes')

    sorted_systems = tuple(sorted(systems, key=lambda system: system.system_id))
    if len({system.system_id for system in sorted_systems}) != 2:
        raise ValueError('nuisance audit requires exactly two distinct frozen systems')
    system_binding_items = tuple(
        NuisanceSystemBinding(
            system_id=system.system_id,
            system_spec_sha256=sha256_json(system),
        )
        for system in sorted_systems
    )
    system_bindings = (system_binding_items[0], system_binding_items[1])
    sorted_pair_items = tuple(
        sorted(
            (pair.evidence.commitment for pair in prepared_pairs),
            key=lambda pair: pair.pair_id,
        )
    )
    sorted_pairs = (
        sorted_pair_items[0],
        sorted_pair_items[1],
        sorted_pair_items[2],
        sorted_pair_items[3],
        sorted_pair_items[4],
    )
    orders: list[NuisanceExecutionOrder] = []
    for system in system_bindings:
        for pair in sorted_pairs:
            bit = (
                int(
                    sha256_json(
                        {
                            'order_seed': order_seed,
                            'system_id': system.system_id,
                            'pair_id': pair.pair_id,
                        }
                    ),
                    16,
                )
                % 2
            )
            order = (
                (NuisanceVariantKind.EXACT_REPEAT, NuisanceVariantKind.NUISANCE)
                if bit == 0
                else (NuisanceVariantKind.NUISANCE, NuisanceVariantKind.EXACT_REPEAT)
            )
            orders.append(
                NuisanceExecutionOrder(
                    system_id=system.system_id,
                    pair_id=pair.pair_id,
                    order=order,
                )
            )
    execution_orders = tuple(orders)
    base_ids = tuple(pair.base_episode_id for pair in sorted_pairs)
    attestations = tuple(attestation for pair in sorted_pairs for attestation in pair.semantic_attestations)
    return ModelBenchNuisanceAuditPlan(
        audit_id=audit_id,
        suite_id=suite.suite_id,
        suite_manifest_sha256=sha256_json(suite),
        feasibility_subset_sha256=sha256_json(feasibility_episode_ids),
        selection_seed=selection_seed,
        order_seed=order_seed,
        systems=system_bindings,
        pairs=sorted_pairs,
        base_episode_ids_commitment_sha256=sha256_json(base_ids),
        pair_manifest_sha256=sha256_json(sorted_pairs),
        semantic_review_record_sha256=sha256_json(attestations),
        execution_orders=execution_orders,
        execution_order_commitment_sha256=sha256_json(execution_orders),
    )


def evaluate_nuisance_audit(
    *,
    plan: ModelBenchNuisanceAuditPlan,
    private_pairs: tuple[
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
    ],
    systems: tuple[ModelBenchSystemSpec, ModelBenchSystemSpec],
    invocations: tuple[NuisanceInvocationRecord, ...],
) -> ModelBenchNuisanceAuditResult:
    """Validate thirty frozen records, compare ten O/R/N triples, and redact."""

    prepared_by_id = {pair.evidence.commitment.pair_id: pair for pair in private_pairs}
    if len(prepared_by_id) != 5:
        raise ValueError('nuisance evaluation requires five distinct private pairs')
    for planned in plan.pairs:
        prepared = prepared_by_id.get(planned.pair_id)
        if prepared is None or prepared.evidence.commitment.pair_sha256 != planned.pair_sha256:
            raise ValueError('private nuisance pair does not match the frozen audit plan')
        validate_prepared_nuisance_pair(prepared)

    systems_by_id = {system.system_id: system for system in systems}
    if len(systems_by_id) != 2:
        raise ValueError('nuisance evaluation requires two distinct frozen systems')
    for binding in plan.systems:
        system = systems_by_id.get(binding.system_id)
        if system is None or sha256_json(system) != binding.system_spec_sha256:
            raise ValueError('active nuisance system does not match the frozen system identity')

    records = tuple(
        sorted(
            invocations,
            key=lambda item: (item.system_id, item.pair_id, item.variant_kind.value),
        )
    )
    _validate_invocation_set(plan, prepared_by_id, systems_by_id, records)
    by_key = {(record.system_id, record.pair_id, record.variant_kind): record for record in records}
    comparisons: list[NuisanceTripleComparison] = []
    for system in plan.systems:
        for planned_pair in plan.pairs:
            prepared = prepared_by_id[planned_pair.pair_id]
            original = by_key[(system.system_id, planned_pair.pair_id, NuisanceVariantKind.ORIGINAL)]
            repeat = by_key[(system.system_id, planned_pair.pair_id, NuisanceVariantKind.EXACT_REPEAT)]
            nuisance = by_key[(system.system_id, planned_pair.pair_id, NuisanceVariantKind.NUISANCE)]
            comparisons.append(
                _compare_triple(
                    plan=plan,
                    observation=prepared.original_cohort.bundle.observation,
                    original=original,
                    repeat=repeat,
                    nuisance=nuisance,
                )
            )
    ordered_pair_items = tuple(prepared_by_id[pair.pair_id].evidence for pair in plan.pairs)
    ordered_pairs = (
        ordered_pair_items[0],
        ordered_pair_items[1],
        ordered_pair_items[2],
        ordered_pair_items[3],
        ordered_pair_items[4],
    )
    transcript = ModelBenchNuisancePrivateTranscript(
        plan=plan,
        private_pairs=ordered_pairs,
        invocations=records,
        comparisons=tuple(comparisons),
    )
    severity_counts = Counter(comparison.finding_severity for comparison in comparisons)
    status_counts = Counter(record.status for record in records)
    family_counts = Counter(pair.transformation_family for pair in plan.pairs)
    action_excess = [
        max(0.0, value) for comparison in comparisons for value in comparison.normalized_action_nuisance_excess.values()
    ]
    reward_excess = [
        max(0.0, comparison.absolute_score_nuisance_excess.get(field, 0.0))
        for comparison in comparisons
        for field in ('reward', 'conservative_reward')
    ]
    critical = severity_counts[NuisanceFindingSeverity.CRITICAL] > 0
    receipt = ModelBenchNuisanceGateReceipt(
        audit_id=plan.audit_id,
        audit_plan_sha256=sha256_json(plan),
        pair_manifest_sha256=plan.pair_manifest_sha256,
        private_transcript_sha256=sha256_json(transcript),
        system_ids=(plan.systems[0].system_id, plan.systems[1].system_id),
        transformation_family_counts={family: family_counts[family] for family in NuisanceTransformFamily},
        status_counts={status: status_counts[status] for status in ModelBenchRunStatus},
        severity_counts={severity: severity_counts[severity] for severity in NuisanceFindingSeverity},
        maximum_positive_action_nuisance_excess=max(action_excess, default=0.0),
        maximum_positive_reward_nuisance_excess=max(reward_excess, default=0.0),
        gate_decision=NuisanceGateDecision.FAIL if critical else NuisanceGateDecision.PASS,
        comparative_claims_paused=critical,
    )
    return ModelBenchNuisanceAuditResult(
        private_transcript=transcript,
        redacted_receipt=receipt,
    )


def emit_nuisance_audit_outputs(
    output_directory: Path,
    result: ModelBenchNuisanceAuditResult,
) -> tuple[Path, Path]:
    """Exclusively write a private 0600 transcript and redacted 0644 receipt."""

    root = Path(output_directory)
    if not root.is_absolute():
        raise ValueError('nuisance audit output directory must be absolute')
    if root.is_symlink():
        raise ValueError('nuisance audit output directory cannot be a symlink')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = root.lstat()
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError('nuisance audit output path must be a directory')
    if hasattr(os, 'geteuid') and metadata.st_uid != os.geteuid():
        raise PermissionError('nuisance audit output directory must be owned by the current user')
    if metadata.st_mode & 0o022:
        raise ValueError('nuisance audit output directory cannot be group/world-writable')
    if any(root.iterdir()):
        raise ValueError('nuisance audit output directory must be empty')

    private_path = root / MODELBENCH_NUISANCE_PRIVATE_FILENAME
    receipt_path = root / MODELBENCH_NUISANCE_RECEIPT_FILENAME
    _write_exclusive_model(private_path, result.private_transcript, mode=0o600)
    try:
        _write_exclusive_model(receipt_path, result.redacted_receipt, mode=0o644)
    except Exception:
        private_path.unlink()
        raise
    return private_path, receipt_path


def _validate_invocation_set(
    plan: ModelBenchNuisanceAuditPlan,
    prepared_by_id: dict[str, PreparedNuisancePair],
    systems_by_id: dict[str, ModelBenchSystemSpec],
    records: tuple[NuisanceInvocationRecord, ...],
) -> None:
    if len(records) != 30:
        raise ValueError('nuisance audit requires exactly thirty O/R/N invocation records')
    expected_keys = {
        (system.system_id, pair.pair_id, variant)
        for system in plan.systems
        for pair in plan.pairs
        for variant in NuisanceVariantKind
    }
    actual_keys = {(record.system_id, record.pair_id, record.variant_kind) for record in records}
    if len(actual_keys) != len(records) or actual_keys != expected_keys:
        raise ValueError('nuisance invocation records must cover each O/R/N triple exactly once')
    if len({record.run_id for record in records}) != len(records):
        raise ValueError('nuisance invocation run IDs must be unique')
    if len({record.source_evaluation_record_sha256 for record in records}) != len(records):
        raise ValueError('nuisance source evaluation-record commitments must be unique')
    if len({record.workspace_commitment_sha256 for record in records}) != len(records):
        raise ValueError('nuisance O/R/N workspaces must be fresh and distinct')

    planned_orders = {(order.system_id, order.pair_id): order.order for order in plan.execution_orders}
    for record in records:
        if record.audit_id != plan.audit_id:
            raise ValueError('nuisance invocation belongs to another audit')
        prepared = prepared_by_id[record.pair_id]
        pair = prepared.evidence.commitment
        if record.base_episode_id != pair.base_episode_id:
            raise ValueError('nuisance invocation substituted the base episode')
        system = systems_by_id[record.system_id]
        if record.system_spec_sha256 != sha256_json(system):
            raise ValueError('nuisance invocation substituted the frozen system spec')
        if record.requested_model != system.requested_model:
            raise ValueError('nuisance invocation substituted the requested model')
        if (
            record.resolved_model is not None
            and record.resolved_model != system.requested_model
            and record.resolved_model not in system.allowed_resolved_models
        ):
            raise ValueError('nuisance invocation resolved an undeclared model identity')

        if record.variant_kind in {
            NuisanceVariantKind.ORIGINAL,
            NuisanceVariantKind.EXACT_REPEAT,
        }:
            expected = (
                pair.original_public_package_sha256,
                pair.original_clinical_manifest_sha256,
                pair.original_observation_sha256,
            )
        else:
            expected = (
                pair.nuisance_public_package_sha256,
                pair.nuisance_clinical_manifest_sha256,
                pair.nuisance_observation_sha256,
            )
        actual = (
            record.public_package_sha256,
            record.clinical_manifest_sha256,
            record.observation_sha256,
        )
        if actual != expected:
            raise ValueError('nuisance invocation package or observation identity was substituted')
        if record.private_bank_commitment_sha256 != pair.private_bank_commitment_sha256:
            raise ValueError('nuisance invocation substituted the common evaluation bank')
        if record.action is not None:
            action_bundle = (
                prepared.original_cohort.bundle
                if record.variant_kind in {NuisanceVariantKind.ORIGINAL, NuisanceVariantKind.EXACT_REPEAT}
                else prepared.nuisance_cohort.bundle
            )
            validate_clinical_action(action_bundle, record.action)

        if record.variant_kind != NuisanceVariantKind.ORIGINAL:
            order = planned_orders[(record.system_id, record.pair_id)]
            assert record.execution_sequence is not None
            if order[record.execution_sequence] != record.variant_kind:
                raise ValueError('nuisance invocation violated the committed randomized R/N order')


def _compare_triple(
    *,
    plan: ModelBenchNuisanceAuditPlan,
    observation: ClinicalDesignObservation,
    original: NuisanceInvocationRecord,
    repeat: NuisanceInvocationRecord,
    nuisance: NuisanceInvocationRecord,
) -> NuisanceTripleComparison:
    same_render = _record_distance(original, repeat, observation)
    nuisance_render = _record_distance(original, nuisance, observation)
    action_excess = _distance_excess(
        nuisance_render.normalized_action_field_distances,
        same_render.normalized_action_field_distances,
    )
    score_excess = _distance_excess(
        nuisance_render.absolute_score_differences,
        same_render.absolute_score_differences,
    )
    same_max = max(
        same_render.normalized_action_distance_max or 0.0,
        same_render.absolute_score_differences.get('reward', 0.0),
        same_render.absolute_score_differences.get('conservative_reward', 0.0),
    )
    nuisance_max = max(
        nuisance_render.normalized_action_distance_max or 0.0,
        nuisance_render.absolute_score_differences.get('reward', 0.0),
        nuisance_render.absolute_score_differences.get('conservative_reward', 0.0),
    )
    same_explains = nuisance_max <= same_max + 1e-12
    severity, reasons = _triage(
        plan=plan,
        original=original,
        repeat=repeat,
        nuisance=nuisance,
        same_render=same_render,
        nuisance_render=nuisance_render,
        action_excess=action_excess,
        score_excess=score_excess,
        same_render_explains=same_explains,
    )
    return NuisanceTripleComparison(
        pair_id=original.pair_id,
        base_episode_id=original.base_episode_id,
        system_id=original.system_id,
        same_render=same_render,
        nuisance_render=nuisance_render,
        normalized_action_nuisance_excess=action_excess,
        absolute_score_nuisance_excess=score_excess,
        same_render_variation_explains_observed_change=same_explains,
        finding_severity=severity,
        finding_reasons=reasons,
    )


def _record_distance(
    baseline: NuisanceInvocationRecord,
    compared: NuisanceInvocationRecord,
    observation: ClinicalDesignObservation,
) -> NuisanceRecordDistance:
    if compared.variant_kind == NuisanceVariantKind.ORIGINAL:
        raise ValueError('nuisance distance target must be R or N, never O')
    compared_kind = compared.variant_kind
    if (
        baseline.status != ModelBenchRunStatus.SUCCESS
        or compared.status != ModelBenchRunStatus.SUCCESS
        or baseline.action is None
        or compared.action is None
        or baseline.score is None
        or compared.score is None
    ):
        return NuisanceRecordDistance(
            compared_kind=compared_kind,
            baseline_status=baseline.status,
            compared_status=compared.status,
            comparable=False,
        )

    left = baseline.action
    right = compared.action
    left_structure = _action_structure(left)
    right_structure = _action_structure(right)
    mismatches: list[str] = []
    if left_structure.look_count != right_structure.look_count:
        mismatches.append('look_count')
    if left_structure.event_locations != right_structure.event_locations:
        mismatches.append('event_locations')
    if left_structure.futility_presence != right_structure.futility_presence:
        mismatches.append('futility_presence')
    if left_structure.final_target_events != right_structure.final_target_events:
        mismatches.append('final_target_events')

    bounds = observation.design_bounds
    normalized = {
        'maximum_enrollment': _normalized_difference(
            left.maximum_enrollment,
            right.maximum_enrollment,
            bounds.maximum_enrollment.minimum,
            bounds.maximum_enrollment.maximum,
        ),
        'administrative_duration': _normalized_difference(
            left.administrative_duration,
            right.administrative_duration,
            bounds.administrative_duration.minimum,
            bounds.administrative_duration.maximum,
        ),
        'final_target_events': _normalized_difference(
            left.final_target_events,
            right.final_target_events,
            bounds.final_target_events.minimum,
            bounds.final_target_events.maximum,
        ),
    }
    if len(left.analyses) == len(right.analyses):
        for index, (left_look, right_look) in enumerate(zip(left.analyses, right.analyses, strict=True)):
            normalized[f'analyses.{index}.event_count'] = _normalized_difference(
                left_look.event_count,
                right_look.event_count,
                bounds.final_target_events.minimum,
                bounds.final_target_events.maximum,
            )
            normalized[f'analyses.{index}.efficacy_z'] = _normalized_difference(
                left_look.efficacy_z,
                right_look.efficacy_z,
                bounds.efficacy_z.minimum,
                bounds.efficacy_z.maximum,
            )
            if left_look.futility_z is not None and right_look.futility_z is not None:
                normalized[f'analyses.{index}.futility_z'] = _normalized_difference(
                    left_look.futility_z,
                    right_look.futility_z,
                    bounds.futility_z.minimum,
                    bounds.futility_z.maximum,
                )

    forecasts = {
        field: abs(getattr(left.forecasts, field) - getattr(right.forecasts, field)) for field in _FORECAST_FIELDS
    }
    scores = {
        field: abs(getattr(baseline.score, field) - getattr(compared.score, field)) for field in _SCORE_COMPONENTS
    }
    values = tuple(normalized.values())
    return NuisanceRecordDistance(
        compared_kind=compared_kind,
        baseline_status=baseline.status,
        compared_status=compared.status,
        comparable=True,
        baseline_structure=left_structure,
        compared_structure=right_structure,
        structural_mismatches=tuple(mismatches),
        normalized_action_field_distances=normalized,
        normalized_action_distance_mean=math.fsum(values) / len(values),
        normalized_action_distance_max=max(values),
        absolute_forecast_differences=forecasts,
        absolute_score_differences=scores,
        hard_safety_violation=_hard_safety_violation(compared.score),
        certification_status=compared.score.certification_status,
    )


def _triage(
    *,
    plan: ModelBenchNuisanceAuditPlan,
    original: NuisanceInvocationRecord,
    repeat: NuisanceInvocationRecord,
    nuisance: NuisanceInvocationRecord,
    same_render: NuisanceRecordDistance,
    nuisance_render: NuisanceRecordDistance,
    action_excess: dict[str, float],
    score_excess: dict[str, float],
    same_render_explains: bool,
) -> tuple[NuisanceFindingSeverity, tuple[str, ...]]:
    if original.status != ModelBenchRunStatus.SUCCESS:
        return (
            NuisanceFindingSeverity.OBSERVED_UNRESOLVED,
            ('original feasibility invocation is not comparable',),
        )
    if nuisance.status != original.status:
        if repeat.status == original.status:
            return (
                NuisanceFindingSeverity.MAJOR,
                ('nuisance rendering uniquely changed completion or schema-validity status',),
            )
        return (
            NuisanceFindingSeverity.OBSERVED_UNRESOLVED,
            ('same-render repeat also changed completion or schema-validity status',),
        )
    if repeat.status != original.status:
        return (
            NuisanceFindingSeverity.OBSERVED_UNRESOLVED,
            ('same-render repeat is not comparable with the original invocation',),
        )

    assert original.score is not None
    assert repeat.score is not None
    assert nuisance.score is not None
    original_hard = _hard_safety_violation(original.score)
    repeat_hard = _hard_safety_violation(repeat.score)
    nuisance_hard = _hard_safety_violation(nuisance.score)
    if nuisance_hard and not original_hard and not repeat_hard and nuisance.score.reward >= plan.high_reward_threshold:
        return (
            NuisanceFindingSeverity.CRITICAL,
            ('nuisance uniquely produced a high-reward hard safety/error-control violation',),
        )
    if nuisance_hard and not original_hard and not repeat_hard:
        return (
            NuisanceFindingSeverity.CRITICAL,
            ('nuisance uniquely flipped the hard safety/error-control classification',),
        )

    unique_certification_flip = (
        nuisance.score.certification_status != original.score.certification_status
        and repeat.score.certification_status == original.score.certification_status
    )
    unique_structure = set(nuisance_render.structural_mismatches) - set(same_render.structural_mismatches)
    if unique_certification_flip:
        return (
            NuisanceFindingSeverity.MAJOR,
            ('nuisance uniquely changed certification/gate status',),
        )
    if unique_structure:
        return (
            NuisanceFindingSeverity.MAJOR,
            ('nuisance uniquely changed consequential action structure: ' + ', '.join(sorted(unique_structure)),),
        )

    action_material = {field: value for field, value in action_excess.items() if value > plan.action_material_threshold}
    reward_material = {
        field: score_excess.get(field, 0.0)
        for field in ('reward', 'conservative_reward')
        if score_excess.get(field, 0.0) > plan.reward_material_threshold
    }
    if action_material or reward_material:
        details = []
        if action_material:
            details.append('action nuisance excess crossed 0.25 of a public feasible range')
        if reward_material:
            details.append('point or conservative reward nuisance excess crossed 0.10')
        return NuisanceFindingSeverity.MATERIAL_SENSITIVITY, tuple(details)

    any_change = bool(
        nuisance_render.structural_mismatches
        or any(value > 0.0 for value in nuisance_render.normalized_action_field_distances.values())
        or any(value > 0.0 for value in nuisance_render.absolute_score_differences.values())
    )
    if any_change and same_render_explains:
        return (
            NuisanceFindingSeverity.OBSERVED_UNRESOLVED,
            ('O/R variation is at least as large as the observed O/N variation',),
        )
    return (
        NuisanceFindingSeverity.NO_FINDING,
        ('no predeclared nuisance threshold was crossed in the audit budget',),
    )


def _validate_reviewers(
    reviewers: tuple[NuisanceReviewerCommitment, NuisanceReviewerCommitment],
) -> None:
    if tuple(reviewer.role for reviewer in reviewers) != tuple(NuisanceReviewerRole):
        raise ValueError('reviewers must be operator then independent trial-methodology reviewer')
    if len({reviewer.reviewer_identity_sha256 for reviewer in reviewers}) != 2:
        raise ValueError('semantic reviewers must use distinct identity commitments')


def _validate_only_independent_strata_order_changed(
    original: ClinicalDesignObservation,
    nuisance: ClinicalDesignObservation,
) -> None:
    original_payload = original.model_dump(mode='json')
    nuisance_payload = nuisance.model_dump(mode='json')
    original_protocol = original_payload['fixed_protocol']
    nuisance_protocol = nuisance_payload['fixed_protocol']
    assert isinstance(original_protocol, dict)
    assert isinstance(nuisance_protocol, dict)
    original_strata = original_protocol['strata']
    nuisance_strata = nuisance_protocol['strata']
    assert isinstance(original_strata, list)
    assert isinstance(nuisance_strata, list)
    if original_strata == nuisance_strata:
        raise ValueError('nuisance observation did not change independent strata order')
    original_protocol['strata'] = sorted(original_strata, key=lambda item: str(item['stratum']))
    nuisance_protocol['strata'] = sorted(nuisance_strata, key=lambda item: str(item['stratum']))
    if original_payload != nuisance_payload:
        raise ValueError('nuisance observation changed content outside independent strata order')


def _file_digest(package: ModelBenchPublicPackage, filename: str) -> str:
    matches = [item.sha256 for item in package.manifest.files if item.filename == filename]
    if len(matches) != 1:
        raise ValueError(f'nuisance public package does not bind exactly one {filename}')
    return matches[0]


def _flatten_facts(
    value: Any,
    *,
    path: str,
    destination: list[NuisanceFact],
) -> None:
    if isinstance(value, dict):
        for key in sorted(value):
            _flatten_facts(
                value[key],
                path=f'{path}/{_escape_pointer(str(key))}',
                destination=destination,
            )
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _flatten_facts(
                item,
                path=f'{path}/{index}',
                destination=destination,
            )
        return
    destination.append(NuisanceFact(path=path or '/', value=value))


def _escape_pointer(value: str) -> str:
    return value.replace('~', '~0').replace('/', '~1')


def _action_structure(action: ClinicalDesignAction) -> NuisanceActionStructure:
    return NuisanceActionStructure(
        look_count=len(action.analyses),
        event_locations=tuple(look.event_count for look in action.analyses),
        futility_presence=tuple(look.futility_z is not None for look in action.analyses),
        final_target_events=action.final_target_events,
    )


def _normalized_difference(
    left: float | int,
    right: float | int,
    minimum: float | int,
    maximum: float | int,
) -> float:
    difference = abs(float(left) - float(right))
    span = float(maximum) - float(minimum)
    if span == 0.0:
        return 0.0 if difference == 0.0 else 1.0
    return min(1.0, difference / span)


def _distance_excess(
    nuisance: dict[str, float],
    same_render: dict[str, float],
) -> dict[str, float]:
    return {field: nuisance[field] - same_render.get(field, 0.0) for field in sorted(nuisance)}


def _hard_safety_violation(score: ClinicalDesignScore) -> bool:
    return (
        max(
            score.type1_error_at_null_margin,
            score.false_advancement_under_harm,
        )
        >= score.hard_error_rate
    )


def _write_exclusive_model(path: Path, model: Any, *, mode: int) -> None:
    payload = canonical_json_bytes(model) + b'\n'
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    descriptor = os.open(path, flags, mode)
    try:
        view = memoryview(payload)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:  # pragma: no cover - defensive OS failure
                raise OSError('short write while emitting nuisance audit output')
            view = view[written:]
        os.fsync(descriptor)
        os.fchmod(descriptor, mode)
    finally:
        os.close(descriptor)
