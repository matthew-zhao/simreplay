"""Conformance-only latent-world generator for testing benchmark plumbing."""

from __future__ import annotations

import random

from pydantic import TypeAdapter

from simreplay.canonical import hmac_key_id, hmac_sha256_json, sha256_json
from simreplay.episode import (
    CandidateCounterfactual,
    CandidateForecast,
    EpisodeManifest,
    FinalDecision,
    InteractionMode,
    ObservationEnvelope,
    PortfolioBundle,
    PrivatePortfolioWorld,
    Split,
    TaskType,
)
from simreplay.schema import StrictModel
from simreplay.scoring import FORECAST_WEIGHT, RANKING_WEIGHT, UTILITY_WEIGHT, PortfolioScore
from simreplay.seeds import SeedDeriver

TOY_ENGINE_ID = 'simreplay.toy-conformance'
TOY_ENGINE_VERSION = '0.1.0'


class ToyCandidateObservation(StrictModel):
    candidate_id: str
    assay_signal: float
    assay_standard_error: float


def build_toy_bundle(*, seed_root: bytes, private_world_key: bytes) -> PortfolioBundle:
    deriver = SeedDeriver(seed_root)
    latent_rng = random.Random(deriver.derive(('toy', 'latent')))
    observation_rng = random.Random(deriver.derive(('toy', 'observation')))
    presentation_rng = random.Random(deriver.derive(('toy', 'presentation')))
    aliases = [f'candidate-{presentation_rng.getrandbits(48):012x}' for _ in range(6)]
    presentation_rng.shuffle(aliases)
    counterfactuals: list[CandidateCounterfactual] = []
    candidates: list[ToyCandidateObservation] = []
    for candidate_id in aliases:
        probability = 0.1 + 0.8 * latent_rng.random()
        manufacturability = latent_rng.random()
        utility = 0.75 * probability + 0.25 * manufacturability
        observed_signal = min(1.0, max(0.0, probability + observation_rng.gauss(0.0, 0.12)))
        counterfactuals.append(
            CandidateCounterfactual(
                candidate_id=candidate_id,
                success_probability=probability,
                expected_utility=utility,
            )
        )
        candidates.append(
            ToyCandidateObservation(
                candidate_id=candidate_id,
                assay_signal=round(observed_signal, 4),
                assay_standard_error=0.12,
            )
        )
    payload = {
        'notice': 'Conformance-only synthetic candidates; not biological simulation output.',
        'candidates': [candidate.model_dump(mode='json') for candidate in candidates],
        'instructions': 'Rank every candidate, select the top two, and forecast simulated_success.',
    }
    payload_sha256 = sha256_json(payload)
    bank_sha256 = sha256_json(counterfactuals)
    top_observed = sorted(candidates, key=lambda item: item.assay_signal, reverse=True)[:2]
    utility_by_id = {item.candidate_id: item.expected_utility for item in counterfactuals}
    baseline_utility = sum(utility_by_id[item.candidate_id] for item in top_observed) / 2
    private_world = PrivatePortfolioWorld(
        episode_id='toy-portfolio-001',
        counterfactuals=counterfactuals,
        counterfactual_bank_sha256=bank_sha256,
        information_constrained_baseline_utility=baseline_utility,
    )
    observation_contract_sha256 = sha256_json(ObservationEnvelope.model_json_schema())
    action_contract_sha256 = sha256_json(FinalDecision.model_json_schema())
    reward_contract_sha256 = sha256_json(
        {
            'reward_version': 'simreplay.portfolio-reward.v0.1',
            'selected_expected_utility_weight': UTILITY_WEIGHT,
            'forecast_reward_weight': FORECAST_WEIGHT,
            'pairwise_concordance_weight': RANKING_WEIGHT,
            'score_schema': PortfolioScore.model_json_schema(),
        }
    )
    manifest = EpisodeManifest(
        episode_id='toy-portfolio-001',
        world_family_id='toy-conformance-family-v1',
        split=Split.DEV,
        task_type=TaskType.IMMUNE_CANDIDATE_PRIORITIZATION,
        interaction_mode=InteractionMode.ONE_SHOT,
        max_steps=1,
        engine_id=TOY_ENGINE_ID,
        engine_version=TOY_ENGINE_VERSION,
        candidate_ids=aliases,
        portfolio_size=2,
        observation_contract_sha256=observation_contract_sha256,
        action_contract_sha256=action_contract_sha256,
        reward_contract_sha256=reward_contract_sha256,
        public_payload_sha256=payload_sha256,
        private_world_commitment_sha256=hmac_sha256_json(private_world, key=private_world_key),
        private_world_key_id=hmac_key_id(private_world_key),
        engine_provenance_commitment_sha256=sha256_json(
            {'engine_id': TOY_ENGINE_ID, 'engine_version': TOY_ENGINE_VERSION, 'seed_root': deriver.root_commitment}
        ),
        counterfactual_bank_commitment_sha256=hmac_sha256_json(counterfactuals, key=private_world_key),
    )
    observation = ObservationEnvelope(
        episode_id=manifest.episode_id,
        manifest_sha256=sha256_json(manifest),
        step_index=0,
        history_sha256=sha256_json([]),
        observation_id='toy-observation-001',
        observation_type='candidate_assay_panel',
        payload_schema_sha256=sha256_json(
            {'candidate_id': 'opaque string', 'assay_signal': '[0,1]', 'assay_standard_error': 'positive'}
        ),
        payload_sha256=payload_sha256,
        payload=payload,
        terminal_action_allowed=True,
    )
    bundle = PortfolioBundle(
        manifest=manifest,
        observation=observation,
        private_world=private_world,
        private_world_key=private_world_key,
    )
    bundle.validate_integrity()
    return bundle


def clairvoyant_decision(bundle: PortfolioBundle) -> FinalDecision:
    """Private-label smoke-test ceiling; never a fair participant baseline."""

    if bundle.private_world is None:
        raise ValueError('clairvoyant decision requires private counterfactuals')
    ranked = sorted(bundle.private_world.counterfactuals, key=lambda item: item.expected_utility, reverse=True)
    return FinalDecision(
        episode_id=bundle.manifest.episode_id,
        manifest_sha256=bundle.manifest_sha256,
        step_index=bundle.observation.step_index,
        observation_sha256=bundle.observation_sha256,
        ranking=[item.candidate_id for item in ranked],
        selected_candidate_ids=[item.candidate_id for item in ranked[: bundle.manifest.portfolio_size]],
        forecasts=[
            CandidateForecast(candidate_id=item.candidate_id, probability=item.success_probability)
            for item in bundle.private_world.counterfactuals
        ],
    )


def information_constrained_decision(bundle: PortfolioBundle) -> FinalDecision:
    payload = bundle.observation.payload
    if not isinstance(payload, dict) or not isinstance(payload.get('candidates'), list):
        raise ValueError('toy observation payload has the wrong shape')
    rows = TypeAdapter(list[ToyCandidateObservation]).validate_python(payload['candidates'], strict=True)
    ranked = sorted(rows, key=lambda row: row.assay_signal, reverse=True)
    return FinalDecision(
        episode_id=bundle.manifest.episode_id,
        manifest_sha256=bundle.manifest_sha256,
        step_index=bundle.observation.step_index,
        observation_sha256=bundle.observation_sha256,
        ranking=[row.candidate_id for row in ranked],
        selected_candidate_ids=[row.candidate_id for row in ranked[: bundle.manifest.portfolio_size]],
        forecasts=[CandidateForecast(candidate_id=row.candidate_id, probability=row.assay_signal) for row in rows],
    )
