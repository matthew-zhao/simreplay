from __future__ import annotations

import base64
import math
import subprocess
from datetime import datetime, timedelta, timezone
from functools import cache
from pathlib import Path

import pytest
from pydantic import ValidationError

from simreplay.canonical import sha256_file, sha256_json
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.modelbench_official import (
    ModelBenchOfficialReadinessError,
    ModelBenchReleaseAttestationError,
    append_modelbench_official_release_history,
    audit_modelbench_official_release,
    bind_modelbench_release_attestation,
    build_modelbench_release_attestation_statement,
    modelbench_official_eligibility_policy,
    sign_modelbench_release_attestation,
    verify_modelbench_official_release,
)
from simreplay.modelbench_official_schema import (
    ModelBenchAdmittedAnchorEvidence,
    ModelBenchOfficialArtifactBindings,
    ModelBenchOfficialBlockerCode,
    ModelBenchOfficialEligibilityReport,
    ModelBenchOfficialReleaseEvidence,
    ModelBenchOfficialReleaseHistory,
    ModelBenchReleaseAttestationReceipt,
    ModelBenchReleaseTrustPolicy,
    TrustedModelBenchReleaseAttestor,
)
from simreplay.modelbench_schema import (
    ModelBenchAggregationContract,
    ModelBenchEpisodeEntry,
    ModelBenchReleaseCommitment,
    ModelBenchSuiteManifest,
    ModelBenchTier,
)
from simreplay.modelbench_suite import build_modelbench_development_suite
from simreplay.snapshot_witness import ed25519_public_key_sha256, resolve_openssl_executable

NOW = datetime(2030, 1, 1, 12, tzinfo=timezone.utc)
ACTION = f'{700_001:064x}'
REWARD = f'{700_002:064x}'
SYSTEM_PROTOCOL = f'{700_003:064x}'
EVALUATOR_IMAGE = f'{700_004:064x}'
EVALUATOR_PROTOCOL = f'{700_005:064x}'
ATTESTOR_ARTIFACT = f'{700_006:064x}'
ELIGIBILITY_POLICY = sha256_json(modelbench_official_eligibility_policy())


def _hash(index: int) -> str:
    return f'{index:064x}'


def _entries(prefix: str, count: int, *, offset: int) -> tuple[ModelBenchEpisodeEntry, ...]:
    family_width = 5
    cluster_count = 30
    return tuple(
        ModelBenchEpisodeEntry(
            episode_id=f'{prefix}-episode-{index:05d}',
            generator_family_id=f'{prefix}-family-{index // family_width:05d}',
            generator_family_fingerprint_sha256=_hash(offset + 10_000 + index // family_width),
            scientific_cluster_id=f'anchor-{(index // family_width) % cluster_count:02d}',
            clinical_manifest_sha256=_hash(offset + 20_000 + index),
            public_package_sha256=_hash(offset + 30_000 + index),
            private_bank_commitment_sha256=_hash(offset + 40_000 + index),
            private_evaluation_commitment_sha256=_hash(offset + 50_000 + index),
            source_dossier_sha256=_hash(offset + 60_000 + index // family_width),
            weight=1.0 / count,
        )
        for index in range(count)
    )


@cache
def _pre_attestation_release() -> tuple[ModelBenchSuiteManifest, ModelBenchSuiteManifest]:
    aggregation = ModelBenchAggregationContract()

    def suite(
        tier: ModelBenchTier,
        entries: tuple[ModelBenchEpisodeEntry, ...],
        *,
        suffix: str,
        release_offset: int,
    ) -> ModelBenchSuiteManifest:
        return ModelBenchSuiteManifest(
            suite_id=f'modelbench-{suffix}-v1',
            suite_version='1.0.0',
            tier=tier,
            episode_count=len(entries),
            generator_family_count=len({entry.generator_family_id for entry in entries}),
            scientific_cluster_count=len({entry.scientific_cluster_id for entry in entries}),
            episodes=entries,
            action_contract_sha256=ACTION,
            reward_contract_sha256=REWARD,
            system_protocol_sha256=SYSTEM_PROTOCOL,
            aggregation=aggregation,
            aggregation_contract_sha256=sha256_json(aggregation),
            release_commitment=ModelBenchReleaseCommitment(
                private_suite_hmac_sha256=_hash(release_offset),
                hmac_key_id=_hash(release_offset + 1),
                evaluator_image_sha256=EVALUATOR_IMAGE,
                evaluator_protocol_sha256=EVALUATOR_PROTOCOL,
            ),
        )

    leaderboard = suite(
        ModelBenchTier.SEALED_LEADERBOARD,
        _entries('leaderboard', 1_000, offset=1_000_000),
        suffix='leaderboard',
        release_offset=1_900_000,
    )
    reserve = suite(
        ModelBenchTier.SEALED_RESERVE,
        _entries('reserve', 250, offset=2_000_000),
        suffix='reserve',
        release_offset=2_900_000,
    )
    return leaderboard, reserve


@cache
def _evidence() -> ModelBenchOfficialReleaseEvidence:
    leaderboard, reserve = _pre_attestation_release()
    release_entries = (*leaderboard.episodes, *reserve.episodes)
    anchors = tuple(
        ModelBenchAdmittedAnchorEvidence(
            anchor_id=f'admitted-anchor-{index:02d}',
            scientific_cluster_id=f'anchor-{index:02d}',
            registry_record_ids=(f'NCT{index:08d}',),
            scientific_lineage_fingerprint_sha256=_hash(2_900_000 + index),
            independent_lineage_review_sha256=_hash(2_950_000 + index),
            source_artifact_sha256=_hash(3_000_000 + index),
            suite_source_dossier_sha256s=tuple(
                sorted(
                    {
                        entry.source_dossier_sha256
                        for entry in release_entries
                        if entry.scientific_cluster_id == f'anchor-{index:02d}'
                    }
                )
            ),
            admission_review_sha256=_hash(3_100_000 + index),
            normalization_dossier_sha256=_hash(3_200_000 + index),
            source_witness_binding_sha256=_hash(3_250_000 + index),
            snapshot_checkpoint_sha256=_hash(3_260_000 + index),
            witness_request_sha256=_hash(3_270_000 + index),
            witness_policy_sha256=_hash(3_300_000),
            witness_quorum_verification_sha256=_hash(3_400_000 + index),
            witness_deployment_attestation_sha256s=(
                _hash(3_410_000),
                _hash(3_420_000),
            ),
            verified_witness_count=2,
            distinct_operator_count=2,
            latest_witnessed_at=NOW - timedelta(days=2),
            planning_cutoff_at=NOW - timedelta(days=1),
        )
        for index in range(30)
    )
    return ModelBenchOfficialReleaseEvidence(
        admitted_anchors=anchors,
        anchor_intake_catalog_sha256=_hash(3_490_001),
        anchor_admission_policy_sha256=_hash(3_490_002),
        anchor_lineage_adjudication_report_sha256=_hash(3_490_003),
        artifacts=ModelBenchOfficialArtifactBindings(
            engine_artifact_sha256=_hash(3_500_001),
            engine_attestation_sha256=_hash(3_500_101),
            evaluator_image_sha256=EVALUATOR_IMAGE,
            evaluator_image_attestation_sha256=_hash(3_500_102),
            evaluator_protocol_sha256=EVALUATOR_PROTOCOL,
            runtime_artifact_sha256=_hash(3_500_002),
            runtime_attestation_sha256=_hash(3_500_103),
            adapter_artifact_sha256=_hash(3_500_003),
            adapter_attestation_sha256=_hash(3_500_104),
            action_contract_sha256=ACTION,
            reward_contract_sha256=REWARD,
            aggregation_contract_sha256=leaderboard.aggregation_contract_sha256,
            system_protocol_sha256=SYSTEM_PROTOCOL,
            provider_gateway_artifact_sha256=_hash(3_500_004),
            provider_gateway_deployment_attestation_sha256=_hash(3_500_105),
            isolation_policy_sha256=_hash(3_500_005),
            evaluator_authentication_policy_sha256=_hash(3_500_106),
            one_start_execution_policy_sha256=_hash(3_500_107),
            secret_generation_attestation_sha256=_hash(3_500_108),
            leak_scan_report_sha256=_hash(3_500_006),
            statistical_policy_sha256=_hash(3_500_007),
            replication_budget_policy_sha256=_hash(3_500_109),
            rank_stability_report_sha256=_hash(3_500_110),
            power_analysis_report_sha256=_hash(3_500_111),
            simultaneous_certification_policy_sha256=_hash(3_500_112),
            generator_review_report_sha256=_hash(3_500_113),
            reserve_disjointness_report_sha256=_hash(3_500_114),
            output_withholding_policy_sha256=_hash(3_500_008),
            output_withholding_enforcement_attestation_sha256=_hash(3_500_115),
        ),
    )


def _generate_keypair(root: Path) -> tuple[Path, Path, Path]:
    openssl = resolve_openssl_executable()
    private_key = root / 'release-private.pem'
    public_key = root / 'release-public.pem'
    subprocess.run(
        [str(openssl), 'genpkey', '-algorithm', 'ED25519', '-out', str(private_key)],
        check=True,
        capture_output=True,
    )
    private_key.chmod(0o600)
    subprocess.run(
        [str(openssl), 'pkey', '-in', str(private_key), '-pubout', '-out', str(public_key)],
        check=True,
        capture_output=True,
    )
    return private_key, public_key, openssl


@cache
def _genesis_history() -> ModelBenchOfficialReleaseHistory:
    return ModelBenchOfficialReleaseHistory(
        registry_id='modelbench-official-release-history',
        sequence=0,
        releases=(),
    )


def _signed_release(tmp_path: Path):
    leaderboard, reserve = _pre_attestation_release()
    evidence = _evidence()
    history = _genesis_history()
    private_key, public_key, openssl = _generate_keypair(tmp_path)
    key_sha256 = ed25519_public_key_sha256(public_key, openssl_executable=openssl)
    policy = ModelBenchReleaseTrustPolicy(
        policy_id='official-release-trust-v1',
        trusted_attestors=(
            TrustedModelBenchReleaseAttestor(
                attestor_id='release-attestor-a',
                operator_id='release-operator-a',
                public_key_sha256=key_sha256,
                accepted_attestor_artifact_sha256s=(ATTESTOR_ARTIFACT,),
            ),
        ),
    )
    statement = build_modelbench_release_attestation_statement(
        release_id='modelbench-release-2030-001',
        leaderboard=leaderboard,
        reserve=reserve,
        evidence=evidence,
        trust_policy=policy,
        prior_release_history=history,
        attestor_id='release-attestor-a',
        public_key_path=public_key,
        attestor_artifact_sha256=ATTESTOR_ARTIFACT,
        issued_at=NOW,
        openssl_executable=openssl,
    )
    receipt = sign_modelbench_release_attestation(
        statement,
        private_key_path=private_key,
        public_key_path=public_key,
        openssl_executable=openssl,
    )
    final_leaderboard, final_reserve = bind_modelbench_release_attestation(leaderboard, reserve, receipt)
    return final_leaderboard, final_reserve, evidence, receipt, policy, history, public_key, openssl


def test_current_development_suite_reports_machine_readable_ineligibility() -> None:
    descriptor = development_simtrial_design_descriptor('0' * 64)
    suite = build_modelbench_development_suite(engine_descriptor=descriptor).manifest

    report = audit_modelbench_official_release(suite, evaluated_at=NOW)

    assert report.official_score_eligible is False
    assert {
        ModelBenchOfficialBlockerCode.LEADERBOARD_NOT_SEALED,
        ModelBenchOfficialBlockerCode.LEADERBOARD_TOO_SMALL,
        ModelBenchOfficialBlockerCode.RESERVE_MISSING,
        ModelBenchOfficialBlockerCode.ADMITTED_ANCHOR_EVIDENCE_MISSING,
        ModelBenchOfficialBlockerCode.ATTESTATION_MISSING,
    }.issubset(report.blocker_codes)
    # Fifty retrospective development IDs satisfy only the manifest's numeric
    # cluster shape. They do not substitute for admitted prospective evidence.
    assert ModelBenchOfficialBlockerCode.LEADERBOARD_TOO_FEW_CLUSTERS not in report.blocker_codes

    payload = report.model_dump(exclude_computed_fields=True)
    payload['official_score_eligible'] = True
    with pytest.raises(ValidationError):
        ModelBenchOfficialEligibilityReport.model_validate(payload)


def test_valid_signature_and_complete_release_derive_official_eligibility(tmp_path: Path) -> None:
    leaderboard, reserve, evidence, receipt, policy, history, public_key, openssl = _signed_release(tmp_path)

    # These variables simulate immutable evaluator configuration. Production
    # must never derive either pin from the submitted release bundle itself.
    pinned_policy_root = sha256_json(policy)
    pinned_history_root = sha256_json(history)
    pinned_openssl = sha256_file(openssl)
    verified = verify_modelbench_official_release(
        leaderboard,
        reserve=reserve,
        evidence=evidence,
        attestation=receipt,
        trust_policy=policy,
        prior_release_history=history,
        public_key_paths={'release-attestor-a': public_key},
        expected_trust_policy_sha256=pinned_policy_root,
        expected_eligibility_policy_sha256=ELIGIBILITY_POLICY,
        expected_prior_release_history_sha256=pinned_history_root,
        expected_openssl_sha256=pinned_openssl,
        verified_at=NOW + timedelta(minutes=1),
        openssl_executable=openssl,
    )

    assert verified.official_score_eligible is True
    assert verified.eligibility_report.blocker_codes == ()
    assert verified.release_attestation_receipt_sha256 == sha256_json(receipt)

    updated_history = append_modelbench_official_release_history(
        history,
        verified,
        leaderboard=leaderboard,
        reserve=reserve,
        attestation=receipt,
    )
    assert updated_history.sequence == 1
    assert updated_history.previous_history_sha256 == pinned_history_root
    assert updated_history.releases[0].release_id == verified.release_id


def test_prior_official_release_cannot_be_replayed_as_a_new_release(tmp_path: Path) -> None:
    leaderboard, reserve, evidence, receipt, policy, history, public_key, openssl = _signed_release(tmp_path)
    verified = verify_modelbench_official_release(
        leaderboard,
        reserve=reserve,
        evidence=evidence,
        attestation=receipt,
        trust_policy=policy,
        prior_release_history=history,
        public_key_paths={'release-attestor-a': public_key},
        expected_trust_policy_sha256=sha256_json(policy),
        expected_eligibility_policy_sha256=ELIGIBILITY_POLICY,
        expected_prior_release_history_sha256=sha256_json(history),
        expected_openssl_sha256=sha256_file(openssl),
        verified_at=NOW + timedelta(minutes=1),
        openssl_executable=openssl,
    )
    published_history = append_modelbench_official_release_history(
        history,
        verified,
        leaderboard=leaderboard,
        reserve=reserve,
        attestation=receipt,
    )

    report = audit_modelbench_official_release(
        leaderboard,
        reserve=reserve,
        evidence=evidence,
        prior_release_history=published_history,
        expected_prior_release_history_sha256=sha256_json(published_history),
        evaluated_at=NOW + timedelta(minutes=2),
    )

    assert {
        ModelBenchOfficialBlockerCode.PRIOR_RELEASE_EPISODE_ID_REUSED,
        ModelBenchOfficialBlockerCode.PRIOR_RELEASE_FAMILY_REUSED,
        ModelBenchOfficialBlockerCode.PRIOR_RELEASE_CLINICAL_MANIFEST_REUSED,
        ModelBenchOfficialBlockerCode.PRIOR_RELEASE_PRIVATE_BANK_REUSED,
        ModelBenchOfficialBlockerCode.PRIOR_RELEASE_PRIVATE_EVALUATION_REUSED,
        ModelBenchOfficialBlockerCode.PRIOR_RELEASE_HMAC_KEY_REUSED,
        ModelBenchOfficialBlockerCode.PRIOR_RELEASE_SUITE_COMMITMENT_REUSED,
    }.issubset(report.blocker_codes)


def test_caller_supplied_trust_policy_is_not_a_trust_root(tmp_path: Path) -> None:
    leaderboard, reserve, evidence, receipt, policy, history, public_key, openssl = _signed_release(tmp_path)
    report = audit_modelbench_official_release(
        leaderboard,
        reserve=reserve,
        evidence=evidence,
        attestation=receipt,
        trust_policy=policy,
        prior_release_history=history,
        public_key_paths={'release-attestor-a': public_key},
        expected_openssl_sha256=sha256_file(openssl),
        evaluated_at=NOW + timedelta(minutes=1),
        openssl_executable=openssl,
    )

    assert ModelBenchOfficialBlockerCode.TRUST_POLICY_ROOT_UNPINNED in report.blocker_codes
    with pytest.raises(ModelBenchOfficialReadinessError, match='trust_policy_root_mismatch'):
        verify_modelbench_official_release(
            leaderboard,
            reserve=reserve,
            evidence=evidence,
            attestation=receipt,
            trust_policy=policy,
            prior_release_history=history,
            public_key_paths={'release-attestor-a': public_key},
            expected_trust_policy_sha256='f' * 64,
            expected_eligibility_policy_sha256=ELIGIBILITY_POLICY,
            expected_prior_release_history_sha256=sha256_json(history),
            expected_openssl_sha256=sha256_file(openssl),
            verified_at=NOW + timedelta(minutes=1),
            openssl_executable=openssl,
        )


def test_eligibility_policy_must_match_the_out_of_band_root(tmp_path: Path) -> None:
    leaderboard, reserve, evidence, receipt, policy, history, public_key, openssl = _signed_release(tmp_path)
    report = audit_modelbench_official_release(
        leaderboard,
        reserve=reserve,
        evidence=evidence,
        attestation=receipt,
        trust_policy=policy,
        prior_release_history=history,
        public_key_paths={'release-attestor-a': public_key},
        expected_trust_policy_sha256=sha256_json(policy),
        expected_eligibility_policy_sha256='e' * 64,
        expected_prior_release_history_sha256=sha256_json(history),
        expected_openssl_sha256=sha256_file(openssl),
        evaluated_at=NOW + timedelta(minutes=1),
        openssl_executable=openssl,
    )

    assert ModelBenchOfficialBlockerCode.ELIGIBILITY_POLICY_ROOT_MISMATCH in report.blocker_codes


def test_release_attestation_cannot_predate_its_witness_evidence(tmp_path: Path) -> None:
    _leaderboard, _reserve, evidence, _receipt, policy, history, public_key, openssl = _signed_release(tmp_path)
    pre_leaderboard, pre_reserve = _pre_attestation_release()

    with pytest.raises(ModelBenchReleaseAttestationError, match='cannot predate'):
        build_modelbench_release_attestation_statement(
            release_id='modelbench-release-backdated',
            leaderboard=pre_leaderboard,
            reserve=pre_reserve,
            evidence=evidence,
            trust_policy=policy,
            prior_release_history=history,
            attestor_id='release-attestor-a',
            public_key_path=public_key,
            attestor_artifact_sha256=ATTESTOR_ARTIFACT,
            issued_at=NOW - timedelta(days=3),
            openssl_executable=openssl,
        )


def test_bare_attestation_hash_cannot_make_a_release_eligible() -> None:
    leaderboard, reserve = _pre_attestation_release()
    arbitrary_hash = 'f' * 64

    def bind_unverified_hash(suite: ModelBenchSuiteManifest) -> ModelBenchSuiteManifest:
        payload = suite.model_dump(mode='python')
        release = payload['release_commitment']
        assert release is not None
        release['release_attestation_sha256'] = arbitrary_hash
        return ModelBenchSuiteManifest.model_validate(payload)

    claimed_leaderboard = bind_unverified_hash(leaderboard)
    claimed_reserve = bind_unverified_hash(reserve)
    report = audit_modelbench_official_release(
        claimed_leaderboard,
        reserve=claimed_reserve,
        evidence=_evidence(),
        evaluated_at=NOW,
    )

    assert ModelBenchOfficialBlockerCode.ATTESTATION_MISSING in report.blocker_codes
    assert report.official_score_eligible is False


def test_arbitrary_signature_fails_closed_even_when_its_hash_is_bound(tmp_path: Path) -> None:
    leaderboard, reserve, evidence, receipt, policy, history, public_key, openssl = _signed_release(tmp_path)
    pre_leaderboard, pre_reserve = _pre_attestation_release()
    forged_signature = base64.b64encode(b'\x00' * 64).decode('ascii')
    forged = ModelBenchReleaseAttestationReceipt(
        statement=receipt.statement,
        signature_base64=forged_signature,
    )
    forged_leaderboard, forged_reserve = bind_modelbench_release_attestation(
        pre_leaderboard,
        pre_reserve,
        forged,
    )

    report = audit_modelbench_official_release(
        forged_leaderboard,
        reserve=forged_reserve,
        evidence=evidence,
        attestation=forged,
        trust_policy=policy,
        prior_release_history=history,
        public_key_paths={'release-attestor-a': public_key},
        expected_trust_policy_sha256=sha256_json(policy),
        expected_eligibility_policy_sha256=ELIGIBILITY_POLICY,
        expected_prior_release_history_sha256=sha256_json(history),
        expected_openssl_sha256=sha256_file(openssl),
        evaluated_at=NOW + timedelta(minutes=1),
        openssl_executable=openssl,
    )
    assert ModelBenchOfficialBlockerCode.ATTESTATION_SIGNATURE_INVALID in report.blocker_codes
    assert report.official_score_eligible is False

    with pytest.raises(ModelBenchOfficialReadinessError, match='attestation_signature_invalid'):
        verify_modelbench_official_release(
            forged_leaderboard,
            reserve=forged_reserve,
            evidence=evidence,
            attestation=forged,
            trust_policy=policy,
            prior_release_history=history,
            public_key_paths={'release-attestor-a': public_key},
            expected_trust_policy_sha256=sha256_json(policy),
            expected_eligibility_policy_sha256=ELIGIBILITY_POLICY,
            expected_prior_release_history_sha256=sha256_json(history),
            expected_openssl_sha256=sha256_file(openssl),
            verified_at=NOW + timedelta(minutes=1),
            openssl_executable=openssl,
        )

    assert leaderboard.official_score_eligible is False
    assert reserve.official_score_eligible is False


def test_signed_evidence_substitution_is_rejected(tmp_path: Path) -> None:
    leaderboard, reserve, evidence, receipt, policy, history, public_key, openssl = _signed_release(tmp_path)
    substituted = evidence.model_copy(
        update={
            'artifacts': evidence.artifacts.model_copy(
                update={'leak_scan_report_sha256': _hash(9_999_999)},
            )
        }
    )

    report = audit_modelbench_official_release(
        leaderboard,
        reserve=reserve,
        evidence=substituted,
        attestation=receipt,
        trust_policy=policy,
        prior_release_history=history,
        public_key_paths={'release-attestor-a': public_key},
        expected_trust_policy_sha256=sha256_json(policy),
        expected_eligibility_policy_sha256=ELIGIBILITY_POLICY,
        expected_prior_release_history_sha256=sha256_json(history),
        expected_openssl_sha256=sha256_file(openssl),
        evaluated_at=NOW + timedelta(minutes=1),
        openssl_executable=openssl,
    )

    assert ModelBenchOfficialBlockerCode.ATTESTATION_STATEMENT_MISMATCH in report.blocker_codes
    assert report.official_score_eligible is False


def test_anchor_evidence_must_bind_the_suite_source_dossiers() -> None:
    leaderboard, reserve = _pre_attestation_release()
    evidence = _evidence()
    anchors = list(evidence.admitted_anchors)
    anchors[0] = anchors[0].model_copy(update={'suite_source_dossier_sha256s': (_hash(9_000_001),)})
    substituted = evidence.model_copy(update={'admitted_anchors': tuple(anchors)})

    report = audit_modelbench_official_release(
        leaderboard,
        reserve=reserve,
        evidence=substituted,
        evaluated_at=NOW,
    )

    assert ModelBenchOfficialBlockerCode.ANCHOR_SOURCE_DOSSIER_MISMATCH in report.blocker_codes


@pytest.mark.parametrize(
    ('field', 'expected_message'),
    (
        ('source_artifact_sha256', 'unique source artifacts'),
        ('scientific_lineage_fingerprint_sha256', 'unique scientific lineage fingerprints'),
        ('independent_lineage_review_sha256', 'unique independent lineage reviews'),
    ),
)
def test_anchor_clones_cannot_inflate_the_admitted_anchor_count(field: str, expected_message: str) -> None:
    evidence = _evidence()
    anchors = list(evidence.admitted_anchors)
    anchors[1] = anchors[1].model_copy(update={field: getattr(anchors[0], field)})

    with pytest.raises(ValidationError, match=expected_message):
        ModelBenchOfficialReleaseEvidence(
            admitted_anchors=tuple(anchors),
            anchor_intake_catalog_sha256=evidence.anchor_intake_catalog_sha256,
            anchor_admission_policy_sha256=evidence.anchor_admission_policy_sha256,
            anchor_lineage_adjudication_report_sha256=evidence.anchor_lineage_adjudication_report_sha256,
            artifacts=evidence.artifacts,
        )


def test_registry_record_cannot_be_counted_in_two_anchor_lineages() -> None:
    evidence = _evidence()
    anchors = list(evidence.admitted_anchors)
    anchors[1] = anchors[1].model_copy(update={'registry_record_ids': anchors[0].registry_record_ids})

    with pytest.raises(ValidationError, match='one registry record in multiple lineages'):
        ModelBenchOfficialReleaseEvidence(
            admitted_anchors=tuple(anchors),
            anchor_intake_catalog_sha256=evidence.anchor_intake_catalog_sha256,
            anchor_admission_policy_sha256=evidence.anchor_admission_policy_sha256,
            anchor_lineage_adjudication_report_sha256=evidence.anchor_lineage_adjudication_report_sha256,
            artifacts=evidence.artifacts,
        )


def test_release_pair_overlap_blocks_attestation_before_signing(tmp_path: Path) -> None:
    leaderboard, reserve = _pre_attestation_release()
    entries = list(reserve.episodes)
    for index in range(5):
        entries[index] = entries[index].model_copy(
            update={'generator_family_fingerprint_sha256': leaderboard.episodes[0].generator_family_fingerprint_sha256}
        )
    entries[5] = entries[5].model_copy(
        update={'private_evaluation_commitment_sha256': (leaderboard.episodes[0].private_evaluation_commitment_sha256)}
    )
    entries[6] = entries[6].model_copy(update={'episode_id': leaderboard.episodes[0].episode_id})
    entries[7] = entries[7].model_copy(
        update={'clinical_manifest_sha256': leaderboard.episodes[0].clinical_manifest_sha256}
    )
    entries[8] = entries[8].model_copy(
        update={'private_bank_commitment_sha256': leaderboard.episodes[0].private_bank_commitment_sha256}
    )
    assert leaderboard.release_commitment is not None
    assert reserve.release_commitment is not None
    overlapping_release = reserve.release_commitment.model_copy(
        update={
            'hmac_key_id': leaderboard.release_commitment.hmac_key_id,
            'private_suite_hmac_sha256': leaderboard.release_commitment.private_suite_hmac_sha256,
        }
    )
    payload = reserve.model_dump(mode='python')
    payload['episodes'] = tuple(entries)
    payload['release_commitment'] = overlapping_release
    overlapping_reserve = ModelBenchSuiteManifest.model_validate(payload)

    _private_key, public_key, openssl = _generate_keypair(tmp_path)
    key_sha256 = ed25519_public_key_sha256(public_key, openssl_executable=openssl)
    policy = ModelBenchReleaseTrustPolicy(
        policy_id='official-release-trust-v1',
        trusted_attestors=(
            TrustedModelBenchReleaseAttestor(
                attestor_id='release-attestor-a',
                operator_id='release-operator-a',
                public_key_sha256=key_sha256,
                accepted_attestor_artifact_sha256s=(ATTESTOR_ARTIFACT,),
            ),
        ),
    )

    with pytest.raises(ModelBenchOfficialReadinessError) as raised:
        build_modelbench_release_attestation_statement(
            release_id='modelbench-release-overlap',
            leaderboard=leaderboard,
            reserve=overlapping_reserve,
            evidence=_evidence(),
            trust_policy=policy,
            prior_release_history=_genesis_history(),
            attestor_id='release-attestor-a',
            public_key_path=public_key,
            attestor_artifact_sha256=ATTESTOR_ARTIFACT,
            issued_at=NOW,
            openssl_executable=openssl,
        )

    assert {
        ModelBenchOfficialBlockerCode.FAMILY_FINGERPRINT_OVERLAP,
        ModelBenchOfficialBlockerCode.EPISODE_ID_OVERLAP,
        ModelBenchOfficialBlockerCode.CLINICAL_MANIFEST_OVERLAP,
        ModelBenchOfficialBlockerCode.PRIVATE_BANK_COMMITMENT_OVERLAP,
        ModelBenchOfficialBlockerCode.PRIVATE_EVALUATION_COMMITMENT_OVERLAP,
        ModelBenchOfficialBlockerCode.HMAC_KEY_ID_REUSED,
        ModelBenchOfficialBlockerCode.PRIVATE_SUITE_COMMITMENT_REUSED,
    }.issubset(raised.value.blocker_codes)


def test_release_entry_fixture_has_expected_family_shape() -> None:
    leaderboard, reserve = _pre_attestation_release()

    assert leaderboard.generator_family_count == math.ceil(leaderboard.episode_count / 5)
    assert reserve.generator_family_count == math.ceil(reserve.episode_count / 5)
