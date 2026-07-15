"""Content-bound public observations, final decisions, and private worlds."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from simreplay.canonical import hmac_key_id, hmac_sha256_json, sha256_json
from simreplay.schema import SHA256_PATTERN, StrictModel

EPISODE_SCHEMA_VERSION = 'simreplay.episode.v0.1'
PORTFOLIO_REWARD_VERSION = 'simreplay.portfolio-reward.v0.1'


class Split(str, enum.Enum):
    TRAIN = 'train'
    DEV = 'dev'
    TEST = 'test'


class TaskType(str, enum.Enum):
    CLINICAL_TRIAL_DESIGN = 'clinical_trial_design'
    IMMUNE_CANDIDATE_PRIORITIZATION = 'immune_candidate_prioritization'


class InteractionMode(str, enum.Enum):
    ONE_SHOT = 'one_shot'
    SEQUENTIAL = 'sequential'


class ResourceBudget(StrictModel):
    resource_id: str = Field(pattern=r'^[a-z0-9][a-z0-9._-]+$')
    remaining: int = Field(ge=0)


class EpisodeManifest(StrictModel):
    schema_version: Literal['simreplay.episode.v0.1'] = EPISODE_SCHEMA_VERSION
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    world_family_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    split: Split
    task_type: TaskType
    interaction_mode: InteractionMode
    max_steps: int = Field(gt=0)
    truth_scope: Literal['within_committed_simulator'] = 'within_committed_simulator'
    engine_id: str = Field(pattern=r'^[a-z0-9][a-z0-9._-]+$')
    engine_version: str = Field(min_length=1)
    candidate_ids: list[str] = Field(min_length=2)
    portfolio_size: int = Field(gt=0)
    resource_budgets: list[ResourceBudget] = Field(default_factory=list)
    observation_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_version: Literal['simreplay.portfolio-reward.v0.1'] = PORTFOLIO_REWARD_VERSION
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    public_payload_sha256: str = Field(pattern=SHA256_PATTERN)
    private_world_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    private_world_key_id: str = Field(pattern=SHA256_PATTERN)
    engine_provenance_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    counterfactual_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)

    @model_validator(mode='after')
    def validate_episode_contract(self) -> Self:
        if len(self.candidate_ids) != len(set(self.candidate_ids)):
            raise ValueError('candidate IDs must be unique')
        if self.portfolio_size > len(self.candidate_ids):
            raise ValueError('portfolio size cannot exceed candidate count')
        if self.interaction_mode == InteractionMode.ONE_SHOT and self.max_steps != 1:
            raise ValueError('one-shot episodes require max_steps=1')
        budget_ids = [budget.resource_id for budget in self.resource_budgets]
        if len(budget_ids) != len(set(budget_ids)):
            raise ValueError('resource budget IDs must be unique')
        return self


class ObservationEnvelope(StrictModel):
    schema_version: Literal['simreplay.episode.v0.1'] = EPISODE_SCHEMA_VERSION
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    step_index: int = Field(ge=0)
    history_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    observation_type: str = Field(pattern=r'^[a-z0-9][a-z0-9._-]+$')
    payload_schema_sha256: str = Field(pattern=SHA256_PATTERN)
    payload_sha256: str = Field(pattern=SHA256_PATTERN)
    payload: JsonValue
    remaining_budget: list[ResourceBudget] = Field(default_factory=list)
    terminal_action_allowed: bool

    @model_validator(mode='after')
    def validate_payload(self) -> Self:
        if sha256_json(self.payload) != self.payload_sha256:
            raise ValueError('observation payload hash does not match its payload')
        return self


class CandidateForecast(StrictModel):
    candidate_id: str = Field(min_length=1)
    target_id: Literal['simulated_success'] = 'simulated_success'
    probability: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)


class FinalDecision(StrictModel):
    schema_version: Literal['simreplay.episode.v0.1'] = EPISODE_SCHEMA_VERSION
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    step_index: int = Field(ge=0)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    ranking: list[str] = Field(min_length=1)
    selected_candidate_ids: list[str] = Field(min_length=1)
    forecasts: list[CandidateForecast] = Field(min_length=1)


class CandidateCounterfactual(StrictModel):
    candidate_id: str = Field(min_length=1)
    success_probability: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    expected_utility: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)


class PrivatePortfolioWorld(StrictModel):
    schema_version: Literal['simreplay.episode.v0.1'] = EPISODE_SCHEMA_VERSION
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    counterfactuals: list[CandidateCounterfactual] = Field(min_length=2)
    counterfactual_bank_sha256: str = Field(pattern=SHA256_PATTERN)
    information_constrained_baseline_utility: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_candidates(self) -> Self:
        candidate_ids = [candidate.candidate_id for candidate in self.counterfactuals]
        if len(candidate_ids) != len(set(candidate_ids)):
            raise ValueError('private counterfactual candidate IDs must be unique')
        return self


@dataclass(frozen=True)
class PortfolioBundle:
    manifest: EpisodeManifest
    observation: ObservationEnvelope
    private_world: PrivatePortfolioWorld | None = None
    private_world_key: bytes | None = None

    @property
    def manifest_sha256(self) -> str:
        return sha256_json(self.manifest)

    @property
    def observation_sha256(self) -> str:
        return sha256_json(self.observation)

    def validate_integrity(self) -> None:
        if sha256_json(self.observation.payload) != self.observation.payload_sha256:
            raise ValueError('observation payload hash does not match its payload')
        if self.observation.episode_id != self.manifest.episode_id:
            raise ValueError('observation episode ID does not match manifest')
        if self.observation.manifest_sha256 != self.manifest_sha256:
            raise ValueError('observation is not bound to the manifest')
        if self.observation.payload_sha256 != self.manifest.public_payload_sha256:
            raise ValueError('manifest does not bind the observation payload')
        if self.observation.remaining_budget != self.manifest.resource_budgets:
            raise ValueError('initial observation budget does not match manifest')
        if self.private_world is None:
            if self.private_world_key is not None:
                raise ValueError('a public-only bundle cannot contain a private commitment key')
            return
        if self.private_world_key is None:
            raise ValueError('private world validation requires its HMAC key')
        if self.private_world.episode_id != self.manifest.episode_id:
            raise ValueError('private world episode ID does not match manifest')
        private_ids = [candidate.candidate_id for candidate in self.private_world.counterfactuals]
        if private_ids != self.manifest.candidate_ids:
            raise ValueError('private counterfactual order must match manifest candidates')
        if self.private_world.counterfactual_bank_sha256 != sha256_json(self.private_world.counterfactuals):
            raise ValueError('private counterfactual bank hash does not match its records')
        if hmac_key_id(self.private_world_key) != self.manifest.private_world_key_id:
            raise ValueError('private world HMAC key ID does not match manifest')
        if (
            hmac_sha256_json(self.private_world.counterfactuals, key=self.private_world_key)
            != self.manifest.counterfactual_bank_commitment_sha256
        ):
            raise ValueError('private counterfactual bank HMAC does not match manifest')
        if (
            hmac_sha256_json(self.private_world, key=self.private_world_key)
            != self.manifest.private_world_commitment_sha256
        ):
            raise ValueError('private world HMAC commitment does not match manifest')
