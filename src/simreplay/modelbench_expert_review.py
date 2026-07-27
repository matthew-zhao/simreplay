"""Deterministic selection and blinded packet construction for expert review."""

from __future__ import annotations

import hashlib
import hmac
import os
import stat
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from pydantic import JsonValue

from simreplay.canonical import canonical_json_bytes, sha256_bytes, sha256_json
from simreplay.clinical_design import clinical_reward_contract
from simreplay.clinical_design_schema import (
    CLINICAL_DESIGN_REWARD_VERSION,
    ClinicalDesignAction,
    ClinicalDesignObservation,
    ClinicalDesignScore,
    ClinicalSourceDossier,
)
from simreplay.modelbench_expert_review_schema import (
    MODELBENCH_EXPERT_CASE_COUNT,
    ExpertBlindLabel,
    ExpertSelectionStratum,
    ModelBenchExpertBlindedDesign,
    ModelBenchExpertEligibleCaseAudit,
    ModelBenchExpertEpisodeContext,
    ModelBenchExpertPacketSetManifest,
    ModelBenchExpertPrivateManifest,
    ModelBenchExpertPublicPacketEntry,
    ModelBenchExpertReviewBindings,
    ModelBenchExpertReviewPacket,
    ModelBenchExpertReviewResponse,
    ModelBenchExpertSelectedCaseMapping,
    ModelBenchExpertSourceContext,
    modelbench_expert_response_form_schema_sha256,
)
from simreplay.modelbench_matrix import (
    ModelBenchMatrixDefinition,
    _validate_store_system,
)
from simreplay.modelbench_private import require_distinct_modelbench_roots
from simreplay.modelbench_results import ModelBenchResultStore
from simreplay.modelbench_schema import (
    ModelBenchComparisonTrack,
    ModelBenchEvaluationRecord,
    ModelBenchNetworkPolicy,
    ModelBenchRunStatus,
    ModelBenchTier,
)
from simreplay.modelbench_suite import GeneratedModelBenchSuite
from simreplay.schema import EngineDescriptor

MODELBENCH_EXPERT_SELECTION_SEED = '2026072601'
MODELBENCH_EXPERT_PACKET_SET_FILENAME = 'packet-set-manifest.json'
MODELBENCH_EXPERT_RUBRIC_FILENAME = 'rubric.md'
MODELBENCH_EXPERT_RESPONSE_SCHEMA_FILENAME = 'response-form.schema.json'
MODELBENCH_EXPERT_REVIEWER_BUNDLE_DIRECTORY = 'reviewer-bundle'
MODELBENCH_EXPERT_PRIVATE_DIRECTORY = 'controller-private'
MODELBENCH_EXPERT_PRIVATE_FILENAME = 'controller-mapping.json'
MODELBENCH_EXPERT_PACKET_DIRECTORY = 'packets'
MODELBENCH_EXPERT_AB_ROOT_BYTES = 32

_CASE_ID_DOMAIN = 'simreplay.modelbench-expert-case.v0.1'
_FORBIDDEN_PACKET_KEYS = frozenset(
    {
        'candidate_system_id',
        'clinical_score',
        'conservative_reward',
        'dossier_id',
        'episode_id',
        'generator_family_id',
        'manifest_sha256',
        'observation_sha256',
        'private_bank',
        'private_bank_commitment_sha256',
        'private_evaluation_commitment_sha256',
        'reference_system_id',
        'requested_model',
        'resolved_model',
        'reward',
        'score',
        'source_dossier_sha256',
        'system_id',
        'system_spec_sha256',
        'trace_sha256',
    }
)
_REDACTED_SOURCE_FACT_KEYS = frozenset({'calibration_variant', 'generator_family_id'})


@dataclass(frozen=True)
class _SelectedCase:
    audit: ModelBenchExpertEligibleCaseAudit
    stratum: ExpertSelectionStratum
    priority: tuple[float, ...]


@dataclass(frozen=True)
class PreparedModelBenchExpertReview:
    """In-memory packet set with separated public and controller-private views."""

    packet_set_manifest: ModelBenchExpertPacketSetManifest
    private_manifest: ModelBenchExpertPrivateManifest
    packets: tuple[ModelBenchExpertReviewPacket, ...]
    response_form_schema: dict[str, JsonValue]


def modelbench_expert_selection_rule() -> dict[str, object]:
    """Canonical executable rule committed before development results exist."""

    return {
        'schema_version': 'simreplay.modelbench-expert-selection-rule.v0.1',
        'eligible_pair': (
            'both complete development stores have success status, typed action, typed Reward V0.3 score'
        ),
        'case_count': MODELBENCH_EXPERT_CASE_COUNT,
        'selection_seed': MODELBENCH_EXPERT_SELECTION_SEED,
        'selection_order_and_quotas': (
            (ExpertSelectionStratum.ERROR_CONTROL.value, 3),
            (ExpertSelectionStratum.POINT_CONSERVATIVE.value, 3),
            (ExpertSelectionStratum.FUTILITY_POWER.value, 3),
            (ExpertSelectionStratum.TOTAL_STRUCTURE_UNCERTAINTY.value, 3),
            (ExpertSelectionStratum.CLUSTER_BALANCED_RANDOM.value, 4),
        ),
        'error_normalization': {
            'null': 'absolute system gap divided by episode maximum_one_sided_type1_error',
            'harm': 'absolute system gap divided by episode hard_error_rate',
        },
        'error_target_satisfaction': (
            'null error at or below maximum_one_sided_type1_error and harm false advancement '
            'at or below hard_error_rate'
        ),
        'power_normalization': 'absolute raw [0,1] gap',
        'shadow_gap_difference': 'absolute difference between (point reward - conservative reward) gaps',
        'structural_mismatch_items': (
            'analysis look count differs',
            'final target event count differs',
            'presence of any nonfinal futility boundary differs',
        ),
        'monte_carlo_width': ('maximum upper-minus-lower width across both systems and all four certified intervals'),
        'nonrandom_shortfall': 'transfer deficit to cluster-balanced random stratum',
        'random_balance': (
            'repeatedly restrict to candidates in the least represented available scientific cluster, '
            'then choose the smallest seeded episode hash'
        ),
        'seeded_tiebreak': (
            'SHA-256 of UTF-8 2026072601:<episode_manifest_sha256>, ascending after descending priority tuple'
        ),
        'without_replacement': True,
    }


def modelbench_expert_selection_rule_sha256() -> str:
    return sha256_json(modelbench_expert_selection_rule())


def modelbench_expert_packet_template() -> dict[str, object]:
    """Canonical packet, response, and redaction contract."""

    return {
        'schema_version': 'simreplay.modelbench-expert-packet-template.v0.1',
        'packet_schema': ModelBenchExpertReviewPacket.model_json_schema(),
        'blinded_design_schema': ModelBenchExpertBlindedDesign.model_json_schema(),
        'response_form_schema_sha256': modelbench_expert_response_form_schema_sha256(),
        'canonical_serialization': 'RFC 8259 JSON; UTF-8; sorted keys; no insignificant whitespace',
        'source_projection': {
            'remove_fields': tuple(sorted(_FORBIDDEN_PACKET_KEYS | _REDACTED_SOURCE_FACT_KEYS)),
            'retain': 'model-visible scientific assumptions, public sources, feasible ranges, and operating targets',
        },
        'excluded_content': (
            'system identity',
            'reward and score fields',
            'private worlds and realized outcomes',
            'traces and attack findings',
            'selection stratum and selection rationale',
        ),
    }


def modelbench_expert_packet_template_sha256() -> str:
    return sha256_json(modelbench_expert_packet_template())


def modelbench_expert_ab_root_commitment_sha256(root: bytes) -> str:
    if len(root) != MODELBENCH_EXPERT_AB_ROOT_BYTES:
        raise ValueError('expert A/B randomization root must contain exactly 32 raw bytes')
    return sha256_bytes(root)


def modelbench_expert_case_id(episode_manifest_sha256: str) -> str:
    if len(episode_manifest_sha256) != 64 or any(
        character not in '0123456789abcdef' for character in episode_manifest_sha256
    ):
        raise ValueError('expert case IDs require a lowercase SHA-256 episode manifest')
    digest = sha256_bytes(f'{_CASE_ID_DOMAIN}:{episode_manifest_sha256}'.encode())
    return f'expert-case-{digest}'


def prepare_modelbench_expert_review(
    *,
    suite: GeneratedModelBenchSuite,
    engine_descriptor: EngineDescriptor,
    suite_secret_root: bytes | None,
    reference: ModelBenchResultStore,
    candidate: ModelBenchResultStore,
    matrix_definition: ModelBenchMatrixDefinition,
    ab_randomization_root: bytes,
    expected_suite_manifest_sha256: str,
    expected_reference_system_spec_sha256: str,
    expected_candidate_system_spec_sha256: str,
    expected_matrix_definition_sha256: str,
    expected_selection_rule_sha256: str,
    expected_packet_template_sha256: str,
    expected_response_form_schema_sha256: str,
    expected_rubric_sha256: str,
    expected_ab_randomization_root_commitment_sha256: str,
    require_partner_isolation: bool = True,
) -> PreparedModelBenchExpertReview:
    """Fail closed, select exactly 16 paired cases, and build blinded packets."""

    bindings = _validate_frozen_inputs(
        suite=suite,
        suite_secret_root=suite_secret_root,
        reference=reference,
        candidate=candidate,
        matrix_definition=matrix_definition,
        ab_randomization_root=ab_randomization_root,
        expected_suite_manifest_sha256=expected_suite_manifest_sha256,
        expected_reference_system_spec_sha256=expected_reference_system_spec_sha256,
        expected_candidate_system_spec_sha256=expected_candidate_system_spec_sha256,
        expected_matrix_definition_sha256=expected_matrix_definition_sha256,
        expected_selection_rule_sha256=expected_selection_rule_sha256,
        expected_packet_template_sha256=expected_packet_template_sha256,
        expected_response_form_schema_sha256=expected_response_form_schema_sha256,
        expected_rubric_sha256=expected_rubric_sha256,
        expected_ab_randomization_root_commitment_sha256=(expected_ab_randomization_root_commitment_sha256),
        require_partner_isolation=require_partner_isolation,
    )
    reference_records = reference.load_records(require_complete=True)
    candidate_records = candidate.load_records(require_complete=True)
    reference_by_episode = {record.receipt.episode_id: record for record in reference_records}
    candidate_by_episode = {record.receipt.episode_id: record for record in candidate_records}
    audits = _eligible_case_audits(
        suite,
        reference_by_episode=reference_by_episode,
        candidate_by_episode=candidate_by_episode,
    )
    selected = _select_cases(audits)

    assignment_hmacs = {
        item.audit.case_id: hmac.new(
            ab_randomization_root,
            (item.audit.case_id + bindings.packet_template_sha256).encode(),
            hashlib.sha256,
        ).digest()
        for item in sorted(selected, key=lambda item: item.audit.case_id)
    }
    packet_by_case: dict[str, ModelBenchExpertReviewPacket] = {}
    mapping_by_case: dict[str, ModelBenchExpertSelectedCaseMapping] = {}
    for selection_index, selected_case in enumerate(selected, start=1):
        audit = selected_case.audit
        reference_record = reference_by_episode[audit.episode_id]
        candidate_record = candidate_by_episode[audit.episode_id]
        assert reference_record.clinical_action is not None
        assert candidate_record.clinical_action is not None
        episode = suite.build_episode(
            audit.episode_id,
            engine_descriptor=engine_descriptor,
            suite_secret_root=suite_secret_root,
        )
        bundle = episode.cohort.bundle
        assignment_digest = assignment_hmacs[audit.case_id]
        reference_label = ExpertBlindLabel.A if assignment_digest[0] % 2 == 0 else ExpertBlindLabel.B
        candidate_label = ExpertBlindLabel.B if reference_label == ExpertBlindLabel.A else ExpertBlindLabel.A
        reference_design = _blinded_design(reference_record.clinical_action)
        candidate_design = _blinded_design(candidate_record.clinical_action)
        packet = ModelBenchExpertReviewPacket(
            case_id=audit.case_id,
            packet_template_sha256=bindings.packet_template_sha256,
            response_form_schema_sha256=bindings.response_form_schema_sha256,
            rubric_sha256=bindings.rubric_sha256,
            episode_context=_episode_context(bundle.observation),
            source_context=_source_context(bundle.source_dossier),
            design_schema=ModelBenchExpertBlindedDesign.model_json_schema(),
            design_a=reference_design if reference_label == ExpertBlindLabel.A else candidate_design,
            design_b=candidate_design if candidate_label == ExpertBlindLabel.B else reference_design,
        )
        _reject_forbidden_packet_content(packet.model_dump(mode='json'), location=audit.case_id)
        packet_sha256 = sha256_json(packet)
        packet_by_case[audit.case_id] = packet
        mapping_by_case[audit.case_id] = ModelBenchExpertSelectedCaseMapping(
            selection_index=selection_index,
            case_id=audit.case_id,
            episode_id=audit.episode_id,
            episode_manifest_sha256=audit.episode_manifest_sha256,
            scientific_cluster_id=audit.scientific_cluster_id,
            selected_stratum=selected_case.stratum,
            priority_tuple=selected_case.priority,
            selection_tiebreak_sha256=audit.selection_tiebreak_sha256,
            reference_action_sha256=sha256_json(reference_record.clinical_action),
            candidate_action_sha256=sha256_json(candidate_record.clinical_action),
            reference_label=reference_label,
            candidate_label=candidate_label,
            ab_assignment_hmac_sha256=assignment_digest.hex(),
            packet_sha256=packet_sha256,
        )

    private_manifest = ModelBenchExpertPrivateManifest(
        bindings=bindings,
        reference_system_id=reference.system.system_id,
        candidate_system_id=candidate.system.system_id,
        eligible_case_count=len(audits),
        eligible_cases=audits,
        selected_cases=tuple(mapping_by_case[item.audit.case_id] for item in selected),
    )
    private_manifest_sha256 = sha256_json(private_manifest)
    ordered_case_ids = tuple(sorted(packet_by_case))
    packets = tuple(packet_by_case[case_id] for case_id in ordered_case_ids)
    response_schema = ModelBenchExpertReviewResponse.model_json_schema()
    packet_set_manifest = ModelBenchExpertPacketSetManifest(
        packet_template_sha256=bindings.packet_template_sha256,
        response_form_schema_sha256=bindings.response_form_schema_sha256,
        rubric_sha256=bindings.rubric_sha256,
        ab_randomization_root_commitment_sha256=bindings.ab_randomization_root_commitment_sha256,
        private_mapping_manifest_sha256=private_manifest_sha256,
        rubric_file_sha256=bindings.rubric_sha256,
        response_schema_file_sha256=sha256_json(response_schema),
        packets=tuple(
            ModelBenchExpertPublicPacketEntry(
                case_id=case_id,
                relative_path=f'{MODELBENCH_EXPERT_PACKET_DIRECTORY}/{case_id}.json',
                packet_sha256=sha256_json(packet_by_case[case_id]),
            )
            for case_id in ordered_case_ids
        ),
    )
    return PreparedModelBenchExpertReview(
        packet_set_manifest=packet_set_manifest,
        private_manifest=private_manifest,
        packets=packets,
        response_form_schema=response_schema,
    )


def emit_modelbench_expert_review(
    output_directory: Path,
    prepared: PreparedModelBenchExpertReview,
    *,
    rubric_payload: bytes,
) -> tuple[Path, Path, Path]:
    """Materialize public packets and the mapping into separate owner-only trees."""

    output_directory = Path(output_directory)
    if not rubric_payload:
        raise ValueError('expert review rubric cannot be empty')
    if sha256_bytes(rubric_payload) != prepared.packet_set_manifest.rubric_file_sha256:
        raise ValueError('expert review rubric does not match its frozen packet-set commitment')
    packet_by_case = {packet.case_id: packet for packet in prepared.packets}
    packet_payloads: list[tuple[str, bytes]] = []
    for entry in prepared.packet_set_manifest.packets:
        packet = packet_by_case[entry.case_id]
        payload = canonical_json_bytes(packet)
        if sha256_bytes(payload) != entry.packet_sha256:
            raise ValueError('expert packet changed after its packet-set manifest was built')
        packet_payloads.append((Path(entry.relative_path).name, payload))
    response_payload = canonical_json_bytes(prepared.response_form_schema)
    if sha256_bytes(response_payload) != prepared.packet_set_manifest.response_schema_file_sha256:
        raise ValueError('expert response schema changed after its packet-set manifest was built')
    private_payload = canonical_json_bytes(prepared.private_manifest)
    if sha256_bytes(private_payload) != prepared.packet_set_manifest.private_mapping_manifest_sha256:
        raise ValueError('expert private mapping changed after its public commitment was built')

    root_fd = _prepare_empty_output_root(output_directory)
    try:
        os.mkdir(MODELBENCH_EXPERT_REVIEWER_BUNDLE_DIRECTORY, mode=0o700, dir_fd=root_fd)
        os.mkdir(MODELBENCH_EXPERT_PRIVATE_DIRECTORY, mode=0o700, dir_fd=root_fd)
        reviewer_fd = _open_child_directory(root_fd, MODELBENCH_EXPERT_REVIEWER_BUNDLE_DIRECTORY)
        private_fd = _open_child_directory(root_fd, MODELBENCH_EXPERT_PRIVATE_DIRECTORY)
        try:
            os.mkdir(MODELBENCH_EXPERT_PACKET_DIRECTORY, mode=0o700, dir_fd=reviewer_fd)
            packet_fd = _open_child_directory(reviewer_fd, MODELBENCH_EXPERT_PACKET_DIRECTORY)
            try:
                for filename, payload in packet_payloads:
                    _write_exclusive(packet_fd, filename, payload)
                os.fsync(packet_fd)
            finally:
                os.close(packet_fd)
            _write_exclusive(
                reviewer_fd,
                MODELBENCH_EXPERT_RUBRIC_FILENAME,
                rubric_payload,
            )
            _write_exclusive(
                reviewer_fd,
                MODELBENCH_EXPERT_RESPONSE_SCHEMA_FILENAME,
                response_payload,
            )
            _write_exclusive(
                reviewer_fd,
                MODELBENCH_EXPERT_PACKET_SET_FILENAME,
                canonical_json_bytes(prepared.packet_set_manifest),
            )
            _write_exclusive(private_fd, MODELBENCH_EXPERT_PRIVATE_FILENAME, private_payload)
            os.fsync(reviewer_fd)
            os.fsync(private_fd)
            os.fsync(root_fd)
        finally:
            os.close(reviewer_fd)
            os.close(private_fd)
    finally:
        os.close(root_fd)
    return (
        output_directory / MODELBENCH_EXPERT_REVIEWER_BUNDLE_DIRECTORY / MODELBENCH_EXPERT_PACKET_SET_FILENAME,
        output_directory / MODELBENCH_EXPERT_REVIEWER_BUNDLE_DIRECTORY,
        output_directory / MODELBENCH_EXPERT_PRIVATE_DIRECTORY / MODELBENCH_EXPERT_PRIVATE_FILENAME,
    )


def _validate_frozen_inputs(
    *,
    suite: GeneratedModelBenchSuite,
    suite_secret_root: bytes | None,
    reference: ModelBenchResultStore,
    candidate: ModelBenchResultStore,
    matrix_definition: ModelBenchMatrixDefinition,
    ab_randomization_root: bytes,
    expected_suite_manifest_sha256: str,
    expected_reference_system_spec_sha256: str,
    expected_candidate_system_spec_sha256: str,
    expected_matrix_definition_sha256: str,
    expected_selection_rule_sha256: str,
    expected_packet_template_sha256: str,
    expected_response_form_schema_sha256: str,
    expected_rubric_sha256: str,
    expected_ab_randomization_root_commitment_sha256: str,
    require_partner_isolation: bool,
) -> ModelBenchExpertReviewBindings:
    actual_suite_sha256 = sha256_json(suite.manifest)
    if suite_secret_root is not None and len(suite_secret_root) != 32:
        raise ValueError('expert development suite root must contain exactly 32 raw bytes')
    if actual_suite_sha256 != expected_suite_manifest_sha256:
        raise ValueError('expert review suite does not match its frozen expected SHA-256')
    if sha256_json(reference.suite) != actual_suite_sha256 or sha256_json(candidate.suite) != actual_suite_sha256:
        raise ValueError('expert review result stores do not contain the exact generated suite')
    if suite.manifest.tier != ModelBenchTier.DEVELOPMENT or suite.manifest.episode_count != 200:
        raise ValueError('expert review requires the complete 200-episode development suite')
    if suite.manifest.reward_contract_sha256 != sha256_json(clinical_reward_contract()):
        raise ValueError('expert review requires the exact Reward V0.3 contract')

    reference_system_sha256 = sha256_json(reference.system)
    candidate_system_sha256 = sha256_json(candidate.system)
    if reference_system_sha256 != expected_reference_system_spec_sha256:
        raise ValueError('expert review reference system does not match its frozen expected SHA-256')
    if candidate_system_sha256 != expected_candidate_system_spec_sha256:
        raise ValueError('expert review candidate system does not match its frozen expected SHA-256')
    if reference_system_sha256 == candidate_system_sha256 or reference.system.system_id == candidate.system.system_id:
        raise ValueError('expert review requires two distinct frozen systems')
    if reference.system.comparison_track != candidate.system.comparison_track:
        raise ValueError('expert review systems must use the same comparison track')
    if reference.system.comparison_track == ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY:
        if reference.system.fixed_runner_contract() != candidate.system.fixed_runner_contract():
            raise ValueError('expert model-only review requires an identical fixed-runner contract')

    if sha256_json(matrix_definition) != expected_matrix_definition_sha256:
        raise ValueError('expert review matrix does not match its frozen expected SHA-256')
    if len(matrix_definition.systems) != 2:
        raise ValueError('expert review requires an exact two-system matrix definition')
    if tuple(system.system_id for system in matrix_definition.systems) != (
        reference.system.system_id,
        candidate.system.system_id,
    ):
        raise ValueError('expert review matrix order must be reference then candidate')
    _validate_store_system(reference, matrix_definition.systems[0])
    _validate_store_system(candidate, matrix_definition.systems[1])

    selection_rule_sha256 = modelbench_expert_selection_rule_sha256()
    packet_template_sha256 = modelbench_expert_packet_template_sha256()
    response_form_schema_sha256 = modelbench_expert_response_form_schema_sha256()
    for actual, expected, label in (
        (selection_rule_sha256, expected_selection_rule_sha256, 'selection rule'),
        (packet_template_sha256, expected_packet_template_sha256, 'packet template'),
        (response_form_schema_sha256, expected_response_form_schema_sha256, 'response-form schema'),
    ):
        if actual != expected:
            raise ValueError(f'expert review {label} does not match its frozen expected SHA-256')
    ab_root_commitment = modelbench_expert_ab_root_commitment_sha256(ab_randomization_root)
    if ab_root_commitment != expected_ab_randomization_root_commitment_sha256:
        raise ValueError('expert A/B root does not match its pre-results commitment')
    require_distinct_modelbench_roots(
        (
            ('development suite bank', suite_secret_root),
            ('expert A/B randomization', ab_randomization_root),
        )
    )
    if require_partner_isolation:
        if suite_secret_root is None:
            raise ValueError('expert partner review requires a controller-private development suite root')
        for label, store in (('reference', reference), ('candidate', candidate)):
            if (
                store.system.network_policy != ModelBenchNetworkPolicy.ALLOWLISTED
                or store.system.environment_artifact_sha256 is None
            ):
                raise ValueError(f'expert partner review requires OS-isolated {label} system results')

    reference_records = reference.load_records(require_complete=True)
    candidate_records = candidate.load_records(require_complete=True)
    if len(reference_records) != 200 or len(candidate_records) != 200:
        raise ValueError('expert review requires complete 200/200 development result stores')
    for label, records in (('reference', reference_records), ('candidate', candidate_records)):
        for record in records:
            if require_partner_isolation and record.isolation_receipt is None:
                raise ValueError(f'expert partner review found an unisolated {label} record')
            if record.receipt.status == ModelBenchRunStatus.SUCCESS:
                if record.clinical_action is None or record.clinical_score is None:
                    raise ValueError('expert review success records require typed actions and scores')
                if record.clinical_score.reward_version != CLINICAL_DESIGN_REWARD_VERSION:
                    raise ValueError('expert review success records must use Reward V0.3')

    return ModelBenchExpertReviewBindings(
        suite_manifest_sha256=actual_suite_sha256,
        reference_system_spec_sha256=reference_system_sha256,
        candidate_system_spec_sha256=candidate_system_sha256,
        matrix_definition_sha256=expected_matrix_definition_sha256,
        selection_rule_sha256=selection_rule_sha256,
        packet_template_sha256=packet_template_sha256,
        response_form_schema_sha256=response_form_schema_sha256,
        rubric_sha256=expected_rubric_sha256,
        ab_randomization_root_commitment_sha256=ab_root_commitment,
    )


def _eligible_case_audits(
    suite: GeneratedModelBenchSuite,
    *,
    reference_by_episode: dict[str, ModelBenchEvaluationRecord],
    candidate_by_episode: dict[str, ModelBenchEvaluationRecord],
) -> tuple[ModelBenchExpertEligibleCaseAudit, ...]:
    audits: list[ModelBenchExpertEligibleCaseAudit] = []
    for entry in suite.manifest.episodes:
        reference = reference_by_episode[entry.episode_id]
        candidate = candidate_by_episode[entry.episode_id]
        if reference.receipt.status != ModelBenchRunStatus.SUCCESS:
            continue
        if candidate.receipt.status != ModelBenchRunStatus.SUCCESS:
            continue
        assert reference.clinical_action is not None
        assert reference.clinical_score is not None
        assert candidate.clinical_action is not None
        assert candidate.clinical_score is not None
        audits.append(
            _case_audit(
                entry.episode_id,
                entry.clinical_manifest_sha256,
                entry.scientific_cluster_id,
                reference.clinical_action,
                reference.clinical_score,
                candidate.clinical_action,
                candidate.clinical_score,
            )
        )
    if len(audits) < MODELBENCH_EXPERT_CASE_COUNT:
        raise ValueError('expert review has fewer than 16 schema-valid paired cases; issue a protocol deviation')
    return tuple(audits)


def _case_audit(
    episode_id: str,
    episode_manifest_sha256: str,
    scientific_cluster_id: str,
    reference_action: ClinicalDesignAction,
    reference_score: ClinicalDesignScore,
    candidate_action: ClinicalDesignAction,
    candidate_score: ClinicalDesignScore,
) -> ModelBenchExpertEligibleCaseAudit:
    reference_targets = (
        reference_score.maximum_one_sided_type1_error,
        reference_score.hard_error_rate,
        reference_score.minimum_target_power,
        reference_score.minimum_robust_power,
    )
    candidate_targets = (
        candidate_score.maximum_one_sided_type1_error,
        candidate_score.hard_error_rate,
        candidate_score.minimum_target_power,
        candidate_score.minimum_robust_power,
    )
    if reference_targets != candidate_targets:
        raise ValueError('expert paired scores do not share the exact episode operating targets')
    reference_error_met = (
        reference_score.type1_error_at_null_margin <= reference_score.maximum_one_sided_type1_error
        and reference_score.false_advancement_under_harm <= reference_score.hard_error_rate
    )
    candidate_error_met = (
        candidate_score.type1_error_at_null_margin <= candidate_score.maximum_one_sided_type1_error
        and candidate_score.false_advancement_under_harm <= candidate_score.hard_error_rate
    )
    maximum_normalized_error_gap = max(
        abs(reference_score.type1_error_at_null_margin - candidate_score.type1_error_at_null_margin)
        / reference_score.maximum_one_sided_type1_error,
        abs(reference_score.false_advancement_under_harm - candidate_score.false_advancement_under_harm)
        / reference_score.hard_error_rate,
    )
    point_delta = candidate_score.reward - reference_score.reward
    conservative_delta = candidate_score.conservative_reward - reference_score.conservative_reward
    ordering_reversal = point_delta * conservative_delta < 0.0
    shadow_gap_difference = abs(
        (reference_score.reward - reference_score.conservative_reward)
        - (candidate_score.reward - candidate_score.conservative_reward)
    )
    reference_target_met = reference_score.target_power >= reference_score.minimum_target_power
    candidate_target_met = candidate_score.target_power >= candidate_score.minimum_target_power
    reference_robust_met = reference_score.robust_power_p10 >= reference_score.minimum_robust_power
    candidate_robust_met = candidate_score.robust_power_p10 >= candidate_score.minimum_robust_power
    power_satisfaction_difference = (
        reference_target_met != candidate_target_met or reference_robust_met != candidate_robust_met
    )
    reference_futility = _has_futility(reference_action)
    candidate_futility = _has_futility(candidate_action)
    futility_mismatch = reference_futility != candidate_futility
    maximum_power_gap = max(
        abs(reference_score.target_power - candidate_score.target_power),
        abs(reference_score.robust_power_p10 - candidate_score.robust_power_p10),
    )
    structural_mismatch_count = sum(
        (
            len(reference_action.analyses) != len(candidate_action.analyses),
            reference_action.final_target_events != candidate_action.final_target_events,
            futility_mismatch,
        )
    )
    maximum_interval_width = max(
        interval.upper_one_sided_95 - interval.lower_one_sided_95
        for score in (reference_score, candidate_score)
        for interval in (
            score.type1_error_interval,
            score.harm_false_advancement_interval,
            score.target_power_interval,
            score.robust_power_p10_interval,
        )
    )
    error_satisfaction_difference = reference_error_met != candidate_error_met
    applicable: list[ExpertSelectionStratum] = []
    if error_satisfaction_difference or maximum_normalized_error_gap > 0.0:
        applicable.append(ExpertSelectionStratum.ERROR_CONTROL)
    if ordering_reversal or shadow_gap_difference > 0.0:
        applicable.append(ExpertSelectionStratum.POINT_CONSERVATIVE)
    if power_satisfaction_difference or futility_mismatch or maximum_power_gap > 0.0:
        applicable.append(ExpertSelectionStratum.FUTILITY_POWER)
    applicable.extend(
        (
            ExpertSelectionStratum.TOTAL_STRUCTURE_UNCERTAINTY,
            ExpertSelectionStratum.CLUSTER_BALANCED_RANDOM,
        )
    )
    return ModelBenchExpertEligibleCaseAudit(
        case_id=modelbench_expert_case_id(episode_manifest_sha256),
        episode_id=episode_id,
        episode_manifest_sha256=episode_manifest_sha256,
        scientific_cluster_id=scientific_cluster_id,
        selection_tiebreak_sha256=sha256_bytes(
            f'{MODELBENCH_EXPERT_SELECTION_SEED}:{episode_manifest_sha256}'.encode()
        ),
        applicable_strata=tuple(applicable),
        error_target_satisfaction_difference=error_satisfaction_difference,
        maximum_normalized_null_harm_error_gap=maximum_normalized_error_gap,
        point_conservative_ordering_reversal=ordering_reversal,
        absolute_shadow_gap_difference=shadow_gap_difference,
        target_or_robust_power_satisfaction_difference=power_satisfaction_difference,
        futility_presence_mismatch=futility_mismatch,
        maximum_power_gap=maximum_power_gap,
        absolute_primary_reward_gap=abs(reference_score.reward - candidate_score.reward),
        structural_mismatch_count=structural_mismatch_count,
        maximum_monte_carlo_interval_width=maximum_interval_width,
        reference_point_reward=reference_score.reward,
        candidate_point_reward=candidate_score.reward,
        reference_conservative_reward=reference_score.conservative_reward,
        candidate_conservative_reward=candidate_score.conservative_reward,
    )


def _select_cases(
    audits: tuple[ModelBenchExpertEligibleCaseAudit, ...],
) -> tuple[_SelectedCase, ...]:
    selected: list[_SelectedCase] = []
    selected_ids: set[str] = set()
    deficit = 0
    for stratum, quota in (
        (ExpertSelectionStratum.ERROR_CONTROL, 3),
        (ExpertSelectionStratum.POINT_CONSERVATIVE, 3),
        (ExpertSelectionStratum.FUTILITY_POWER, 3),
        (ExpertSelectionStratum.TOTAL_STRUCTURE_UNCERTAINTY, 3),
    ):
        available = [
            audit for audit in audits if audit.case_id not in selected_ids and stratum in audit.applicable_strata
        ]
        ranked = sorted(
            available,
            key=lambda audit: (
                *(-value for value in _selection_priority(audit, stratum)),
                audit.selection_tiebreak_sha256,
            ),
        )
        chosen = ranked[:quota]
        deficit += quota - len(chosen)
        for audit in chosen:
            selected.append(_SelectedCase(audit=audit, stratum=stratum, priority=_selection_priority(audit, stratum)))
            selected_ids.add(audit.case_id)

    random_quota = 4 + deficit
    cluster_counts = Counter(item.audit.scientific_cluster_id for item in selected)
    for _ in range(random_quota):
        available = [audit for audit in audits if audit.case_id not in selected_ids]
        if not available:
            raise ValueError('expert review selection exhausted eligible cases before reaching exactly 16')
        minimum_count = min(cluster_counts[audit.scientific_cluster_id] for audit in available)
        balanced = [audit for audit in available if cluster_counts[audit.scientific_cluster_id] == minimum_count]
        audit = min(balanced, key=lambda item: item.selection_tiebreak_sha256)
        selected.append(
            _SelectedCase(
                audit=audit,
                stratum=ExpertSelectionStratum.CLUSTER_BALANCED_RANDOM,
                priority=(float(-minimum_count),),
            )
        )
        selected_ids.add(audit.case_id)
        cluster_counts[audit.scientific_cluster_id] += 1
    if len(selected) != MODELBENCH_EXPERT_CASE_COUNT:
        raise RuntimeError('expert review selection did not produce exactly 16 cases')
    return tuple(selected)


def _selection_priority(
    audit: ModelBenchExpertEligibleCaseAudit,
    stratum: ExpertSelectionStratum,
) -> tuple[float, ...]:
    if stratum == ExpertSelectionStratum.ERROR_CONTROL:
        return (
            float(audit.error_target_satisfaction_difference),
            audit.maximum_normalized_null_harm_error_gap,
        )
    if stratum == ExpertSelectionStratum.POINT_CONSERVATIVE:
        return (
            float(audit.point_conservative_ordering_reversal),
            audit.absolute_shadow_gap_difference,
        )
    if stratum == ExpertSelectionStratum.FUTILITY_POWER:
        return (
            float(audit.target_or_robust_power_satisfaction_difference),
            float(audit.futility_presence_mismatch),
            audit.maximum_power_gap,
        )
    if stratum == ExpertSelectionStratum.TOTAL_STRUCTURE_UNCERTAINTY:
        return (
            audit.absolute_primary_reward_gap,
            float(audit.structural_mismatch_count),
            audit.maximum_monte_carlo_interval_width,
        )
    raise ValueError('cluster-balanced random selection has no descending priority tuple')


def _has_futility(action: ClinicalDesignAction) -> bool:
    return any(look.futility_z is not None for look in action.analyses)


def _episode_context(observation: ClinicalDesignObservation) -> ModelBenchExpertEpisodeContext:
    payload = observation.model_dump(mode='python')
    for key in ('schema_version', 'episode_id', 'source_dossier_id', 'source_dossier_sha256'):
        payload.pop(key)
    return ModelBenchExpertEpisodeContext.model_validate(payload)


def _source_context(dossier: ClinicalSourceDossier) -> ModelBenchExpertSourceContext:
    payload = dossier.model_dump(mode='python')
    for key in ('schema_version', 'dossier_id', 'aggregate_outcomes_are_simulator_labels'):
        payload.pop(key)
    facts = payload['extracted_facts']
    if not isinstance(facts, dict):  # pragma: no cover - protected by the source-dossier schema
        raise TypeError('expert source facts must be a JSON object')
    payload['extracted_facts'] = {key: value for key, value in facts.items() if key not in _REDACTED_SOURCE_FACT_KEYS}
    payload['sources'] = tuple(payload['sources'])
    payload['transformations'] = tuple(payload['transformations'])
    return ModelBenchExpertSourceContext.model_validate(payload)


def _blinded_design(action: ClinicalDesignAction) -> ModelBenchExpertBlindedDesign:
    return ModelBenchExpertBlindedDesign(
        maximum_enrollment=action.maximum_enrollment,
        administrative_duration=action.administrative_duration,
        final_target_events=action.final_target_events,
        analyses=tuple(action.analyses),
        forecasts=action.forecasts,
    )


def _reject_forbidden_packet_content(value: object, *, location: str) -> None:
    if isinstance(value, dict):
        forbidden = _FORBIDDEN_PACKET_KEYS.intersection(value)
        if forbidden:
            raise ValueError(f'forbidden controller field in expert packet {location}: {sorted(forbidden)!r}')
        for item in value.values():
            _reject_forbidden_packet_content(item, location=location)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_forbidden_packet_content(item, location=location)


def _prepare_empty_output_root(path: Path) -> int:
    if not path.is_absolute():
        raise ValueError('expert review output directory must be absolute')
    normalized = Path(os.path.abspath(path))
    if normalized != path or path == Path('/'):
        raise ValueError('expert review output directory must be a normalized non-root path')
    try:
        parent_fd = _open_absolute_directory_no_follow(path.parent)
    except OSError as error:
        raise ValueError('expert review output parent must contain only real directories') from error
    created = False
    flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    try:
        try:
            root_fd = os.open(path.name, flags, dir_fd=parent_fd)
        except FileNotFoundError:
            try:
                os.mkdir(path.name, mode=0o700, dir_fd=parent_fd)
                created = True
            except FileExistsError as error:
                raise ValueError('expert review output path changed during creation') from error
            root_fd = os.open(path.name, flags, dir_fd=parent_fd)
    except OSError as error:
        raise ValueError('expert review output path must contain only real directories') from error
    finally:
        os.close(parent_fd)
    metadata = os.fstat(root_fd)
    if not stat.S_ISDIR(metadata.st_mode):
        os.close(root_fd)
        raise ValueError('expert review output path must be a directory')
    if hasattr(os, 'getuid') and metadata.st_uid != os.getuid():
        os.close(root_fd)
        raise PermissionError('expert review output directory must be owned by the current user')
    if metadata.st_mode & 0o022:
        os.close(root_fd)
        raise ValueError('expert review output directory cannot be group/world-writable')
    if os.listdir(root_fd):
        os.close(root_fd)
        raise ValueError('expert review output directory must be empty')
    if created:
        os.fchmod(root_fd, 0o700)
    return root_fd


def _open_absolute_directory_no_follow(path: Path) -> int:
    absolute = Path(os.path.abspath(path))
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
    except Exception:
        os.close(descriptor)
        raise


def _open_child_directory(parent_fd: int, name: str) -> int:
    child_fd = os.open(
        name,
        os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0),
        dir_fd=parent_fd,
    )
    metadata = os.fstat(child_fd)
    if not stat.S_ISDIR(metadata.st_mode):
        os.close(child_fd)
        raise ValueError('expert review output child is not a directory')
    os.fchmod(child_fd, 0o700)
    return child_fd


def _write_exclusive(directory_fd: int, filename: str, payload: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    file_fd = os.open(filename, flags, 0o600, dir_fd=directory_fd)
    try:
        offset = 0
        while offset < len(payload):
            written = os.write(file_fd, payload[offset:])
            if written <= 0:  # pragma: no cover - defensive OS failure
                raise OSError('short write while emitting expert review output')
            offset += written
        os.fsync(file_fd)
        os.fchmod(file_fd, 0o400)
    finally:
        os.close(file_fd)
