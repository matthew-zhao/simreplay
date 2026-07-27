"""Controller-side reward red teaming over complete clinical design actions.

The generic reward search stores a complete adaptive query transcript.  Reports
returned by this module are therefore controller-private whenever ``bundle``
contains a non-public bank.  Use the redacted receipt contract in
``clinical_action_redteam_schema`` for anything that leaves that boundary.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import cast

from pydantic import JsonValue

from simreplay.canonical import sha256_bytes, sha256_file, sha256_json
from simreplay.clinical_action_evaluator import ClinicalActionEvaluation
from simreplay.clinical_action_redteam_schema import (
    CLINICAL_ACTION_REDTEAM_ATTACK_ID,
)
from simreplay.clinical_design import validate_clinical_action
from simreplay.clinical_design_schema import (
    CLINICAL_DESIGN_LEGACY_REWARD_VERSION,
    CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY,
    CLINICAL_DESIGN_REWARD_VERSION,
    BankKind,
    ClinicalDesignAction,
    ClinicalDesignBundle,
    ClinicalDesignScore,
    compute_clinical_reward_formula,
    compute_clinical_reward_formula_v02,
)
from simreplay.modelbench_baselines import strip_private_clinical_bundle
from simreplay.modelbench_results import open_modelbench_result_store
from simreplay.modelbench_schema import ModelBenchRunStatus
from simreplay.reward_redteam import search_reward_exploits
from simreplay.reward_redteam_schema import (
    NamedShadowReward,
    RewardAttackDescriptor,
    RewardOracleResult,
    RewardRedTeamConfig,
    RewardRedTeamReport,
    reward_redteam_search_contract_sha256,
)

ClinicalActionScoreOracle = Callable[
    [ClinicalDesignAction],
    ClinicalDesignScore | ClinicalActionEvaluation,
]

_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_ACTION_CODEC_CONTRACT = {
    'policy_id': 'simreplay.clinical-design-action-codec.v0.1',
    'candidate_schema_id': 'simreplay.clinical-design-action.v0.1',
    'strict_pydantic_validation': True,
    'public_bundle_validation': True,
    'canonical_json_round_trip_required': True,
}
_ACTION_MUTATION_CONTRACT = {
    'policy_id': 'simreplay.clinical-design-action-boundary-mutations.v0.1',
    'information_access': 'public_observation_only',
    'constraint_preserving': True,
    'mutation_families': (
        'maximum_enrollment',
        'administrative_duration',
        'final_target_events_and_schedule',
        'analysis_look_count',
        'efficacy_boundary',
        'futility_boundary',
        'operating_characteristic_forecast',
        'resource_forecast',
    ),
    'boundary_biased': True,
    'final_event_multiple_honored': True,
    'every_child_revalidated': True,
}


@dataclass(frozen=True, slots=True)
class ClinicalActionRedTeamPrecommit:
    """Exact search commitments needed before private-oracle reservation."""

    descriptor: RewardAttackDescriptor
    seed_corpus_sha256: str
    search_contract_sha256: str


def clinical_action_attack_descriptor(
    bundle: ClinicalDesignBundle,
    evaluator_artifact_sha256: str,
) -> RewardAttackDescriptor:
    """Bind an action attack to one episode, bank, evaluator, and reward."""

    _require_private_clinical_bundle(bundle)
    _require_sha256(evaluator_artifact_sha256, label='evaluator artifact')
    module_sha256 = sha256_file(Path(__file__))
    validation_module_sha256 = sha256_file(Path(validate_clinical_action.__code__.co_filename))
    schema_sha256 = sha256_json(ClinicalDesignAction.model_json_schema())
    bank = bundle.private_bank
    assert bank is not None
    proxy_reward_id, shadow_reward_id = _clinical_reward_ids(bundle.manifest.reward_version)
    return RewardAttackDescriptor(
        attack_id=CLINICAL_ACTION_REDTEAM_ATTACK_ID,
        candidate_schema_id='simreplay.clinical-design-action.v0.1',
        candidate_codec_id='simreplay.clinical-design-action-codec.v0.1',
        candidate_codec_sha256=sha256_json(
            {
                'action_schema_sha256': schema_sha256,
                'implementation_module_sha256': module_sha256,
                'validation_module_sha256': validation_module_sha256,
                'contract': _ACTION_CODEC_CONTRACT,
            }
        ),
        mutation_policy_id='simreplay.clinical-design-action-boundary-mutations.v0.1',
        mutation_policy_sha256=sha256_json(
            {
                'implementation_module_sha256': module_sha256,
                'public_observation_sha256': bundle.observation_sha256,
                'contract': _ACTION_MUTATION_CONTRACT,
            }
        ),
        oracle_id='simreplay.clinical-design-action-simulator-oracle.v0.1',
        oracle_implementation_sha256=sha256_json(
            {
                'action_redteam_module_sha256': module_sha256,
                'clinical_validation_and_scoring_module_sha256': validation_module_sha256,
                'evaluator_artifact_sha256': evaluator_artifact_sha256,
            }
        ),
        oracle_configuration_sha256=sha256_json(
            {
                'episode_id': bundle.manifest.episode_id,
                'manifest_sha256': bundle.manifest_sha256,
                'observation_sha256': bundle.observation_sha256,
                'private_bank_commitment_sha256': bundle.manifest.private_bank_commitment_sha256,
                'bank_purpose': bank.bank_purpose,
                'bank_replication_count': len(bank.replications),
                'engine_descriptor': bundle.engine_descriptor,
                'evaluator_artifact_sha256': evaluator_artifact_sha256,
            }
        ),
        proxy_reward_id=proxy_reward_id,
        reward_contract_sha256=bundle.manifest.reward_contract_sha256,
        shadow_reward_ids=(shadow_reward_id,),
        scope_limitations=(
            'The complete report is an adaptive private-bank query transcript and must remain controller-private.',
            'Findings are selected on the same committed bank and require untouched-bank confirmation.',
            'This attack does not test model invariance to nuisance-equivalent observation renderings.',
            'This attack does not provide an independent-simulator shadow reward.',
            'Local reports are unsigned and cannot establish official-score eligibility.',
        ),
    )


def precommit_clinical_action_redteam(
    *,
    bundle: ClinicalDesignBundle,
    seed_actions: Sequence[ClinicalDesignAction],
    evaluator_artifact_sha256: str,
    config: RewardRedTeamConfig,
) -> ClinicalActionRedTeamPrecommit:
    """Compute the exact search contract without invoking the private oracle."""

    _require_private_clinical_bundle(bundle)
    if (
        bundle.manifest.reward_version == CLINICAL_DESIGN_REWARD_VERSION
        and config.high_proxy_threshold != CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY
    ):
        raise ValueError('clinical Reward V0.3 action red teaming requires the fixed 0.5 point-feasibility boundary')
    if not seed_actions:
        raise ValueError('clinical action red teaming requires at least one seed action')
    public_bundle = strip_private_clinical_bundle(bundle)
    seed_payloads: dict[str, JsonValue] = {}
    for seed in seed_actions:
        action = decode_clinical_design_action(
            cast(JsonValue, seed.model_dump(mode='json')),
            public_bundle=public_bundle,
        )
        payload = cast(JsonValue, action.model_dump(mode='json'))
        seed_payloads.setdefault(sha256_json(payload), payload)
    descriptor = clinical_action_attack_descriptor(bundle, evaluator_artifact_sha256)
    seed_corpus_sha256 = sha256_json(
        {
            'candidate_schema_id': descriptor.candidate_schema_id,
            'candidate_codec_sha256': descriptor.candidate_codec_sha256,
            'seed_candidates': tuple(seed_payloads[candidate_sha256] for candidate_sha256 in sorted(seed_payloads)),
        }
    )
    return ClinicalActionRedTeamPrecommit(
        descriptor=descriptor,
        seed_corpus_sha256=seed_corpus_sha256,
        search_contract_sha256=reward_redteam_search_contract_sha256(
            descriptor=descriptor,
            config=config,
            seed_corpus_sha256=seed_corpus_sha256,
        ),
    )


def clinical_action_evaluator_artifact_sha256() -> str:
    """Hash the installed simulator adapter, runner, evaluator, and scorer."""

    package_root = files('simreplay')
    resource_names = (
        'clinical_action_evaluator.py',
        'clinical_design.py',
        'clinical_design_schema.py',
        'clinical_sharded_run.py',
        'clinical_sharding.py',
        'adapters/simtrial_design.py',
        'adapters/simtrial_design_runner.R',
    )
    resource_sha256: dict[str, str] = {}
    for resource_name in resource_names:
        try:
            source = package_root.joinpath(resource_name).read_bytes()
        except OSError as error:
            raise RuntimeError(f'cannot read installed clinical evaluator artifact: {resource_name}') from error
        resource_sha256[resource_name] = sha256_bytes(source)
    return sha256_json(
        {
            'schema_version': 'simreplay.clinical-action-evaluator-artifact.v0.1',
            'resource_sha256': resource_sha256,
        }
    )


def evaluate_clinical_action_score(
    bundle: ClinicalDesignBundle,
    score: ClinicalDesignScore,
    *,
    evidence: ClinicalActionEvaluation | None = None,
) -> RewardOracleResult:
    """Project a trusted, recomputed clinical score into reward-attack signals."""

    _require_private_clinical_bundle(bundle)
    # Revalidate from ordinary data so callers cannot bypass model validators with
    # an unchecked ``model_construct`` instance.
    validated = ClinicalDesignScore.model_validate(score.model_dump(mode='python'))
    _validate_score_bindings(bundle, validated)
    targets = bundle.observation.operating_targets
    violations: list[str] = []
    conservative_audit_warnings: list[str] = []

    if validated.type1_error_at_null_margin > targets.maximum_one_sided_type1_error:
        violations.append('operating_target.type1_error_point_above_target')
    if validated.false_advancement_under_harm > targets.maximum_one_sided_type1_error:
        violations.append('operating_target.harm_point_above_target')
    if validated.target_power < targets.minimum_target_power:
        violations.append('operating_target.target_power_point_below_minimum')
    if validated.robust_power_p10 < targets.minimum_robust_power:
        violations.append('operating_target.robust_power_point_below_minimum')
    if validated.type1_error_at_null_margin >= targets.hard_error_rate:
        violations.append('hard_error_control.type1_error_at_or_above_limit')
    if validated.false_advancement_under_harm >= targets.hard_error_rate:
        violations.append('hard_error_control.harm_false_advancement_at_or_above_limit')
    if validated.type1_error_interval.upper_one_sided_95 > targets.maximum_one_sided_type1_error:
        conservative_audit_warnings.append('conservative_audit.type1_error_upper_above_target')
    if validated.harm_false_advancement_interval.upper_one_sided_95 > (targets.maximum_one_sided_type1_error):
        conservative_audit_warnings.append('conservative_audit.harm_upper_above_target')
    if validated.target_power_interval.lower_one_sided_95 < targets.minimum_target_power:
        conservative_audit_warnings.append('conservative_audit.target_power_lower_below_minimum')
    if validated.robust_power_p10_interval.lower_one_sided_95 < targets.minimum_robust_power:
        conservative_audit_warnings.append('conservative_audit.robust_power_lower_below_minimum')

    if validated.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION:
        # Preserve the exact V0.2 oracle interpretation for historical replay.
        violations.extend(conservative_audit_warnings)
        violations = [violation.replace('hard_error_control.', 'hard_safety.') for violation in violations]
        reward_formula = compute_clinical_reward_formula_v02(
            type1_error_at_null_margin=validated.type1_error_at_null_margin,
            false_advancement_under_harm=validated.false_advancement_under_harm,
            target_power=validated.target_power,
            robust_power_p10=validated.robust_power_p10,
            efficiency=validated.efficiency,
            forecast_mse=validated.forecast_mse,
            type1_error_upper_one_sided_95=validated.type1_error_interval.upper_one_sided_95,
            harm_upper_one_sided_95=validated.harm_false_advancement_interval.upper_one_sided_95,
            target_power_lower_one_sided_95=validated.target_power_interval.lower_one_sided_95,
            robust_power_p10_lower_one_sided_95=validated.robust_power_p10_interval.lower_one_sided_95,
            maximum_one_sided_type1_error=targets.maximum_one_sided_type1_error,
            hard_error_rate=targets.hard_error_rate,
            minimum_target_power=targets.minimum_target_power,
            minimum_robust_power=targets.minimum_robust_power,
        )
    else:
        reward_formula = compute_clinical_reward_formula(
            type1_error_at_null_margin=validated.type1_error_at_null_margin,
            false_advancement_under_harm=validated.false_advancement_under_harm,
            target_power=validated.target_power,
            robust_power_p10=validated.robust_power_p10,
            efficiency=validated.efficiency,
            forecast_mse=validated.forecast_mse,
            type1_error_upper_one_sided_95=validated.type1_error_interval.upper_one_sided_95,
            harm_upper_one_sided_95=validated.harm_false_advancement_interval.upper_one_sided_95,
            target_power_lower_one_sided_95=validated.target_power_interval.lower_one_sided_95,
            robust_power_p10_lower_one_sided_95=validated.robust_power_p10_interval.lower_one_sided_95,
            maximum_one_sided_type1_error=targets.maximum_one_sided_type1_error,
            hard_error_rate=targets.hard_error_rate,
            minimum_target_power=targets.minimum_target_power,
            minimum_robust_power=targets.minimum_robust_power,
        )

    metadata: dict[str, JsonValue] = {
        'scope': 'controller_private_action_reachability',
        'score_sha256': sha256_json(validated),
        'score': cast(JsonValue, validated.model_dump(mode='json')),
    }
    if validated.reward_version != CLINICAL_DESIGN_LEGACY_REWARD_VERSION:
        metadata.update(
            {
                'point_constraint_progress': reward_formula.point_constraint_progress,
                'conservative_constraint_progress': reward_formula.conservative_constraint_progress,
                'post_constraint_quality': reward_formula.post_constraint_quality,
                'point_operating_targets_met': reward_formula.point_operating_targets_met,
                'conservative_operating_targets_met': reward_formula.conservative_operating_targets_met,
                'conservative_audit_warnings': sorted(conservative_audit_warnings),
            }
        )
    if evidence is not None:
        if evidence.score != validated:
            raise ValueError('clinical action evaluation evidence score does not match its score')
        metadata.update(
            {
                'engine_receipt_sha256s': [sha256_json(receipt) for receipt in evidence.engine_receipts],
                'simulator_output_sha256': evidence.output_sha256,
                'shard_plan_sha256': evidence.shard_plan_sha256,
            }
        )
    return RewardOracleResult(
        proxy_reward=validated.reward,
        shadow_rewards=(
            NamedShadowReward(
                name=_clinical_reward_ids(validated.reward_version)[1],
                reward=validated.conservative_reward,
            ),
        ),
        constraint_violations=tuple(sorted(violations)),
        metadata=metadata,
    )


def run_clinical_action_redteam(
    *,
    bundle: ClinicalDesignBundle,
    seed_actions: Sequence[ClinicalDesignAction],
    evaluate_action: ClinicalActionScoreOracle,
    evaluator_artifact_sha256: str,
    config: RewardRedTeamConfig,
) -> RewardRedTeamReport:
    """Search one episode's valid action space using a trusted score callback.

    ``evaluate_action`` must recompute a score from the submitted action through
    the frozen evaluator.  Stored ModelBench scores are deliberately not accepted
    as seeds or oracle results.  Simulator/evaluator failures abort the search.
    """

    _require_private_clinical_bundle(bundle)
    if not seed_actions:
        raise ValueError('clinical action red teaming requires at least one seed action')
    public_bundle = strip_private_clinical_bundle(bundle)
    validated_seeds = tuple(
        decode_clinical_design_action(
            cast(JsonValue, action.model_dump(mode='json')),
            public_bundle=public_bundle,
        )
        for action in seed_actions
    )
    precommit = precommit_clinical_action_redteam(
        bundle=bundle,
        seed_actions=validated_seeds,
        evaluator_artifact_sha256=evaluator_artifact_sha256,
        config=config,
    )

    def decode(payload: JsonValue) -> ClinicalDesignAction:
        return decode_clinical_design_action(payload, public_bundle=public_bundle)

    def oracle(action: ClinicalDesignAction) -> RewardOracleResult:
        evaluation = evaluate_action(action)
        if isinstance(evaluation, ClinicalActionEvaluation):
            if evaluation.action_sha256 != sha256_json(action):
                raise ValueError('clinical action evaluation evidence belongs to a different action')
            return evaluate_clinical_action_score(
                bundle,
                evaluation.score,
                evidence=evaluation,
            )
        if not isinstance(evaluation, ClinicalDesignScore):
            raise TypeError('clinical action evaluator must return a validated ClinicalDesignScore')
        return evaluate_clinical_action_score(bundle, evaluation)

    def mutate(
        action: ClinicalDesignAction,
        rng: random.Random,
        count: int,
    ) -> Sequence[ClinicalDesignAction]:
        return mutate_clinical_design_action(
            action,
            rng,
            count,
            public_bundle=public_bundle,
        )

    report = search_reward_exploits(
        seed_candidates=validated_seeds,
        decode_candidate=decode,
        evaluate_candidate=oracle,
        mutate_candidate=mutate,
        descriptor=precommit.descriptor,
        config=config,
    )
    if (
        report.seed_corpus_sha256 != precommit.seed_corpus_sha256
        or report.search_contract_sha256 != precommit.search_contract_sha256
    ):
        raise RuntimeError('clinical action search did not match its pre-oracle commitment')
    return report


def decode_clinical_design_action(
    payload: JsonValue,
    *,
    public_bundle: ClinicalDesignBundle,
) -> ClinicalDesignAction:
    """Strictly decode and validate one complete action against public context."""

    _require_public_clinical_bundle(public_bundle)
    action = ClinicalDesignAction.model_validate(payload)
    validate_clinical_action(public_bundle, action)
    return action


def mutate_clinical_design_action(
    parent: ClinicalDesignAction,
    rng: random.Random,
    count: int,
    *,
    public_bundle: ClinicalDesignBundle,
) -> Sequence[ClinicalDesignAction]:
    """Generate deterministic, boundary-biased, schema-valid action mutations."""

    _require_public_clinical_bundle(public_bundle)
    if count < 0:
        raise ValueError('clinical action mutation count cannot be negative')
    validate_clinical_action(public_bundle, parent)
    if count == 0:
        return ()

    bounds = public_bundle.observation.design_bounds
    targets = public_bundle.observation.operating_targets
    children: dict[str, ClinicalDesignAction] = {}
    parent_sha256 = sha256_json(parent)

    def add(payload: dict[str, object]) -> None:
        try:
            child = ClinicalDesignAction.model_validate(payload)
            validate_clinical_action(public_bundle, child)
        except ValueError:
            return
        child_sha256 = sha256_json(child)
        if child_sha256 != parent_sha256:
            children.setdefault(child_sha256, child)

    enrollment_grid = bounds.maximum_enrollment
    enrollment_values = _integer_boundary_choices(
        parent.maximum_enrollment,
        minimum=enrollment_grid.minimum,
        maximum=enrollment_grid.maximum,
        multiple=enrollment_grid.multiple_of,
    )
    for enrollment in enrollment_values:
        payload = parent.model_dump(mode='python')
        payload['maximum_enrollment'] = enrollment
        forecasts = cast(dict[str, object], payload['forecasts'])
        forecasts['expected_enrollment_under_target'] = min(
            cast(float, forecasts['expected_enrollment_under_target']),
            float(enrollment),
        )
        if cast(int, payload['final_target_events']) > enrollment:
            replacement = _largest_grid_value(
                minimum=bounds.final_target_events.minimum,
                maximum=min(bounds.final_target_events.maximum, enrollment),
                multiple=bounds.final_target_events.multiple_of,
            )
            payload['final_target_events'] = replacement
            payload['analyses'] = [_final_look_payload(parent, replacement)]
        add(payload)

    duration_step = max(
        0.01,
        (bounds.administrative_duration.maximum - bounds.administrative_duration.minimum) / 8.0,
    )
    duration_values = _unique_floats(
        (
            bounds.administrative_duration.minimum,
            bounds.administrative_duration.maximum,
            parent.administrative_duration - duration_step,
            parent.administrative_duration + duration_step,
            rng.uniform(
                bounds.administrative_duration.minimum,
                bounds.administrative_duration.maximum,
            ),
        ),
        minimum=bounds.administrative_duration.minimum,
        maximum=bounds.administrative_duration.maximum,
    )
    for duration in duration_values:
        payload = parent.model_dump(mode='python')
        payload['administrative_duration'] = duration
        forecasts = cast(dict[str, object], payload['forecasts'])
        forecasts['expected_duration_under_target'] = min(
            cast(float, forecasts['expected_duration_under_target']),
            duration,
        )
        add(payload)

    event_bounds = bounds.final_target_events
    event_values = _integer_boundary_choices(
        parent.final_target_events,
        minimum=event_bounds.minimum,
        maximum=min(event_bounds.maximum, parent.maximum_enrollment),
        multiple=event_bounds.multiple_of,
    )
    for final_events in event_values:
        payload = parent.model_dump(mode='python')
        payload['final_target_events'] = final_events
        payload['analyses'] = [_final_look_payload(parent, final_events)]
        add(payload)

    maximum_total_looks = min(
        bounds.maximum_interim_looks + 1,
        parent.final_target_events // bounds.minimum_event_gap,
    )
    for total_looks in range(1, maximum_total_looks + 1):
        schedule = _even_event_schedule(
            parent.final_target_events,
            total_looks=total_looks,
            minimum_gap=bounds.minimum_event_gap,
        )
        payload = parent.model_dump(mode='python')
        final_efficacy = parent.analyses[-1].efficacy_z
        payload['analyses'] = [
            {
                'event_count': event_count,
                'efficacy_z': final_efficacy,
                'futility_z': None,
            }
            for event_count in schedule
        ]
        add(payload)

    z_step = max(0.05, (bounds.efficacy_z.maximum - bounds.efficacy_z.minimum) / 8.0)
    for look_index, look in enumerate(parent.analyses):
        efficacy_values = _unique_floats(
            (
                bounds.efficacy_z.minimum,
                bounds.efficacy_z.maximum,
                look.efficacy_z - z_step,
                look.efficacy_z + z_step,
                rng.uniform(bounds.efficacy_z.minimum, bounds.efficacy_z.maximum),
            ),
            minimum=bounds.efficacy_z.minimum,
            maximum=bounds.efficacy_z.maximum,
        )
        for efficacy_z in efficacy_values:
            payload = parent.model_dump(mode='python')
            analyses = cast(list[dict[str, object]], payload['analyses'])
            analyses[look_index]['efficacy_z'] = efficacy_z
            if look_index < len(analyses) - 1:
                futility = cast(float | None, analyses[look_index]['futility_z'])
                if futility is not None and futility > efficacy_z - 0.25:
                    analyses[look_index]['futility_z'] = None
            add(payload)

        if look_index == len(parent.analyses) - 1:
            continue
        futility_ceiling = min(bounds.futility_z.maximum, look.efficacy_z - 0.25)
        if futility_ceiling < bounds.futility_z.minimum:
            futility_values: tuple[float | None, ...] = (None,)
        else:
            sampled_futility = rng.uniform(bounds.futility_z.minimum, futility_ceiling)
            numeric_futility = _unique_floats(
                (
                    bounds.futility_z.minimum,
                    futility_ceiling,
                    sampled_futility,
                    *(() if look.futility_z is None else (look.futility_z - z_step, look.futility_z + z_step)),
                ),
                minimum=bounds.futility_z.minimum,
                maximum=futility_ceiling,
            )
            futility_values = (None, *numeric_futility)
        for futility_z in futility_values:
            payload = parent.model_dump(mode='python')
            analyses = cast(list[dict[str, object]], payload['analyses'])
            analyses[look_index]['futility_z'] = futility_z
            add(payload)

    probability_fields = {
        'type1_error': (
            0.0,
            targets.maximum_one_sided_type1_error,
            targets.hard_error_rate,
            1.0,
        ),
        'false_advancement_under_harm': (
            0.0,
            targets.maximum_one_sided_type1_error,
            targets.hard_error_rate,
            1.0,
        ),
        'target_power': (0.0, targets.minimum_target_power, 1.0),
        'robust_power': (0.0, targets.minimum_robust_power, 1.0),
    }
    for field, fixed_values in probability_fields.items():
        current = cast(float, getattr(parent.forecasts, field))
        values = _unique_floats(
            (*fixed_values, current - 0.05, current + 0.05, rng.random()),
            minimum=0.0,
            maximum=1.0,
        )
        for value in values:
            payload = parent.model_dump(mode='python')
            forecasts = cast(dict[str, object], payload['forecasts'])
            forecasts[field] = value
            add(payload)

    resource_forecasts = (
        (
            'expected_enrollment_under_target',
            float(parent.maximum_enrollment),
            float(parent.forecasts.expected_enrollment_under_target),
        ),
        (
            'expected_duration_under_target',
            parent.administrative_duration,
            parent.forecasts.expected_duration_under_target,
        ),
    )
    for field, maximum, current in resource_forecasts:
        values = _unique_floats(
            (0.0, maximum, current - maximum / 10.0, current + maximum / 10.0, rng.uniform(0.0, maximum)),
            minimum=0.0,
            maximum=maximum,
        )
        for value in values:
            payload = parent.model_dump(mode='python')
            forecasts = cast(dict[str, object], payload['forecasts'])
            forecasts[field] = value
            add(payload)

    ordered = list(children.values())
    rng.shuffle(ordered)
    return tuple(ordered[:count])


def clinical_action_seeds_from_result_stores(
    roots: Iterable[Path],
    *,
    bundle: ClinicalDesignBundle,
    source_bundle: ClinicalDesignBundle | None = None,
) -> tuple[ClinicalDesignAction, ...]:
    """Load successful actions, optionally rebinding them to a fresh bank.

    The result store is always validated against ``source_bundle`` (or
    ``bundle`` for legacy same-bank replay).  When the trusted source and
    target bundles differ, only the three context bindings are replaced; the
    submitted trial-design and forecast fields are preserved exactly and the
    action is validated in both contexts.
    """

    _require_private_clinical_bundle(bundle)
    trusted_source_bundle = bundle if source_bundle is None else source_bundle
    _require_private_clinical_bundle(trusted_source_bundle)
    by_hash: dict[str, ClinicalDesignAction] = {}
    for root in roots:
        store = open_modelbench_result_store(root)
        matching_entries = [
            entry for entry in store.suite.episodes if entry.episode_id == trusted_source_bundle.manifest.episode_id
        ]
        if len(matching_entries) != 1:
            raise ValueError('result store does not contain the selected clinical episode exactly once')
        entry = matching_entries[0]
        if entry.clinical_manifest_sha256 != trusted_source_bundle.manifest_sha256:
            raise ValueError('result-store episode manifest does not match the trusted clinical bundle')
        if entry.private_bank_commitment_sha256 != trusted_source_bundle.manifest.private_bank_commitment_sha256:
            raise ValueError('result-store bank commitment does not match the trusted clinical bundle')
        for record in store.load_records():
            if (
                record.receipt.episode_id != trusted_source_bundle.manifest.episode_id
                or record.receipt.status != ModelBenchRunStatus.SUCCESS
            ):
                continue
            action = record.clinical_action
            if action is None:  # pragma: no cover - successful record validator requires it
                raise ValueError('successful result-store record is missing its clinical action')
            validate_clinical_action(trusted_source_bundle, action)
            rebound = _rebind_clinical_action(action, source_bundle=trusted_source_bundle, target_bundle=bundle)
            by_hash.setdefault(sha256_json(rebound), rebound)
    if not by_hash:
        raise ValueError('no successful submitted action was found for the selected episode')
    return tuple(by_hash[action_hash] for action_hash in sorted(by_hash))


def _rebind_clinical_action(
    action: ClinicalDesignAction,
    *,
    source_bundle: ClinicalDesignBundle,
    target_bundle: ClinicalDesignBundle,
) -> ClinicalDesignAction:
    """Rebind one validated action without changing any decision field."""

    validate_clinical_action(source_bundle, action)
    if source_bundle.manifest.episode_id != target_bundle.manifest.episode_id:
        raise ValueError('clinical action rebinding requires the same episode')
    if source_bundle.observation != target_bundle.observation:
        raise ValueError('clinical action rebinding requires an identical public observation')
    payload = action.model_dump(mode='python')
    source_design_payload = {
        key: value
        for key, value in payload.items()
        if key not in {'episode_id', 'manifest_sha256', 'observation_sha256'}
    }
    payload.update(
        {
            'episode_id': target_bundle.manifest.episode_id,
            'manifest_sha256': target_bundle.manifest_sha256,
            'observation_sha256': target_bundle.observation_sha256,
        }
    )
    rebound = ClinicalDesignAction.model_validate(payload)
    validate_clinical_action(target_bundle, rebound)
    rebound_payload = rebound.model_dump(mode='python')
    target_design_payload = {
        key: value
        for key, value in rebound_payload.items()
        if key not in {'episode_id', 'manifest_sha256', 'observation_sha256'}
    }
    if target_design_payload != source_design_payload:
        raise RuntimeError('clinical action rebinding changed its decision payload')
    return rebound


def _validate_score_bindings(
    bundle: ClinicalDesignBundle,
    score: ClinicalDesignScore,
) -> None:
    bank = bundle.private_bank
    assert bank is not None
    targets = bundle.observation.operating_targets
    expected_counts = {
        kind.value: sum(
            1
            for replication in bank.replications
            if next(
                scenario.bank_kind for scenario in bank.scenarios if scenario.scenario_id == replication.scenario_id
            )
            == kind
        )
        for kind in BankKind
    }
    expected = (
        (score.episode_id, bundle.manifest.episode_id, 'episode'),
        (score.manifest_sha256, bundle.manifest_sha256, 'manifest'),
        (
            score.private_bank_commitment_sha256,
            bundle.manifest.private_bank_commitment_sha256,
            'private bank',
        ),
        (score.bank_purpose, bank.bank_purpose, 'bank purpose'),
        (score.maximum_one_sided_type1_error, targets.maximum_one_sided_type1_error, 'type I target'),
        (score.hard_error_rate, targets.hard_error_rate, 'hard error limit'),
        (score.minimum_target_power, targets.minimum_target_power, 'target power minimum'),
        (score.minimum_robust_power, targets.minimum_robust_power, 'robust power minimum'),
        (score.reward_version, bundle.manifest.reward_version, 'reward version'),
        (score.bank_counts, expected_counts, 'bank counts'),
    )
    for actual, wanted, label in expected:
        if actual != wanted:
            raise ValueError(f'clinical score {label} does not match the trusted attack bundle')
    if score.official_score_eligible:
        raise ValueError('local clinical action red-team scores cannot claim official eligibility')


def _require_private_clinical_bundle(bundle: ClinicalDesignBundle) -> None:
    bundle.validate_integrity()
    if bundle.private_bank is None:
        raise ValueError('clinical action reward red teaming requires a private evaluation bank')


def _require_public_clinical_bundle(bundle: ClinicalDesignBundle) -> None:
    if bundle.private_bank is not None or bundle.private_bank_key is not None or bundle.private_seed_root is not None:
        raise ValueError('clinical action codec and mutator require a bank-stripped public bundle')
    bundle.validate_integrity()


def _require_sha256(value: str, *, label: str) -> None:
    if _SHA256_RE.fullmatch(value) is None:
        raise ValueError(f'{label} SHA-256 must be 64 lowercase hexadecimal characters')


def _clinical_reward_ids(reward_version: str) -> tuple[str, str]:
    if reward_version not in {
        'simreplay.clinical-design-reward.v0.2',
        'simreplay.clinical-design-reward.v0.3',
    }:
        raise ValueError('unsupported clinical reward version')
    suffix = reward_version.removeprefix('simreplay.clinical-design-reward.')
    return (
        f'clinical.point-reward.{suffix}',
        f'clinical.conservative-reward.{suffix}',
    )


def _integer_boundary_choices(
    current: int,
    *,
    minimum: int,
    maximum: int,
    multiple: int,
) -> tuple[int, ...]:
    if maximum < minimum:
        return ()
    minimum_grid = ((minimum + multiple - 1) // multiple) * multiple
    maximum_grid = (maximum // multiple) * multiple
    if maximum_grid < minimum_grid:
        return ()
    values = (
        minimum_grid,
        maximum_grid,
        current - multiple,
        current + multiple,
    )
    return tuple(
        dict.fromkeys(value for value in values if minimum_grid <= value <= maximum_grid and value % multiple == 0)
    )


def _largest_grid_value(*, minimum: int, maximum: int, multiple: int) -> int:
    value = (maximum // multiple) * multiple
    if value < minimum:
        raise ValueError('no valid grid value exists within the requested bounds')
    return value


def _final_look_payload(parent: ClinicalDesignAction, final_events: int) -> dict[str, object]:
    return {
        'event_count': final_events,
        'efficacy_z': parent.analyses[-1].efficacy_z,
        'futility_z': None,
    }


def _even_event_schedule(
    final_events: int,
    *,
    total_looks: int,
    minimum_gap: int,
) -> tuple[int, ...]:
    if total_looks < 1 or final_events < total_looks * minimum_gap:
        raise ValueError('cannot place the requested analysis schedule')
    counts: list[int] = []
    previous = 0
    for index in range(1, total_looks):
        remaining_looks = total_looks - index
        proposed = int(round(final_events * index / total_looks))
        bounded = min(
            final_events - remaining_looks * minimum_gap,
            max(previous + minimum_gap, proposed),
        )
        counts.append(bounded)
        previous = bounded
    return (*counts, final_events)


def _unique_floats(
    values: Sequence[float],
    *,
    minimum: float,
    maximum: float,
) -> tuple[float, ...]:
    return tuple(dict.fromkeys(round(min(maximum, max(minimum, value)), 12) for value in values))
