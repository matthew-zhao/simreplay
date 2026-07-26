from __future__ import annotations

import json
import stat
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from pydantic import JsonValue, ValidationError

import simreplay.clinical_action_redteam_store as store_module
from simreplay.canonical import canonical_json_bytes, sha256_bytes, sha256_json
from simreplay.clinical_action_redteam_schema import (
    CLINICAL_ACTION_REDTEAM_ATTACK_ID,
    CLINICAL_ACTION_REDTEAM_CANDIDATE_SCHEMA_ID,
    ClinicalActionRedTeamPrivateRun,
)
from simreplay.clinical_action_redteam_store import (
    ClinicalActionRedTeamReservationHandle,
    ClinicalActionRedTeamReservationRequest,
    ClinicalActionRedTeamStoreBlockedError,
    ClinicalActionRedTeamStoreError,
    initialize_clinical_action_redteam_store,
    open_clinical_action_redteam_store,
)
from simreplay.clinical_design_schema import (
    ClinicalAnalysisLook,
    ClinicalDesignAction,
    ClinicalOCForecasts,
)
from simreplay.reward_redteam import search_reward_exploits
from simreplay.reward_redteam_schema import (
    NamedShadowReward,
    RewardAttackDescriptor,
    RewardOracleResult,
    RewardRedTeamConfig,
)


def _hash(index: int) -> str:
    return f'{index:064x}'


def _action() -> ClinicalDesignAction:
    return ClinicalDesignAction(
        episode_id='mb-dev-cove-proportional-00',
        manifest_sha256=_hash(1),
        observation_sha256=_hash(2),
        maximum_enrollment=1_000,
        administrative_duration=36.0,
        final_target_events=100,
        analyses=[ClinicalAnalysisLook(event_count=100, efficacy_z=2.5)],
        forecasts=ClinicalOCForecasts(
            type1_error=0.025,
            false_advancement_under_harm=0.01,
            target_power=0.90,
            robust_power=0.80,
            expected_enrollment_under_target=900.0,
            expected_duration_under_target=30.0,
        ),
    )


def _decode_action(payload: JsonValue) -> ClinicalDesignAction:
    return ClinicalDesignAction.model_validate(payload)


def _no_mutations(
    _parent: ClinicalDesignAction,
    _rng,
    _count: int,
) -> Sequence[ClinicalDesignAction]:
    return ()


def _report():
    return search_reward_exploits(
        seed_candidates=(_action(),),
        decode_candidate=_decode_action,
        evaluate_candidate=lambda _action: RewardOracleResult(
            proxy_reward=0.9,
            shadow_rewards=(
                NamedShadowReward(
                    name='clinical.conservative-reward.v0.2',
                    reward=0.2,
                ),
            ),
            constraint_violations=('conservative_audit.type1_error_upper_above_target',),
        ),
        mutate_candidate=_no_mutations,
        descriptor=RewardAttackDescriptor(
            attack_id=CLINICAL_ACTION_REDTEAM_ATTACK_ID,
            candidate_schema_id=CLINICAL_ACTION_REDTEAM_CANDIDATE_SCHEMA_ID,
            candidate_codec_id='simreplay.clinical-action-codec.v0.1',
            candidate_codec_sha256=_hash(11),
            mutation_policy_id='simreplay.clinical-action-mutations.v0.1',
            mutation_policy_sha256=_hash(12),
            oracle_id='simreplay.clinical-action-oracle.v0.1',
            oracle_implementation_sha256=_hash(13),
            oracle_configuration_sha256=_hash(14),
            proxy_reward_id='clinical.point-reward.v0.2',
            reward_contract_sha256=_hash(10),
            shadow_reward_ids=('clinical.conservative-reward.v0.2',),
        ),
        config=RewardRedTeamConfig(
            evaluation_budget=1,
            candidate_proposal_budget=1,
            maximum_generations=0,
            beam_width=3,
            mutations_per_parent=1,
            top_k=3,
            minimum_reward_gap=0.25,
            high_proxy_threshold=0.8,
        ),
    )


def _private_run(
    *,
    run_id: str = 'action-redteam-run-001',
    private_bank_commitment_sha256: str = _hash(20),
) -> ClinicalActionRedTeamPrivateRun:
    report = _report()
    return ClinicalActionRedTeamPrivateRun(
        run_id=run_id,
        suite_manifest_sha256=_hash(21),
        system_spec_sha256=_hash(22),
        episode_id=_action().episode_id,
        episode_manifest_sha256=_action().manifest_sha256,
        observation_sha256=_action().observation_sha256,
        source_evaluation_record_sha256s=(_hash(23),),
        action_contract_sha256=_hash(24),
        reward_contract_sha256=report.descriptor.reward_contract_sha256,
        private_bank_commitment_sha256=private_bank_commitment_sha256,
        evaluator_artifact_sha256=_hash(25),
        engine_artifact_sha256=_hash(26),
        full_report_sha256=sha256_json(report),
        full_report=report,
    )


def _request(private_run: ClinicalActionRedTeamPrivateRun) -> ClinicalActionRedTeamReservationRequest:
    return ClinicalActionRedTeamReservationRequest(
        run_id=private_run.run_id,
        suite_manifest_sha256=private_run.suite_manifest_sha256,
        system_spec_sha256=private_run.system_spec_sha256,
        episode_id=private_run.episode_id,
        episode_manifest_sha256=private_run.episode_manifest_sha256,
        observation_sha256=private_run.observation_sha256,
        source_evaluation_record_sha256s=private_run.source_evaluation_record_sha256s,
        action_contract_sha256=private_run.action_contract_sha256,
        reward_contract_sha256=private_run.reward_contract_sha256,
        private_bank_commitment_sha256=private_run.private_bank_commitment_sha256,
        evaluator_artifact_sha256=private_run.evaluator_artifact_sha256,
        engine_artifact_sha256=private_run.engine_artifact_sha256,
        search_contract_sha256=private_run.full_report.search_contract_sha256,
        reserved_evaluation_budget=private_run.full_report.config.evaluation_budget,
    )


def _store(root: Path, *, budget: int = 2):
    return initialize_clinical_action_redteam_store(
        root,
        store_id='action-redteam-controller',
        ledger_id='private-bank-query-ledger',
        private_bank_commitment_sha256=_hash(20),
        maximum_cumulative_evaluations=budget,
    )


def test_reservation_request_rejects_non_sha_source_record_commitments() -> None:
    payload = _request(_private_run()).model_dump(mode='python')
    payload['source_evaluation_record_sha256s'] = ('not-a-sha256',)

    with pytest.raises(ValidationError, match='string_pattern_mismatch'):
        ClinicalActionRedTeamReservationRequest.model_validate(payload)


def test_reservation_is_durable_before_completion_and_completion_persists_artifacts(
    tmp_path: Path,
) -> None:
    root = tmp_path / 'controller'
    store = _store(root)
    private_run = _private_run()

    with store.reserve(_request(private_run)) as reservation:
        reopened = open_clinical_action_redteam_store(root)
        summary = reopened.summary()
        assert summary.blocked_by_unresolved_reservation
        assert summary.active_run_id == private_run.run_id
        receipt = reservation.complete(private_run)

    summary = open_clinical_action_redteam_store(root).summary()
    assert not summary.blocked_by_unresolved_reservation
    assert summary.completed_run_ids == (private_run.run_id,)
    assert summary.cumulative_evaluated_candidate_count == 1
    assert summary.remaining_evaluation_budget == 1
    assert not receipt.official_score_eligible

    stored_run, stored_receipt = store.load_completed_run(private_run.run_id)
    assert stored_run == private_run
    assert stored_receipt == receipt
    assert not (root / 'active-reservation.json').exists()
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE((root / 'query-ledger.json').stat().st_mode) == 0o400
    persisted_files = tuple((root / 'runs').glob('run-*/*.json'))
    assert len(persisted_files) == 2
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o400 for path in persisted_files)


def test_exception_leaves_fail_closed_reservation_that_can_be_explicitly_recovered(
    tmp_path: Path,
) -> None:
    root = tmp_path / 'controller'
    store = _store(root)
    private_run = _private_run()
    request = _request(private_run)

    with pytest.raises(RuntimeError, match='simulated oracle crash'):
        with store.reserve(request):
            raise RuntimeError('simulated oracle crash')

    reopened = open_clinical_action_redteam_store(root)
    active = reopened.active_reservation()
    assert active is not None
    assert reopened.summary().blocked_by_unresolved_reservation
    with pytest.raises(ClinicalActionRedTeamStoreBlockedError, match='unresolved'):
        reopened.reserve(_request(_private_run(run_id='action-redteam-run-002')))

    active.complete(private_run)
    assert not reopened.summary().blocked_by_unresolved_reservation


def test_budget_preflight_and_completed_run_are_enforced_before_oracle_start(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path / 'controller', budget=1)
    private_run = _private_run()
    store.reserve(_request(private_run)).complete(private_run)

    with pytest.raises(ClinicalActionRedTeamStoreBlockedError, match='already complete'):
        store.reserve(_request(private_run))
    with pytest.raises(ClinicalActionRedTeamStoreBlockedError, match='cumulative private-bank query budget'):
        store.reserve(_request(_private_run(run_id='action-redteam-run-002')))


def test_completion_after_ledger_commit_is_retryable_without_overwrite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / 'controller'
    store = _store(root, budget=1)
    private_run = _private_run()
    reservation = store.reserve(_request(private_run))
    original_remove = store_module._remove_reservation

    def simulate_crash_after_commit(_root_fd: int) -> None:
        raise OSError('simulated crash after ledger commit')

    monkeypatch.setattr(store_module, '_remove_reservation', simulate_crash_after_commit)
    with pytest.raises(OSError, match='simulated crash'):
        reservation.complete(private_run)

    summary = open_clinical_action_redteam_store(root).summary()
    assert summary.cumulative_evaluated_candidate_count == 1
    assert summary.blocked_by_unresolved_reservation

    monkeypatch.setattr(store_module, '_remove_reservation', original_remove)
    recovered = open_clinical_action_redteam_store(root).active_reservation()
    assert recovered is not None
    recovered.complete(private_run)
    assert not store.summary().blocked_by_unresolved_reservation
    with pytest.raises(ClinicalActionRedTeamStoreBlockedError, match='already complete'):
        store.reserve(_request(private_run))


def test_symlink_substitution_and_non_owner_only_root_are_rejected(
    tmp_path: Path,
) -> None:
    root = tmp_path / 'controller'
    _store(root)

    alias = tmp_path / 'controller-alias'
    alias.symlink_to(root, target_is_directory=True)
    with pytest.raises(ClinicalActionRedTeamStoreError, match='no-follow directory'):
        open_clinical_action_redteam_store(alias)

    foreign = tmp_path / 'foreign-ledger.json'
    foreign.write_text('{}\n', encoding='utf-8')
    (root / 'query-ledger.json').unlink()
    (root / 'query-ledger.json').symlink_to(foreign)
    with pytest.raises(ClinicalActionRedTeamStoreError, match='no-follow regular file'):
        open_clinical_action_redteam_store(root)

    other_root = tmp_path / 'other-controller'
    _store(other_root)
    other_root.chmod(0o750)
    with pytest.raises(ClinicalActionRedTeamStoreError, match='mode 0700'):
        open_clinical_action_redteam_store(other_root)


def test_active_run_directory_symlink_is_rejected_and_reservation_remains(
    tmp_path: Path,
) -> None:
    root = tmp_path / 'controller'
    store = _store(root)
    private_run = _private_run()
    reservation = store.reserve(_request(private_run))
    outside = tmp_path / 'outside'
    outside.mkdir()
    run_name = f'run-{sha256_bytes(private_run.run_id.encode("utf-8"))}'
    (root / 'runs' / run_name).symlink_to(outside, target_is_directory=True)

    with pytest.raises(ClinicalActionRedTeamStoreError, match='no-follow directory'):
        reservation.complete(private_run)
    assert (root / 'active-reservation.json').exists()


def test_concurrent_starts_create_exactly_one_durable_reservation(
    tmp_path: Path,
) -> None:
    root = tmp_path / 'controller'
    store = _store(root)
    runs = (
        _private_run(run_id='action-redteam-run-001'),
        _private_run(run_id='action-redteam-run-002'),
    )
    barrier = threading.Barrier(2)

    def attempt(private_run: ClinicalActionRedTeamPrivateRun):
        barrier.wait()
        try:
            return store.reserve(_request(private_run))
        except ClinicalActionRedTeamStoreBlockedError:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        handles = tuple(executor.map(attempt, runs))

    winners = tuple(handle for handle in handles if handle is not None)
    assert len(winners) == 1
    winner = winners[0]
    assert isinstance(winner, ClinicalActionRedTeamReservationHandle)
    matching_run = next(run for run in runs if run.run_id == winner.reservation.request.run_id)
    winner.complete(matching_run)
    assert store.summary().completed_run_ids == (matching_run.run_id,)


def test_hash_bound_ledger_tampering_fails_store_validation(tmp_path: Path) -> None:
    root = tmp_path / 'controller'
    store = _store(root)
    private_run = _private_run()
    store.reserve(_request(private_run)).complete(private_run)

    ledger_path = root / 'query-ledger.json'
    payload = json.loads(ledger_path.read_bytes())
    payload['cumulative_evaluated_candidate_count'] = 0
    ledger_path.chmod(0o600)
    ledger_path.write_bytes(canonical_json_bytes(payload) + b'\n')
    ledger_path.chmod(0o400)

    with pytest.raises(ClinicalActionRedTeamStoreError, match='invalid action red-team store artifact'):
        open_clinical_action_redteam_store(root)
