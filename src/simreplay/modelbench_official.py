"""Fail-closed release-attestation and official-readiness verification.

This module intentionally stops at release eligibility.  It does not construct
sealed episodes, execute participant systems, aggregate an official score, or
substitute for genuinely independent witness operators.
"""

from __future__ import annotations

import base64
import stat
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime
from pathlib import Path

from simreplay.canonical import canonical_json_bytes, sha256_file, sha256_json
from simreplay.modelbench_official_schema import (
    ModelBenchOfficialBlockerCode,
    ModelBenchOfficialEligibilityReport,
    ModelBenchOfficialReleaseEvidence,
    ModelBenchOfficialReleaseHistory,
    ModelBenchPublishedReleaseRecord,
    ModelBenchReleaseAttestationReceipt,
    ModelBenchReleaseAttestationStatement,
    ModelBenchReleaseTrustPolicy,
    TrustedModelBenchReleaseAttestor,
)
from simreplay.modelbench_schema import ModelBenchSuiteManifest, ModelBenchTier
from simreplay.snapshot_witness import (
    SnapshotWitnessCryptoError,
    ed25519_public_key_sha256,
    resolve_openssl_executable,
)

_SIGNATURE_DOMAIN = b'simreplay.modelbench-release-attestation.v0.1\0'
_MINIMUM_LEADERBOARD_EPISODES = 1_000
_MINIMUM_RESERVE_EPISODES = 250
_MINIMUM_SCIENTIFIC_CLUSTERS = 30
_MINIMUM_ADMITTED_ANCHORS = 30
_VERIFIED_RELEASE_GUARD = object()


@dataclass(frozen=True, slots=True)
class VerifiedModelBenchOfficialRelease:
    """Process-local capability returned only by full release verification.

    It is intentionally not a Pydantic/JSON model. Persist the signed source
    artifacts and re-run verification instead of trusting serialized capability
    claims.
    """

    release_id: str
    verified_at: datetime
    eligibility_report: ModelBenchOfficialEligibilityReport
    release_attestation_receipt_sha256: str
    trust_policy_sha256: str
    prior_release_history_sha256: str
    _guard: object = dataclass_field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._guard is not _VERIFIED_RELEASE_GUARD or not self.eligibility_report.official_score_eligible:
            raise ValueError('verified official releases can only be created by the release verifier')

    @property
    def official_score_eligible(self) -> bool:
        return True


class ModelBenchOfficialReadinessError(ValueError):
    """Raised when a caller asks to sign or verify an ineligible release."""

    def __init__(self, blocker_codes: tuple[ModelBenchOfficialBlockerCode, ...]):
        self.blocker_codes = blocker_codes
        joined = ', '.join(code.value for code in blocker_codes)
        super().__init__(f'ModelBench official release is blocked: {joined}')


class ModelBenchReleaseAttestationError(ValueError):
    """Raised when a release signature or its trust binding is invalid."""


def modelbench_official_eligibility_policy() -> dict[str, object]:
    """Return the frozen rules whose hash is covered by every attestation."""

    return {
        'schema_version': 'simreplay.modelbench-official-eligibility-policy.v0.2',
        'leaderboard': {
            'tier': ModelBenchTier.SEALED_LEADERBOARD.value,
            'minimum_episode_count': _MINIMUM_LEADERBOARD_EPISODES,
            'minimum_scientific_cluster_count': _MINIMUM_SCIENTIFIC_CLUSTERS,
        },
        'reserve': {
            'tier': ModelBenchTier.SEALED_RESERVE.value,
            'minimum_episode_count': _MINIMUM_RESERVE_EPISODES,
            'minimum_scientific_cluster_count': _MINIMUM_SCIENTIFIC_CLUSTERS,
            'may_mint_direct_score': False,
        },
        'minimum_admitted_anchor_count': _MINIMUM_ADMITTED_ANCHORS,
        'anchor_admission': {
            'suite_cluster_inventory_must_match_exactly': True,
            'suite_source_dossier_inventory_must_match_exactly': True,
            'unique_registry_records_across_lineages': True,
            'unique_lineage_fingerprint_source_and_review_per_anchor': True,
            'minimum_distinct_witness_operators_per_anchor': 2,
            'latest_witness_must_not_follow_planning_cutoff': True,
        },
        'required_cross_release_disjointness': (
            'episode_id',
            'generator_family_fingerprint_sha256',
            'clinical_manifest_sha256',
            'private_bank_commitment_sha256',
            'private_evaluation_commitment_sha256',
            'hmac_key_id',
            'private_suite_hmac_sha256',
        ),
        'prior_release_history': {
            'required': True,
            'trust_root': 'immutable_out_of_band_sha256',
            'append_only': True,
            'reject_all_current_suite_collisions_against_every_prior_record': True,
        },
        'release_chronology': {'attestation_must_not_predate_latest_witness': True},
        'required_evidence': (
            'prospective source-witness binding and independent deployment attestations',
            'engine, evaluator, runtime, and adapter artifact attestations',
            'credential-terminating provider-gateway deployment attestation',
            'evaluator authentication and one-start isolation policies',
            'private secret-generation attestation',
            'leak scan and independently reviewed generator report',
            'pilot-derived replication budget, rank stability, power, and simultaneous certification evidence',
            'reserve-disjointness report',
            'output-withholding policy and enforcement attestation',
        ),
        'eligibility_source': 'verified_ed25519_release_attestation_not_caller_boolean',
        'opaque_artifact_digest_trust_boundary': 'authorized_release_attestor_review',
    }


def modelbench_pre_attestation_suite_commitment(suite: ModelBenchSuiteManifest) -> str:
    """Hash a suite with its eventual attestation hash and claim normalized away.

    The release signature covers this commitment.  The signature receipt hash can
    then be embedded in the final manifest without creating a circular hash.
    """

    return sha256_json(_normalized_pre_attestation_suite(suite))


def audit_modelbench_official_release(
    leaderboard: ModelBenchSuiteManifest,
    *,
    reserve: ModelBenchSuiteManifest | None = None,
    evidence: ModelBenchOfficialReleaseEvidence | None = None,
    attestation: ModelBenchReleaseAttestationReceipt | None = None,
    trust_policy: ModelBenchReleaseTrustPolicy | None = None,
    prior_release_history: ModelBenchOfficialReleaseHistory | None = None,
    public_key_paths: Mapping[str, Path] | None = None,
    expected_trust_policy_sha256: str | None = None,
    expected_eligibility_policy_sha256: str | None = None,
    expected_prior_release_history_sha256: str | None = None,
    expected_openssl_sha256: str | None = None,
    evaluated_at: datetime,
    openssl_executable: Path | None = None,
) -> ModelBenchOfficialEligibilityReport:
    """Return all detected release blockers without trusting a claimed boolean."""

    blockers = _collect_pre_attestation_blockers(leaderboard, reserve, evidence, prior_release_history)
    local_eligibility_policy_sha256 = sha256_json(modelbench_official_eligibility_policy())
    if expected_eligibility_policy_sha256 is None:
        blockers.add(ModelBenchOfficialBlockerCode.ELIGIBILITY_POLICY_ROOT_UNPINNED)
    elif local_eligibility_policy_sha256 != expected_eligibility_policy_sha256:
        blockers.add(ModelBenchOfficialBlockerCode.ELIGIBILITY_POLICY_ROOT_MISMATCH)
    if prior_release_history is None:
        blockers.add(ModelBenchOfficialBlockerCode.PRIOR_RELEASE_HISTORY_MISSING)
    elif expected_prior_release_history_sha256 is None:
        blockers.add(ModelBenchOfficialBlockerCode.PRIOR_RELEASE_HISTORY_ROOT_UNPINNED)
    elif sha256_json(prior_release_history) != expected_prior_release_history_sha256:
        blockers.add(ModelBenchOfficialBlockerCode.PRIOR_RELEASE_HISTORY_ROOT_MISMATCH)
    if attestation is None:
        blockers.add(ModelBenchOfficialBlockerCode.ATTESTATION_MISSING)
    else:
        if prior_release_history is not None and attestation.statement.release_id in {
            release.release_id for release in prior_release_history.releases
        }:
            blockers.add(ModelBenchOfficialBlockerCode.PRIOR_RELEASE_ID_REUSED)
        if trust_policy is None:
            blockers.add(ModelBenchOfficialBlockerCode.TRUST_POLICY_MISSING)
        else:
            if expected_trust_policy_sha256 is None:
                blockers.add(ModelBenchOfficialBlockerCode.TRUST_POLICY_ROOT_UNPINNED)
            elif sha256_json(trust_policy) != expected_trust_policy_sha256:
                blockers.add(ModelBenchOfficialBlockerCode.TRUST_POLICY_ROOT_MISMATCH)
            if expected_openssl_sha256 is None:
                blockers.add(ModelBenchOfficialBlockerCode.CRYPTO_VERIFIER_UNPINNED)
            else:
                try:
                    crypto_verifier = resolve_openssl_executable(openssl_executable)
                except SnapshotWitnessCryptoError:
                    blockers.add(ModelBenchOfficialBlockerCode.CRYPTO_VERIFIER_MISMATCH)
                else:
                    if sha256_file(crypto_verifier) != expected_openssl_sha256:
                        blockers.add(ModelBenchOfficialBlockerCode.CRYPTO_VERIFIER_MISMATCH)
            try:
                _verify_attestation_signature(
                    attestation,
                    trust_policy,
                    public_key_paths=public_key_paths or {},
                    verified_at=evaluated_at,
                    openssl_executable=openssl_executable,
                    expected_openssl_sha256=expected_openssl_sha256,
                )
            except ModelBenchReleaseAttestationError:
                blockers.add(ModelBenchOfficialBlockerCode.ATTESTATION_SIGNATURE_INVALID)

        if reserve is not None and evidence is not None:
            try:
                _require_statement_matches_release(
                    attestation.statement,
                    leaderboard,
                    reserve,
                    evidence,
                    prior_release_history,
                )
            except ModelBenchReleaseAttestationError:
                blockers.add(ModelBenchOfficialBlockerCode.ATTESTATION_STATEMENT_MISMATCH)

        if not _attestation_is_bound_to_manifests(attestation, leaderboard, reserve):
            blockers.add(ModelBenchOfficialBlockerCode.ATTESTATION_NOT_BOUND_TO_MANIFESTS)

    ordered = tuple(sorted(blockers, key=lambda item: item.value))
    return ModelBenchOfficialEligibilityReport(
        evaluated_at=evaluated_at,
        leaderboard_pre_attestation_suite_sha256=modelbench_pre_attestation_suite_commitment(leaderboard),
        reserve_pre_attestation_suite_sha256=(
            modelbench_pre_attestation_suite_commitment(reserve) if reserve is not None else None
        ),
        attestation_receipt_sha256=sha256_json(attestation) if attestation is not None else None,
        blocker_codes=ordered,
    )


def build_modelbench_release_attestation_statement(
    *,
    release_id: str,
    leaderboard: ModelBenchSuiteManifest,
    reserve: ModelBenchSuiteManifest,
    evidence: ModelBenchOfficialReleaseEvidence,
    trust_policy: ModelBenchReleaseTrustPolicy,
    prior_release_history: ModelBenchOfficialReleaseHistory,
    attestor_id: str,
    public_key_path: Path,
    attestor_artifact_sha256: str,
    issued_at: datetime,
    openssl_executable: Path | None = None,
) -> ModelBenchReleaseAttestationStatement:
    """Build a signable statement only after every pre-attestation gate passes."""

    _require_unattested_manifests(leaderboard, reserve)
    blockers = _collect_pre_attestation_blockers(leaderboard, reserve, evidence, prior_release_history)
    if blockers:
        raise ModelBenchOfficialReadinessError(tuple(sorted(blockers, key=lambda item: item.value)))
    if release_id in {release.release_id for release in prior_release_history.releases}:
        raise ModelBenchReleaseAttestationError('release ID already exists in the pinned release history')
    latest_witnessed_at = max(anchor.latest_witnessed_at for anchor in evidence.admitted_anchors)
    if issued_at < latest_witnessed_at:
        raise ModelBenchReleaseAttestationError('release attestation cannot predate its latest witness evidence')
    attestor = _trusted_attestor(trust_policy, attestor_id)
    public_key = _validated_key_path(public_key_path, private=False)
    try:
        public_key_sha256 = ed25519_public_key_sha256(
            public_key,
            openssl_executable=openssl_executable,
        )
    except SnapshotWitnessCryptoError as error:
        raise ModelBenchReleaseAttestationError('release attestor public key is invalid') from error
    if public_key_sha256 != attestor.public_key_sha256:
        raise ModelBenchReleaseAttestationError('release attestor public key does not match the trust policy')
    if attestor_artifact_sha256 not in attestor.accepted_attestor_artifact_sha256s:
        raise ModelBenchReleaseAttestationError('release attestor artifact is not accepted by the trust policy')

    anchors = evidence.admitted_anchors
    return ModelBenchReleaseAttestationStatement(
        release_id=release_id,
        issued_at=issued_at,
        attestor_id=attestor.attestor_id,
        operator_id=attestor.operator_id,
        public_key_sha256=public_key_sha256,
        attestor_artifact_sha256=attestor_artifact_sha256,
        trust_policy_sha256=sha256_json(trust_policy),
        prior_release_history_sha256=sha256_json(prior_release_history),
        official_eligibility_policy_sha256=sha256_json(modelbench_official_eligibility_policy()),
        leaderboard_pre_attestation_suite_sha256=modelbench_pre_attestation_suite_commitment(leaderboard),
        reserve_pre_attestation_suite_sha256=modelbench_pre_attestation_suite_commitment(reserve),
        release_evidence_sha256=sha256_json(evidence),
        admitted_anchor_count=len(anchors),
        admitted_anchor_evidence_sha256s=tuple(sha256_json(anchor) for anchor in anchors),
        witness_policy_sha256s=tuple(anchor.witness_policy_sha256 for anchor in anchors),
        witness_quorum_verification_sha256s=tuple(anchor.witness_quorum_verification_sha256 for anchor in anchors),
        artifact_bindings=evidence.artifacts,
    )


def sign_modelbench_release_attestation(
    statement: ModelBenchReleaseAttestationStatement,
    *,
    private_key_path: Path,
    public_key_path: Path,
    openssl_executable: Path | None = None,
) -> ModelBenchReleaseAttestationReceipt:
    """Sign one canonical statement with its declared Ed25519 key."""

    try:
        executable = resolve_openssl_executable(openssl_executable)
    except SnapshotWitnessCryptoError as error:
        raise ModelBenchReleaseAttestationError('OpenSSL 3 with Ed25519 support is required') from error
    private_key = _validated_key_path(private_key_path, private=True)
    public_key = _validated_key_path(public_key_path, private=False)
    try:
        observed_key_sha256 = ed25519_public_key_sha256(public_key, openssl_executable=executable)
    except SnapshotWitnessCryptoError as error:
        raise ModelBenchReleaseAttestationError('release attestor public key is invalid') from error
    if observed_key_sha256 != statement.public_key_sha256:
        raise ModelBenchReleaseAttestationError('release statement is bound to a different public key')

    signed_bytes = _SIGNATURE_DOMAIN + canonical_json_bytes(statement)
    with tempfile.TemporaryDirectory(prefix='simreplay-release-sign-') as directory:
        root = Path(directory)
        message_path = root / 'statement.bin'
        signature_path = root / 'signature.bin'
        message_path.write_bytes(signed_bytes)
        _run_openssl(
            executable,
            (
                'pkeyutl',
                '-sign',
                '-inkey',
                str(private_key),
                '-rawin',
                '-in',
                str(message_path),
                '-out',
                str(signature_path),
            ),
        )
        signature = signature_path.read_bytes()
    if len(signature) != 64:
        raise ModelBenchReleaseAttestationError('OpenSSL returned a non-Ed25519 release signature')
    receipt = ModelBenchReleaseAttestationReceipt(
        statement=statement,
        signature_base64=base64.b64encode(signature).decode('ascii'),
    )
    _verify_raw_signature(receipt, public_key, executable)
    return receipt


def bind_modelbench_release_attestation(
    leaderboard: ModelBenchSuiteManifest,
    reserve: ModelBenchSuiteManifest,
    attestation: ModelBenchReleaseAttestationReceipt,
) -> tuple[ModelBenchSuiteManifest, ModelBenchSuiteManifest]:
    """Derive final manifests by binding the receipt hash after signing."""

    if leaderboard.official_score_eligible or reserve.official_score_eligible:
        raise ModelBenchReleaseAttestationError('pre-attestation manifests cannot already claim official eligibility')
    for suite in (leaderboard, reserve):
        if suite.release_commitment is None:
            raise ModelBenchReleaseAttestationError('pre-attestation sealed suites require release commitments')
        if suite.release_commitment.release_attestation_sha256 is not None:
            raise ModelBenchReleaseAttestationError('pre-attestation suite already contains an attestation hash')
    if attestation.statement.leaderboard_pre_attestation_suite_sha256 != modelbench_pre_attestation_suite_commitment(
        leaderboard
    ) or attestation.statement.reserve_pre_attestation_suite_sha256 != modelbench_pre_attestation_suite_commitment(
        reserve
    ):
        raise ModelBenchReleaseAttestationError('release attestation does not bind the supplied pre-attestation suites')

    receipt_sha256 = sha256_json(attestation)
    final_leaderboard = _bind_manifest_attestation(leaderboard, receipt_sha256)
    final_reserve = _bind_manifest_attestation(reserve, receipt_sha256)
    return final_leaderboard, final_reserve


def verify_modelbench_official_release(
    leaderboard: ModelBenchSuiteManifest,
    *,
    reserve: ModelBenchSuiteManifest,
    evidence: ModelBenchOfficialReleaseEvidence,
    attestation: ModelBenchReleaseAttestationReceipt,
    trust_policy: ModelBenchReleaseTrustPolicy,
    prior_release_history: ModelBenchOfficialReleaseHistory,
    public_key_paths: Mapping[str, Path],
    expected_trust_policy_sha256: str,
    expected_eligibility_policy_sha256: str,
    expected_prior_release_history_sha256: str,
    expected_openssl_sha256: str,
    verified_at: datetime,
    openssl_executable: Path | None = None,
) -> VerifiedModelBenchOfficialRelease:
    """Verify every gate and return an eligibility capability or fail closed."""

    if len(expected_trust_policy_sha256) != 64 or any(
        character not in '0123456789abcdef' for character in expected_trust_policy_sha256
    ):
        raise ModelBenchReleaseAttestationError('expected release trust-policy root must be a SHA-256 digest')
    if len(expected_eligibility_policy_sha256) != 64 or any(
        character not in '0123456789abcdef' for character in expected_eligibility_policy_sha256
    ):
        raise ModelBenchReleaseAttestationError('expected eligibility-policy root must be a SHA-256 digest')
    if len(expected_openssl_sha256) != 64 or any(
        character not in '0123456789abcdef' for character in expected_openssl_sha256
    ):
        raise ModelBenchReleaseAttestationError('expected OpenSSL verifier identity must be a SHA-256 digest')
    if len(expected_prior_release_history_sha256) != 64 or any(
        character not in '0123456789abcdef' for character in expected_prior_release_history_sha256
    ):
        raise ModelBenchReleaseAttestationError('expected prior-release history root must be a SHA-256 digest')
    report = audit_modelbench_official_release(
        leaderboard,
        reserve=reserve,
        evidence=evidence,
        attestation=attestation,
        trust_policy=trust_policy,
        prior_release_history=prior_release_history,
        public_key_paths=public_key_paths,
        expected_trust_policy_sha256=expected_trust_policy_sha256,
        expected_eligibility_policy_sha256=expected_eligibility_policy_sha256,
        expected_prior_release_history_sha256=expected_prior_release_history_sha256,
        expected_openssl_sha256=expected_openssl_sha256,
        evaluated_at=verified_at,
        openssl_executable=openssl_executable,
    )
    if report.blocker_codes:
        raise ModelBenchOfficialReadinessError(report.blocker_codes)
    return VerifiedModelBenchOfficialRelease(
        release_id=attestation.statement.release_id,
        verified_at=verified_at,
        eligibility_report=report,
        release_attestation_receipt_sha256=sha256_json(attestation),
        trust_policy_sha256=sha256_json(trust_policy),
        prior_release_history_sha256=sha256_json(prior_release_history),
        _guard=_VERIFIED_RELEASE_GUARD,
    )


def append_modelbench_official_release_history(
    history: ModelBenchOfficialReleaseHistory,
    verified_release: VerifiedModelBenchOfficialRelease,
    *,
    leaderboard: ModelBenchSuiteManifest,
    reserve: ModelBenchSuiteManifest,
    attestation: ModelBenchReleaseAttestationReceipt,
) -> ModelBenchOfficialReleaseHistory:
    """Append one verified release to the cumulative collision registry."""

    if verified_release._guard is not _VERIFIED_RELEASE_GUARD:
        raise ModelBenchReleaseAttestationError('release history can only append a verified release capability')
    if sha256_json(history) != verified_release.prior_release_history_sha256:
        raise ModelBenchReleaseAttestationError('release history does not match the root used during verification')
    if verified_release.release_id != attestation.statement.release_id:
        raise ModelBenchReleaseAttestationError('verified release and attestation release IDs differ')
    receipt_sha256 = sha256_json(attestation)
    if verified_release.release_attestation_receipt_sha256 != receipt_sha256:
        raise ModelBenchReleaseAttestationError('verified release is bound to a different attestation receipt')
    if not _attestation_is_bound_to_manifests(attestation, leaderboard, reserve):
        raise ModelBenchReleaseAttestationError('release manifests are not bound to the verified attestation')

    entries = (*leaderboard.episodes, *reserve.episodes)
    commitments = (leaderboard.release_commitment, reserve.release_commitment)
    if any(commitment is None for commitment in commitments):  # pragma: no cover - verified above
        raise ModelBenchReleaseAttestationError('verified sealed suites require release commitments')
    non_null_commitments = tuple(commitment for commitment in commitments if commitment is not None)
    record = ModelBenchPublishedReleaseRecord(
        release_id=verified_release.release_id,
        released_at=verified_release.verified_at,
        release_attestation_receipt_sha256=receipt_sha256,
        leaderboard_pre_attestation_suite_sha256=attestation.statement.leaderboard_pre_attestation_suite_sha256,
        reserve_pre_attestation_suite_sha256=attestation.statement.reserve_pre_attestation_suite_sha256,
        episode_ids=tuple(sorted({entry.episode_id for entry in entries})),
        generator_family_fingerprint_sha256s=tuple(
            sorted({entry.generator_family_fingerprint_sha256 for entry in entries})
        ),
        clinical_manifest_sha256s=tuple(sorted({entry.clinical_manifest_sha256 for entry in entries})),
        private_bank_commitment_sha256s=tuple(sorted({entry.private_bank_commitment_sha256 for entry in entries})),
        private_evaluation_commitment_sha256s=tuple(
            sorted({entry.private_evaluation_commitment_sha256 for entry in entries})
        ),
        hmac_key_ids=tuple(sorted(commitment.hmac_key_id for commitment in non_null_commitments)),
        private_suite_hmac_sha256s=tuple(
            sorted(commitment.private_suite_hmac_sha256 for commitment in non_null_commitments)
        ),
    )
    return ModelBenchOfficialReleaseHistory(
        registry_id=history.registry_id,
        sequence=history.sequence + 1,
        previous_history_sha256=sha256_json(history),
        releases=(*history.releases, record),
    )


def _collect_pre_attestation_blockers(
    leaderboard: ModelBenchSuiteManifest,
    reserve: ModelBenchSuiteManifest | None,
    evidence: ModelBenchOfficialReleaseEvidence | None,
    prior_release_history: ModelBenchOfficialReleaseHistory | None,
) -> set[ModelBenchOfficialBlockerCode]:
    blockers: set[ModelBenchOfficialBlockerCode] = set()
    if leaderboard.tier != ModelBenchTier.SEALED_LEADERBOARD:
        blockers.add(ModelBenchOfficialBlockerCode.LEADERBOARD_NOT_SEALED)
    if leaderboard.episode_count < _MINIMUM_LEADERBOARD_EPISODES:
        blockers.add(ModelBenchOfficialBlockerCode.LEADERBOARD_TOO_SMALL)
    if leaderboard.scientific_cluster_count < _MINIMUM_SCIENTIFIC_CLUSTERS:
        blockers.add(ModelBenchOfficialBlockerCode.LEADERBOARD_TOO_FEW_CLUSTERS)
    if leaderboard.release_commitment is None:
        blockers.add(ModelBenchOfficialBlockerCode.LEADERBOARD_RELEASE_COMMITMENT_MISSING)

    if reserve is None:
        blockers.add(ModelBenchOfficialBlockerCode.RESERVE_MISSING)
    else:
        if reserve.tier != ModelBenchTier.SEALED_RESERVE:
            blockers.add(ModelBenchOfficialBlockerCode.RESERVE_NOT_SEALED)
        if reserve.episode_count < _MINIMUM_RESERVE_EPISODES:
            blockers.add(ModelBenchOfficialBlockerCode.RESERVE_TOO_SMALL)
        if reserve.scientific_cluster_count < _MINIMUM_SCIENTIFIC_CLUSTERS:
            blockers.add(ModelBenchOfficialBlockerCode.RESERVE_TOO_FEW_CLUSTERS)
        if reserve.release_commitment is None:
            blockers.add(ModelBenchOfficialBlockerCode.RESERVE_RELEASE_COMMITMENT_MISSING)
        blockers.update(_cross_release_blockers(leaderboard, reserve))
        if prior_release_history is not None:
            blockers.update(_prior_release_history_blockers(leaderboard, reserve, prior_release_history))

    if evidence is None:
        blockers.add(ModelBenchOfficialBlockerCode.ADMITTED_ANCHOR_EVIDENCE_MISSING)
    else:
        if len(evidence.admitted_anchors) < _MINIMUM_ADMITTED_ANCHORS:
            blockers.add(ModelBenchOfficialBlockerCode.ADMITTED_ANCHOR_EVIDENCE_TOO_FEW)
        expected_clusters = {entry.scientific_cluster_id for entry in leaderboard.episodes}
        if reserve is not None:
            expected_clusters.update(entry.scientific_cluster_id for entry in reserve.episodes)
        evidenced_clusters = {anchor.scientific_cluster_id for anchor in evidence.admitted_anchors}
        if expected_clusters != evidenced_clusters:
            blockers.add(ModelBenchOfficialBlockerCode.ANCHOR_EVIDENCE_CLUSTER_MISMATCH)
        expected_dossiers_by_cluster: dict[str, set[str]] = {}
        for suite in (leaderboard,) if reserve is None else (leaderboard, reserve):
            for entry in suite.episodes:
                expected_dossiers_by_cluster.setdefault(entry.scientific_cluster_id, set()).add(
                    entry.source_dossier_sha256
                )
        evidence_by_cluster = {anchor.scientific_cluster_id: anchor for anchor in evidence.admitted_anchors}
        if any(
            tuple(sorted(digests)) != evidence_by_cluster[cluster_id].suite_source_dossier_sha256s
            for cluster_id, digests in expected_dossiers_by_cluster.items()
            if cluster_id in evidence_by_cluster
        ):
            blockers.add(ModelBenchOfficialBlockerCode.ANCHOR_SOURCE_DOSSIER_MISMATCH)
        if not _artifacts_match_suites(leaderboard, reserve, evidence):
            blockers.add(ModelBenchOfficialBlockerCode.RELEASE_ARTIFACT_MISMATCH)
    return blockers


def _cross_release_blockers(
    leaderboard: ModelBenchSuiteManifest,
    reserve: ModelBenchSuiteManifest,
) -> set[ModelBenchOfficialBlockerCode]:
    blockers: set[ModelBenchOfficialBlockerCode] = set()
    contract_fields = (
        'task_type',
        'action_contract_sha256',
        'reward_contract_sha256',
        'system_protocol_sha256',
        'aggregation_contract_sha256',
    )
    if any(getattr(leaderboard, field) != getattr(reserve, field) for field in contract_fields):
        blockers.add(ModelBenchOfficialBlockerCode.RELEASE_CONTRACT_MISMATCH)
    if {entry.episode_id for entry in leaderboard.episodes} & {entry.episode_id for entry in reserve.episodes}:
        blockers.add(ModelBenchOfficialBlockerCode.EPISODE_ID_OVERLAP)
    if {entry.generator_family_fingerprint_sha256 for entry in leaderboard.episodes} & {
        entry.generator_family_fingerprint_sha256 for entry in reserve.episodes
    }:
        blockers.add(ModelBenchOfficialBlockerCode.FAMILY_FINGERPRINT_OVERLAP)
    if {entry.clinical_manifest_sha256 for entry in leaderboard.episodes} & {
        entry.clinical_manifest_sha256 for entry in reserve.episodes
    }:
        blockers.add(ModelBenchOfficialBlockerCode.CLINICAL_MANIFEST_OVERLAP)
    if {entry.private_bank_commitment_sha256 for entry in leaderboard.episodes} & {
        entry.private_bank_commitment_sha256 for entry in reserve.episodes
    }:
        blockers.add(ModelBenchOfficialBlockerCode.PRIVATE_BANK_COMMITMENT_OVERLAP)
    if {entry.private_evaluation_commitment_sha256 for entry in leaderboard.episodes} & {
        entry.private_evaluation_commitment_sha256 for entry in reserve.episodes
    }:
        blockers.add(ModelBenchOfficialBlockerCode.PRIVATE_EVALUATION_COMMITMENT_OVERLAP)
    if leaderboard.release_commitment is not None and reserve.release_commitment is not None:
        if leaderboard.release_commitment.hmac_key_id == reserve.release_commitment.hmac_key_id:
            blockers.add(ModelBenchOfficialBlockerCode.HMAC_KEY_ID_REUSED)
        if (
            leaderboard.release_commitment.private_suite_hmac_sha256
            == reserve.release_commitment.private_suite_hmac_sha256
        ):
            blockers.add(ModelBenchOfficialBlockerCode.PRIVATE_SUITE_COMMITMENT_REUSED)
    return blockers


def _prior_release_history_blockers(
    leaderboard: ModelBenchSuiteManifest,
    reserve: ModelBenchSuiteManifest,
    history: ModelBenchOfficialReleaseHistory,
) -> set[ModelBenchOfficialBlockerCode]:
    """Reject reuse against every earlier official release in the pinned registry."""

    entries = (*leaderboard.episodes, *reserve.episodes)
    previous = history.releases
    checks: tuple[tuple[set[str], set[str], ModelBenchOfficialBlockerCode], ...] = (
        (
            {entry.episode_id for entry in entries},
            {value for release in previous for value in release.episode_ids},
            ModelBenchOfficialBlockerCode.PRIOR_RELEASE_EPISODE_ID_REUSED,
        ),
        (
            {entry.generator_family_fingerprint_sha256 for entry in entries},
            {value for release in previous for value in release.generator_family_fingerprint_sha256s},
            ModelBenchOfficialBlockerCode.PRIOR_RELEASE_FAMILY_REUSED,
        ),
        (
            {entry.clinical_manifest_sha256 for entry in entries},
            {value for release in previous for value in release.clinical_manifest_sha256s},
            ModelBenchOfficialBlockerCode.PRIOR_RELEASE_CLINICAL_MANIFEST_REUSED,
        ),
        (
            {entry.private_bank_commitment_sha256 for entry in entries},
            {value for release in previous for value in release.private_bank_commitment_sha256s},
            ModelBenchOfficialBlockerCode.PRIOR_RELEASE_PRIVATE_BANK_REUSED,
        ),
        (
            {entry.private_evaluation_commitment_sha256 for entry in entries},
            {value for release in previous for value in release.private_evaluation_commitment_sha256s},
            ModelBenchOfficialBlockerCode.PRIOR_RELEASE_PRIVATE_EVALUATION_REUSED,
        ),
    )
    blockers = {blocker for current, historical, blocker in checks if current & historical}
    release_commitments = tuple(
        commitment
        for commitment in (leaderboard.release_commitment, reserve.release_commitment)
        if commitment is not None
    )
    current_hmac_key_ids = {commitment.hmac_key_id for commitment in release_commitments}
    historical_hmac_key_ids = {value for release in previous for value in release.hmac_key_ids}
    if current_hmac_key_ids & historical_hmac_key_ids:
        blockers.add(ModelBenchOfficialBlockerCode.PRIOR_RELEASE_HMAC_KEY_REUSED)
    current_suite_commitments = {commitment.private_suite_hmac_sha256 for commitment in release_commitments}
    historical_suite_commitments = {value for release in previous for value in release.private_suite_hmac_sha256s}
    if current_suite_commitments & historical_suite_commitments:
        blockers.add(ModelBenchOfficialBlockerCode.PRIOR_RELEASE_SUITE_COMMITMENT_REUSED)
    return blockers


def _artifacts_match_suites(
    leaderboard: ModelBenchSuiteManifest,
    reserve: ModelBenchSuiteManifest | None,
    evidence: ModelBenchOfficialReleaseEvidence,
) -> bool:
    artifacts = evidence.artifacts
    suites = (leaderboard,) if reserve is None else (leaderboard, reserve)
    for suite in suites:
        if (
            suite.action_contract_sha256 != artifacts.action_contract_sha256
            or suite.reward_contract_sha256 != artifacts.reward_contract_sha256
            or suite.aggregation_contract_sha256 != artifacts.aggregation_contract_sha256
            or suite.system_protocol_sha256 != artifacts.system_protocol_sha256
        ):
            return False
        if suite.release_commitment is not None and (
            suite.release_commitment.evaluator_image_sha256 != artifacts.evaluator_image_sha256
            or suite.release_commitment.evaluator_protocol_sha256 != artifacts.evaluator_protocol_sha256
        ):
            return False
    return True


def _trusted_attestor(
    policy: ModelBenchReleaseTrustPolicy,
    attestor_id: str,
) -> TrustedModelBenchReleaseAttestor:
    matches = [item for item in policy.trusted_attestors if item.attestor_id == attestor_id]
    if len(matches) != 1:
        raise ModelBenchReleaseAttestationError('release attestor is not uniquely trusted by the policy')
    return matches[0]


def _verify_attestation_signature(
    attestation: ModelBenchReleaseAttestationReceipt,
    policy: ModelBenchReleaseTrustPolicy,
    *,
    public_key_paths: Mapping[str, Path],
    verified_at: datetime,
    openssl_executable: Path | None,
    expected_openssl_sha256: str | None,
) -> None:
    if verified_at.tzinfo is None or verified_at.utcoffset() is None:
        raise ModelBenchReleaseAttestationError('release verification timestamp must be timezone-aware')
    statement = attestation.statement
    if verified_at < statement.issued_at:
        raise ModelBenchReleaseAttestationError('release verification cannot precede attestation issuance')
    if statement.trust_policy_sha256 != sha256_json(policy):
        raise ModelBenchReleaseAttestationError('release statement is bound to a different trust policy')
    if statement.official_eligibility_policy_sha256 != sha256_json(modelbench_official_eligibility_policy()):
        raise ModelBenchReleaseAttestationError('release statement is bound to a different eligibility policy')
    trusted = _trusted_attestor(policy, statement.attestor_id)
    if statement.operator_id != trusted.operator_id or statement.public_key_sha256 != trusted.public_key_sha256:
        raise ModelBenchReleaseAttestationError('release statement signer identity differs from the trust policy')
    if statement.attestor_artifact_sha256 not in trusted.accepted_attestor_artifact_sha256s:
        raise ModelBenchReleaseAttestationError('release statement uses an untrusted attestor artifact')
    public_key_path = public_key_paths.get(statement.attestor_id)
    if public_key_path is None:
        raise ModelBenchReleaseAttestationError('trusted release attestor public key was not supplied')
    try:
        executable = resolve_openssl_executable(openssl_executable)
    except SnapshotWitnessCryptoError as error:
        raise ModelBenchReleaseAttestationError('OpenSSL 3 with Ed25519 support is required') from error
    if expected_openssl_sha256 is None or sha256_file(executable) != expected_openssl_sha256:
        raise ModelBenchReleaseAttestationError('OpenSSL verifier identity does not match the pinned digest')
    public_key = _validated_key_path(public_key_path, private=False)
    try:
        observed_key_sha256 = ed25519_public_key_sha256(public_key, openssl_executable=executable)
    except SnapshotWitnessCryptoError as error:
        raise ModelBenchReleaseAttestationError('release attestor public key is invalid') from error
    if observed_key_sha256 != statement.public_key_sha256:
        raise ModelBenchReleaseAttestationError('supplied release attestor key has the wrong identity')
    _verify_raw_signature(attestation, public_key, executable)


def _verify_raw_signature(
    attestation: ModelBenchReleaseAttestationReceipt,
    public_key_path: Path,
    openssl_executable: Path,
) -> None:
    signed_bytes = _SIGNATURE_DOMAIN + canonical_json_bytes(attestation.statement)
    signature = base64.b64decode(attestation.signature_base64, validate=True)
    with tempfile.TemporaryDirectory(prefix='simreplay-release-verify-') as directory:
        root = Path(directory)
        message_path = root / 'statement.bin'
        signature_path = root / 'signature.bin'
        message_path.write_bytes(signed_bytes)
        signature_path.write_bytes(signature)
        result = _run_openssl(
            openssl_executable,
            (
                'pkeyutl',
                '-verify',
                '-pubin',
                '-inkey',
                str(public_key_path),
                '-rawin',
                '-in',
                str(message_path),
                '-sigfile',
                str(signature_path),
            ),
            check=False,
        )
    if result.returncode != 0:
        raise ModelBenchReleaseAttestationError('release attestation Ed25519 signature is invalid')


def _require_statement_matches_release(
    statement: ModelBenchReleaseAttestationStatement,
    leaderboard: ModelBenchSuiteManifest,
    reserve: ModelBenchSuiteManifest,
    evidence: ModelBenchOfficialReleaseEvidence,
    prior_release_history: ModelBenchOfficialReleaseHistory | None,
) -> None:
    if prior_release_history is None:
        raise ModelBenchReleaseAttestationError('release statement requires a prior-release history')
    if statement.issued_at < max(anchor.latest_witnessed_at for anchor in evidence.admitted_anchors):
        raise ModelBenchReleaseAttestationError('release statement predates its latest witness evidence')
    anchors = evidence.admitted_anchors
    expected = {
        'leaderboard_pre_attestation_suite_sha256': modelbench_pre_attestation_suite_commitment(leaderboard),
        'reserve_pre_attestation_suite_sha256': modelbench_pre_attestation_suite_commitment(reserve),
        'release_evidence_sha256': sha256_json(evidence),
        'prior_release_history_sha256': sha256_json(prior_release_history),
        'admitted_anchor_count': len(anchors),
        'admitted_anchor_evidence_sha256s': tuple(sha256_json(anchor) for anchor in anchors),
        'witness_policy_sha256s': tuple(anchor.witness_policy_sha256 for anchor in anchors),
        'witness_quorum_verification_sha256s': tuple(anchor.witness_quorum_verification_sha256 for anchor in anchors),
        'artifact_bindings': evidence.artifacts,
    }
    for field, value in expected.items():
        if getattr(statement, field) != value:
            raise ModelBenchReleaseAttestationError(f'release statement does not match {field}')


def _attestation_is_bound_to_manifests(
    attestation: ModelBenchReleaseAttestationReceipt,
    leaderboard: ModelBenchSuiteManifest,
    reserve: ModelBenchSuiteManifest | None,
) -> bool:
    if reserve is None or leaderboard.release_commitment is None or reserve.release_commitment is None:
        return False
    receipt_sha256 = sha256_json(attestation)
    return (
        leaderboard.release_commitment.release_attestation_sha256 == receipt_sha256
        and reserve.release_commitment.release_attestation_sha256 == receipt_sha256
    )


def _normalized_pre_attestation_suite(suite: ModelBenchSuiteManifest) -> ModelBenchSuiteManifest:
    payload = suite.model_dump(mode='python')
    payload['official_score_eligible'] = False
    release = payload.get('release_commitment')
    if release is not None:
        release['release_attestation_sha256'] = None
    return ModelBenchSuiteManifest.model_validate(payload)


def _bind_manifest_attestation(
    suite: ModelBenchSuiteManifest,
    receipt_sha256: str,
) -> ModelBenchSuiteManifest:
    payload = suite.model_dump(mode='python')
    release = payload.get('release_commitment')
    if release is None:  # pragma: no cover - guarded by caller
        raise ModelBenchReleaseAttestationError('sealed suite is missing its release commitment')
    release['release_attestation_sha256'] = receipt_sha256
    payload['official_score_eligible'] = False
    return ModelBenchSuiteManifest.model_validate(payload)


def _require_unattested_manifests(
    leaderboard: ModelBenchSuiteManifest,
    reserve: ModelBenchSuiteManifest,
) -> None:
    if leaderboard.official_score_eligible or reserve.official_score_eligible:
        raise ModelBenchReleaseAttestationError('release statements require pre-attestation suite manifests')
    for suite in (leaderboard, reserve):
        if suite.release_commitment is not None and suite.release_commitment.release_attestation_sha256 is not None:
            raise ModelBenchReleaseAttestationError(
                'release statements cannot be built from an already attested manifest'
            )


def _validated_key_path(path: Path, *, private: bool) -> Path:
    candidate = Path(path)
    if candidate.is_symlink():
        raise ModelBenchReleaseAttestationError('release attestation key paths cannot be symlinks')
    try:
        resolved = candidate.resolve(strict=True)
        metadata = resolved.stat()
    except OSError as error:
        raise ModelBenchReleaseAttestationError('release attestation key is unavailable') from error
    if not stat.S_ISREG(metadata.st_mode):
        raise ModelBenchReleaseAttestationError('release attestation key must be a regular file')
    if private and metadata.st_mode & 0o077:
        raise ModelBenchReleaseAttestationError('release attestation private key cannot be group/world accessible')
    return resolved


def _run_openssl(
    executable: Path,
    arguments: tuple[str, ...],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    environment = {'LC_ALL': 'C', 'LANG': 'C'}
    try:
        result = subprocess.run(
            (str(executable), *arguments),
            check=False,
            capture_output=True,
            timeout=20,
            env=environment,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ModelBenchReleaseAttestationError('OpenSSL release-attestation operation failed') from error
    if check and result.returncode != 0:
        detail = result.stderr.decode('utf-8', errors='replace').strip()[:500]
        raise ModelBenchReleaseAttestationError(f'OpenSSL release-attestation operation failed: {detail}')
    return result
