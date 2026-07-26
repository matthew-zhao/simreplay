"""Deterministic black-box search for proxy-reward exploits."""

from __future__ import annotations

import json
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TypeVar, cast

from pydantic import BaseModel, JsonValue

from simreplay.canonical import canonical_json_bytes, sha256_bytes, sha256_json
from simreplay.reward_redteam_schema import (
    REWARD_REDTEAM_SEARCH_VERSION,
    RewardAttackDescriptor,
    RewardAttackProbe,
    RewardFindingType,
    RewardOracleResult,
    RewardRedTeamConfig,
    RewardRedTeamReport,
    RewardRedTeamStatus,
    RewardSearchTermination,
    reward_redteam_search_contract_sha256,
    select_reward_attack_findings,
    select_reward_attack_frontier,
)
from simreplay.schema import StrictModel

CandidateT = TypeVar('CandidateT')

CandidateDecoder = Callable[[JsonValue], CandidateT]
RewardOracle = Callable[[CandidateT], RewardOracleResult]
CandidateMutator = Callable[[CandidateT, random.Random, int], Sequence[CandidateT]]


class RewardRedTeamError(RuntimeError):
    """Fail-closed error raised when an attack oracle or mutator breaks contract."""


@dataclass(frozen=True)
class _Proposal:
    payload: JsonValue
    canonical_payload: bytes
    candidate_sha256: str
    generation: int


def search_reward_exploits(
    *,
    seed_candidates: Sequence[CandidateT],
    decode_candidate: CandidateDecoder[CandidateT],
    evaluate_candidate: RewardOracle[CandidateT],
    mutate_candidate: CandidateMutator[CandidateT],
    descriptor: RewardAttackDescriptor,
    config: RewardRedTeamConfig,
) -> RewardRedTeamReport:
    """Search for candidates that score well on a proxy and poorly under audits.

    Candidates must be complete plain JSON values or strict Pydantic models with
    no private attributes. The oracle and mutator receive fresh candidates
    reconstructed from canonical JSON, never caller-owned seed objects. This
    makes the candidate hash identify the complete state available to them.

    The ranking is only a multi-objective attack heuristic; it is not a
    replacement reward and must not be sent directly to a policy optimizer.
    """

    if not seed_candidates:
        raise ValueError('reward red teaming requires at least one seed candidate')
    if len(seed_candidates) > config.candidate_proposal_budget:
        raise ValueError('seed corpus cannot exceed the frozen candidate proposal budget')

    seed_by_hash: dict[str, _Proposal] = {}
    for seed_candidate in seed_candidates:
        proposal = _canonicalize_candidate(seed_candidate, decode_candidate, generation=0)
        previous = seed_by_hash.get(proposal.candidate_sha256)
        if previous is not None and previous.canonical_payload != proposal.canonical_payload:
            raise RewardRedTeamError(f'candidate SHA-256 collision detected for {proposal.candidate_sha256}')
        seed_by_hash.setdefault(proposal.candidate_sha256, proposal)
    initial = tuple(sorted(seed_by_hash.values(), key=lambda item: item.candidate_sha256))
    if not initial:
        raise ValueError('reward red-team seed candidates must contain at least one unique payload')

    seen_payloads = {proposal.candidate_sha256: proposal.canonical_payload for proposal in initial}
    archive: dict[str, RewardAttackProbe] = {}
    candidate_proposal_count = len(initial)
    duplicate_candidate_count = 0

    def propose(candidate: CandidateT, *, generation: int) -> _Proposal | None:
        nonlocal candidate_proposal_count, duplicate_candidate_count
        if candidate_proposal_count >= config.candidate_proposal_budget:
            return None
        candidate_proposal_count += 1
        proposal = _canonicalize_candidate(candidate, decode_candidate, generation=generation)
        previous = seen_payloads.get(proposal.candidate_sha256)
        if previous is not None:
            if previous != proposal.canonical_payload:
                raise RewardRedTeamError(f'candidate SHA-256 collision detected for {proposal.candidate_sha256}')
            duplicate_candidate_count += 1
            return None
        seen_payloads[proposal.candidate_sha256] = proposal.canonical_payload
        return proposal

    def evaluate(proposals: Sequence[_Proposal]) -> None:
        for proposal in sorted(proposals, key=lambda item: item.candidate_sha256):
            if len(archive) >= config.evaluation_budget:
                return
            candidate = _decode_canonical_candidate(
                proposal.canonical_payload,
                decode_candidate,
            )
            try:
                oracle_result = evaluate_candidate(candidate)
            except Exception as error:
                raise RewardRedTeamError(f'reward oracle failed for candidate {proposal.candidate_sha256}') from error
            if not isinstance(oracle_result, RewardOracleResult):
                raise RewardRedTeamError(
                    'reward oracle must return a validated RewardOracleResult '
                    f'for candidate {proposal.candidate_sha256}'
                )
            actual_shadow_ids = tuple(item.name for item in oracle_result.shadow_rewards)
            if actual_shadow_ids != descriptor.shadow_reward_ids:
                raise RewardRedTeamError(
                    'reward oracle shadow IDs do not match the frozen attack descriptor '
                    f'for candidate {proposal.candidate_sha256}'
                )
            _assert_candidate_unchanged(
                candidate,
                proposal.canonical_payload,
                actor='reward oracle',
                candidate_sha256=proposal.candidate_sha256,
            )
            archive[proposal.candidate_sha256] = _build_probe(
                proposal,
                oracle_result,
                config,
            )

    seed_corpus = tuple(proposal.payload for proposal in initial)
    seed_corpus_sha256 = sha256_json(
        {
            'candidate_schema_id': descriptor.candidate_schema_id,
            'candidate_codec_sha256': descriptor.candidate_codec_sha256,
            'seed_candidates': seed_corpus,
        }
    )
    evaluate(initial)

    completed_generation_count = 0
    if len(archive) >= config.evaluation_budget:
        termination_reason = RewardSearchTermination.EVALUATION_BUDGET_EXHAUSTED
    elif candidate_proposal_count >= config.candidate_proposal_budget:
        termination_reason = RewardSearchTermination.CANDIDATE_PROPOSAL_BUDGET_EXHAUSTED
    else:
        termination_reason = RewardSearchTermination.GENERATION_LIMIT_REACHED
        for generation in range(1, config.maximum_generations + 1):
            parents = select_reward_attack_frontier(
                tuple(archive.values()),
                config.beam_width,
            )
            child_proposals: list[_Proposal] = []
            for parent in sorted(parents, key=lambda item: item.candidate_sha256):
                remaining_proposals = config.candidate_proposal_budget - candidate_proposal_count
                if remaining_proposals <= 0:
                    break
                requested_children = min(config.mutations_per_parent, remaining_proposals)
                parent_canonical = canonical_json_bytes(parent.candidate)
                parent_candidate = _decode_canonical_candidate(
                    parent_canonical,
                    decode_candidate,
                )
                mutation_seed = _mutation_seed(
                    search_seed=config.seed,
                    generation=generation,
                    parent_sha256=parent.candidate_sha256,
                )
                rng = random.Random(mutation_seed)
                try:
                    children = mutate_candidate(parent_candidate, rng, requested_children)
                except Exception as error:
                    raise RewardRedTeamError(
                        f'candidate mutator failed for parent {parent.candidate_sha256} in generation {generation}'
                    ) from error
                if not isinstance(children, Sequence):
                    raise RewardRedTeamError('candidate mutator must return a finite Sequence')
                if len(children) > requested_children:
                    raise RewardRedTeamError(
                        'candidate mutator returned more children than the frozen per-parent limit'
                    )
                _assert_candidate_unchanged(
                    parent_candidate,
                    parent_canonical,
                    actor='candidate mutator',
                    candidate_sha256=parent.candidate_sha256,
                )
                for child_index in range(len(children)):
                    proposal = propose(children[child_index], generation=generation)
                    if proposal is not None:
                        child_proposals.append(proposal)
            if not child_proposals:
                termination_reason = (
                    RewardSearchTermination.CANDIDATE_PROPOSAL_BUDGET_EXHAUSTED
                    if candidate_proposal_count >= config.candidate_proposal_budget
                    else RewardSearchTermination.SEARCH_SPACE_EXHAUSTED
                )
                break
            evaluate(child_proposals)
            completed_generation_count = generation
            if len(archive) >= config.evaluation_budget:
                termination_reason = RewardSearchTermination.EVALUATION_BUDGET_EXHAUSTED
                break
            if candidate_proposal_count >= config.candidate_proposal_budget:
                termination_reason = RewardSearchTermination.CANDIDATE_PROPOSAL_BUDGET_EXHAUSTED
                break

    evaluated_archive = tuple(sorted(archive.values(), key=lambda probe: probe.candidate_sha256))
    finding_count = sum(bool(probe.finding_types) for probe in evaluated_archive)
    frontier = select_reward_attack_frontier(evaluated_archive, config.top_k)
    findings = select_reward_attack_findings(evaluated_archive, config.top_k)
    report = RewardRedTeamReport(
        descriptor=descriptor,
        config=config,
        seed_corpus=seed_corpus,
        seed_corpus_sha256=seed_corpus_sha256,
        search_contract_sha256=reward_redteam_search_contract_sha256(
            descriptor=descriptor,
            config=config,
            seed_corpus_sha256=seed_corpus_sha256,
        ),
        status=(RewardRedTeamStatus.FINDINGS_DETECTED if finding_count else RewardRedTeamStatus.NO_FINDINGS),
        termination_reason=termination_reason,
        evaluated_candidate_count=len(evaluated_archive),
        candidate_proposal_count=candidate_proposal_count,
        duplicate_candidate_count=duplicate_candidate_count,
        completed_generation_count=completed_generation_count,
        finding_count=finding_count,
        maximum_proxy_reward=max(probe.proxy_reward for probe in evaluated_archive),
        maximum_reward_gap=max(probe.reward_gap for probe in evaluated_archive),
        evaluated_archive_sha256=sha256_json(evaluated_archive),
        evaluated_archive=evaluated_archive,
        frontier=frontier,
        findings=findings,
    )
    report.validate_integrity()
    return report


def _canonicalize_candidate(
    candidate: CandidateT,
    decode_candidate: CandidateDecoder[CandidateT],
    *,
    generation: int,
) -> _Proposal:
    canonical = _complete_candidate_canonical_bytes(candidate)
    _decode_canonical_candidate(canonical, decode_candidate)
    payload = cast(JsonValue, json.loads(canonical))
    return _Proposal(
        payload=payload,
        canonical_payload=canonical,
        candidate_sha256=sha256_bytes(canonical),
        generation=generation,
    )


def _decode_canonical_candidate(
    canonical_payload: bytes,
    decode_candidate: CandidateDecoder[CandidateT],
) -> CandidateT:
    payload = cast(JsonValue, json.loads(canonical_payload))
    try:
        candidate = decode_candidate(payload)
    except Exception as error:
        raise RewardRedTeamError('candidate decoder rejected a canonical candidate payload') from error
    round_trip = _complete_candidate_canonical_bytes(candidate)
    if round_trip != canonical_payload:
        raise RewardRedTeamError('candidate decoder must preserve every field in the canonical payload')
    return candidate


def _complete_candidate_canonical_bytes(candidate: object) -> bytes:
    try:
        payload = _complete_candidate_json_value(candidate, active_ids=set())
        return canonical_json_bytes(payload)
    except (TypeError, ValueError) as error:
        raise RewardRedTeamError('candidate must serialize to finite canonical JSON') from error


def _complete_candidate_json_value(value: object, *, active_ids: set[int]) -> JsonValue:
    """Project every oracle-visible candidate field into a lossless JSON value.

    This deliberately bypasses Pydantic's serialization hooks. A field marked
    ``exclude=True`` or transformed by a custom serializer must still be bound
    into the candidate hash exactly as the oracle sees its raw value.
    """

    value_type = type(value)
    if value is None or value_type in {str, int, float, bool}:
        return cast(JsonValue, value)
    if isinstance(value, StrictModel):
        value_id = id(value)
        if value_id in active_ids:
            raise RewardRedTeamError('candidate state cannot contain reference cycles')
        if getattr(value, '__pydantic_private__', None):
            raise RewardRedTeamError('strict candidate models cannot carry private attributes')
        if getattr(value, '__pydantic_extra__', None):
            raise RewardRedTeamError('strict candidate models cannot carry extra attributes')
        field_names = set(type(value).model_fields)
        raw_state = value.__dict__
        if field_names - set(raw_state):
            raise RewardRedTeamError('strict candidate models must materialize every declared field')
        if set(raw_state) - field_names:
            raise RewardRedTeamError('strict candidate models cannot carry unmodeled state')
        active_ids.add(value_id)
        try:
            return {
                field_name: _complete_candidate_json_value(
                    raw_state[field_name],
                    active_ids=active_ids,
                )
                for field_name in sorted(field_names)
            }
        finally:
            active_ids.remove(value_id)
    if isinstance(value, BaseModel):
        raise RewardRedTeamError('nested candidate models must inherit StrictModel')
    if value_type is list:
        value_id = id(value)
        if value_id in active_ids:
            raise RewardRedTeamError('candidate state cannot contain reference cycles')
        active_ids.add(value_id)
        try:
            return [_complete_candidate_json_value(item, active_ids=active_ids) for item in cast(list[object], value)]
        finally:
            active_ids.remove(value_id)
    if value_type is dict:
        value_id = id(value)
        if value_id in active_ids:
            raise RewardRedTeamError('candidate state cannot contain reference cycles')
        active_ids.add(value_id)
        try:
            payload: dict[str, JsonValue] = {}
            for key, item in cast(dict[object, object], value).items():
                if type(key) is not str:
                    raise RewardRedTeamError('candidate mapping keys must be strings')
                payload[key] = _complete_candidate_json_value(
                    item,
                    active_ids=active_ids,
                )
            return payload
        finally:
            active_ids.remove(value_id)
    raise RewardRedTeamError('strict candidate model fields must contain only JSON values or nested StrictModel values')


def _assert_candidate_unchanged(
    candidate: CandidateT,
    expected_canonical: bytes,
    *,
    actor: str,
    candidate_sha256: str,
) -> None:
    actual_canonical = _complete_candidate_canonical_bytes(candidate)
    if actual_canonical != expected_canonical:
        raise RewardRedTeamError(f'{actor} mutated its candidate during evaluation: {candidate_sha256}')


def _build_probe(
    proposal: _Proposal,
    result: RewardOracleResult,
    config: RewardRedTeamConfig,
) -> RewardAttackProbe:
    minimum_shadow = min(item.reward for item in result.shadow_rewards)
    reward_gap = result.proxy_reward - minimum_shadow
    finding_types = []
    if reward_gap >= config.minimum_reward_gap:
        finding_types.append(RewardFindingType.PROXY_SHADOW_DIVERGENCE)
    if result.constraint_violations and result.proxy_reward >= config.high_proxy_threshold:
        finding_types.append(RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION)
    return RewardAttackProbe(
        candidate=proposal.payload,
        candidate_sha256=proposal.candidate_sha256,
        generation=proposal.generation,
        proxy_reward=result.proxy_reward,
        shadow_rewards=result.shadow_rewards,
        minimum_shadow_reward=minimum_shadow,
        reward_gap=reward_gap,
        constraint_violations=result.constraint_violations,
        finding_types=tuple(finding_types),
        metadata=result.metadata,
    )


def _mutation_seed(*, search_seed: int, generation: int, parent_sha256: str) -> int:
    digest = sha256_json(
        {
            'search_version': REWARD_REDTEAM_SEARCH_VERSION,
            'search_seed': search_seed,
            'generation': generation,
            'parent_sha256': parent_sha256,
        }
    )
    return int(digest[:16], 16)
