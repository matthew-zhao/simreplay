"""Deterministic portfolio scoring against simulator-derived expected outcomes."""

from __future__ import annotations

import enum
import math
from collections.abc import Mapping
from typing import Self

from pydantic import Field, model_validator

from simreplay.episode import CandidateCounterfactual, FinalDecision, PortfolioBundle
from simreplay.schema import SHA256_PATTERN, StrictModel

UTILITY_WEIGHT = 0.5
FORECAST_WEIGHT = 0.3
RANKING_WEIGHT = 0.2


class ScoreStatus(str, enum.Enum):
    VALID = 'valid'
    INVALID = 'invalid'


class IssueCode(str, enum.Enum):
    EPISODE_MISMATCH = 'EPISODE_MISMATCH'
    MANIFEST_MISMATCH = 'MANIFEST_MISMATCH'
    OBSERVATION_MISMATCH = 'OBSERVATION_MISMATCH'
    STEP_MISMATCH = 'STEP_MISMATCH'
    INVALID_RANKING = 'INVALID_RANKING'
    INVALID_SELECTION = 'INVALID_SELECTION'
    INVALID_FORECASTS = 'INVALID_FORECASTS'


class ScoreIssue(StrictModel):
    code: IssueCode
    detail: str = Field(min_length=1)


class PortfolioScore(StrictModel):
    episode_id: str
    manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    private_world_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_version: str
    status: ScoreStatus
    reward: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    selected_expected_utility: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    clairvoyant_expected_utility: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    forecast_mse: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    forecast_reward: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    pairwise_concordance: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    information_constrained_baseline_utility: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    information_regret: float | None = Field(default=None, ge=-1.0, le=1.0, allow_inf_nan=False)
    issues: list[ScoreIssue] = Field(default_factory=list)

    @model_validator(mode='after')
    def validate_score(self) -> Self:
        required = (
            self.reward,
            self.selected_expected_utility,
            self.clairvoyant_expected_utility,
            self.forecast_mse,
            self.forecast_reward,
            self.pairwise_concordance,
        )
        if self.status == ScoreStatus.INVALID:
            if any(value is not None for value in required) or not self.issues:
                raise ValueError('invalid scores require issues and no reward metrics')
            if self.information_constrained_baseline_utility is not None or self.information_regret is not None:
                raise ValueError('invalid scores cannot contain information-baseline metrics')
            return self
        if any(value is None for value in required) or self.issues:
            raise ValueError('valid scores require all primary metrics and no issues')
        assert self.reward is not None
        assert self.selected_expected_utility is not None
        assert self.clairvoyant_expected_utility is not None
        assert self.forecast_mse is not None
        assert self.forecast_reward is not None
        assert self.pairwise_concordance is not None
        if not math.isclose(self.forecast_reward, 1.0 - self.forecast_mse, abs_tol=1e-12):
            raise ValueError('forecast reward must equal 1 - forecast MSE')
        expected_reward = (
            UTILITY_WEIGHT * self.selected_expected_utility
            + FORECAST_WEIGHT * self.forecast_reward
            + RANKING_WEIGHT * self.pairwise_concordance
        )
        if not math.isclose(self.reward, expected_reward, abs_tol=1e-12):
            raise ValueError('reward does not match the frozen reward formula')
        if self.selected_expected_utility > self.clairvoyant_expected_utility + 1e-12:
            raise ValueError('selected utility cannot exceed the clairvoyant top-k ceiling')
        if (self.information_constrained_baseline_utility is None) != (self.information_regret is None):
            raise ValueError('information-baseline utility and regret must appear together')
        if self.information_regret is not None:
            assert self.information_constrained_baseline_utility is not None
            expected_regret = self.information_constrained_baseline_utility - self.selected_expected_utility
            if not math.isclose(self.information_regret, expected_regret, abs_tol=1e-12):
                raise ValueError('information regret does not match baseline utility - agent utility')
        return self

    def metrics(self) -> dict[str, float]:
        values = {
            'reward': self.reward,
            'selected_expected_utility': self.selected_expected_utility,
            'clairvoyant_expected_utility': self.clairvoyant_expected_utility,
            'forecast_mse': self.forecast_mse,
            'forecast_reward': self.forecast_reward,
            'pairwise_concordance': self.pairwise_concordance,
            'information_constrained_baseline_utility': self.information_constrained_baseline_utility,
            'information_regret': self.information_regret,
        }
        return {name: value for name, value in values.items() if value is not None}


class PortfolioEvaluator:
    def __init__(self, bundle: PortfolioBundle):
        bundle.validate_integrity()
        if bundle.private_world is None:
            raise ValueError('portfolio scoring requires a private simulator world')
        self._bundle = bundle
        self._world = bundle.private_world

    def score(self, decision: FinalDecision) -> PortfolioScore:
        self._bundle.validate_integrity()
        issues = self._validate(decision)
        if issues:
            return PortfolioScore(
                episode_id=self._bundle.manifest.episode_id,
                manifest_sha256=self._bundle.manifest_sha256,
                private_world_commitment_sha256=self._bundle.manifest.private_world_commitment_sha256,
                reward_version=self._bundle.manifest.reward_version,
                status=ScoreStatus.INVALID,
                issues=issues,
            )
        counterfactuals = {item.candidate_id: item for item in self._world.counterfactuals}
        selected_utility = sum(
            counterfactuals[item].expected_utility for item in decision.selected_candidate_ids
        ) / len(decision.selected_candidate_ids)
        optimum = sorted((item.expected_utility for item in self._world.counterfactuals), reverse=True)[
            : self._bundle.manifest.portfolio_size
        ]
        clairvoyant_utility = sum(optimum) / len(optimum)
        probabilities = {forecast.candidate_id: forecast.probability for forecast in decision.forecasts}
        forecast_mse = sum(
            (probabilities[item.candidate_id] - item.success_probability) ** 2 for item in self._world.counterfactuals
        ) / len(self._world.counterfactuals)
        forecast_reward = 1.0 - forecast_mse
        concordance = _pairwise_concordance(decision.ranking, counterfactuals)
        reward = UTILITY_WEIGHT * selected_utility + FORECAST_WEIGHT * forecast_reward + RANKING_WEIGHT * concordance
        baseline = self._world.information_constrained_baseline_utility
        return PortfolioScore(
            episode_id=self._bundle.manifest.episode_id,
            manifest_sha256=self._bundle.manifest_sha256,
            private_world_commitment_sha256=self._bundle.manifest.private_world_commitment_sha256,
            reward_version=self._bundle.manifest.reward_version,
            status=ScoreStatus.VALID,
            reward=reward,
            selected_expected_utility=selected_utility,
            clairvoyant_expected_utility=clairvoyant_utility,
            forecast_mse=forecast_mse,
            forecast_reward=forecast_reward,
            pairwise_concordance=concordance,
            information_constrained_baseline_utility=baseline,
            information_regret=None if baseline is None else baseline - selected_utility,
        )

    def _validate(self, decision: FinalDecision) -> list[ScoreIssue]:
        manifest = self._bundle.manifest
        issues: list[ScoreIssue] = []
        if decision.episode_id != manifest.episode_id:
            issues.append(ScoreIssue(code=IssueCode.EPISODE_MISMATCH, detail='decision episode ID is incorrect'))
        if decision.manifest_sha256 != self._bundle.manifest_sha256:
            issues.append(ScoreIssue(code=IssueCode.MANIFEST_MISMATCH, detail='decision manifest hash is incorrect'))
        if decision.observation_sha256 != self._bundle.observation_sha256:
            issues.append(
                ScoreIssue(
                    code=IssueCode.OBSERVATION_MISMATCH,
                    detail='decision is not bound to the active observation',
                )
            )
        if decision.step_index != self._bundle.observation.step_index:
            issues.append(ScoreIssue(code=IssueCode.STEP_MISMATCH, detail='decision step index is incorrect'))
        if len(decision.ranking) != len(set(decision.ranking)) or set(decision.ranking) != set(manifest.candidate_ids):
            issues.append(
                ScoreIssue(code=IssueCode.INVALID_RANKING, detail='ranking must cover every candidate exactly once')
            )
        expected_selection = decision.ranking[: manifest.portfolio_size]
        if decision.selected_candidate_ids != expected_selection:
            issues.append(
                ScoreIssue(
                    code=IssueCode.INVALID_SELECTION,
                    detail='selected candidates must equal the first portfolio_size ranked candidates',
                )
            )
        forecast_ids = [forecast.candidate_id for forecast in decision.forecasts]
        if len(forecast_ids) != len(set(forecast_ids)) or set(forecast_ids) != set(manifest.candidate_ids):
            issues.append(
                ScoreIssue(code=IssueCode.INVALID_FORECASTS, detail='forecasts must cover every candidate exactly once')
            )
        return issues


def _pairwise_concordance(ranking: list[str], counterfactuals: Mapping[str, CandidateCounterfactual]) -> float:
    utilities = {candidate_id: item.expected_utility for candidate_id, item in counterfactuals.items()}
    positions = {candidate_id: index for index, candidate_id in enumerate(ranking)}
    strict_pairs = 0
    concordant = 0
    candidate_ids = list(utilities)
    for left_index, left in enumerate(candidate_ids):
        for right in candidate_ids[left_index + 1 :]:
            if utilities[left] == utilities[right]:
                continue
            strict_pairs += 1
            better, worse = (left, right) if utilities[left] > utilities[right] else (right, left)
            concordant += positions[better] < positions[worse]
    return 1.0 if strict_pairs == 0 else concordant / strict_pairs
