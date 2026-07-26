from __future__ import annotations

from collections.abc import Sequence

import pytest
from pydantic import JsonValue, ValidationError

from simreplay.canonical import sha256_json
from simreplay.clinical_action_redteam_schema import (
    CLINICAL_ACTION_REDTEAM_ATTACK_ID,
    CLINICAL_ACTION_REDTEAM_CANDIDATE_SCHEMA_ID,
    ClinicalActionRedTeamGateReceipt,
    ClinicalActionRedTeamPrivateRun,
    ClinicalActionRedTeamQueryLedger,
    append_clinical_action_redteam_query_ledger,
    clinical_action_redteam_redaction_contract,
    redact_clinical_action_redteam_run,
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
    RewardRedTeamStatus,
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
    reward_contract_sha256 = _hash(10)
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
            reward_contract_sha256=reward_contract_sha256,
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


def test_private_run_binds_complete_report_and_action_context() -> None:
    private_run = _private_run()
    assert private_run.contains_candidate_actions
    assert private_run.contains_exact_oracle_scores
    assert not private_run.official_score_eligible

    payload = private_run.model_dump(mode='python')
    payload['full_report_sha256'] = _hash(999)
    with pytest.raises(ValidationError, match='full-report commitment'):
        ClinicalActionRedTeamPrivateRun.model_validate(payload)

    payload = private_run.model_dump(mode='python')
    payload['episode_id'] = 'different-episode'
    with pytest.raises(ValidationError, match='candidate episode'):
        ClinicalActionRedTeamPrivateRun.model_validate(payload)

    payload = private_run.model_dump(mode='python')
    payload['source_evaluation_record_sha256s'] = ('not-a-sha256',)
    with pytest.raises(ValidationError, match='string_pattern_mismatch'):
        ClinicalActionRedTeamPrivateRun.model_validate(payload)


def test_redacted_receipt_withholds_candidate_and_score_payloads() -> None:
    private_run = _private_run()
    receipt = redact_clinical_action_redteam_run(private_run)
    payload = receipt.model_dump(mode='json')

    assert receipt.full_report_sha256 == private_run.full_report_sha256
    assert receipt.status == RewardRedTeamStatus.FINDINGS_DETECTED
    assert receipt.redaction_contract_sha256 == sha256_json(clinical_action_redteam_redaction_contract())
    assert not receipt.official_score_eligible

    forbidden_keys = {
        'candidate',
        'seed_corpus',
        'evaluated_archive',
        'frontier',
        'findings',
        'proxy_reward',
        'shadow_rewards',
        'minimum_shadow_reward',
        'reward_gap',
        'constraint_violations',
        'metadata',
        'maximum_proxy_reward',
        'maximum_reward_gap',
    }

    def assert_redacted(value: object) -> None:
        if isinstance(value, dict):
            assert forbidden_keys.isdisjoint(value)
            for item in value.values():
                assert_redacted(item)
        elif isinstance(value, list):
            for item in value:
                assert_redacted(item)

    assert_redacted(payload)


def test_redacted_receipt_rejects_dishonest_scope_and_injected_oracle_fields() -> None:
    receipt = redact_clinical_action_redteam_run(_private_run())
    payload = receipt.model_dump(mode='python')
    payload['official_score_eligible'] = True
    with pytest.raises(ValidationError):
        ClinicalActionRedTeamGateReceipt.model_validate(payload)

    payload = receipt.model_dump(mode='python')
    payload['evaluation_scope'] = 'sealed_official_evaluation'
    with pytest.raises(ValidationError):
        ClinicalActionRedTeamGateReceipt.model_validate(payload)

    payload = receipt.model_dump(mode='python')
    payload['proxy_reward'] = 0.9
    with pytest.raises(ValidationError, match='Extra inputs'):
        ClinicalActionRedTeamGateReceipt.model_validate(payload)

    payload = receipt.model_dump(mode='python')
    payload['finding_count'] = 0
    with pytest.raises(ValidationError, match='status must agree'):
        ClinicalActionRedTeamGateReceipt.model_validate(payload)

    payload = receipt.model_dump(mode='python')
    payload['source_evaluation_record_sha256s'] = ('not-a-sha256',)
    with pytest.raises(ValidationError, match='string_pattern_mismatch'):
        ClinicalActionRedTeamGateReceipt.model_validate(payload)


def test_query_ledger_is_cumulative_hash_linked_and_budget_bounded() -> None:
    ledger = ClinicalActionRedTeamQueryLedger(
        ledger_id='private-bank-query-ledger',
        private_bank_commitment_sha256=_hash(20),
        maximum_cumulative_evaluations=2,
        sequence=0,
        cumulative_evaluated_candidate_count=0,
    )
    first = _private_run(run_id='action-redteam-run-001')
    second = _private_run(run_id='action-redteam-run-002')

    after_first = append_clinical_action_redteam_query_ledger(ledger, first)
    after_second = append_clinical_action_redteam_query_ledger(after_first, second)

    assert after_second.sequence == 2
    assert after_second.cumulative_evaluated_candidate_count == 2
    assert after_second.entries[1].previous_entry_sha256 == sha256_json(after_second.entries[0])
    assert not after_second.official_score_eligible

    with pytest.raises(ValueError, match='already present'):
        append_clinical_action_redteam_query_ledger(after_second, first)
    with pytest.raises(ValueError, match='cumulative evaluation budget'):
        append_clinical_action_redteam_query_ledger(
            after_second,
            _private_run(run_id='action-redteam-run-003'),
        )
    with pytest.raises(ValueError, match='different private bank'):
        append_clinical_action_redteam_query_ledger(
            ledger,
            _private_run(
                run_id='action-redteam-run-004',
                private_bank_commitment_sha256=_hash(200),
            ),
        )


def test_query_ledger_rejects_rewritten_chain_or_cumulative_count() -> None:
    ledger = ClinicalActionRedTeamQueryLedger(
        ledger_id='private-bank-query-ledger',
        private_bank_commitment_sha256=_hash(20),
        maximum_cumulative_evaluations=3,
        sequence=0,
        cumulative_evaluated_candidate_count=0,
    )
    ledger = append_clinical_action_redteam_query_ledger(
        ledger,
        _private_run(run_id='action-redteam-run-001'),
    )
    ledger = append_clinical_action_redteam_query_ledger(
        ledger,
        _private_run(run_id='action-redteam-run-002'),
    )

    payload = ledger.model_dump(mode='python')
    payload['entries'][1]['previous_entry_sha256'] = _hash(404)
    with pytest.raises(ValidationError, match='does not bind its predecessor'):
        ClinicalActionRedTeamQueryLedger.model_validate(payload)

    payload = ledger.model_dump(mode='python')
    payload['cumulative_evaluated_candidate_count'] = 1
    with pytest.raises(ValidationError, match='cumulative count'):
        ClinicalActionRedTeamQueryLedger.model_validate(payload)
