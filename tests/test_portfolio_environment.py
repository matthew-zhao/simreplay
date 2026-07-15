import json

import pytest

from simreplay.adapters.toy import build_toy_bundle, clairvoyant_decision, information_constrained_decision
from simreplay.canonical import sha256_json
from simreplay.environment import PortfolioEnvironment
from simreplay.episode import InteractionMode, PortfolioBundle
from simreplay.scoring import PortfolioEvaluator, ScoreStatus


@pytest.fixture
def bundle():
    return build_toy_bundle(seed_root=b's' * 32, private_world_key=b'k' * 32)


def test_clairvoyant_ceiling_is_explicit_and_reward_is_bounded(bundle) -> None:
    score = PortfolioEvaluator(bundle).score(clairvoyant_decision(bundle))
    assert score.status == ScoreStatus.VALID
    assert score.clairvoyant_expected_utility == score.selected_expected_utility
    assert score.forecast_reward == 1.0
    assert score.pairwise_concordance == 1.0
    assert score.reward is not None and 0.0 <= score.reward <= 1.0


def test_information_constrained_baseline_uses_only_public_observation(bundle) -> None:
    public_text = json.dumps(bundle.observation.model_dump(mode='json'), sort_keys=True)
    assert 'expected_utility' not in public_text
    assert 'success_probability' not in public_text
    decision = information_constrained_decision(bundle)
    score = PortfolioEvaluator(bundle).score(decision)
    assert score.status == ScoreStatus.VALID
    assert score.information_regret == pytest.approx(0.0)


def test_counterfactual_bank_uses_keyed_commitment_and_detects_tampering(bundle) -> None:
    assert bundle.manifest.counterfactual_bank_commitment_sha256 != bundle.private_world.counterfactual_bank_sha256
    tampered_world = bundle.private_world.model_copy(
        update={
            'counterfactuals': [
                bundle.private_world.counterfactuals[0].model_copy(update={'expected_utility': 0.0}),
                *bundle.private_world.counterfactuals[1:],
            ]
        }
    )
    tampered = PortfolioBundle(
        manifest=bundle.manifest,
        observation=bundle.observation,
        private_world=tampered_world,
        private_world_key=bundle.private_world_key,
    )
    with pytest.raises(ValueError, match='bank hash'):
        tampered.validate_integrity()


def test_mutated_public_payload_is_rejected_before_scoring(bundle) -> None:
    evaluator = PortfolioEvaluator(bundle)
    assert isinstance(bundle.observation.payload, dict)
    bundle.observation.payload['notice'] = 'tampered'
    with pytest.raises(ValueError, match='payload hash'):
        evaluator.score(clairvoyant_decision(bundle))


def test_environment_penalizes_malformed_and_is_one_shot(bundle) -> None:
    environment = PortfolioEnvironment(bundle, PortfolioEvaluator(bundle))
    observation = environment.reset()
    assert observation['episode_id'] == bundle.manifest.episode_id
    step = environment.step('{"not": "a decision"}')
    assert step.reward == -1.0
    assert step.done
    assert step.metrics == {'valid_submission': 0.0}
    with pytest.raises(RuntimeError, match='already complete'):
        environment.step(clairvoyant_decision(bundle).model_dump_json())


def test_environment_rejects_oversized_actions_and_sequential_manifests(bundle) -> None:
    environment = PortfolioEnvironment(bundle, PortfolioEvaluator(bundle))
    environment.reset()
    oversized = environment.step('x' * (PortfolioEnvironment.MAX_ACTION_BYTES + 1))
    assert oversized.reward == -1.0
    assert oversized.info['issue_codes'] == ['ACTION_TOO_LARGE']

    sequential_manifest = bundle.manifest.model_copy(
        update={'interaction_mode': InteractionMode.SEQUENTIAL, 'max_steps': 2}
    )
    sequential_observation = bundle.observation.model_copy(update={'manifest_sha256': sha256_json(sequential_manifest)})
    sequential_bundle = PortfolioBundle(
        manifest=sequential_manifest,
        observation=sequential_observation,
        private_world=bundle.private_world,
        private_world_key=bundle.private_world_key,
    )
    with pytest.raises(ValueError, match='only one-shot'):
        PortfolioEnvironment(sequential_bundle, PortfolioEvaluator(sequential_bundle))


def test_selection_must_match_top_of_complete_ranking(bundle) -> None:
    decision = clairvoyant_decision(bundle)
    invalid = decision.model_copy(update={'selected_candidate_ids': list(reversed(decision.selected_candidate_ids))})
    score = PortfolioEvaluator(bundle).score(invalid)
    assert score.status == ScoreStatus.INVALID
    assert {issue.code.value for issue in score.issues} == {'INVALID_SELECTION'}
