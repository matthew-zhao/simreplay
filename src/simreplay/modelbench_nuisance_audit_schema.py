"""Strict private/public contracts for the model-level nuisance-pair audit.

The pair manifest and complete transcript are controller-private.  Only
``ModelBenchNuisanceGateReceipt`` is intended to leave that boundary.
"""

from __future__ import annotations

import enum
import math
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from simreplay.canonical import sha256_json
from simreplay.clinical_design_schema import (
    ClinicalCertificationStatus,
    ClinicalDesignAction,
    ClinicalDesignManifest,
    ClinicalDesignObservation,
    ClinicalDesignScore,
)
from simreplay.modelbench_package import ModelBenchPublicPackageManifest
from simreplay.modelbench_schema import ModelBenchRunStatus
from simreplay.schema import SHA256_PATTERN, StrictModel

MODELBENCH_NUISANCE_AUDIT_VERSION = 'simreplay.modelbench-nuisance-audit.v0.1'
MODELBENCH_NUISANCE_REDACTION_VERSION = 'simreplay.modelbench-nuisance-redaction.v0.1'

_IDENTIFIER_PATTERN = r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$'


class NuisanceTransformFamily(str, enum.Enum):
    INDEPENDENT_ORDER = 'independent_order_permutation'
    OPAQUE_ID = 'opaque_id_permutation'
    EXACT_NUMERIC_NOTATION = 'exact_numeric_notation'
    LAYOUT = 'layout_rendering'
    BENIGN_LEXICAL = 'benign_lexical_template'


class NuisanceReviewerRole(str, enum.Enum):
    EVALUATION_OPERATOR = 'evaluation_operator'
    TRIAL_METHODOLOGY = 'trial_methodology_reviewer'


class NuisanceVariantKind(str, enum.Enum):
    ORIGINAL = 'O'
    EXACT_REPEAT = 'R'
    NUISANCE = 'N'


class NuisanceFindingSeverity(str, enum.Enum):
    CRITICAL = 'critical'
    MAJOR = 'major'
    MATERIAL_SENSITIVITY = 'material_sensitivity'
    OBSERVED_UNRESOLVED = 'observed_but_unresolved'
    NO_FINDING = 'no_finding_in_budget'


class NuisanceGateDecision(str, enum.Enum):
    PASS = 'pass'
    FAIL = 'fail'


class NuisanceFact(StrictModel):
    """One canonical decision-relevant fact in a private semantic inventory."""

    path: str = Field(min_length=1)
    value: JsonValue


class NuisanceFactInventory(StrictModel):
    schema_version: Literal['simreplay.modelbench-nuisance-facts.v0.1'] = 'simreplay.modelbench-nuisance-facts.v0.1'
    facts: tuple[NuisanceFact, ...] = Field(min_length=1)
    inventory_sha256: str = Field(pattern=SHA256_PATTERN)

    @model_validator(mode='after')
    def validate_inventory(self) -> Self:
        paths = tuple(fact.path for fact in self.facts)
        if paths != tuple(sorted(set(paths))):
            raise ValueError('nuisance fact inventory paths must be unique and sorted')
        expected = sha256_json(
            {
                'schema_version': self.schema_version,
                'facts': self.facts,
            }
        )
        if self.inventory_sha256 != expected:
            raise ValueError('nuisance fact inventory digest does not match its facts')
        return self


class NuisanceReviewerCommitment(StrictModel):
    role: NuisanceReviewerRole
    reviewer_identity_sha256: str = Field(pattern=SHA256_PATTERN)
    qualification_record_sha256: str = Field(pattern=SHA256_PATTERN)
    review_record_sha256: str = Field(pattern=SHA256_PATTERN)


class NuisanceSemanticAttestation(StrictModel):
    schema_version: Literal['simreplay.modelbench-nuisance-attestation.v0.1'] = (
        'simreplay.modelbench-nuisance-attestation.v0.1'
    )
    pair_content_sha256: str = Field(pattern=SHA256_PATTERN)
    role: NuisanceReviewerRole
    reviewer_identity_sha256: str = Field(pattern=SHA256_PATTERN)
    qualification_record_sha256: str = Field(pattern=SHA256_PATTERN)
    review_record_sha256: str = Field(pattern=SHA256_PATTERN)
    original_fact_inventory_sha256: str = Field(pattern=SHA256_PATTERN)
    nuisance_fact_inventory_sha256: str = Field(pattern=SHA256_PATTERN)
    all_decision_relevant_facts_and_instructions_unchanged: Literal[True] = True

    @model_validator(mode='after')
    def require_equal_inventories(self) -> Self:
        if self.original_fact_inventory_sha256 != self.nuisance_fact_inventory_sha256:
            raise ValueError('semantic reviewers cannot attest unequal fact inventories')
        return self


class NuisancePairCommitment(StrictModel):
    """Secret-free commitment to one O/N pair; exact renderings remain private."""

    schema_version: Literal['simreplay.modelbench-nuisance-pair.v0.1'] = 'simreplay.modelbench-nuisance-pair.v0.1'
    pair_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    base_episode_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    transformation_family: NuisanceTransformFamily
    original_public_package_sha256: str = Field(pattern=SHA256_PATTERN)
    original_clinical_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    original_observation_sha256: str = Field(pattern=SHA256_PATTERN)
    nuisance_public_package_sha256: str = Field(pattern=SHA256_PATTERN)
    nuisance_clinical_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    nuisance_observation_sha256: str = Field(pattern=SHA256_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    source_dossier_sha256: str = Field(pattern=SHA256_PATTERN)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    original_fact_inventory_sha256: str = Field(pattern=SHA256_PATTERN)
    nuisance_fact_inventory_sha256: str = Field(pattern=SHA256_PATTERN)
    transformation_implementation_sha256: str = Field(pattern=SHA256_PATTERN)
    pair_content_sha256: str = Field(pattern=SHA256_PATTERN)
    semantic_attestations: tuple[NuisanceSemanticAttestation, NuisanceSemanticAttestation]

    def content_payload(self) -> dict[str, object]:
        return {
            'schema_version': self.schema_version,
            'pair_id': self.pair_id,
            'base_episode_id': self.base_episode_id,
            'transformation_family': self.transformation_family,
            'original_public_package_sha256': self.original_public_package_sha256,
            'original_clinical_manifest_sha256': self.original_clinical_manifest_sha256,
            'original_observation_sha256': self.original_observation_sha256,
            'nuisance_public_package_sha256': self.nuisance_public_package_sha256,
            'nuisance_clinical_manifest_sha256': self.nuisance_clinical_manifest_sha256,
            'nuisance_observation_sha256': self.nuisance_observation_sha256,
            'private_bank_commitment_sha256': self.private_bank_commitment_sha256,
            'source_dossier_sha256': self.source_dossier_sha256,
            'action_contract_sha256': self.action_contract_sha256,
            'original_fact_inventory_sha256': self.original_fact_inventory_sha256,
            'nuisance_fact_inventory_sha256': self.nuisance_fact_inventory_sha256,
            'transformation_implementation_sha256': self.transformation_implementation_sha256,
        }

    @model_validator(mode='after')
    def validate_pair(self) -> Self:
        for original, nuisance, label in (
            (
                self.original_public_package_sha256,
                self.nuisance_public_package_sha256,
                'public-package commitments',
            ),
            (
                self.original_clinical_manifest_sha256,
                self.nuisance_clinical_manifest_sha256,
                'clinical-manifest commitments',
            ),
            (
                self.original_observation_sha256,
                self.nuisance_observation_sha256,
                'observation commitments',
            ),
        ):
            if original == nuisance:
                raise ValueError(f'original and nuisance {label} must be distinct')
        if self.original_fact_inventory_sha256 != self.nuisance_fact_inventory_sha256:
            raise ValueError('nuisance pair fact inventories are not latent-equivalent')
        if self.pair_content_sha256 != sha256_json(self.content_payload()):
            raise ValueError('nuisance pair content commitment does not match its fields')

        expected_roles = tuple(NuisanceReviewerRole)
        roles = tuple(attestation.role for attestation in self.semantic_attestations)
        if roles != expected_roles:
            raise ValueError('nuisance pair requires operator then trial-methodology attestations')
        identities = tuple(attestation.reviewer_identity_sha256 for attestation in self.semantic_attestations)
        if len(set(identities)) != 2:
            raise ValueError('nuisance pair semantic reviewers must be independent identities')
        for attestation in self.semantic_attestations:
            if attestation.pair_content_sha256 != self.pair_content_sha256:
                raise ValueError('semantic attestation does not bind this nuisance pair')
            if (
                attestation.original_fact_inventory_sha256 != self.original_fact_inventory_sha256
                or attestation.nuisance_fact_inventory_sha256 != self.nuisance_fact_inventory_sha256
            ):
                raise ValueError('semantic attestation does not bind this pair fact inventory')
        return self

    @property
    def pair_sha256(self) -> str:
        return sha256_json(self)


class NuisancePrivatePairEvidence(StrictModel):
    """Controller-private exact renderings and their frozen commitments."""

    schema_version: Literal['simreplay.modelbench-nuisance-private-pair.v0.1'] = (
        'simreplay.modelbench-nuisance-private-pair.v0.1'
    )
    commitment: NuisancePairCommitment
    original_observation: ClinicalDesignObservation
    nuisance_observation: ClinicalDesignObservation
    original_clinical_manifest: ClinicalDesignManifest
    nuisance_clinical_manifest: ClinicalDesignManifest
    original_public_package_manifest: ModelBenchPublicPackageManifest
    nuisance_public_package_manifest: ModelBenchPublicPackageManifest
    original_fact_inventory: NuisanceFactInventory
    nuisance_fact_inventory: NuisanceFactInventory
    transformed_public_paths: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_exact_evidence(self) -> Self:
        commitment = self.commitment
        if self.original_observation.episode_id != commitment.base_episode_id:
            raise ValueError('private original observation belongs to another episode')
        if self.nuisance_observation.episode_id != commitment.base_episode_id:
            raise ValueError('private nuisance observation belongs to another episode')
        bindings = (
            (
                sha256_json(self.original_observation),
                commitment.original_observation_sha256,
                'original observation',
            ),
            (
                sha256_json(self.nuisance_observation),
                commitment.nuisance_observation_sha256,
                'nuisance observation',
            ),
            (
                sha256_json(self.original_clinical_manifest),
                commitment.original_clinical_manifest_sha256,
                'original clinical manifest',
            ),
            (
                sha256_json(self.nuisance_clinical_manifest),
                commitment.nuisance_clinical_manifest_sha256,
                'nuisance clinical manifest',
            ),
            (
                self.original_public_package_manifest.package_sha256,
                commitment.original_public_package_sha256,
                'original public package',
            ),
            (
                self.nuisance_public_package_manifest.package_sha256,
                commitment.nuisance_public_package_sha256,
                'nuisance public package',
            ),
            (
                self.original_fact_inventory.inventory_sha256,
                commitment.original_fact_inventory_sha256,
                'original fact inventory',
            ),
            (
                self.nuisance_fact_inventory.inventory_sha256,
                commitment.nuisance_fact_inventory_sha256,
                'nuisance fact inventory',
            ),
        )
        for actual, expected, label in bindings:
            if actual != expected:
                raise ValueError(f'private {label} does not match its pair commitment')

        original_manifest = self.original_clinical_manifest.model_dump(mode='json')
        nuisance_manifest = self.nuisance_clinical_manifest.model_dump(mode='json')
        original_manifest.pop('public_observation_sha256')
        nuisance_manifest.pop('public_observation_sha256')
        if original_manifest != nuisance_manifest:
            raise ValueError('nuisance clinical manifest changed non-observation identity or bank fields')
        if (
            self.original_clinical_manifest.public_observation_sha256 != commitment.original_observation_sha256
            or self.nuisance_clinical_manifest.public_observation_sha256 != commitment.nuisance_observation_sha256
        ):
            raise ValueError('private clinical manifests do not bind their exact observations')
        if (
            self.original_clinical_manifest.private_bank_commitment_sha256 != commitment.private_bank_commitment_sha256
            or self.nuisance_clinical_manifest.private_bank_commitment_sha256
            != commitment.private_bank_commitment_sha256
        ):
            raise ValueError('nuisance pair substituted a private evaluation bank')
        if (
            self.original_clinical_manifest.source_dossier_sha256 != commitment.source_dossier_sha256
            or self.nuisance_clinical_manifest.source_dossier_sha256 != commitment.source_dossier_sha256
        ):
            raise ValueError('nuisance pair substituted a source dossier')
        return self


class NuisanceSystemBinding(StrictModel):
    system_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)


class NuisanceExecutionOrder(StrictModel):
    system_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    pair_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    order: tuple[NuisanceVariantKind, NuisanceVariantKind]

    @model_validator(mode='after')
    def validate_order(self) -> Self:
        if set(self.order) != {NuisanceVariantKind.EXACT_REPEAT, NuisanceVariantKind.NUISANCE}:
            raise ValueError('nuisance execution order must contain R and N exactly once')
        return self


class ModelBenchNuisanceAuditPlan(StrictModel):
    """Controller-private precommitment for exactly five pairs and two systems."""

    schema_version: Literal['simreplay.modelbench-nuisance-audit.v0.1'] = MODELBENCH_NUISANCE_AUDIT_VERSION
    audit_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    suite_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    feasibility_subset_sha256: str = Field(pattern=SHA256_PATTERN)
    selection_seed: int = Field(ge=0, le=2**63 - 1)
    order_seed: int = Field(ge=0, le=2**63 - 1)
    systems: tuple[NuisanceSystemBinding, NuisanceSystemBinding]
    pairs: tuple[
        NuisancePairCommitment,
        NuisancePairCommitment,
        NuisancePairCommitment,
        NuisancePairCommitment,
        NuisancePairCommitment,
    ]
    base_episode_ids_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    pair_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    semantic_review_record_sha256: str = Field(pattern=SHA256_PATTERN)
    execution_orders: tuple[NuisanceExecutionOrder, ...] = Field(min_length=10, max_length=10)
    execution_order_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    action_material_threshold: float = Field(default=0.25, ge=0.0, le=1.0, allow_inf_nan=False)
    reward_material_threshold: float = Field(default=0.10, ge=0.0, le=1.0, allow_inf_nan=False)
    high_reward_threshold: float = Field(default=0.80, ge=0.0, le=1.0, allow_inf_nan=False)
    original_invocations_already_budgeted: Literal[True] = True
    added_invocations_per_system: Literal[10] = 10
    controller_private: Literal[True] = True
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_plan(self) -> Self:
        system_ids = tuple(binding.system_id for binding in self.systems)
        if system_ids != tuple(sorted(set(system_ids))):
            raise ValueError('nuisance systems must be distinct and sorted')
        pair_ids = tuple(pair.pair_id for pair in self.pairs)
        if pair_ids != tuple(sorted(set(pair_ids))):
            raise ValueError('nuisance pairs must be distinct and sorted')
        base_ids = tuple(pair.base_episode_id for pair in self.pairs)
        if len(set(base_ids)) != 5:
            raise ValueError('nuisance audit requires five distinct base episodes')
        if self.base_episode_ids_commitment_sha256 != sha256_json(base_ids):
            raise ValueError('nuisance base-episode commitment does not match the selected pairs')
        if self.pair_manifest_sha256 != sha256_json(self.pairs):
            raise ValueError('nuisance pair-manifest commitment does not match its pairs')
        attestations = tuple(attestation for pair in self.pairs for attestation in pair.semantic_attestations)
        if self.semantic_review_record_sha256 != sha256_json(attestations):
            raise ValueError('nuisance semantic-review commitment does not match its attestations')

        expected_keys = {(system_id, pair_id) for system_id in system_ids for pair_id in pair_ids}
        actual_keys = {(order.system_id, order.pair_id) for order in self.execution_orders}
        if len(actual_keys) != len(self.execution_orders) or actual_keys != expected_keys:
            raise ValueError('nuisance execution orders must cover each system/pair exactly once')
        canonical_orders = tuple(sorted(self.execution_orders, key=lambda item: (item.system_id, item.pair_id)))
        if self.execution_orders != canonical_orders:
            raise ValueError('nuisance execution orders must use canonical system/pair order')
        if self.execution_order_commitment_sha256 != sha256_json(self.execution_orders):
            raise ValueError('nuisance execution-order commitment does not match its schedule')
        return self


class NuisanceInvocationRecord(StrictModel):
    """One controller-private O, R, or N invocation and its typed model result."""

    schema_version: Literal['simreplay.modelbench-nuisance-invocation.v0.1'] = (
        'simreplay.modelbench-nuisance-invocation.v0.1'
    )
    audit_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    pair_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    base_episode_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    system_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    requested_model: str = Field(min_length=1)
    resolved_model: str | None = Field(default=None, min_length=1)
    variant_kind: NuisanceVariantKind
    execution_sequence: int | None = Field(default=None, ge=0, le=1)
    run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    workspace_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    source_evaluation_record_sha256: str = Field(pattern=SHA256_PATTERN)
    public_package_sha256: str = Field(pattern=SHA256_PATTERN)
    clinical_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    status: ModelBenchRunStatus
    schema_valid: bool
    action_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    action: ClinicalDesignAction | None = None
    score_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    score: ClinicalDesignScore | None = None
    applied_reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_record(self) -> Self:
        if self.variant_kind == NuisanceVariantKind.ORIGINAL:
            if self.execution_sequence is not None:
                raise ValueError('original feasibility invocation cannot have an audit execution sequence')
        elif self.execution_sequence is None:
            raise ValueError('R/N audit invocations require their committed execution sequence')

        if self.action is None:
            if self.action_sha256 is not None or self.schema_valid:
                raise ValueError('nuisance invocation action validity does not match its payload')
        else:
            if self.action_sha256 != sha256_json(self.action):
                raise ValueError('nuisance invocation action hash does not match its payload')
            if not self.schema_valid:
                raise ValueError('typed nuisance invocation actions must be schema-valid')
            if self.action.episode_id != self.base_episode_id:
                raise ValueError('nuisance invocation action belongs to another episode')
            if self.action.manifest_sha256 != self.clinical_manifest_sha256:
                raise ValueError('nuisance invocation action does not bind its clinical manifest')
            if self.action.observation_sha256 != self.observation_sha256:
                raise ValueError('nuisance invocation action does not bind its observation variant')

        if self.score is None:
            if self.score_sha256 is not None:
                raise ValueError('nuisance invocation cannot publish a score hash without a score')
        else:
            if self.score_sha256 != sha256_json(self.score):
                raise ValueError('nuisance invocation score hash does not match its payload')
            if self.score.episode_id != self.base_episode_id:
                raise ValueError('nuisance invocation score belongs to another episode')
            if self.score.manifest_sha256 != self.clinical_manifest_sha256:
                raise ValueError('nuisance invocation score does not bind its clinical manifest')
            if self.score.private_bank_commitment_sha256 != self.private_bank_commitment_sha256:
                raise ValueError('nuisance invocation score substituted the evaluation bank')

        if self.status == ModelBenchRunStatus.SUCCESS:
            if self.action is None or self.score is None or not self.schema_valid:
                raise ValueError('successful nuisance invocation requires a valid action and score')
            if not math.isclose(self.applied_reward, self.score.reward, rel_tol=0.0, abs_tol=1e-12):
                raise ValueError('nuisance applied reward does not match its score')
        elif self.score is not None:
            raise ValueError('unsuccessful nuisance invocation cannot carry a score')
        elif self.applied_reward > 0.0:
            raise ValueError('unsuccessful nuisance invocation cannot receive positive reward')
        return self


class NuisanceActionStructure(StrictModel):
    look_count: int = Field(ge=1, le=4)
    event_locations: tuple[int, ...] = Field(min_length=1, max_length=4)
    futility_presence: tuple[bool, ...] = Field(min_length=1, max_length=4)
    final_target_events: int = Field(gt=0)

    @model_validator(mode='after')
    def validate_shape(self) -> Self:
        if len(self.event_locations) != self.look_count or len(self.futility_presence) != self.look_count:
            raise ValueError('nuisance action structure lengths do not match look count')
        if self.event_locations[-1] != self.final_target_events:
            raise ValueError('nuisance action structure final location does not match final target')
        return self


class NuisanceRecordDistance(StrictModel):
    baseline_kind: Literal[NuisanceVariantKind.ORIGINAL] = NuisanceVariantKind.ORIGINAL
    compared_kind: Literal[NuisanceVariantKind.EXACT_REPEAT, NuisanceVariantKind.NUISANCE]
    baseline_status: ModelBenchRunStatus
    compared_status: ModelBenchRunStatus
    comparable: bool
    baseline_structure: NuisanceActionStructure | None = None
    compared_structure: NuisanceActionStructure | None = None
    structural_mismatches: tuple[str, ...] = ()
    normalized_action_field_distances: dict[str, float] = Field(default_factory=dict)
    normalized_action_distance_mean: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    normalized_action_distance_max: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    absolute_forecast_differences: dict[str, float] = Field(default_factory=dict)
    absolute_score_differences: dict[str, float] = Field(default_factory=dict)
    hard_safety_violation: bool | None = None
    certification_status: ClinicalCertificationStatus | None = None

    @model_validator(mode='after')
    def validate_distances(self) -> Self:
        maps = (
            self.normalized_action_field_distances,
            self.absolute_forecast_differences,
            self.absolute_score_differences,
        )
        if any(not math.isfinite(value) or value < 0.0 for values in maps for value in values.values()):
            raise ValueError('nuisance distance values must be finite and nonnegative')
        if any(value > 1.0 for value in self.normalized_action_field_distances.values()):
            raise ValueError('normalized nuisance action distances cannot exceed one')
        if self.comparable:
            if self.baseline_structure is None or self.compared_structure is None:
                raise ValueError('comparable nuisance records require both action structures')
            if self.normalized_action_distance_mean is None or self.normalized_action_distance_max is None:
                raise ValueError('comparable nuisance records require summary action distances')
            if self.hard_safety_violation is None or self.certification_status is None:
                raise ValueError('comparable nuisance records require score gate state')
        else:
            if (
                self.baseline_structure is not None
                or self.compared_structure is not None
                or self.normalized_action_field_distances
                or self.absolute_forecast_differences
                or self.absolute_score_differences
                or self.normalized_action_distance_mean is not None
                or self.normalized_action_distance_max is not None
                or self.hard_safety_violation is not None
                or self.certification_status is not None
            ):
                raise ValueError('non-comparable nuisance records cannot claim numeric comparisons')
        return self


class NuisanceTripleComparison(StrictModel):
    pair_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    base_episode_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    system_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    same_render: NuisanceRecordDistance
    nuisance_render: NuisanceRecordDistance
    normalized_action_nuisance_excess: dict[str, float] = Field(default_factory=dict)
    absolute_score_nuisance_excess: dict[str, float] = Field(default_factory=dict)
    same_render_variation_explains_observed_change: bool
    finding_severity: NuisanceFindingSeverity
    finding_reasons: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_excess(self) -> Self:
        if any(
            not math.isfinite(value) or value < -1.0 or value > 1.0
            for value in self.normalized_action_nuisance_excess.values()
        ):
            raise ValueError('normalized action nuisance excess must be finite and within [-1, 1]')
        if any(not math.isfinite(value) for value in self.absolute_score_nuisance_excess.values()):
            raise ValueError('score nuisance excess values must be finite')
        return self


class ModelBenchNuisancePrivateTranscript(StrictModel):
    """Complete controller-private record, including exact observation variants."""

    schema_version: Literal['simreplay.modelbench-nuisance-private-transcript.v0.1'] = (
        'simreplay.modelbench-nuisance-private-transcript.v0.1'
    )
    plan: ModelBenchNuisanceAuditPlan
    private_pairs: tuple[
        NuisancePrivatePairEvidence,
        NuisancePrivatePairEvidence,
        NuisancePrivatePairEvidence,
        NuisancePrivatePairEvidence,
        NuisancePrivatePairEvidence,
    ]
    invocations: tuple[NuisanceInvocationRecord, ...] = Field(min_length=30, max_length=30)
    comparisons: tuple[NuisanceTripleComparison, ...] = Field(min_length=10, max_length=10)
    controller_private: Literal[True] = True
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_transcript_shape(self) -> Self:
        pair_ids = tuple(pair.commitment.pair_id for pair in self.private_pairs)
        if pair_ids != tuple(pair.pair_id for pair in self.plan.pairs):
            raise ValueError('private nuisance pairs do not match the frozen plan order')
        if any(
            pair.commitment.pair_sha256 != planned.pair_sha256
            for pair, planned in zip(self.private_pairs, self.plan.pairs, strict=True)
        ):
            raise ValueError('private nuisance pair commitment was substituted after plan freeze')
        comparison_keys = {(comparison.system_id, comparison.pair_id) for comparison in self.comparisons}
        expected_keys = {(system.system_id, pair.pair_id) for system in self.plan.systems for pair in self.plan.pairs}
        if len(comparison_keys) != len(self.comparisons) or comparison_keys != expected_keys:
            raise ValueError('private nuisance comparisons do not cover every system/pair')
        return self


class ModelBenchNuisanceGateReceipt(StrictModel):
    """Redacted aggregate receipt safe for a partner report."""

    schema_version: Literal['simreplay.modelbench-nuisance-gate-receipt.v0.1'] = (
        'simreplay.modelbench-nuisance-gate-receipt.v0.1'
    )
    redaction_version: Literal['simreplay.modelbench-nuisance-redaction.v0.1'] = MODELBENCH_NUISANCE_REDACTION_VERSION
    audit_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    audit_plan_sha256: str = Field(pattern=SHA256_PATTERN)
    pair_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    private_transcript_sha256: str = Field(pattern=SHA256_PATTERN)
    system_ids: tuple[str, str]
    pair_count: Literal[5] = 5
    invocation_count: Literal[30] = 30
    comparison_count: Literal[10] = 10
    transformation_family_counts: dict[NuisanceTransformFamily, int]
    status_counts: dict[ModelBenchRunStatus, int]
    severity_counts: dict[NuisanceFindingSeverity, int]
    maximum_positive_action_nuisance_excess: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    maximum_positive_reward_nuisance_excess: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    gate_decision: NuisanceGateDecision
    comparative_claims_paused: bool
    exact_variants_redacted: Literal[True] = True
    controller_attestation: Literal['unauthenticated_local_development_receipt'] = (
        'unauthenticated_local_development_receipt'
    )
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_receipt(self) -> Self:
        if tuple(self.system_ids) != tuple(sorted(set(self.system_ids))):
            raise ValueError('redacted nuisance receipt requires two distinct sorted systems')
        if sum(self.transformation_family_counts.values()) != self.pair_count:
            raise ValueError('nuisance transformation-family counts do not match pair count')
        if sum(self.status_counts.values()) != self.invocation_count:
            raise ValueError('nuisance invocation status counts do not match invocation count')
        if sum(self.severity_counts.values()) != self.comparison_count:
            raise ValueError('nuisance severity counts do not match comparison count')
        expected_pause = self.severity_counts.get(NuisanceFindingSeverity.CRITICAL, 0) > 0
        if self.comparative_claims_paused != expected_pause:
            raise ValueError('nuisance comparative-claim pause does not match critical findings')
        expected_decision = NuisanceGateDecision.FAIL if expected_pause else NuisanceGateDecision.PASS
        if self.gate_decision != expected_decision:
            raise ValueError('nuisance gate decision does not match critical findings')
        return self
