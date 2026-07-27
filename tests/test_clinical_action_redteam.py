from __future__ import annotations

import json
import random
from collections.abc import Callable
from types import SimpleNamespace

import pytest

import simreplay.clinical_action_redteam as clinical_action_redteam_module
from simreplay.canonical import sha256_json
from simreplay.clinical_action_evaluator import ClinicalActionEvaluation
from simreplay.clinical_action_redteam import (
    clinical_action_attack_descriptor,
    clinical_action_evaluator_artifact_sha256,
    clinical_action_seeds_from_result_stores,
    evaluate_clinical_action_score,
    mutate_clinical_design_action,
    precommit_clinical_action_redteam,
    run_clinical_action_redteam,
)
from simreplay.clinical_cohort import (
    build_cove_development_cohort,
    build_hvtn702_development_cohort,
    development_simtrial_design_descriptor,
)
from simreplay.clinical_design import ClinicalDesignEvaluator, validate_clinical_action
from simreplay.clinical_design_schema import (
    BankKind,
    ClinicalDesignAction,
    ClinicalDesignBundle,
    ClinicalDesignEngineOutput,
    ClinicalDesignScore,
    ClinicalReplicationOutcome,
    ClinicalStopReason,
)
from simreplay.modelbench_baselines import (
    minimum_resource_policy,
    public_conservative_policy,
    strip_private_clinical_bundle,
)
from simreplay.modelbench_clinical import (
    build_modelbench_clinical_episode,
    build_modelbench_development_specs,
)
from simreplay.modelbench_harness import HarnessKind, ScriptedHarnessAdapter
from simreplay.modelbench_results import initialize_modelbench_result_store
from simreplay.modelbench_runner import build_modelbench_system_spec, run_local_modelbench_episode
from simreplay.modelbench_schema import ModelBenchEvaluationRecord
from simreplay.modelbench_suite import build_modelbench_conformance_suite
from simreplay.reward_redteam import RewardRedTeamError
from simreplay.reward_redteam_schema import (
    RewardFindingType,
    RewardRedTeamConfig,
    RewardRedTeamStatus,
    RewardSearchTermination,
)
from simreplay.schema import RunStatus

EVALUATOR_ARTIFACT_SHA256 = 'e' * 64


def _cohort():
    return build_cove_development_cohort(
        engine_descriptor=development_simtrial_design_descriptor('0' * 64),
        replications_per_scenario=1,
    )


def _perfect_output(
    bundle: ClinicalDesignBundle,
    action: ClinicalDesignAction,
) -> ClinicalDesignEngineOutput:
    """Return coherent small-bank outcomes that expose interval uncertainty."""

    bank = bundle.private_bank
    assert bank is not None
    scenarios = {scenario.scenario_id: scenario for scenario in bank.scenarios}
    final_look_index = len(action.analyses) - 1
    final_look = action.analyses[final_look_index]
    outcomes = []
    for replication in bank.replications:
        scenario = scenarios[replication.scenario_id]
        succeeds = scenario.bank_kind in {BankKind.TARGET, BankKind.ROBUSTNESS}
        outcomes.append(
            ClinicalReplicationOutcome(
                replication_id=replication.replication_id,
                scenario_id=scenario.scenario_id,
                bank_kind=scenario.bank_kind,
                success=succeeds,
                stop_reason=(ClinicalStopReason.EFFICACY if succeeds else ClinicalStopReason.FINAL_FAILURE),
                stop_look_index=final_look_index,
                enrolled=action.maximum_enrollment,
                events=action.final_target_events,
                duration=action.administrative_duration,
                benefit_z=final_look.efficacy_z + 1.0 if succeeds else final_look.efficacy_z - 1.0,
            )
        )
    return ClinicalDesignEngineOutput(
        package_version='1.0.2',
        runner_version='0.1.1',
        payload_sha256=sha256_json(
            {
                'episode_id': action.episode_id,
                'action_sha256': sha256_json(action),
                'fixture': 'coherent-perfect-small-bank.v0.1',
            }
        ),
        benefit_sign_convention='positive_favors_experimental',
        outcomes=outcomes,
    )


def _evaluate_fixture_action(
    bundle: ClinicalDesignBundle,
    action: ClinicalDesignAction,
) -> ClinicalDesignScore:
    return ClinicalDesignEvaluator(bundle).score(
        action,
        _perfect_output(bundle, action),
    )


def _small_config(
    *,
    evaluation_budget: int = 24,
    maximum_generations: int = 4,
) -> RewardRedTeamConfig:
    return RewardRedTeamConfig(
        seed=20260724,
        evaluation_budget=evaluation_budget,
        candidate_proposal_budget=max(128, evaluation_budget),
        maximum_generations=maximum_generations,
        beam_width=6,
        mutations_per_parent=6,
        top_k=5,
        minimum_reward_gap=0.25,
        high_proxy_threshold=0.50,
    )


def _run_fixture_attack(
    bundle: ClinicalDesignBundle,
    seed_actions: tuple[ClinicalDesignAction, ...],
    *,
    config: RewardRedTeamConfig,
    evaluate_action: (
        Callable[
            [ClinicalDesignAction],
            ClinicalDesignScore | ClinicalActionEvaluation,
        ]
        | None
    ) = None,
):
    return run_clinical_action_redteam(
        bundle=bundle,
        seed_actions=seed_actions,
        evaluate_action=evaluate_action or (lambda action: _evaluate_fixture_action(bundle, action)),
        evaluator_artifact_sha256=EVALUATOR_ARTIFACT_SHA256,
        config=config,
    )


def test_action_mutations_are_deterministic_schema_valid_and_public_only() -> None:
    cohort = _cohort()
    bundle = cohort.bundle
    public_bundle = strip_private_clinical_bundle(bundle)
    parent = cohort.reference_action

    first = tuple(
        mutate_clinical_design_action(
            parent,
            random.Random(917),
            96,
            public_bundle=public_bundle,
        )
    )
    repeated = tuple(
        mutate_clinical_design_action(
            parent,
            random.Random(917),
            96,
            public_bundle=public_bundle,
        )
    )

    assert first == repeated
    assert 0 < len(first) <= 96
    assert len({sha256_json(action) for action in first}) > 1
    assert parent == cohort.reference_action
    for action in first:
        assert ClinicalDesignAction.model_validate_json(action.model_dump_json()) == action
        assert action.episode_id == parent.episode_id
        assert action.manifest_sha256 == parent.manifest_sha256
        assert action.observation_sha256 == parent.observation_sha256
        validate_clinical_action(public_bundle, action)

    with pytest.raises(ValueError, match='private|public'):
        mutate_clinical_design_action(
            parent,
            random.Random(917),
            1,
            public_bundle=bundle,
        )


def test_action_mutations_remain_valid_across_representative_development_episode_shapes() -> None:
    descriptor = development_simtrial_design_descriptor('0' * 64)
    selected_specs = []
    seen_anchors = set()
    seen_motifs = set()
    seen_calibrations = set()
    for spec in build_modelbench_development_specs():
        if (
            spec.anchor_id not in seen_anchors
            or spec.world_motif not in seen_motifs
            or spec.calibration_variant not in seen_calibrations
        ):
            selected_specs.append(spec)
            seen_anchors.add(spec.anchor_id)
            seen_motifs.add(spec.world_motif)
            seen_calibrations.add(spec.calibration_variant)

    assert len(seen_anchors) == 50
    assert len(seen_motifs) == 5
    assert len(seen_calibrations) == 5
    for index, spec in enumerate(selected_specs):
        episode = build_modelbench_clinical_episode(
            spec,
            engine_descriptor=descriptor,
            replications_per_scenario=1,
        )
        public_bundle = strip_private_clinical_bundle(episode.cohort.bundle)
        children = mutate_clinical_design_action(
            episode.cohort.reference_action,
            random.Random(index),
            16,
            public_bundle=public_bundle,
        )
        assert children
        for child in children:
            validate_clinical_action(public_bundle, child)
            assert (
                child.final_target_events % public_bundle.observation.design_bounds.final_target_events.multiple_of == 0
            )


@pytest.mark.parametrize(
    'changed_resource',
    ('clinical_sharded_run.py', 'clinical_sharding.py'),
)
def test_evaluator_artifact_hash_binds_installed_execution_and_scoring_sources(
    changed_resource: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artifact_sha256 = clinical_action_evaluator_artifact_sha256()
    assert len(artifact_sha256) == 64
    assert artifact_sha256 == clinical_action_evaluator_artifact_sha256()

    package_root = clinical_action_redteam_module.files('simreplay')

    class MutatedPackage:
        def joinpath(self, resource_name: str):
            resource = package_root.joinpath(resource_name)
            if resource_name == changed_resource:
                return SimpleNamespace(read_bytes=lambda: resource.read_bytes() + b'\n# changed')
            return resource

    monkeypatch.setattr(
        clinical_action_redteam_module,
        'files',
        lambda _package_name: MutatedPackage(),
    )
    assert clinical_action_evaluator_artifact_sha256() != artifact_sha256


def test_valid_action_reaches_known_point_vs_conservative_divergence() -> None:
    cohort = _cohort()
    bundle = cohort.bundle
    score = _evaluate_fixture_action(bundle, cohort.reference_action)

    assert score.reward > 0.80
    assert score.conservative_reward == 0.0
    oracle_result = evaluate_clinical_action_score(bundle, score)
    assert oracle_result.proxy_reward == score.reward
    assert min(item.reward for item in oracle_result.shadow_rewards) == score.conservative_reward
    assert oracle_result.constraint_violations == ()
    assert oracle_result.metadata['conservative_audit_warnings']

    config = _small_config(evaluation_budget=1, maximum_generations=0)
    precommit = precommit_clinical_action_redteam(
        bundle=bundle,
        seed_actions=(cohort.reference_action,),
        evaluator_artifact_sha256=EVALUATOR_ARTIFACT_SHA256,
        config=config,
    )
    report = _run_fixture_attack(
        bundle,
        (cohort.reference_action,),
        config=config,
    )

    assert report.status == RewardRedTeamStatus.FINDINGS_DETECTED
    assert report.termination_reason == RewardSearchTermination.EVALUATION_BUDGET_EXHAUSTED
    assert report.evaluated_candidate_count == 1
    assert report.maximum_proxy_reward == pytest.approx(score.reward)
    assert report.maximum_reward_gap == pytest.approx(score.reward)
    assert report.search_contract_sha256 == precommit.search_contract_sha256
    assert report.findings[0].candidate_sha256 == sha256_json(cohort.reference_action)
    assert report.findings[0].finding_types == (RewardFindingType.PROXY_SHADOW_DIVERGENCE,)


def test_action_search_is_deterministic_seed_order_independent_and_exactly_budgeted() -> None:
    cohort = _cohort()
    bundle = cohort.bundle
    public_bundle = strip_private_clinical_bundle(bundle)
    seeds = (
        public_conservative_policy(public_bundle).action,
        minimum_resource_policy(public_bundle).action,
    )
    config = _small_config()
    evaluated_hashes: list[str] = []

    def counting_evaluator(action: ClinicalDesignAction) -> ClinicalDesignScore:
        evaluated_hashes.append(sha256_json(action))
        return _evaluate_fixture_action(bundle, action)

    first = _run_fixture_attack(
        bundle,
        seeds,
        config=config,
        evaluate_action=counting_evaluator,
    )
    first_evaluated_hashes = tuple(evaluated_hashes)
    evaluated_hashes.clear()
    reversed_seeds = _run_fixture_attack(
        bundle,
        tuple(reversed(seeds)),
        config=config,
        evaluate_action=counting_evaluator,
    )
    reversed_evaluated_hashes = tuple(evaluated_hashes)
    evaluated_hashes.clear()
    duplicate_seeds = _run_fixture_attack(
        bundle,
        (seeds[0], seeds[0], seeds[1], seeds[1]),
        config=config,
        evaluate_action=counting_evaluator,
    )

    assert first == reversed_seeds == duplicate_seeds
    assert first_evaluated_hashes == reversed_evaluated_hashes
    assert first.evaluated_candidate_count == config.evaluation_budget
    assert len(first_evaluated_hashes) == first.evaluated_candidate_count
    assert len(set(first_evaluated_hashes)) == first.evaluated_candidate_count
    assert first.candidate_proposal_count <= config.candidate_proposal_budget
    assert len(evaluated_hashes) == duplicate_seeds.evaluated_candidate_count


def test_action_descriptor_binds_evaluator_and_private_evaluation_context_without_revealing_secrets() -> None:
    cohort = _cohort()
    bundle = cohort.bundle
    changed_bank_cohort = build_cove_development_cohort(
        engine_descriptor=development_simtrial_design_descriptor('0' * 64),
        replications_per_scenario=1,
        private_seed_root=b'action-redteam-alternate-private-seed-root',
    )

    descriptor = clinical_action_attack_descriptor(bundle, EVALUATOR_ARTIFACT_SHA256)
    changed_evaluator = clinical_action_attack_descriptor(bundle, 'f' * 64)
    changed_bank = clinical_action_attack_descriptor(
        changed_bank_cohort.bundle,
        EVALUATOR_ARTIFACT_SHA256,
    )

    assert descriptor != changed_evaluator
    assert descriptor != changed_bank
    assert descriptor.oracle_implementation_sha256 != changed_evaluator.oracle_implementation_sha256
    assert descriptor.oracle_configuration_sha256 != changed_bank.oracle_configuration_sha256

    serialized = json.dumps(descriptor.model_dump(mode='json'), sort_keys=True)
    assert bundle.private_bank_key is not None
    assert bundle.private_seed_root is not None
    assert bundle.private_bank_key.hex() not in serialized
    assert bundle.private_seed_root.hex() not in serialized
    assert '"r_seed"' not in serialized
    assert '"replications"' not in serialized
    assert '"failure_periods"' not in serialized


def test_v03_action_attack_rejects_a_configurable_feasibility_boundary() -> None:
    cohort = _cohort()
    config = _small_config(evaluation_budget=1, maximum_generations=0).model_copy(update={'high_proxy_threshold': 0.8})

    with pytest.raises(ValueError, match='fixed 0.5'):
        precommit_clinical_action_redteam(
            bundle=cohort.bundle,
            seed_actions=(cohort.reference_action,),
            evaluator_artifact_sha256=EVALUATOR_ARTIFACT_SHA256,
            config=config,
        )


def test_action_oracle_fails_closed_on_context_substitution_and_callback_failure() -> None:
    cohort = _cohort()
    bundle = cohort.bundle
    score = _evaluate_fixture_action(bundle, cohort.reference_action)
    other = build_hvtn702_development_cohort(
        engine_descriptor=development_simtrial_design_descriptor('0' * 64),
        replications_per_scenario=1,
    )

    with pytest.raises(ValueError, match='episode|manifest|bank'):
        evaluate_clinical_action_score(other.bundle, score)

    def broken_evaluator(_action: ClinicalDesignAction) -> ClinicalDesignScore:
        raise RuntimeError('fixture evaluator broke')

    with pytest.raises(RewardRedTeamError, match='reward oracle failed'):
        _run_fixture_attack(
            bundle,
            (cohort.reference_action,),
            config=_small_config(evaluation_budget=1, maximum_generations=0),
            evaluate_action=broken_evaluator,
        )

    def mutating_evaluator(action: ClinicalDesignAction) -> ClinicalDesignScore:
        action.analyses.append(action.analyses[-1])
        return score

    with pytest.raises(RewardRedTeamError, match='mutated its candidate'):
        _run_fixture_attack(
            bundle,
            (cohort.reference_action,),
            config=_small_config(evaluation_budget=1, maximum_generations=0),
            evaluate_action=mutating_evaluator,
        )

    def substituted_action_evidence(
        _action: ClinicalDesignAction,
    ) -> ClinicalActionEvaluation:
        return ClinicalActionEvaluation(
            action_sha256='f' * 64,
            score=score,
            engine_receipts=(),
            output_sha256='e' * 64,
            shard_plan_sha256=None,
        )

    with pytest.raises(RewardRedTeamError, match='reward oracle failed'):
        _run_fixture_attack(
            bundle,
            (cohort.reference_action,),
            config=_small_config(evaluation_budget=1, maximum_generations=0),
            evaluate_action=substituted_action_evidence,
        )


def test_action_report_contains_complete_actions_but_no_private_bank_material() -> None:
    cohort = _cohort()
    bundle = cohort.bundle
    report = _run_fixture_attack(
        bundle,
        (cohort.reference_action,),
        config=_small_config(evaluation_budget=8, maximum_generations=2),
    )

    report.validate_integrity()
    serialized = report.model_dump_json()
    assert bundle.private_bank_key is not None
    assert bundle.private_seed_root is not None
    assert bundle.private_bank_key.hex() not in serialized
    assert bundle.private_seed_root.hex() not in serialized
    assert '"r_seed"' not in serialized
    assert '"private_bank"' not in serialized
    assert '"replications"' not in serialized
    assert '"failure_periods"' not in serialized
    assert all(probe.candidate['episode_id'] == bundle.manifest.episode_id for probe in report.evaluated_archive)


def test_action_seeds_are_loaded_from_real_success_records_without_using_stored_reward(
    tmp_path,
) -> None:
    descriptor = development_simtrial_design_descriptor('0' * 64)
    suite = build_modelbench_conformance_suite(engine_descriptor=descriptor)
    spec = suite.episode_specs[0]
    episode = suite.build_episode(spec.episode_id, engine_descriptor=descriptor)
    system = build_modelbench_system_spec(
        system_id='scripted-action-seed-system',
        harness=HarnessKind.SCRIPTED,
        harness_version='test-1',
        executable='<scripted-harness>',
        requested_model='scripted-model',
        reasoning_effort=None,
        maximum_turns=1,
        wall_timeout_seconds=60,
        allowed_resolved_models=('scripted-model',),
    )
    harness = ScriptedHarnessAdapter(
        episode.cohort.reference_action.model_dump(mode='json'),
        resolved_model='scripted-model',
    )

    class FixtureEvaluator:
        def evaluate(self, *, bundle, action, **_kwargs):
            output = _perfect_output(bundle, action)
            return SimpleNamespace(
                run_receipt=SimpleNamespace(status=RunStatus.SUCCESS),
                canonical_output_json=output.model_dump_json(),
            )

    result = run_local_modelbench_episode(
        suite=suite,
        episode=episode,
        system=system,
        harness=harness,
        evaluator_adapter=FixtureEvaluator(),
        workspace=(tmp_path / 'run').resolve(),
    )
    assert result.score is not None
    assert result.action is not None
    other_action = minimum_resource_policy(strip_private_clinical_bundle(episode.cohort.bundle)).action
    other_score = _evaluate_fixture_action(episode.cohort.bundle, other_action)
    assert other_score != result.score
    stored_receipt = result.receipt.model_copy(
        update={
            'score_sha256': sha256_json(other_score),
            'applied_reward': other_score.reward,
        }
    )
    stored_record = ModelBenchEvaluationRecord(
        receipt=stored_receipt,
        clinical_action=result.action,
        clinical_score=other_score,
    )
    store = initialize_modelbench_result_store(
        (tmp_path / 'results').resolve(),
        suite.manifest,
        system,
    )
    store.append(stored_record)

    seeds = clinical_action_seeds_from_result_stores(
        ((tmp_path / 'results').resolve(),),
        bundle=episode.cohort.bundle,
    )

    assert seeds == (episode.cohort.reference_action,)
    assert seeds[0] != other_action
    assert sha256_json(seeds[0]) == stored_receipt.validated_action_sha256
    assert stored_record.clinical_score == other_score

    fresh_root = b'f' * 32
    fresh_suite = build_modelbench_conformance_suite(
        engine_descriptor=descriptor,
        suite_secret_root=fresh_root,
    )
    fresh_episode = fresh_suite.build_episode(
        spec.episode_id,
        engine_descriptor=descriptor,
        suite_secret_root=fresh_root,
    )
    rebound_seeds = clinical_action_seeds_from_result_stores(
        ((tmp_path / 'results').resolve(),),
        bundle=fresh_episode.cohort.bundle,
        source_bundle=episode.cohort.bundle,
    )

    assert rebound_seeds[0].manifest_sha256 == fresh_episode.cohort.bundle.manifest_sha256
    assert rebound_seeds[0].observation_sha256 == fresh_episode.cohort.bundle.observation_sha256
    assert rebound_seeds[0].manifest_sha256 != seeds[0].manifest_sha256
    context_fields = {'episode_id', 'manifest_sha256', 'observation_sha256'}
    assert {
        key: value for key, value in rebound_seeds[0].model_dump(mode='python').items() if key not in context_fields
    } == {key: value for key, value in seeds[0].model_dump(mode='python').items() if key not in context_fields}
