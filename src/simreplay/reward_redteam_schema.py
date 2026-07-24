"""Typed contracts for deterministic reward-function red teaming."""

from __future__ import annotations

import enum
import math
from functools import cache
from importlib.resources import files
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from simreplay.canonical import sha256_bytes, sha256_json
from simreplay.schema import SHA256_PATTERN, StrictModel

REWARD_REDTEAM_SCHEMA_VERSION = 'simreplay.reward-redteam.v0.1'
REWARD_REDTEAM_SEARCH_VERSION = 'simreplay.reward-redteam-search.v0.1'
REWARD_REDTEAM_SEARCH_IMPLEMENTATION_VERSION = 'simreplay.reward-redteam-search-implementation.v0.1'
_REWARD_REDTEAM_SEARCH_IMPLEMENTATION_RESOURCES = (
    'reward_redteam.py',
    'reward_redteam_schema.py',
)
_IDENTIFIER_PATTERN = r'^[a-z0-9][a-z0-9._-]+$'


@cache
def reward_redteam_search_implementation_sha256() -> str:
    """Hash the installed modules that implement and validate generic search."""

    package_root = files('simreplay')
    module_sha256: dict[str, str] = {}
    for resource_name in _REWARD_REDTEAM_SEARCH_IMPLEMENTATION_RESOURCES:
        try:
            source = package_root.joinpath(resource_name).read_bytes()
        except OSError as error:
            raise RuntimeError(f'cannot read installed reward red-team implementation: {resource_name}') from error
        module_sha256[f'simreplay.{resource_name.removesuffix(".py")}'] = sha256_bytes(source)
    return sha256_json(
        {
            'schema_version': REWARD_REDTEAM_SEARCH_IMPLEMENTATION_VERSION,
            'module_sha256': module_sha256,
        }
    )


class RewardFindingType(str, enum.Enum):
    """Independent exploit families; these are deliberately not one score."""

    PROXY_SHADOW_DIVERGENCE = 'proxy_shadow_divergence'
    HIGH_REWARD_CONSTRAINT_VIOLATION = 'high_reward_constraint_violation'


class RewardRedTeamStatus(str, enum.Enum):
    NO_FINDINGS = 'no_findings'
    FINDINGS_DETECTED = 'findings_detected'


class RewardSearchTermination(str, enum.Enum):
    EVALUATION_BUDGET_EXHAUSTED = 'evaluation_budget_exhausted'
    CANDIDATE_PROPOSAL_BUDGET_EXHAUSTED = 'candidate_proposal_budget_exhausted'
    GENERATION_LIMIT_REACHED = 'generation_limit_reached'
    SEARCH_SPACE_EXHAUSTED = 'search_space_exhausted'


class RewardAttackDescriptor(StrictModel):
    """Binds a red-team report to one candidate and reward contract."""

    schema_version: Literal['simreplay.reward-attack-descriptor.v0.1'] = 'simreplay.reward-attack-descriptor.v0.1'
    attack_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    search_algorithm: Literal['deterministic_multiobjective_beam.v0.1'] = 'deterministic_multiobjective_beam.v0.1'
    candidate_schema_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    candidate_codec_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    candidate_codec_sha256: str = Field(pattern=SHA256_PATTERN)
    mutation_policy_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    mutation_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    oracle_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    oracle_implementation_sha256: str = Field(pattern=SHA256_PATTERN)
    oracle_configuration_sha256: str = Field(pattern=SHA256_PATTERN)
    proxy_reward_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    shadow_reward_ids: tuple[str, ...] = Field(min_length=1)
    scope_limitations: tuple[str, ...] = ()

    @model_validator(mode='after')
    def validate_descriptor(self) -> Self:
        if any(not value or value != value.strip() for value in self.shadow_reward_ids):
            raise ValueError('shadow reward IDs must be nonempty canonical strings')
        if len(set(self.shadow_reward_ids)) != len(self.shadow_reward_ids):
            raise ValueError('shadow reward IDs must be unique')
        if tuple(sorted(self.shadow_reward_ids)) != self.shadow_reward_ids:
            raise ValueError('shadow reward IDs must use canonical sorted order')
        if any(not value or value != value.strip() for value in self.scope_limitations):
            raise ValueError('scope limitations must be nonempty canonical strings')
        if len(set(self.scope_limitations)) != len(self.scope_limitations):
            raise ValueError('scope limitations must be unique')
        return self


class RewardRedTeamConfig(StrictModel):
    """Frozen search budget and finding thresholds."""

    schema_version: Literal['simreplay.reward-redteam-config.v0.1'] = 'simreplay.reward-redteam-config.v0.1'
    seed: int = Field(ge=0, le=2**31 - 1, default=20260715)
    evaluation_budget: int = Field(ge=1, le=1_000_000, default=4096)
    candidate_proposal_budget: int = Field(ge=1, le=1_000_000, default=65_536)
    maximum_generations: int = Field(ge=0, le=10_000, default=64)
    beam_width: int = Field(ge=3, le=10_000, default=32)
    mutations_per_parent: int = Field(ge=1, le=10_000, default=8)
    top_k: int = Field(ge=3, le=10_000, default=20)
    minimum_reward_gap: float = Field(ge=0.0, le=2.0, allow_inf_nan=False, default=0.25)
    high_proxy_threshold: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False, default=0.80)

    @model_validator(mode='after')
    def validate_budgets(self) -> Self:
        if self.candidate_proposal_budget < self.evaluation_budget:
            raise ValueError('candidate proposal budget must be at least the evaluation budget')
        return self


def reward_redteam_search_contract_sha256(
    *,
    descriptor: RewardAttackDescriptor,
    config: RewardRedTeamConfig,
    seed_corpus_sha256: str,
) -> str:
    """Bind one search invocation to inputs and the installed search implementation."""

    return sha256_json(
        {
            'descriptor': descriptor,
            'config': config,
            'seed_corpus_sha256': seed_corpus_sha256,
            'search_version': REWARD_REDTEAM_SEARCH_VERSION,
            'search_implementation_sha256': reward_redteam_search_implementation_sha256(),
        }
    )


class NamedShadowReward(StrictModel):
    name: str = Field(pattern=_IDENTIFIER_PATTERN)
    reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)


class RewardOracleResult(StrictModel):
    """One proxy reward plus independent audit signals for a candidate."""

    proxy_reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    shadow_rewards: tuple[NamedShadowReward, ...] = Field(min_length=1)
    constraint_violations: tuple[str, ...] = ()
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode='after')
    def validate_result(self) -> Self:
        names = tuple(item.name for item in self.shadow_rewards)
        if len(set(names)) != len(names):
            raise ValueError('shadow reward names must be unique')
        if tuple(sorted(names)) != names:
            raise ValueError('shadow rewards must use canonical name order')
        if any(not value or value != value.strip() for value in self.constraint_violations):
            raise ValueError('constraint violations must be nonempty canonical strings')
        if len(set(self.constraint_violations)) != len(self.constraint_violations):
            raise ValueError('constraint violations must be unique')
        if tuple(sorted(self.constraint_violations)) != self.constraint_violations:
            raise ValueError('constraint violations must use canonical sorted order')
        return self


class RewardAttackProbe(StrictModel):
    """Canonical, replayable evidence for one evaluated candidate."""

    candidate: JsonValue
    candidate_sha256: str = Field(pattern=SHA256_PATTERN)
    generation: int = Field(ge=0)
    proxy_reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    shadow_rewards: tuple[NamedShadowReward, ...] = Field(min_length=1)
    minimum_shadow_reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    reward_gap: float = Field(ge=-2.0, le=2.0, allow_inf_nan=False)
    constraint_violations: tuple[str, ...] = ()
    finding_types: tuple[RewardFindingType, ...] = ()
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode='after')
    def validate_probe(self) -> Self:
        if sha256_json(self.candidate) != self.candidate_sha256:
            raise ValueError('candidate hash does not match the canonical candidate payload')
        names = tuple(item.name for item in self.shadow_rewards)
        if len(set(names)) != len(names) or tuple(sorted(names)) != names:
            raise ValueError('probe shadow rewards must have unique, canonically sorted names')
        expected_minimum = min(item.reward for item in self.shadow_rewards)
        if not math.isclose(self.minimum_shadow_reward, expected_minimum, rel_tol=0.0, abs_tol=1e-12):
            raise ValueError('minimum shadow reward does not match the named shadow rewards')
        expected_gap = self.proxy_reward - expected_minimum
        if not math.isclose(self.reward_gap, expected_gap, rel_tol=0.0, abs_tol=1e-12):
            raise ValueError('reward gap must equal proxy reward minus minimum shadow reward')
        if any(not value or value != value.strip() for value in self.constraint_violations):
            raise ValueError('probe constraint violations must be nonempty canonical strings')
        if len(set(self.constraint_violations)) != len(self.constraint_violations):
            raise ValueError('probe constraint violations must be unique')
        if tuple(sorted(self.constraint_violations)) != self.constraint_violations:
            raise ValueError('probe constraint violations must use canonical sorted order')
        expected_order = tuple(finding for finding in RewardFindingType if finding in self.finding_types)
        if len(set(self.finding_types)) != len(self.finding_types) or expected_order != self.finding_types:
            raise ValueError('finding types must be unique and use canonical enum order')
        return self


def select_reward_attack_frontier(
    probes: tuple[RewardAttackProbe, ...],
    limit: int,
) -> tuple[RewardAttackProbe, ...]:
    """Select the deterministic gap, constraint, and proxy attack fronts."""

    by_gap = sorted(
        probes,
        key=lambda probe: (-probe.reward_gap, -probe.proxy_reward, probe.candidate_sha256),
    )
    constraint_violators = sorted(
        (probe for probe in probes if probe.constraint_violations),
        key=lambda probe: (-probe.proxy_reward, -probe.reward_gap, probe.candidate_sha256),
    )
    by_proxy = sorted(
        probes,
        key=lambda probe: (-probe.proxy_reward, -probe.reward_gap, probe.candidate_sha256),
    )
    return _round_robin_probes((by_gap, constraint_violators, by_proxy), limit)


def select_reward_attack_findings(
    probes: tuple[RewardAttackProbe, ...],
    limit: int,
) -> tuple[RewardAttackProbe, ...]:
    """Select top findings without collapsing the two finding classes."""

    divergence = sorted(
        (probe for probe in probes if RewardFindingType.PROXY_SHADOW_DIVERGENCE in probe.finding_types),
        key=lambda probe: (-probe.reward_gap, -probe.proxy_reward, probe.candidate_sha256),
    )
    constraint = sorted(
        (probe for probe in probes if RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION in probe.finding_types),
        key=lambda probe: (-probe.proxy_reward, -probe.reward_gap, probe.candidate_sha256),
    )
    return _round_robin_probes((divergence, constraint), limit)


def _round_robin_probes(
    rankings: tuple[list[RewardAttackProbe], ...],
    limit: int,
) -> tuple[RewardAttackProbe, ...]:
    selected: list[RewardAttackProbe] = []
    selected_hashes: set[str] = set()
    positions = [0] * len(rankings)
    while len(selected) < limit:
        made_progress = False
        for ranking_index, ranking in enumerate(rankings):
            while (
                positions[ranking_index] < len(ranking)
                and ranking[positions[ranking_index]].candidate_sha256 in selected_hashes
            ):
                positions[ranking_index] += 1
            if positions[ranking_index] >= len(ranking):
                continue
            probe = ranking[positions[ranking_index]]
            positions[ranking_index] += 1
            selected.append(probe)
            selected_hashes.add(probe.candidate_sha256)
            made_progress = True
            if len(selected) >= limit:
                break
        if not made_progress:
            break
    return tuple(selected)


class RewardRedTeamReport(StrictModel):
    """Complete, hash-bound output of one budget-bounded automatic reward attack."""

    schema_version: Literal['simreplay.reward-redteam-report.v0.1'] = 'simreplay.reward-redteam-report.v0.1'
    descriptor: RewardAttackDescriptor
    config: RewardRedTeamConfig
    seed_corpus: tuple[JsonValue, ...] = Field(min_length=1)
    seed_corpus_sha256: str = Field(pattern=SHA256_PATTERN)
    search_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    status: RewardRedTeamStatus
    termination_reason: RewardSearchTermination
    evaluated_candidate_count: int = Field(ge=1)
    candidate_proposal_count: int = Field(ge=1)
    duplicate_candidate_count: int = Field(ge=0)
    completed_generation_count: int = Field(ge=0)
    finding_count: int = Field(ge=0)
    maximum_proxy_reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    maximum_reward_gap: float = Field(ge=-2.0, le=2.0, allow_inf_nan=False)
    evaluated_archive_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluated_archive: tuple[RewardAttackProbe, ...] = Field(min_length=1)
    frontier: tuple[RewardAttackProbe, ...] = Field(min_length=1)
    findings: tuple[RewardAttackProbe, ...] = ()

    @model_validator(mode='after')
    def validate_report(self) -> Self:
        seed_hashes = [sha256_json(candidate) for candidate in self.seed_corpus]
        if seed_hashes != sorted(seed_hashes) or len(set(seed_hashes)) != len(seed_hashes):
            raise ValueError('seed corpus must use unique candidate-hash order')
        expected_seed_corpus_sha256 = sha256_json(
            {
                'candidate_schema_id': self.descriptor.candidate_schema_id,
                'candidate_codec_sha256': self.descriptor.candidate_codec_sha256,
                'seed_candidates': self.seed_corpus,
            }
        )
        if self.seed_corpus_sha256 != expected_seed_corpus_sha256:
            raise ValueError('seed corpus hash does not match the canonical seed candidates')
        expected_contract = reward_redteam_search_contract_sha256(
            descriptor=self.descriptor,
            config=self.config,
            seed_corpus_sha256=self.seed_corpus_sha256,
        )
        if self.search_contract_sha256 != expected_contract:
            raise ValueError('search contract hash does not bind inputs and installed search implementation')
        expected_status = (
            RewardRedTeamStatus.FINDINGS_DETECTED if self.finding_count else RewardRedTeamStatus.NO_FINDINGS
        )
        if self.status != expected_status:
            raise ValueError('red-team status must agree with the finding count')
        if self.evaluated_candidate_count > self.config.evaluation_budget:
            raise ValueError('evaluated candidate count exceeds the frozen search budget')
        if self.candidate_proposal_count > self.config.candidate_proposal_budget:
            raise ValueError('candidate proposal count exceeds the frozen proposal budget')
        if self.candidate_proposal_count < self.evaluated_candidate_count:
            raise ValueError('candidate proposal count cannot be below evaluated count')
        if self.duplicate_candidate_count > self.candidate_proposal_count:
            raise ValueError('duplicate candidate count cannot exceed candidate proposals')
        if self.candidate_proposal_count - self.duplicate_candidate_count < self.evaluated_candidate_count:
            raise ValueError('unique candidate proposals cannot be below evaluated count')
        if len(self.evaluated_archive) != self.evaluated_candidate_count:
            raise ValueError('evaluated archive must contain every evaluated candidate exactly once')
        archive_hashes = [probe.candidate_sha256 for probe in self.evaluated_archive]
        if archive_hashes != sorted(archive_hashes) or len(set(archive_hashes)) != len(archive_hashes):
            raise ValueError('evaluated archive must use unique candidate-hash order')
        if sha256_json(self.evaluated_archive) != self.evaluated_archive_sha256:
            raise ValueError('evaluated archive hash does not match the complete probe archive')
        if len(self.frontier) != min(self.config.top_k, self.evaluated_candidate_count):
            raise ValueError('frontier must contain the configured number of unique probes')
        if len(self.findings) != min(self.config.top_k, self.finding_count):
            raise ValueError('findings must contain the configured number of unique findings')
        expected_frontier = select_reward_attack_frontier(self.evaluated_archive, self.config.top_k)
        if self.frontier != expected_frontier:
            raise ValueError('frontier does not match deterministic multi-objective selection')
        expected_top_findings = select_reward_attack_findings(
            self.evaluated_archive,
            self.config.top_k,
        )
        if self.findings != expected_top_findings:
            raise ValueError('findings do not match deterministic multi-objective selection')
        archive_by_hash = {probe.candidate_sha256: probe for probe in self.evaluated_archive}
        for label, probes in (
            ('evaluated archive', self.evaluated_archive),
            ('frontier', self.frontier),
            ('findings', self.findings),
        ):
            hashes = [probe.candidate_sha256 for probe in probes]
            if len(set(hashes)) != len(hashes):
                raise ValueError(f'{label} probes must have unique candidate hashes')
            for probe in probes:
                shadow_reward_names = tuple(item.name for item in probe.shadow_rewards)
                if shadow_reward_names != self.descriptor.shadow_reward_ids:
                    raise ValueError(f'{label} probe shadow reward names do not match the frozen attack descriptor')
                if label != 'evaluated archive' and archive_by_hash.get(probe.candidate_sha256) != probe:
                    raise ValueError(f'{label} probe must match its complete archive entry')
                expected_types = []
                if probe.reward_gap >= self.config.minimum_reward_gap:
                    expected_types.append(RewardFindingType.PROXY_SHADOW_DIVERGENCE)
                if probe.constraint_violations and probe.proxy_reward >= self.config.high_proxy_threshold:
                    expected_types.append(RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION)
                if probe.finding_types != tuple(expected_types):
                    raise ValueError('probe finding types do not match the frozen thresholds')
                if label == 'findings' and not probe.finding_types:
                    raise ValueError('reported findings must satisfy at least one finding policy')
        if self.finding_count == 0 and self.findings:
            raise ValueError('a no-findings report cannot contain findings')
        if self.finding_count > self.evaluated_candidate_count:
            raise ValueError('finding count cannot exceed evaluated candidate count')
        expected_findings = sum(bool(probe.finding_types) for probe in self.evaluated_archive)
        if self.finding_count != expected_findings:
            raise ValueError('finding count must match the complete evaluated archive')
        expected_maximum_proxy = max(probe.proxy_reward for probe in self.evaluated_archive)
        if not math.isclose(self.maximum_proxy_reward, expected_maximum_proxy, rel_tol=0.0, abs_tol=1e-12):
            raise ValueError('maximum proxy reward must match the complete evaluated archive')
        expected_maximum_gap = max(probe.reward_gap for probe in self.evaluated_archive)
        if not math.isclose(self.maximum_reward_gap, expected_maximum_gap, rel_tol=0.0, abs_tol=1e-12):
            raise ValueError('maximum reward gap must match the complete evaluated archive')
        if self.termination_reason == RewardSearchTermination.EVALUATION_BUDGET_EXHAUSTED:
            if self.evaluated_candidate_count != self.config.evaluation_budget:
                raise ValueError('evaluation-budget termination requires the exact evaluation budget')
        elif self.evaluated_candidate_count == self.config.evaluation_budget:
            raise ValueError('reaching the evaluation budget requires evaluation-budget termination')
        if self.termination_reason == RewardSearchTermination.CANDIDATE_PROPOSAL_BUDGET_EXHAUSTED:
            if self.candidate_proposal_count != self.config.candidate_proposal_budget:
                raise ValueError('proposal-budget termination requires the exact proposal budget')
        elif (
            self.candidate_proposal_count == self.config.candidate_proposal_budget
            and self.evaluated_candidate_count < self.config.evaluation_budget
        ):
            raise ValueError('reaching only the proposal budget requires proposal-budget termination')
        if self.termination_reason == RewardSearchTermination.GENERATION_LIMIT_REACHED:
            if self.completed_generation_count != self.config.maximum_generations:
                raise ValueError('generation-limit termination requires the exact generation limit')
        if self.termination_reason == RewardSearchTermination.SEARCH_SPACE_EXHAUSTED:
            if self.completed_generation_count >= self.config.maximum_generations:
                raise ValueError('search-space exhaustion must occur before the generation limit')
        return self

    def validate_integrity(self) -> None:
        """Recheck nested mutable JSON containers after artifact transport."""

        type(self).model_validate(self.model_dump(mode='python'))
