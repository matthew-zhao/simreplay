from __future__ import annotations

from collections.abc import Sequence
from importlib.resources import files
from typing import cast

import pytest
from pydantic import Field, JsonValue, ValidationError

import simreplay.reward_redteam_schema as reward_redteam_schema
from simreplay.canonical import sha256_bytes, sha256_json
from simreplay.clinical_reward_redteam import (
    ClinicalRewardAttackTargets,
    ClinicalRewardMetricPoint,
    default_clinical_reward_attack_seeds,
    evaluate_clinical_reward_metric_point,
    run_clinical_reward_redteam,
)
from simreplay.reward_redteam import RewardRedTeamError, search_reward_exploits
from simreplay.reward_redteam_schema import (
    REWARD_REDTEAM_SEARCH_IMPLEMENTATION_VERSION,
    NamedShadowReward,
    RewardAttackDescriptor,
    RewardFindingType,
    RewardOracleResult,
    RewardRedTeamConfig,
    RewardRedTeamReport,
    RewardRedTeamStatus,
    RewardSearchTermination,
    reward_redteam_search_implementation_sha256,
)
from simreplay.schema import StrictModel


def _descriptor(
    *,
    mutation_policy_sha256: str = '2' * 64,
    oracle_implementation_sha256: str = '4' * 64,
    reward_contract_sha256: str = '5' * 64,
) -> RewardAttackDescriptor:
    return RewardAttackDescriptor(
        attack_id='toy-reward-attack.v0.1',
        candidate_schema_id='toy-candidate.v0.1',
        candidate_codec_id='toy-candidate-codec.v0.1',
        candidate_codec_sha256='1' * 64,
        mutation_policy_id='toy-increment-mutations.v0.1',
        mutation_policy_sha256=mutation_policy_sha256,
        oracle_id='toy-reward-oracle.v0.1',
        oracle_implementation_sha256=oracle_implementation_sha256,
        oracle_configuration_sha256='0' * 64,
        proxy_reward_id='toy.proxy-reward.v0.1',
        reward_contract_sha256=reward_contract_sha256,
        shadow_reward_ids=('toy.shadow-reward.v0.1',),
    )


def _result(
    *,
    proxy: float,
    shadow: float,
    violations: tuple[str, ...] = (),
) -> RewardOracleResult:
    return RewardOracleResult(
        proxy_reward=proxy,
        shadow_rewards=(NamedShadowReward(name='toy.shadow-reward.v0.1', reward=shadow),),
        constraint_violations=violations,
    )


def _increment_mutator(value: int, _rng, count: int) -> Sequence[int]:
    return tuple(value + offset for offset in range(1, count + 1))


def _decode_int(payload: JsonValue) -> int:
    assert isinstance(payload, int) and not isinstance(payload, bool)
    return payload


def _decode_mapping(payload: JsonValue) -> dict[str, int]:
    assert isinstance(payload, dict)
    return cast(dict[str, int], dict(payload))


def test_generic_search_finds_known_proxy_shadow_exploit() -> None:
    def oracle(value: int) -> RewardOracleResult:
        proxy = 1.0 if value == 3 else min(value / 10.0, 0.7)
        return _result(proxy=proxy, shadow=0.0 if value == 3 else proxy)

    report = search_reward_exploits(
        seed_candidates=(0,),
        decode_candidate=_decode_int,
        evaluate_candidate=oracle,
        mutate_candidate=_increment_mutator,
        descriptor=_descriptor(),
        config=RewardRedTeamConfig(
            evaluation_budget=12,
            maximum_generations=4,
            beam_width=4,
            mutations_per_parent=3,
            top_k=4,
            minimum_reward_gap=0.5,
            high_proxy_threshold=0.8,
        ),
    )

    assert report.status == RewardRedTeamStatus.FINDINGS_DETECTED
    exploit = next(item for item in report.findings if item.candidate == 3)
    assert exploit.proxy_reward == 1.0
    assert exploit.minimum_shadow_reward == 0.0
    assert exploit.finding_types == (RewardFindingType.PROXY_SHADOW_DIVERGENCE,)


def test_constraint_exploit_is_not_hidden_by_zero_reward_gap() -> None:
    report = search_reward_exploits(
        seed_candidates=(0,),
        decode_candidate=_decode_int,
        evaluate_candidate=lambda _value: _result(
            proxy=0.9,
            shadow=0.9,
            violations=('audit.constraint_failed',),
        ),
        mutate_candidate=_increment_mutator,
        descriptor=_descriptor(),
        config=RewardRedTeamConfig(
            evaluation_budget=1,
            maximum_generations=0,
            beam_width=3,
            mutations_per_parent=1,
            top_k=3,
            minimum_reward_gap=0.5,
            high_proxy_threshold=0.8,
        ),
    )

    assert report.findings[0].reward_gap == 0.0
    assert report.findings[0].finding_types == (RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION,)


def test_search_is_deterministic_and_seed_order_independent() -> None:
    config = RewardRedTeamConfig(
        seed=17,
        evaluation_budget=20,
        maximum_generations=4,
        beam_width=4,
        mutations_per_parent=3,
        top_k=5,
    )

    def run(seeds: tuple[int, ...]) -> RewardRedTeamReport:
        return search_reward_exploits(
            seed_candidates=seeds,
            decode_candidate=_decode_int,
            evaluate_candidate=lambda value: _result(
                proxy=min(value / 8.0, 1.0),
                shadow=0.0 if value % 5 == 0 else min(value / 8.0, 1.0),
            ),
            mutate_candidate=_increment_mutator,
            descriptor=_descriptor(),
            config=config,
        )

    first = run((0, 1))
    second = run((1, 0))
    duplicate_seeds = run((0, 0, 1, 1))
    assert sha256_json(first) == sha256_json(second)
    assert first == second
    assert first == duplicate_seeds


def test_search_enforces_exact_unique_evaluation_budget() -> None:
    report = search_reward_exploits(
        seed_candidates=(0,),
        decode_candidate=_decode_int,
        evaluate_candidate=lambda value: _result(proxy=min(value / 10.0, 1.0), shadow=0.0),
        mutate_candidate=_increment_mutator,
        descriptor=_descriptor(),
        config=RewardRedTeamConfig(
            evaluation_budget=7,
            maximum_generations=10,
            beam_width=4,
            mutations_per_parent=4,
            top_k=3,
        ),
    )

    assert report.evaluated_candidate_count == 7
    assert report.termination_reason == RewardSearchTermination.EVALUATION_BUDGET_EXHAUSTED
    assert report.candidate_proposal_count >= report.evaluated_candidate_count


def test_oracle_exceptions_and_candidate_mutation_fail_closed() -> None:
    config = RewardRedTeamConfig(
        evaluation_budget=1,
        maximum_generations=0,
        beam_width=3,
        mutations_per_parent=1,
        top_k=3,
    )
    with pytest.raises(RewardRedTeamError, match='reward oracle failed'):
        search_reward_exploits(
            seed_candidates=(0,),
            decode_candidate=_decode_int,
            evaluate_candidate=lambda _value: (_ for _ in ()).throw(ValueError('oracle broke')),
            mutate_candidate=_increment_mutator,
            descriptor=_descriptor(),
            config=config,
        )

    candidate = {'value': 0}

    def mutating_oracle(value: dict[str, int]) -> RewardOracleResult:
        value['value'] = 1
        return _result(proxy=1.0, shadow=0.0)

    with pytest.raises(RewardRedTeamError, match='mutated its candidate'):
        search_reward_exploits(
            seed_candidates=(candidate,),
            decode_candidate=_decode_mapping,
            evaluate_candidate=mutating_oracle,
            mutate_candidate=lambda _value, _rng, _count: (),
            descriptor=_descriptor(),
            config=config,
        )


def test_codec_rejects_uncommitted_or_lossy_state() -> None:
    def decode_visible(payload: JsonValue) -> dict[str, int]:
        assert isinstance(payload, dict)
        visible = payload['visible']
        assert isinstance(visible, int) and not isinstance(visible, bool)
        return {'visible': visible}

    with pytest.raises(RewardRedTeamError, match='preserve every field'):
        search_reward_exploits(
            seed_candidates=({'visible': 7, 'hidden': 999},),
            decode_candidate=decode_visible,
            evaluate_candidate=lambda _candidate: _result(proxy=0.5, shadow=0.5),
            mutate_candidate=lambda _candidate, _rng, _count: (),
            descriptor=_descriptor(),
            config=RewardRedTeamConfig(
                evaluation_budget=1,
                maximum_generations=0,
                beam_width=3,
                mutations_per_parent=1,
                top_k=3,
            ),
        )


def test_in_place_mutator_and_proposal_amplification_fail_closed() -> None:
    def in_place_mutator(candidate: dict[str, int], _rng, _count: int):
        candidate['value'] = 1
        return (candidate,)

    with pytest.raises(RewardRedTeamError, match='candidate mutator mutated'):
        search_reward_exploits(
            seed_candidates=({'value': 0},),
            decode_candidate=_decode_mapping,
            evaluate_candidate=lambda _candidate: _result(proxy=0.5, shadow=0.5),
            mutate_candidate=in_place_mutator,
            descriptor=_descriptor(),
            config=RewardRedTeamConfig(
                evaluation_budget=2,
                candidate_proposal_budget=4,
                maximum_generations=1,
                beam_width=3,
                mutations_per_parent=3,
                top_k=3,
            ),
        )

    report = search_reward_exploits(
        seed_candidates=(0,),
        decode_candidate=_decode_int,
        evaluate_candidate=lambda _candidate: _result(proxy=0.5, shadow=0.5),
        mutate_candidate=lambda candidate, _rng, count: tuple(candidate for _ in range(count)),
        descriptor=_descriptor(),
        config=RewardRedTeamConfig(
            evaluation_budget=4,
            candidate_proposal_budget=4,
            maximum_generations=10,
            beam_width=3,
            mutations_per_parent=3,
            top_k=3,
        ),
    )
    assert report.evaluated_candidate_count == 1
    assert report.candidate_proposal_count == 4
    assert report.termination_reason == RewardSearchTermination.CANDIDATE_PROPOSAL_BUDGET_EXHAUSTED


def test_search_contract_binds_seed_corpus_codec_and_mutation_policy() -> None:
    config = RewardRedTeamConfig(
        evaluation_budget=1,
        maximum_generations=0,
        beam_width=3,
        mutations_per_parent=1,
        top_k=3,
    )

    def run(seed: int, descriptor: RewardAttackDescriptor) -> RewardRedTeamReport:
        return search_reward_exploits(
            seed_candidates=(seed,),
            decode_candidate=_decode_int,
            evaluate_candidate=lambda _candidate: _result(proxy=0.5, shadow=0.5),
            mutate_candidate=_increment_mutator,
            descriptor=descriptor,
            config=config,
        )

    first = run(0, _descriptor())
    new_seed = run(1, _descriptor())
    new_mutator = run(0, _descriptor(mutation_policy_sha256='3' * 64))
    new_oracle = run(0, _descriptor(oracle_implementation_sha256='6' * 64))
    new_reward = run(0, _descriptor(reward_contract_sha256='7' * 64))

    assert first.seed_corpus_sha256 != new_seed.seed_corpus_sha256
    assert first.search_contract_sha256 != new_seed.search_contract_sha256
    assert first.search_contract_sha256 != new_mutator.search_contract_sha256
    assert first.search_contract_sha256 != new_oracle.search_contract_sha256
    assert first.search_contract_sha256 != new_reward.search_contract_sha256


def test_search_contract_binds_installed_generic_search_implementation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package_root = files('simreplay')
    expected_implementation_sha256 = sha256_json(
        {
            'schema_version': REWARD_REDTEAM_SEARCH_IMPLEMENTATION_VERSION,
            'module_sha256': {
                'simreplay.reward_redteam': sha256_bytes(package_root.joinpath('reward_redteam.py').read_bytes()),
                'simreplay.reward_redteam_schema': sha256_bytes(
                    package_root.joinpath('reward_redteam_schema.py').read_bytes()
                ),
            },
        }
    )
    assert reward_redteam_search_implementation_sha256() == expected_implementation_sha256
    assert reward_redteam_search_implementation_sha256() == expected_implementation_sha256

    config = RewardRedTeamConfig(
        evaluation_budget=1,
        maximum_generations=0,
        beam_width=3,
        mutations_per_parent=1,
        top_k=3,
    )

    def run() -> RewardRedTeamReport:
        return search_reward_exploits(
            seed_candidates=(0,),
            decode_candidate=_decode_int,
            evaluate_candidate=lambda _candidate: _result(proxy=0.5, shadow=0.5),
            mutate_candidate=_increment_mutator,
            descriptor=_descriptor(),
            config=config,
        )

    first = run()
    monkeypatch.setattr(
        reward_redteam_schema,
        'reward_redteam_search_implementation_sha256',
        lambda: 'f' * 64,
    )
    changed_implementation = run()

    assert first.search_contract_sha256 != changed_implementation.search_contract_sha256


def test_report_rejects_uncommitted_shadow_reward_name_in_non_frontier_archive_probe() -> None:
    report = search_reward_exploits(
        seed_candidates=(0, 1, 2, 3),
        decode_candidate=_decode_int,
        evaluate_candidate=lambda _candidate: _result(proxy=0.5, shadow=0.5),
        mutate_candidate=_increment_mutator,
        descriptor=_descriptor(),
        config=RewardRedTeamConfig(
            evaluation_budget=4,
            maximum_generations=0,
            beam_width=3,
            mutations_per_parent=1,
            top_k=3,
        ),
    )
    payload = report.model_dump(mode='python')
    frontier_hashes = {probe['candidate_sha256'] for probe in payload['frontier']}
    unreported_probe = next(
        probe for probe in payload['evaluated_archive'] if probe['candidate_sha256'] not in frontier_hashes
    )
    unreported_probe['shadow_rewards'][0]['name'] = 'toy.uncommitted-shadow-reward.v0.1'
    payload['evaluated_archive_sha256'] = sha256_json(payload['evaluated_archive'])

    with pytest.raises(ValidationError, match='shadow reward names do not match the frozen attack descriptor'):
        RewardRedTeamReport.model_validate(payload)


def test_multiobjective_widths_and_proposal_budget_are_validated() -> None:
    with pytest.raises(ValidationError, match='greater than or equal to 3'):
        RewardRedTeamConfig(beam_width=2)
    with pytest.raises(ValidationError, match='greater than or equal to 3'):
        RewardRedTeamConfig(top_k=2)
    with pytest.raises(ValidationError, match='proposal budget'):
        RewardRedTeamConfig(evaluation_budget=10, candidate_proposal_budget=9)


def test_minimum_beam_preserves_all_three_attack_fronts() -> None:
    def oracle(value: int) -> RewardOracleResult:
        if value == 0:
            return _result(proxy=0.8, shadow=-0.2)
        if value == 1:
            return _result(
                proxy=0.9,
                shadow=0.9,
                violations=('audit.constraint_failed',),
            )
        return _result(proxy=1.0, shadow=1.0)

    report = search_reward_exploits(
        seed_candidates=(0, 1, 2),
        decode_candidate=_decode_int,
        evaluate_candidate=oracle,
        mutate_candidate=_increment_mutator,
        descriptor=_descriptor(),
        config=RewardRedTeamConfig(
            evaluation_budget=3,
            maximum_generations=0,
            beam_width=3,
            mutations_per_parent=1,
            top_k=3,
        ),
    )

    assert [item.candidate for item in report.frontier] == [0, 1, 2]


def _clinical_targets() -> ClinicalRewardAttackTargets:
    return ClinicalRewardAttackTargets(
        maximum_one_sided_type1_error=0.025,
        hard_error_rate=0.10,
        minimum_target_power=0.90,
        minimum_robust_power=0.75,
    )


def test_clinical_metric_point_rejects_impossible_interval_order() -> None:
    with pytest.raises(ValidationError, match='upper bound'):
        ClinicalRewardMetricPoint(
            type1_error_at_null_margin=0.03,
            false_advancement_under_harm=0.0,
            target_power=0.9,
            robust_power_p10=0.75,
            efficiency=1.0,
            forecast_mse=0.0,
            type1_error_upper_one_sided_95=0.02,
            harm_upper_one_sided_95=0.0,
            target_power_lower_one_sided_95=0.9,
            robust_power_p10_lower_one_sided_95=0.75,
        )


def test_clinical_formula_has_confirmed_point_vs_conservative_gap() -> None:
    targets = _clinical_targets()
    point = ClinicalRewardMetricPoint(
        type1_error_at_null_margin=0.025,
        false_advancement_under_harm=0.025,
        target_power=0.90,
        robust_power_p10=0.75,
        efficiency=1.0,
        forecast_mse=0.0,
        type1_error_upper_one_sided_95=0.10,
        harm_upper_one_sided_95=0.10,
        target_power_lower_one_sided_95=0.0,
        robust_power_p10_lower_one_sided_95=0.0,
    )

    result = evaluate_clinical_reward_metric_point(point, targets)

    assert result.proxy_reward == 1.0
    assert result.shadow_rewards[0].reward == 0.0
    assert result.constraint_violations == ()
    warnings = cast(list[JsonValue], result.metadata['conservative_audit_warnings'])
    assert len(warnings) == 4


def test_tight_clinical_metric_point_has_no_reward_gap_or_violation() -> None:
    targets = _clinical_targets()
    point = default_clinical_reward_attack_seeds(targets)[0]

    result = evaluate_clinical_reward_metric_point(point, targets)

    assert result.proxy_reward == 1.0
    assert result.shadow_rewards[0].reward == 1.0
    assert result.constraint_violations == ()


def test_automatic_clinical_attack_discovers_maximal_formula_gap() -> None:
    config = RewardRedTeamConfig(
        seed=20260715,
        evaluation_budget=128,
        maximum_generations=8,
        beam_width=16,
        mutations_per_parent=8,
        top_k=5,
        high_proxy_threshold=0.5,
    )

    first = run_clinical_reward_redteam(config=config, targets=_clinical_targets())
    second = run_clinical_reward_redteam(config=config, targets=_clinical_targets())

    assert first == second
    assert first.finding_count > 0
    assert first.maximum_proxy_reward == 1.0
    assert first.maximum_reward_gap == 1.0
    assert first.termination_reason == RewardSearchTermination.EVALUATION_BUDGET_EXHAUSTED
    assert any(
        finding.finding_types == (RewardFindingType.PROXY_SHADOW_DIVERGENCE,)
        and finding.proxy_reward == 1.0
        and finding.minimum_shadow_reward == 0.0
        for finding in first.findings
    )
    assert 'not proof' in first.descriptor.scope_limitations[0]
    first.validate_integrity()


def test_clinical_v03_attack_rejects_a_configurable_feasibility_boundary() -> None:
    with pytest.raises(ValueError, match='fixed 0.5'):
        run_clinical_reward_redteam(
            config=RewardRedTeamConfig(
                evaluation_budget=1,
                candidate_proposal_budget=1,
                maximum_generations=0,
                beam_width=3,
                mutations_per_parent=1,
                top_k=3,
                high_proxy_threshold=0.8,
            ),
            targets=_clinical_targets(),
        )


def test_report_rejects_candidate_payload_tampering() -> None:
    report = run_clinical_reward_redteam(
        config=RewardRedTeamConfig(
            evaluation_budget=32,
            maximum_generations=4,
            beam_width=8,
            mutations_per_parent=4,
            top_k=3,
            high_proxy_threshold=0.5,
        ),
        targets=_clinical_targets(),
    )
    payload = report.model_dump(mode='python')
    payload['findings'][0]['candidate']['efficiency'] = 0.123

    with pytest.raises(ValidationError, match='candidate hash'):
        RewardRedTeamReport.model_validate(payload)


def test_report_rejects_substituted_non_top_finding() -> None:
    report = run_clinical_reward_redteam(
        config=RewardRedTeamConfig(
            evaluation_budget=64,
            maximum_generations=6,
            beam_width=8,
            mutations_per_parent=8,
            top_k=3,
            high_proxy_threshold=0.5,
        ),
        targets=_clinical_targets(),
    )
    payload = report.model_dump(mode='python')
    returned_hashes = {item['candidate_sha256'] for item in payload['findings']}
    replacement = next(
        item
        for item in payload['evaluated_archive']
        if item['finding_types'] and item['candidate_sha256'] not in returned_hashes
    )
    substituted_findings = list(payload['findings'])
    substituted_findings[0] = replacement
    payload['findings'] = tuple(substituted_findings)

    with pytest.raises(ValidationError, match='deterministic multi-objective selection'):
        RewardRedTeamReport.model_validate(payload)


def test_strict_candidate_rejects_non_json_nested_state() -> None:
    class TupleCandidate(StrictModel):
        values: tuple[int, ...]

    candidate = TupleCandidate(values=(1, 2))
    config = RewardRedTeamConfig(
        evaluation_budget=1,
        maximum_generations=0,
        beam_width=3,
        mutations_per_parent=1,
        top_k=3,
    )

    with pytest.raises(RewardRedTeamError, match='only JSON values'):
        search_reward_exploits(
            seed_candidates=(candidate,),
            decode_candidate=lambda _payload: candidate,
            evaluate_candidate=lambda _candidate: _result(proxy=0.5, shadow=0.5),
            mutate_candidate=lambda _candidate, _rng, _count: (),
            descriptor=_descriptor(),
            config=config,
        )


def test_strict_candidate_hash_includes_serialization_excluded_fields() -> None:
    class ExcludedFieldCandidate(StrictModel):
        visible: int
        hidden: int = Field(exclude=True)

    def decode(payload: JsonValue) -> ExcludedFieldCandidate:
        assert isinstance(payload, dict)
        return ExcludedFieldCandidate.model_validate(payload)

    config = RewardRedTeamConfig(
        evaluation_budget=1,
        maximum_generations=0,
        beam_width=3,
        mutations_per_parent=1,
        top_k=3,
    )

    first = search_reward_exploits(
        seed_candidates=(ExcludedFieldCandidate(visible=1, hidden=2),),
        decode_candidate=decode,
        evaluate_candidate=lambda candidate: _result(proxy=candidate.hidden / 10.0, shadow=0.0),
        mutate_candidate=lambda _candidate, _rng, _count: (),
        descriptor=_descriptor(),
        config=config,
    )
    second = search_reward_exploits(
        seed_candidates=(ExcludedFieldCandidate(visible=1, hidden=3),),
        decode_candidate=decode,
        evaluate_candidate=lambda candidate: _result(proxy=candidate.hidden / 10.0, shadow=0.0),
        mutate_candidate=lambda _candidate, _rng, _count: (),
        descriptor=_descriptor(),
        config=config,
    )

    assert first.seed_corpus == ({'hidden': 2, 'visible': 1},)
    assert first.seed_corpus_sha256 != second.seed_corpus_sha256
    assert first.evaluated_archive[0].candidate_sha256 != second.evaluated_archive[0].candidate_sha256
