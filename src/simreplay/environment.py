"""One-shot RL environment for simulator-backed portfolio decisions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from simreplay.episode import FinalDecision, InteractionMode, PortfolioBundle, Split
from simreplay.scoring import PortfolioEvaluator, ScoreStatus


@dataclass(frozen=True)
class EnvironmentStep:
    reward: float
    done: bool
    metrics: dict[str, float]
    info: dict[str, Any]


class PortfolioEnvironment:
    MAX_ACTION_BYTES = 1024 * 1024

    def __init__(self, bundle: PortfolioBundle, evaluator: PortfolioEvaluator):
        bundle.validate_integrity()
        if bundle.manifest.split == Split.TEST:
            raise ValueError('sealed test episodes require an external one-start runner')
        if bundle.manifest.interaction_mode != InteractionMode.ONE_SHOT:
            raise ValueError('PortfolioEnvironment supports only one-shot manifests')
        self._bundle = bundle
        self._evaluator = evaluator
        self._started = False
        self._done = False

    def reset(self) -> dict[str, Any]:
        self._bundle.validate_integrity()
        self._started = True
        self._done = False
        return self._bundle.observation.model_dump(mode='json')

    def step(self, response_text: str) -> EnvironmentStep:
        if not self._started:
            raise RuntimeError('reset must be called before step')
        if self._done:
            raise RuntimeError('one-shot episode is already complete')
        self._bundle.validate_integrity()
        self._done = True
        if len(response_text.encode('utf-8')) > self.MAX_ACTION_BYTES:
            return EnvironmentStep(
                reward=-1.0,
                done=True,
                metrics={'valid_submission': 0.0},
                info={
                    'episode_id': self._bundle.manifest.episode_id,
                    'status': ScoreStatus.INVALID.value,
                    'issue_codes': ['ACTION_TOO_LARGE'],
                },
            )
        try:
            decision = FinalDecision.model_validate_json(response_text)
        except ValidationError as error:
            return EnvironmentStep(
                reward=-1.0,
                done=True,
                metrics={'valid_submission': 0.0},
                info={
                    'episode_id': self._bundle.manifest.episode_id,
                    'status': ScoreStatus.INVALID.value,
                    'issue_codes': ['PYDANTIC_VALIDATION_ERROR'],
                    'validation_error_count': error.error_count(),
                },
            )
        score = self._evaluator.score(decision)
        return EnvironmentStep(
            reward=score.reward if score.reward is not None else -1.0,
            done=True,
            metrics={'valid_submission': float(score.status == ScoreStatus.VALID), **score.metrics()},
            info={
                'episode_id': self._bundle.manifest.episode_id,
                'status': score.status.value,
                'issue_codes': [issue.code.value for issue in score.issues],
            },
        )
