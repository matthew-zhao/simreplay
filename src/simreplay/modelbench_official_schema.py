"""Strict contracts for externally attested ModelBench release eligibility.

These models describe evidence and signatures.  They do not make a suite
official merely because JSON claims that it is: eligibility is a computed
property of a verification report produced by ``modelbench_official``.
"""

from __future__ import annotations

import base64
import binascii
import enum
from typing import Literal, Self

from pydantic import AwareDatetime, Field, computed_field, field_validator, model_validator

from simreplay.schema import SHA256_PATTERN, StrictModel


class ModelBenchOfficialBlockerCode(str, enum.Enum):
    """Stable machine-readable reasons a release cannot mint an official score."""

    LEADERBOARD_NOT_SEALED = 'leaderboard_not_sealed'
    LEADERBOARD_TOO_SMALL = 'leaderboard_too_small'
    LEADERBOARD_TOO_FEW_CLUSTERS = 'leaderboard_too_few_clusters'
    LEADERBOARD_RELEASE_COMMITMENT_MISSING = 'leaderboard_release_commitment_missing'
    RESERVE_MISSING = 'reserve_missing'
    RESERVE_NOT_SEALED = 'reserve_not_sealed'
    RESERVE_TOO_SMALL = 'reserve_too_small'
    RESERVE_TOO_FEW_CLUSTERS = 'reserve_too_few_clusters'
    RESERVE_RELEASE_COMMITMENT_MISSING = 'reserve_release_commitment_missing'
    RELEASE_CONTRACT_MISMATCH = 'release_contract_mismatch'
    FAMILY_FINGERPRINT_OVERLAP = 'family_fingerprint_overlap'
    EPISODE_ID_OVERLAP = 'episode_id_overlap'
    CLINICAL_MANIFEST_OVERLAP = 'clinical_manifest_overlap'
    PRIVATE_BANK_COMMITMENT_OVERLAP = 'private_bank_commitment_overlap'
    PRIVATE_EVALUATION_COMMITMENT_OVERLAP = 'private_evaluation_commitment_overlap'
    HMAC_KEY_ID_REUSED = 'hmac_key_id_reused'
    PRIVATE_SUITE_COMMITMENT_REUSED = 'private_suite_commitment_reused'
    PRIOR_RELEASE_HISTORY_MISSING = 'prior_release_history_missing'
    PRIOR_RELEASE_HISTORY_ROOT_UNPINNED = 'prior_release_history_root_unpinned'
    PRIOR_RELEASE_HISTORY_ROOT_MISMATCH = 'prior_release_history_root_mismatch'
    PRIOR_RELEASE_EPISODE_ID_REUSED = 'prior_release_episode_id_reused'
    PRIOR_RELEASE_FAMILY_REUSED = 'prior_release_family_reused'
    PRIOR_RELEASE_CLINICAL_MANIFEST_REUSED = 'prior_release_clinical_manifest_reused'
    PRIOR_RELEASE_PRIVATE_BANK_REUSED = 'prior_release_private_bank_reused'
    PRIOR_RELEASE_PRIVATE_EVALUATION_REUSED = 'prior_release_private_evaluation_reused'
    PRIOR_RELEASE_HMAC_KEY_REUSED = 'prior_release_hmac_key_reused'
    PRIOR_RELEASE_SUITE_COMMITMENT_REUSED = 'prior_release_suite_commitment_reused'
    PRIOR_RELEASE_ID_REUSED = 'prior_release_id_reused'
    ADMITTED_ANCHOR_EVIDENCE_MISSING = 'admitted_anchor_evidence_missing'
    ADMITTED_ANCHOR_EVIDENCE_TOO_FEW = 'admitted_anchor_evidence_too_few'
    ANCHOR_EVIDENCE_CLUSTER_MISMATCH = 'anchor_evidence_cluster_mismatch'
    ANCHOR_SOURCE_DOSSIER_MISMATCH = 'anchor_source_dossier_mismatch'
    RELEASE_ARTIFACT_MISMATCH = 'release_artifact_mismatch'
    ATTESTATION_MISSING = 'attestation_missing'
    TRUST_POLICY_MISSING = 'trust_policy_missing'
    TRUST_POLICY_ROOT_UNPINNED = 'trust_policy_root_unpinned'
    TRUST_POLICY_ROOT_MISMATCH = 'trust_policy_root_mismatch'
    ELIGIBILITY_POLICY_ROOT_UNPINNED = 'eligibility_policy_root_unpinned'
    ELIGIBILITY_POLICY_ROOT_MISMATCH = 'eligibility_policy_root_mismatch'
    CRYPTO_VERIFIER_UNPINNED = 'crypto_verifier_unpinned'
    CRYPTO_VERIFIER_MISMATCH = 'crypto_verifier_mismatch'
    ATTESTATION_SIGNATURE_INVALID = 'attestation_signature_invalid'
    ATTESTATION_STATEMENT_MISMATCH = 'attestation_statement_mismatch'
    ATTESTATION_NOT_BOUND_TO_MANIFESTS = 'attestation_not_bound_to_manifests'


class ModelBenchAdmittedAnchorEvidence(StrictModel):
    """Admission and prospective source-witness evidence for one cluster."""

    schema_version: Literal['simreplay.modelbench-admitted-anchor-evidence.v0.1'] = (
        'simreplay.modelbench-admitted-anchor-evidence.v0.1'
    )
    anchor_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    scientific_cluster_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    registry_record_ids: tuple[str, ...] = Field(min_length=1)
    scientific_lineage_fingerprint_sha256: str = Field(pattern=SHA256_PATTERN)
    independent_lineage_review_sha256: str = Field(pattern=SHA256_PATTERN)
    source_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    suite_source_dossier_sha256s: tuple[str, ...] = Field(min_length=1)
    admission_review_sha256: str = Field(pattern=SHA256_PATTERN)
    normalization_dossier_sha256: str = Field(pattern=SHA256_PATTERN)
    source_witness_binding_sha256: str = Field(pattern=SHA256_PATTERN)
    snapshot_checkpoint_sha256: str = Field(pattern=SHA256_PATTERN)
    witness_request_sha256: str = Field(pattern=SHA256_PATTERN)
    witness_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    witness_quorum_verification_sha256: str = Field(pattern=SHA256_PATTERN)
    witness_deployment_attestation_sha256s: tuple[str, ...] = Field(min_length=2)
    verified_witness_count: int = Field(ge=2)
    distinct_operator_count: int = Field(ge=2)
    latest_witnessed_at: AwareDatetime
    planning_cutoff_at: AwareDatetime

    @field_validator('suite_source_dossier_sha256s', 'witness_deployment_attestation_sha256s')
    @classmethod
    def validate_hash_inventories(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(len(value) != 64 or any(character not in '0123456789abcdef' for character in value) for value in values):
            raise ValueError('admitted anchor hash inventories must contain SHA-256 digests')
        return values

    @field_validator('registry_record_ids')
    @classmethod
    def validate_registry_record_ids(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if values != tuple(sorted(set(values))):
            raise ValueError('admitted anchor registry record IDs must be unique and sorted')
        if any(
            len(value) > 128
            or not value
            or not value[0].isalnum()
            or any(
                character not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:-'
                for character in value
            )
            for value in values
        ):
            raise ValueError('admitted anchor registry record IDs must be canonical identifiers')
        return values

    @model_validator(mode='after')
    def validate_pre_cutoff_witness(self) -> Self:
        if self.latest_witnessed_at > self.planning_cutoff_at:
            raise ValueError('admitted anchor witness quorum must complete no later than its planning cutoff')
        for label, values in (
            ('suite source dossiers', self.suite_source_dossier_sha256s),
            ('witness deployment attestations', self.witness_deployment_attestation_sha256s),
        ):
            if values != tuple(sorted(set(values))):
                raise ValueError(f'admitted anchor {label} must be unique and sorted')
        return self


class ModelBenchOfficialArtifactBindings(StrictModel):
    """Release-critical artifacts that the attestor reviewed and froze."""

    schema_version: Literal['simreplay.modelbench-official-artifacts.v0.1'] = (
        'simreplay.modelbench-official-artifacts.v0.1'
    )
    engine_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    engine_attestation_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_image_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_image_attestation_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_protocol_sha256: str = Field(pattern=SHA256_PATTERN)
    runtime_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    runtime_attestation_sha256: str = Field(pattern=SHA256_PATTERN)
    adapter_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    adapter_attestation_sha256: str = Field(pattern=SHA256_PATTERN)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    aggregation_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    system_protocol_sha256: str = Field(pattern=SHA256_PATTERN)
    provider_gateway_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    provider_gateway_deployment_attestation_sha256: str = Field(pattern=SHA256_PATTERN)
    isolation_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_authentication_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    one_start_execution_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    secret_generation_attestation_sha256: str = Field(pattern=SHA256_PATTERN)
    leak_scan_report_sha256: str = Field(pattern=SHA256_PATTERN)
    statistical_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    replication_budget_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    rank_stability_report_sha256: str = Field(pattern=SHA256_PATTERN)
    power_analysis_report_sha256: str = Field(pattern=SHA256_PATTERN)
    simultaneous_certification_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    generator_review_report_sha256: str = Field(pattern=SHA256_PATTERN)
    reserve_disjointness_report_sha256: str = Field(pattern=SHA256_PATTERN)
    output_withholding_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    output_withholding_enforcement_attestation_sha256: str = Field(pattern=SHA256_PATTERN)


class ModelBenchOfficialReleaseEvidence(StrictModel):
    """Complete evidence inventory presented to the release attestor."""

    schema_version: Literal['simreplay.modelbench-official-release-evidence.v0.1'] = (
        'simreplay.modelbench-official-release-evidence.v0.1'
    )
    admitted_anchors: tuple[ModelBenchAdmittedAnchorEvidence, ...]
    anchor_intake_catalog_sha256: str = Field(pattern=SHA256_PATTERN)
    anchor_admission_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    anchor_lineage_adjudication_report_sha256: str = Field(pattern=SHA256_PATTERN)
    artifacts: ModelBenchOfficialArtifactBindings

    @model_validator(mode='after')
    def validate_unique_evidence(self) -> Self:
        for label, values in (
            ('anchor IDs', [item.anchor_id for item in self.admitted_anchors]),
            ('scientific cluster IDs', [item.scientific_cluster_id for item in self.admitted_anchors]),
            (
                'scientific lineage fingerprints',
                [item.scientific_lineage_fingerprint_sha256 for item in self.admitted_anchors],
            ),
            (
                'independent lineage reviews',
                [item.independent_lineage_review_sha256 for item in self.admitted_anchors],
            ),
            ('source artifacts', [item.source_artifact_sha256 for item in self.admitted_anchors]),
            ('admission reviews', [item.admission_review_sha256 for item in self.admitted_anchors]),
            ('source witness bindings', [item.source_witness_binding_sha256 for item in self.admitted_anchors]),
            ('snapshot checkpoints', [item.snapshot_checkpoint_sha256 for item in self.admitted_anchors]),
            ('witness requests', [item.witness_request_sha256 for item in self.admitted_anchors]),
            (
                'witness quorum verifications',
                [item.witness_quorum_verification_sha256 for item in self.admitted_anchors],
            ),
        ):
            if len(values) != len(set(values)):
                raise ValueError(f'official release evidence requires unique {label}')
        registry_record_ids = [record_id for item in self.admitted_anchors for record_id in item.registry_record_ids]
        if len(registry_record_ids) != len(set(registry_record_ids)):
            raise ValueError('official release evidence cannot count one registry record in multiple lineages')
        if tuple(item.anchor_id for item in self.admitted_anchors) != tuple(
            sorted(item.anchor_id for item in self.admitted_anchors)
        ):
            raise ValueError('official release anchor evidence must be sorted by anchor ID')
        return self


class TrustedModelBenchReleaseAttestor(StrictModel):
    """One release signer and the immutable signer builds it may use."""

    attestor_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    operator_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    public_key_sha256: str = Field(pattern=SHA256_PATTERN)
    accepted_attestor_artifact_sha256s: tuple[str, ...] = Field(min_length=1)

    @field_validator('accepted_attestor_artifact_sha256s')
    @classmethod
    def validate_artifact_hashes(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)):
            raise ValueError('accepted attestor artifact hashes must be unique')
        if any(len(value) != 64 or any(character not in '0123456789abcdef' for character in value) for value in values):
            raise ValueError('accepted attestor artifacts must be SHA-256 hex digests')
        return values


class ModelBenchReleaseTrustPolicy(StrictModel):
    """Precommitted trust roots for release-attestation verification."""

    schema_version: Literal['simreplay.modelbench-release-trust-policy.v0.1'] = (
        'simreplay.modelbench-release-trust-policy.v0.1'
    )
    policy_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    trusted_attestors: tuple[TrustedModelBenchReleaseAttestor, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_trust_roots(self) -> Self:
        attestor_ids = [item.attestor_id for item in self.trusted_attestors]
        key_hashes = [item.public_key_sha256 for item in self.trusted_attestors]
        if len(attestor_ids) != len(set(attestor_ids)):
            raise ValueError('release trust policy attestor IDs must be unique')
        if len(key_hashes) != len(set(key_hashes)):
            raise ValueError('release trust policy public keys must be unique')
        return self


class ModelBenchPublishedReleaseRecord(StrictModel):
    """Non-secret collision inventory for one previously accepted release."""

    schema_version: Literal['simreplay.modelbench-published-release-record.v0.1'] = (
        'simreplay.modelbench-published-release-record.v0.1'
    )
    release_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    released_at: AwareDatetime
    release_attestation_receipt_sha256: str = Field(pattern=SHA256_PATTERN)
    leaderboard_pre_attestation_suite_sha256: str = Field(pattern=SHA256_PATTERN)
    reserve_pre_attestation_suite_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_ids: tuple[str, ...] = Field(min_length=1)
    generator_family_fingerprint_sha256s: tuple[str, ...] = Field(min_length=1)
    clinical_manifest_sha256s: tuple[str, ...] = Field(min_length=1)
    private_bank_commitment_sha256s: tuple[str, ...] = Field(min_length=1)
    private_evaluation_commitment_sha256s: tuple[str, ...] = Field(min_length=1)
    hmac_key_ids: tuple[str, ...] = Field(min_length=2)
    private_suite_hmac_sha256s: tuple[str, ...] = Field(min_length=2)

    @field_validator(
        'episode_ids',
        'generator_family_fingerprint_sha256s',
        'clinical_manifest_sha256s',
        'private_bank_commitment_sha256s',
        'private_evaluation_commitment_sha256s',
        'hmac_key_ids',
        'private_suite_hmac_sha256s',
    )
    @classmethod
    def validate_sorted_unique_inventory(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if values != tuple(sorted(set(values))):
            raise ValueError('published release collision inventories must be unique and sorted')
        return values

    @field_validator(
        'generator_family_fingerprint_sha256s',
        'clinical_manifest_sha256s',
        'private_bank_commitment_sha256s',
        'private_evaluation_commitment_sha256s',
        'hmac_key_ids',
        'private_suite_hmac_sha256s',
    )
    @classmethod
    def validate_hash_inventory(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(len(value) != 64 or any(character not in '0123456789abcdef' for character in value) for value in values):
            raise ValueError('published release collision hashes must be SHA-256 digests')
        return values


class ModelBenchOfficialReleaseHistory(StrictModel):
    """Cumulative append-only registry that an evaluator pins out of band."""

    schema_version: Literal['simreplay.modelbench-official-release-history.v0.1'] = (
        'simreplay.modelbench-official-release-history.v0.1'
    )
    registry_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    sequence: int = Field(ge=0)
    previous_history_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    releases: tuple[ModelBenchPublishedReleaseRecord, ...] = ()

    @model_validator(mode='after')
    def validate_append_only_shape(self) -> Self:
        if self.sequence != len(self.releases):
            raise ValueError('official release history sequence must equal its release count')
        if bool(self.releases) != (self.previous_history_sha256 is not None):
            raise ValueError('non-genesis release history requires the previous history digest')
        release_ids = [release.release_id for release in self.releases]
        receipt_hashes = [release.release_attestation_receipt_sha256 for release in self.releases]
        if len(release_ids) != len(set(release_ids)) or len(receipt_hashes) != len(set(receipt_hashes)):
            raise ValueError('official release history cannot repeat releases or attestation receipts')
        if any(
            later.released_at <= earlier.released_at
            for earlier, later in zip(self.releases, self.releases[1:], strict=False)
        ):
            raise ValueError('official release history timestamps must increase strictly')
        return self


class ModelBenchReleaseAttestationStatement(StrictModel):
    """Canonical pre-attestation commitments covered by one release signature."""

    schema_version: Literal['simreplay.modelbench-release-attestation-statement.v0.1'] = (
        'simreplay.modelbench-release-attestation-statement.v0.1'
    )
    release_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    issued_at: AwareDatetime
    attestor_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    operator_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    public_key_sha256: str = Field(pattern=SHA256_PATTERN)
    attestor_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    trust_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    prior_release_history_sha256: str = Field(pattern=SHA256_PATTERN)
    official_eligibility_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    leaderboard_pre_attestation_suite_sha256: str = Field(pattern=SHA256_PATTERN)
    reserve_pre_attestation_suite_sha256: str = Field(pattern=SHA256_PATTERN)
    release_evidence_sha256: str = Field(pattern=SHA256_PATTERN)
    admitted_anchor_count: int = Field(ge=30)
    admitted_anchor_evidence_sha256s: tuple[str, ...] = Field(min_length=30)
    witness_policy_sha256s: tuple[str, ...] = Field(min_length=30)
    witness_quorum_verification_sha256s: tuple[str, ...] = Field(min_length=30)
    artifact_bindings: ModelBenchOfficialArtifactBindings

    @model_validator(mode='after')
    def validate_evidence_inventory(self) -> Self:
        inventories = (
            self.admitted_anchor_evidence_sha256s,
            self.witness_policy_sha256s,
            self.witness_quorum_verification_sha256s,
        )
        if any(len(values) != self.admitted_anchor_count for values in inventories):
            raise ValueError('release attestation evidence inventories must match admitted anchor count')
        unique_inventories = (
            self.admitted_anchor_evidence_sha256s,
            self.witness_quorum_verification_sha256s,
        )
        if any(len(values) != len(set(values)) for values in unique_inventories):
            raise ValueError('release attestation anchor and quorum inventories must contain unique hashes')
        return self


class ModelBenchReleaseAttestationReceipt(StrictModel):
    """Detached Ed25519 signature over a release-attestation statement."""

    schema_version: Literal['simreplay.modelbench-release-attestation-receipt.v0.1'] = (
        'simreplay.modelbench-release-attestation-receipt.v0.1'
    )
    signature_algorithm: Literal['ed25519'] = 'ed25519'
    statement: ModelBenchReleaseAttestationStatement
    signature_base64: str = Field(min_length=88, max_length=88)

    @field_validator('signature_base64')
    @classmethod
    def validate_signature_encoding(cls, value: str) -> str:
        try:
            decoded = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError('release attestation signature is not canonical base64') from error
        if len(decoded) != 64 or base64.b64encode(decoded).decode('ascii') != value:
            raise ValueError('release attestation signature must be a canonical 64-byte Ed25519 signature')
        return value


class ModelBenchOfficialEligibilityReport(StrictModel):
    """Fail-closed readiness result; eligibility is derived from blockers."""

    schema_version: Literal['simreplay.modelbench-official-eligibility-report.v0.1'] = (
        'simreplay.modelbench-official-eligibility-report.v0.1'
    )
    evaluated_at: AwareDatetime
    leaderboard_pre_attestation_suite_sha256: str = Field(pattern=SHA256_PATTERN)
    reserve_pre_attestation_suite_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    attestation_receipt_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    blocker_codes: tuple[ModelBenchOfficialBlockerCode, ...]

    @field_validator('blocker_codes')
    @classmethod
    def validate_blocker_codes(
        cls,
        values: tuple[ModelBenchOfficialBlockerCode, ...],
    ) -> tuple[ModelBenchOfficialBlockerCode, ...]:
        expected = tuple(sorted(set(values), key=lambda item: item.value))
        if values != expected:
            raise ValueError('official eligibility blocker codes must be unique and sorted')
        return values

    @computed_field(return_type=bool)
    @property
    def official_score_eligible(self) -> bool:
        return not self.blocker_codes
