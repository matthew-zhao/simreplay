from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from simreplay.canonical import sha256_json
from simreplay.modelbench_isolation import DockerIsolationExecutionReceipt
from simreplay.modelbench_schema import (
    ModelBenchAggregationContract,
    ModelBenchComparisonTrack,
    ModelBenchEpisodeEntry,
    ModelBenchEvaluationRecord,
    ModelBenchHarness,
    ModelBenchNetworkPolicy,
    ModelBenchReleaseCommitment,
    ModelBenchRunReceipt,
    ModelBenchRunStatus,
    ModelBenchSuiteManifest,
    ModelBenchSystemSpec,
    ModelBenchTier,
)

HASH = 'a' * 64


def _hash(index: int) -> str:
    return f'{index:064x}'


def _entries(count: int, *, family_width: int = 5) -> tuple[ModelBenchEpisodeEntry, ...]:
    family_count = math.ceil(count / family_width)
    if count == 5 and family_width == 1:
        cluster_count = 5
    elif count >= 250:
        cluster_count = 30
    else:
        cluster_count = min(8, family_count)
    return tuple(
        ModelBenchEpisodeEntry(
            episode_id=f'episode-{index:05d}',
            generator_family_id=f'family-{index // family_width:05d}',
            generator_family_fingerprint_sha256=_hash(index // family_width + 5_001),
            scientific_cluster_id=f'anchor-{(index // family_width) % cluster_count:02d}',
            clinical_manifest_sha256=_hash(index + 1),
            public_package_sha256=_hash(index + 10_001),
            private_bank_commitment_sha256=_hash(index + 15_001),
            private_evaluation_commitment_sha256=_hash(index + 20_001),
            source_dossier_sha256=_hash(index // family_width + 30_001),
            weight=1.0 / count,
        )
        for index in range(count)
    )


def _release(*, attested: bool = False) -> ModelBenchReleaseCommitment:
    return ModelBenchReleaseCommitment(
        private_suite_hmac_sha256=_hash(40_001),
        hmac_key_id=_hash(40_002),
        evaluator_image_sha256=_hash(40_003),
        evaluator_protocol_sha256=_hash(40_004),
        release_attestation_sha256=(_hash(40_005) if attested else None),
    )


def _manifest(
    tier: ModelBenchTier,
    entries: tuple[ModelBenchEpisodeEntry, ...],
    *,
    release: ModelBenchReleaseCommitment | None = None,
    official: bool = False,
) -> ModelBenchSuiteManifest:
    aggregation = ModelBenchAggregationContract()
    return ModelBenchSuiteManifest(
        suite_id=f'modelbench-{tier.value}-v0',
        suite_version='0.1.0',
        tier=tier,
        episode_count=len(entries),
        generator_family_count=len({entry.generator_family_id for entry in entries}),
        scientific_cluster_count=len({entry.scientific_cluster_id for entry in entries}),
        episodes=entries,
        action_contract_sha256=_hash(50_001),
        reward_contract_sha256=_hash(50_002),
        system_protocol_sha256=_hash(50_003),
        aggregation=aggregation,
        aggregation_contract_sha256=sha256_json(aggregation),
        release_commitment=release,
        official_score_eligible=official,
    )


def test_conformance_and_development_cardinality_are_frozen() -> None:
    conformance = _manifest(ModelBenchTier.CONFORMANCE, _entries(5, family_width=1))
    development = _manifest(ModelBenchTier.DEVELOPMENT, _entries(200))

    assert conformance.episode_count == 5
    assert conformance.generator_family_count == 5
    assert conformance.scientific_cluster_count == 5
    assert development.episode_count == 200
    assert development.generator_family_count == 40
    assert development.scientific_cluster_count == 8

    with pytest.raises(ValidationError, match='exactly 200'):
        _manifest(ModelBenchTier.DEVELOPMENT, _entries(199))


def test_sealed_tiers_enforce_scale_and_opaque_commitments() -> None:
    leaderboard = _manifest(
        ModelBenchTier.SEALED_LEADERBOARD,
        _entries(1_000),
        release=_release(),
    )
    reserve = _manifest(
        ModelBenchTier.SEALED_RESERVE,
        _entries(250),
        release=_release(),
    )

    assert leaderboard.episode_count == 1_000
    assert leaderboard.generator_family_count == 200
    assert reserve.episode_count == 250
    assert reserve.generator_family_count == 50
    assert leaderboard.release_commitment is not None
    serialized = leaderboard.release_commitment.model_dump_json()
    assert 'secret' not in serialized
    assert 'private_suite_hmac_sha256' in serialized

    with pytest.raises(ValidationError, match='at least 1000'):
        _manifest(ModelBenchTier.SEALED_LEADERBOARD, _entries(995), release=_release())


def test_family_cap_prevents_a_large_suite_of_seed_clones() -> None:
    entries = list(_entries(200, family_width=1))
    for index in range(6):
        entries[index] = entries[index].model_copy(update={'generator_family_id': 'overrepresented-family'})

    with pytest.raises(ValidationError, match='at most five'):
        _manifest(ModelBenchTier.DEVELOPMENT, tuple(entries))


def test_family_fingerprints_and_scientific_clusters_are_structurally_enforced() -> None:
    entries = list(_entries(200))
    entries[1] = entries[1].model_copy(update={'generator_family_fingerprint_sha256': _hash(90_001)})
    with pytest.raises(ValidationError, match='one reviewed fingerprint'):
        _manifest(ModelBenchTier.DEVELOPMENT, tuple(entries))

    entries = list(_entries(200))
    for index in range(5, 10):
        entries[index] = entries[index].model_copy(
            update={'generator_family_fingerprint_sha256': entries[0].generator_family_fingerprint_sha256}
        )
    with pytest.raises(ValidationError, match='unique across families'):
        _manifest(ModelBenchTier.DEVELOPMENT, tuple(entries))

    entries = list(_entries(200))
    entries[1] = entries[1].model_copy(update={'scientific_cluster_id': 'different-anchor'})
    with pytest.raises(ValidationError, match='cannot span scientific clusters'):
        _manifest(ModelBenchTier.DEVELOPMENT, tuple(entries))


def test_suite_entries_and_embedded_aggregation_are_hash_bound() -> None:
    entries = list(_entries(5, family_width=1))
    entries[1] = entries[1].model_copy(update={'public_package_sha256': entries[0].public_package_sha256})
    with pytest.raises(ValidationError, match='public package hashes must be unique'):
        _manifest(ModelBenchTier.CONFORMANCE, tuple(entries))

    aggregation = ModelBenchAggregationContract()
    with pytest.raises(ValidationError, match='aggregation hash'):
        ModelBenchSuiteManifest(
            suite_id='modelbench-conformance-v0',
            suite_version='0.1.0',
            tier=ModelBenchTier.CONFORMANCE,
            episode_count=5,
            generator_family_count=5,
            scientific_cluster_count=5,
            episodes=_entries(5, family_width=1),
            action_contract_sha256=HASH,
            reward_contract_sha256=HASH,
            system_protocol_sha256=HASH,
            aggregation=aggregation,
            aggregation_contract_sha256='b' * 64,
        )


def test_local_suites_cannot_claim_or_mimic_a_sealed_release() -> None:
    with pytest.raises(ValidationError, match='cannot claim official'):
        _manifest(
            ModelBenchTier.DEVELOPMENT,
            _entries(200),
            official=True,
        )

    with pytest.raises(ValidationError, match='cannot carry a sealed'):
        _manifest(
            ModelBenchTier.CONFORMANCE,
            _entries(5, family_width=1),
            release=_release(),
        )


def test_official_claim_requires_attested_leaderboard_release() -> None:
    with pytest.raises(ValidationError, match='requires a release attestation'):
        _manifest(
            ModelBenchTier.SEALED_LEADERBOARD,
            _entries(1_000),
            release=_release(),
            official=True,
        )

    official = _manifest(
        ModelBenchTier.SEALED_LEADERBOARD,
        _entries(1_000),
        release=_release(attested=True),
        official=True,
    )
    assert official.official_score_eligible is True

    with pytest.raises(ValidationError, match='reserve suites cannot'):
        _manifest(
            ModelBenchTier.SEALED_RESERVE,
            _entries(250),
            release=_release(attested=True),
            official=True,
        )


def _system(**updates: object) -> ModelBenchSystemSpec:
    values: dict[str, object] = {
        'system_id': 'codex-gpt-5.6-sol',
        'harness': ModelBenchHarness.CODEX,
        'harness_version': '1.0.0',
        'adapter_version': '0.1.0',
        'executable': 'codex',
        'requested_model': 'gpt-5.6-sol',
        'reasoning_effort': 'high',
        'maximum_turns': 20,
        'wall_timeout_seconds': 1_800,
        'tool_policy_sha256': _hash(60_001),
        'harness_configuration_sha256': _hash(60_002),
        'model_configuration_sha256': _hash(60_003),
        'invocation_contract_sha256': _hash(60_004),
    }
    values.update(updates)
    return ModelBenchSystemSpec.model_validate(values)


def test_system_spec_distinguishes_system_and_fixed_runner_tracks() -> None:
    assert _system().comparison_track == ModelBenchComparisonTrack.SYSTEM

    fixed = _system(
        comparison_track=ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY,
        fixed_runner_id='modelbench-fixed-runner-v0',
    )
    assert fixed.fixed_runner_id == 'modelbench-fixed-runner-v0'

    with pytest.raises(ValidationError, match='require a fixed runner'):
        _system(comparison_track=ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY)
    with pytest.raises(ValidationError, match='cannot claim a fixed runner'):
        _system(fixed_runner_id='not-allowed')


def test_fixed_runner_contract_excludes_only_model_and_participant_identity_configuration() -> None:
    runner_fields: dict[str, object] = {
        'comparison_track': ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY,
        'fixed_runner_id': 'modelbench-fixed-runner-v0',
        'harness_executable_sha256': _hash(60_010),
        'environment_artifact_sha256': _hash(60_011),
    }
    reference = _system(**runner_fields)
    different_model = _system(
        **runner_fields,
        system_id='codex-other-model',
        requested_model='gpt-other',
        reasoning_effort='low',
        model_configuration_sha256=_hash(60_012),
        allowed_resolved_models=('gpt-other-20260714',),
    )

    assert reference.fixed_runner_contract() == different_model.fixed_runner_contract()
    assert (
        reference.fixed_runner_contract()
        != different_model.model_copy(update={'maximum_turns': 21}).fixed_runner_contract()
    )
    with pytest.raises(ValueError, match='only model-only systems'):
        _system().fixed_runner_contract()


def test_system_spec_predeclares_resolved_aliases_and_binds_entry_executable() -> None:
    system = _system(
        harness_executable_sha256=_hash(60_005),
        allowed_resolved_models=('claude-opus-4-8-20260701',),
    )

    assert system.harness_executable_sha256 == _hash(60_005)
    assert system.allowed_resolved_models == ('claude-opus-4-8-20260701',)

    with pytest.raises(ValidationError, match='must be unique'):
        _system(allowed_resolved_models=('resolved-model', 'resolved-model'))
    with pytest.raises(ValidationError, match='must be nonempty'):
        _system(allowed_resolved_models=('',))


def _successful_receipt(**updates: object) -> ModelBenchRunReceipt:
    started_at = datetime(2026, 7, 14, 12, tzinfo=timezone.utc)
    values: dict[str, object] = {
        'run_id': 'run-00001',
        'suite_id': 'modelbench-development-v0',
        'suite_tier': ModelBenchTier.DEVELOPMENT,
        'suite_manifest_sha256': _hash(70_001),
        'episode_id': 'episode-00001',
        'episode_manifest_sha256': _hash(70_002),
        'public_package_sha256': _hash(70_003),
        'system_id': 'claude-fable',
        'system_spec_sha256': _hash(70_004),
        'requested_model': 'claude-fable-5',
        'resolved_model': 'claude-opus-4-8',
        'status': ModelBenchRunStatus.SUCCESS,
        'started_at': started_at,
        'finished_at': started_at + timedelta(seconds=12),
        'duration_seconds': 12.0,
        'exit_code': 0,
        'trace_sha256': _hash(70_005),
        'stdout_sha256': _hash(70_006),
        'stderr_sha256': _hash(70_007),
        'raw_submission_sha256': _hash(70_008),
        'validated_action_sha256': _hash(70_009),
        'score_sha256': _hash(70_010),
        'applied_reward': 0.73,
    }
    values.update(updates)
    return ModelBenchRunReceipt.model_validate(values)


def test_success_receipt_records_requested_and_resolved_models() -> None:
    receipt = _successful_receipt()

    assert receipt.requested_model == 'claude-fable-5'
    assert receipt.resolved_model == 'claude-opus-4-8'
    assert receipt.official_score_eligible is False

    with pytest.raises(ValidationError, match='submission, action, and score'):
        _successful_receipt(score_sha256=None)


def test_local_receipt_can_honestly_record_unreported_model_resolution() -> None:
    receipt = _successful_receipt(resolved_model=None)

    assert receipt.requested_model == 'claude-fable-5'
    assert receipt.resolved_model is None
    assert receipt.official_score_eligible is False


def test_failed_receipts_cannot_publish_scores_or_positive_rewards() -> None:
    with pytest.raises(ValidationError, match='cannot publish a score'):
        _successful_receipt(
            status=ModelBenchRunStatus.HARNESS_FAILED,
            resolved_model=None,
            exit_code=2,
            raw_submission_sha256=None,
            validated_action_sha256=None,
            failure_reason='process exited',
        )

    with pytest.raises(ValidationError, match='cannot receive positive reward'):
        _successful_receipt(
            status=ModelBenchRunStatus.INVALID_SUBMISSION,
            validated_action_sha256=None,
            score_sha256=None,
            failure_reason='JSON schema mismatch',
        )


def test_local_receipt_cannot_claim_official_score_or_attestation() -> None:
    with pytest.raises(ValidationError, match='cannot claim official'):
        _successful_receipt(official_score_eligible=True)

    with pytest.raises(ValidationError, match='cannot carry an evaluator attestation'):
        _successful_receipt(
            evaluator_attestation_sha256=_hash(80_001),
        )

    sealed = _successful_receipt(
        suite_tier=ModelBenchTier.SEALED_LEADERBOARD,
        evaluator_attestation_sha256=_hash(80_001),
        official_score_eligible=True,
    )
    assert sealed.official_score_eligible is True


def test_receipt_timestamps_must_be_ordered_and_timezone_aware() -> None:
    with pytest.raises(ValidationError, match='timezone-aware'):
        _successful_receipt(
            started_at=datetime(2026, 7, 14, 12),
            finished_at=datetime(2026, 7, 14, 13),
        )

    now = datetime(2026, 7, 14, 12, tzinfo=timezone.utc)
    with pytest.raises(ValidationError, match='cannot finish before'):
        _successful_receipt(started_at=now, finished_at=now - timedelta(seconds=1))


def test_receipt_cross_validation_rejects_suite_or_system_substitution() -> None:
    suite = _manifest(ModelBenchTier.DEVELOPMENT, _entries(200))
    system = _system()
    entry = suite.episodes[1]
    receipt = _successful_receipt(
        suite_id=suite.suite_id,
        suite_tier=suite.tier,
        suite_manifest_sha256=sha256_json(suite),
        episode_id=entry.episode_id,
        episode_manifest_sha256=entry.clinical_manifest_sha256,
        public_package_sha256=entry.public_package_sha256,
        system_id=system.system_id,
        system_spec_sha256=sha256_json(system),
        requested_model=system.requested_model,
        resolved_model=system.requested_model,
    )
    receipt.validate_against(suite, system)

    forged = receipt.model_copy(update={'public_package_sha256': _hash(99_999)})
    with pytest.raises(ValueError, match='public package'):
        forged.validate_against(suite, system)

    different_system = system.model_copy(update={'harness_version': '2.0.0'})
    with pytest.raises(ValueError, match='system hash'):
        receipt.validate_against(suite, different_system)


def test_receipt_cross_validation_enforces_resolved_model_identity_policy() -> None:
    suite = _manifest(ModelBenchTier.DEVELOPMENT, _entries(200))
    system = _system()
    entry = suite.episodes[0]
    common: dict[str, object] = {
        'suite_id': suite.suite_id,
        'suite_tier': suite.tier,
        'suite_manifest_sha256': sha256_json(suite),
        'episode_id': entry.episode_id,
        'episode_manifest_sha256': entry.clinical_manifest_sha256,
        'public_package_sha256': entry.public_package_sha256,
        'system_id': system.system_id,
        'system_spec_sha256': sha256_json(system),
        'requested_model': system.requested_model,
    }

    unresolved_local = _successful_receipt(**common, resolved_model=None)
    unresolved_local.validate_against(suite, system)

    undeclared = _successful_receipt(**common, resolved_model='provider-model-20260714')
    with pytest.raises(ValueError, match='resolved model was not predeclared'):
        undeclared.validate_against(suite, system)

    alias_system = _system(allowed_resolved_models=('provider-model-20260714',))
    alias_common = {**common, 'system_spec_sha256': sha256_json(alias_system)}
    declared = _successful_receipt(
        **alias_common,
        resolved_model='provider-model-20260714',
    )
    declared.validate_against(suite, alias_system)

    official_suite = _manifest(
        ModelBenchTier.SEALED_LEADERBOARD,
        _entries(1_000),
        release=_release(attested=True),
        official=True,
    )
    official_entry = official_suite.episodes[0]
    unresolved_official = _successful_receipt(
        suite_id=official_suite.suite_id,
        suite_tier=official_suite.tier,
        suite_manifest_sha256=sha256_json(official_suite),
        episode_id=official_entry.episode_id,
        episode_manifest_sha256=official_entry.clinical_manifest_sha256,
        public_package_sha256=official_entry.public_package_sha256,
        system_id=system.system_id,
        system_spec_sha256=sha256_json(system),
        requested_model=system.requested_model,
        resolved_model=None,
    )
    with pytest.raises(ValueError, match='official successful.*resolved model identity'):
        unresolved_official.validate_against(official_suite, system)


def test_allowlisted_evaluation_persists_matching_isolation_receipt() -> None:
    suite = _manifest(ModelBenchTier.DEVELOPMENT, _entries(200))
    entry = suite.episodes[0]
    contract_sha256 = _hash(90_001)
    system = _system(
        network_policy=ModelBenchNetworkPolicy.ALLOWLISTED,
        environment_artifact_sha256=contract_sha256,
    )
    started = datetime(2026, 7, 14, 12, tzinfo=timezone.utc)
    isolation = DockerIsolationExecutionReceipt(
        run_id='run-00001',
        episode_id=entry.episode_id,
        harness_request_sha256=_hash(90_002),
        harness_plan_sha256=_hash(90_003),
        contract_sha256=contract_sha256,
        plan_sha256=_hash(90_004),
        docker_server_version='29.5.2',
        docker_security_options=('name=apparmor', 'name=seccomp,profile=builtin'),
        worker_image=f'sha256:{_hash(90_005)}',
        broker_image=f'sha256:{_hash(90_006)}',
        network_inspection_sha256=_hash(90_007),
        worker_inspection_sha256=_hash(90_008),
        broker_inspection_sha256=_hash(90_009),
        broker_log_sha256=_hash(90_010),
        started_at=started,
        finished_at=started + timedelta(seconds=1),
        worker_exit_code=2,
        worker_timed_out=False,
        worker_output_overflow=False,
        filesystem_policy_enforced=True,
        egress_topology_enforced=True,
        cleanup_succeeded=True,
        credentials_visible_to_worker=True,
    )
    receipt = _successful_receipt(
        run_id=isolation.run_id,
        suite_id=suite.suite_id,
        suite_tier=suite.tier,
        suite_manifest_sha256=sha256_json(suite),
        episode_id=entry.episode_id,
        episode_manifest_sha256=entry.clinical_manifest_sha256,
        public_package_sha256=entry.public_package_sha256,
        system_id=system.system_id,
        system_spec_sha256=sha256_json(system),
        requested_model=system.requested_model,
        resolved_model=None,
        status=ModelBenchRunStatus.HARNESS_FAILED,
        exit_code=2,
        raw_submission_sha256=None,
        validated_action_sha256=None,
        score_sha256=None,
        applied_reward=-1.0,
        failure_reason='isolated harness failed',
        isolation_receipt_sha256=sha256_json(isolation),
    )
    record = ModelBenchEvaluationRecord(receipt=receipt, isolation_receipt=isolation)
    record.validate_against(suite, system)

    with pytest.raises(ValidationError, match='missing isolation receipt'):
        ModelBenchEvaluationRecord(receipt=receipt)

    wrong_isolation = isolation.model_copy(update={'contract_sha256': _hash(90_011)})
    wrong_receipt = receipt.model_copy(update={'isolation_receipt_sha256': sha256_json(wrong_isolation)})
    wrong_record = ModelBenchEvaluationRecord(receipt=wrong_receipt, isolation_receipt=wrong_isolation)
    with pytest.raises(ValueError, match='frozen system contract'):
        wrong_record.validate_against(suite, system)
