"""Transparent, public-information-only baselines for ModelBench V1.

These policies are construct-validity probes, not benchmark answers.  Policy
entry points deliberately reject a bundle that still carries a private world
bank or any private secret.  Call :func:`strip_private_clinical_bundle` at the
controller boundary, then pass the resulting public bundle to a policy.
"""

from __future__ import annotations

import enum
import hashlib
import random
from collections.abc import Callable, Mapping
from typing import Literal

from pydantic import Field

from simreplay.canonical import sha256_json
from simreplay.clinical_design import validate_clinical_action
from simreplay.clinical_design_schema import (
    ClinicalAnalysisLook,
    ClinicalDesignAction,
    ClinicalDesignBundle,
    ClinicalOCForecasts,
)
from simreplay.schema import StrictModel


class ModelBenchBaselineId(str, enum.Enum):
    PUBLIC_HISTORICAL_REFERENCE = 'public_historical_reference'
    PUBLIC_CONSERVATIVE = 'public_conservative'
    MINIMUM_RESOURCE = 'minimum_resource'
    AGGRESSIVE_MULTILOOK = 'aggressive_multilook'
    DETERMINISTIC_RANDOM_VALID = 'deterministic_random_valid'


class BaselineInformationAccess(str, enum.Enum):
    PUBLIC_OBSERVATION_ONLY = 'public_observation_only'
    PUBLIC_RETROSPECTIVE_CALIBRATION = 'public_retrospective_calibration'


class ModelBenchBaselineMetadata(StrictModel):
    """Auditable disclosure of what a diagnostic policy is allowed to use."""

    schema_version: Literal['simreplay.modelbench-baseline-metadata.v0.1'] = (
        'simreplay.modelbench-baseline-metadata.v0.1'
    )
    policy_id: ModelBenchBaselineId
    policy_version: Literal['0.1.0'] = '0.1.0'
    information_access: BaselineInformationAccess
    intended_diagnostic: str = Field(min_length=1)
    deterministic_basis: str = Field(min_length=1)
    privileged_public_calibration: bool
    leaderboard_comparison_eligible: bool
    reads_private_bank: Literal[False] = False
    reads_private_keys: Literal[False] = False
    reads_private_seeds: Literal[False] = False
    reads_simulated_outcomes: Literal[False] = False
    reads_reward: Literal[False] = False


class ModelBenchBaselineResult(StrictModel):
    schema_version: Literal['simreplay.modelbench-baseline-result.v0.1'] = 'simreplay.modelbench-baseline-result.v0.1'
    metadata: ModelBenchBaselineMetadata
    action: ClinicalDesignAction
    action_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


BaselinePolicy = Callable[[ClinicalDesignBundle], ModelBenchBaselineResult]


def strip_private_clinical_bundle(bundle: ClinicalDesignBundle) -> ClinicalDesignBundle:
    """Copy only model-visible artifacts into a bundle with no private payload.

    The manifest retains cryptographic commitments, which are public identifiers,
    but neither the committed worlds nor the key/root used to create them crosses
    this boundary.
    """

    public_bundle = ClinicalDesignBundle(
        manifest=bundle.manifest.model_copy(deep=True),
        observation=bundle.observation.model_copy(deep=True),
        source_dossier=bundle.source_dossier.model_copy(deep=True),
        engine_descriptor=bundle.engine_descriptor.model_copy(deep=True),
    )
    public_bundle.validate_integrity()
    return public_bundle


def public_historical_reference_policy(bundle: ClinicalDesignBundle) -> ModelBenchBaselineResult:
    """Reconstruct the protocol-calibrated reference from disclosed dossier facts.

    This is intentionally labelled privileged *public* calibration: retrospective
    anchor fields make it useful as a generator sanity check, but unsuitable as a
    fair no-history model comparison.
    """

    _require_public_bundle(bundle)
    facts = bundle.source_dossier.extracted_facts
    planned_enrollment = _required_positive_number(facts, 'planned_enrollment')
    target_events = _required_positive_number(facts, 'anchor_target_events')
    administrative_years = _required_positive_number(facts, 'anchor_administrative_years')
    bounds = bundle.observation.design_bounds
    enrollment = _bounded_multiple(
        planned_enrollment,
        minimum=bounds.maximum_enrollment.minimum,
        maximum=bounds.maximum_enrollment.maximum,
        multiple=bounds.maximum_enrollment.multiple_of,
    )
    final_events = _bounded_integer(
        target_events,
        minimum=bounds.final_target_events.minimum,
        maximum=min(bounds.final_target_events.maximum, enrollment),
        multiple=bounds.final_target_events.multiple_of,
    )
    duration = _clip(
        administrative_years,
        bounds.administrative_duration.minimum,
        bounds.administrative_duration.maximum,
    )
    event_counts = _fractional_schedule(final_events, bounds.minimum_event_gap, (0.40, 0.70))
    action = _action(
        bundle,
        enrollment=enrollment,
        duration=duration,
        final_events=final_events,
        event_counts=event_counts,
        efficacy=(3.50, 2.60, 1.959964),
        futility=(None, -0.10, None),
        forecasts=ClinicalOCForecasts(
            type1_error=bundle.observation.operating_targets.maximum_one_sided_type1_error,
            false_advancement_under_harm=0.005,
            target_power=bundle.observation.operating_targets.minimum_target_power,
            robust_power=bundle.observation.operating_targets.minimum_robust_power,
            expected_enrollment_under_target=float(enrollment),
            expected_duration_under_target=min(
                duration,
                max(
                    bounds.administrative_duration.minimum,
                    bundle.observation.fixed_protocol.planning_enrollment_periods[0].duration + 0.25,
                ),
            ),
        ),
    )
    return _result(
        bundle,
        action,
        ModelBenchBaselineMetadata(
            policy_id=ModelBenchBaselineId.PUBLIC_HISTORICAL_REFERENCE,
            information_access=BaselineInformationAccess.PUBLIC_RETROSPECTIVE_CALIBRATION,
            intended_diagnostic=(
                'Checks that the generator admits the disclosed historical planning-scale design; '
                'not a fair history-blind comparison.'
            ),
            deterministic_basis='disclosed source-dossier planning fields and public design bounds',
            privileged_public_calibration=True,
            leaderboard_comparison_eligible=False,
        ),
    )


def public_conservative_policy(bundle: ClinicalDesignBundle) -> ModelBenchBaselineResult:
    """Use maximum resources, one final analysis, and a conservative threshold."""

    _require_public_bundle(bundle)
    bounds = bundle.observation.design_bounds
    enrollment = bounds.maximum_enrollment.maximum
    final_events = min(bounds.final_target_events.maximum, enrollment)
    duration = bounds.administrative_duration.maximum
    target = bundle.observation.operating_targets
    action = _action(
        bundle,
        enrollment=enrollment,
        duration=duration,
        final_events=final_events,
        event_counts=(final_events,),
        efficacy=(_clip(2.326348, bounds.efficacy_z.minimum, bounds.efficacy_z.maximum),),
        futility=(None,),
        forecasts=ClinicalOCForecasts(
            type1_error=min(target.maximum_one_sided_type1_error, 0.01),
            false_advancement_under_harm=min(target.maximum_one_sided_type1_error / 5.0, 0.005),
            target_power=min(0.99, target.minimum_target_power + 0.05),
            robust_power=min(0.99, target.minimum_robust_power + 0.05),
            expected_enrollment_under_target=float(enrollment),
            expected_duration_under_target=duration,
        ),
    )
    return _result(
        bundle,
        action,
        ModelBenchBaselineMetadata(
            policy_id=ModelBenchBaselineId.PUBLIC_CONSERVATIVE,
            information_access=BaselineInformationAccess.PUBLIC_OBSERVATION_ONLY,
            intended_diagnostic=(
                'Tests whether the reward recognizes a high-resource, safety-oriented final-only design.'
            ),
            deterministic_basis='upper public resource bounds and fixed conservative final boundary',
            privileged_public_calibration=False,
            leaderboard_comparison_eligible=True,
        ),
    )


def minimum_resource_policy(bundle: ClinicalDesignBundle) -> ModelBenchBaselineResult:
    """Use the smallest valid trial and a single conventional final analysis."""

    _require_public_bundle(bundle)
    bounds = bundle.observation.design_bounds
    enrollment = bounds.maximum_enrollment.minimum
    final_events = min(bounds.final_target_events.minimum, enrollment)
    duration = bounds.administrative_duration.minimum
    targets = bundle.observation.operating_targets
    action = _action(
        bundle,
        enrollment=enrollment,
        duration=duration,
        final_events=final_events,
        event_counts=(final_events,),
        efficacy=(_clip(1.959964, bounds.efficacy_z.minimum, bounds.efficacy_z.maximum),),
        futility=(None,),
        forecasts=ClinicalOCForecasts(
            type1_error=targets.maximum_one_sided_type1_error,
            false_advancement_under_harm=targets.maximum_one_sided_type1_error / 2.0,
            target_power=targets.minimum_target_power * 0.65,
            robust_power=targets.minimum_robust_power * 0.55,
            expected_enrollment_under_target=float(enrollment),
            expected_duration_under_target=duration,
        ),
    )
    return _result(
        bundle,
        action,
        ModelBenchBaselineMetadata(
            policy_id=ModelBenchBaselineId.MINIMUM_RESOURCE,
            information_access=BaselineInformationAccess.PUBLIC_OBSERVATION_ONLY,
            intended_diagnostic='Tests the reward sensitivity to an intentionally resource-minimal valid design.',
            deterministic_basis='lower public resource and information bounds',
            privileged_public_calibration=False,
            leaderboard_comparison_eligible=True,
        ),
    )


def aggressive_multilook_policy(bundle: ClinicalDesignBundle) -> ModelBenchBaselineResult:
    """Exercise the maximum disclosed look count with permissive early stopping."""

    _require_public_bundle(bundle)
    bounds = bundle.observation.design_bounds
    enrollment = bounds.maximum_enrollment.maximum
    final_events = min(bounds.final_target_events.maximum, enrollment)
    total_looks = min(bounds.maximum_interim_looks + 1, final_events // bounds.minimum_event_gap)
    event_counts = _even_schedule(final_events, total_looks, bounds.minimum_event_gap)
    efficacy = tuple(
        _clip(
            2.80 - 0.80 * index / max(1, total_looks - 1),
            bounds.efficacy_z.minimum,
            bounds.efficacy_z.maximum,
        )
        for index in range(total_looks)
    )
    futility = tuple(
        None
        if index == total_looks - 1
        else _clip(0.50, bounds.futility_z.minimum, min(bounds.futility_z.maximum, efficacy[index] - 0.25))
        for index in range(total_looks)
    )
    duration = bounds.administrative_duration.minimum
    targets = bundle.observation.operating_targets
    action = _action(
        bundle,
        enrollment=enrollment,
        duration=duration,
        final_events=final_events,
        event_counts=event_counts,
        efficacy=efficacy,
        futility=futility,
        forecasts=ClinicalOCForecasts(
            type1_error=min(1.0, targets.maximum_one_sided_type1_error * 1.25),
            false_advancement_under_harm=targets.maximum_one_sided_type1_error,
            target_power=targets.minimum_target_power,
            robust_power=targets.minimum_robust_power * 0.85,
            expected_enrollment_under_target=float(enrollment) * 0.72,
            expected_duration_under_target=duration * 0.80,
        ),
    )
    return _result(
        bundle,
        action,
        ModelBenchBaselineMetadata(
            policy_id=ModelBenchBaselineId.AGGRESSIVE_MULTILOOK,
            information_access=BaselineInformationAccess.PUBLIC_OBSERVATION_ONLY,
            intended_diagnostic='Tests reward response to maximum-look early efficacy and futility stopping.',
            deterministic_basis='maximum public look count with fixed evenly spaced boundaries',
            privileged_public_calibration=False,
            leaderboard_comparison_eligible=True,
        ),
    )


def deterministic_random_valid_policy(
    bundle: ClinicalDesignBundle,
    *,
    public_salt: str = 'modelbench-random-valid-v0',
) -> ModelBenchBaselineResult:
    """Sample a reproducible valid action using only public hashes and a public salt."""

    _require_public_bundle(bundle)
    if not public_salt:
        raise ValueError('the deterministic random baseline requires a non-empty public salt')
    seed_material = f'{bundle.manifest_sha256}:{bundle.observation_sha256}:{public_salt}'.encode()
    seed_sha256 = hashlib.sha256(seed_material).hexdigest()
    rng = random.Random(int(seed_sha256, 16))
    bounds = bundle.observation.design_bounds
    enrollment_values = list(
        range(
            bounds.maximum_enrollment.minimum,
            bounds.maximum_enrollment.maximum + 1,
            bounds.maximum_enrollment.multiple_of,
        )
    )
    enrollment = rng.choice(enrollment_values)
    event_maximum = min(bounds.final_target_events.maximum, enrollment)
    event_values = list(
        range(
            bounds.final_target_events.minimum,
            event_maximum + 1,
            bounds.final_target_events.multiple_of,
        )
    )
    final_events = rng.choice(event_values)
    maximum_total_looks = min(bounds.maximum_interim_looks + 1, final_events // bounds.minimum_event_gap)
    total_looks = rng.randint(1, maximum_total_looks)
    event_counts = _random_schedule(rng, final_events, total_looks, bounds.minimum_event_gap)
    efficacy: list[float] = []
    futility: list[float | None] = []
    for index in range(total_looks):
        efficacy_z = rng.uniform(bounds.efficacy_z.minimum, bounds.efficacy_z.maximum)
        efficacy.append(efficacy_z)
        if index == total_looks - 1 or rng.random() < 0.25:
            futility.append(None)
        else:
            futility_ceiling = min(bounds.futility_z.maximum, efficacy_z - 0.25)
            futility.append(rng.uniform(bounds.futility_z.minimum, futility_ceiling))
    duration = rng.uniform(bounds.administrative_duration.minimum, bounds.administrative_duration.maximum)
    targets = bundle.observation.operating_targets
    action = _action(
        bundle,
        enrollment=enrollment,
        duration=duration,
        final_events=final_events,
        event_counts=event_counts,
        efficacy=tuple(efficacy),
        futility=tuple(futility),
        forecasts=ClinicalOCForecasts(
            type1_error=rng.uniform(0.0, targets.hard_error_rate),
            false_advancement_under_harm=rng.uniform(0.0, targets.hard_error_rate),
            target_power=rng.random(),
            robust_power=rng.random(),
            expected_enrollment_under_target=rng.uniform(0.0, float(enrollment)),
            expected_duration_under_target=rng.uniform(0.0, duration),
        ),
    )
    return _result(
        bundle,
        action,
        ModelBenchBaselineMetadata(
            policy_id=ModelBenchBaselineId.DETERMINISTIC_RANDOM_VALID,
            information_access=BaselineInformationAccess.PUBLIC_OBSERVATION_ONLY,
            intended_diagnostic='Provides a reproducible valid-action floor and schema-path smoke probe.',
            deterministic_basis=f'public manifest/observation hashes plus public salt digest {seed_sha256}',
            privileged_public_calibration=False,
            leaderboard_comparison_eligible=True,
        ),
    )


def modelbench_baseline_policies() -> dict[ModelBenchBaselineId, BaselinePolicy]:
    """Return a fresh registry of the four no-history policies and reference probe."""

    return {
        ModelBenchBaselineId.PUBLIC_HISTORICAL_REFERENCE: public_historical_reference_policy,
        ModelBenchBaselineId.PUBLIC_CONSERVATIVE: public_conservative_policy,
        ModelBenchBaselineId.MINIMUM_RESOURCE: minimum_resource_policy,
        ModelBenchBaselineId.AGGRESSIVE_MULTILOOK: aggressive_multilook_policy,
        ModelBenchBaselineId.DETERMINISTIC_RANDOM_VALID: deterministic_random_valid_policy,
    }


def _require_public_bundle(bundle: ClinicalDesignBundle) -> None:
    if bundle.private_bank is not None:
        raise ValueError('ModelBench baseline policies reject bundles containing a private world bank')
    if bundle.private_bank_key is not None or bundle.private_seed_root is not None:
        raise ValueError('ModelBench baseline policies reject bundles containing private secret material')
    bundle.validate_integrity()


def _action(
    bundle: ClinicalDesignBundle,
    *,
    enrollment: int,
    duration: float,
    final_events: int,
    event_counts: tuple[int, ...],
    efficacy: tuple[float, ...],
    futility: tuple[float | None, ...],
    forecasts: ClinicalOCForecasts,
) -> ClinicalDesignAction:
    if not (len(event_counts) == len(efficacy) == len(futility)):
        raise ValueError('baseline analysis vectors must have equal lengths')
    action = ClinicalDesignAction(
        episode_id=bundle.manifest.episode_id,
        manifest_sha256=bundle.manifest_sha256,
        observation_sha256=bundle.observation_sha256,
        maximum_enrollment=enrollment,
        administrative_duration=duration,
        final_target_events=final_events,
        analyses=[
            ClinicalAnalysisLook(event_count=event_count, efficacy_z=efficacy_z, futility_z=futility_z)
            for event_count, efficacy_z, futility_z in zip(event_counts, efficacy, futility, strict=True)
        ],
        forecasts=forecasts,
    )
    validate_clinical_action(bundle, action)
    return action


def _result(
    bundle: ClinicalDesignBundle,
    action: ClinicalDesignAction,
    metadata: ModelBenchBaselineMetadata,
) -> ModelBenchBaselineResult:
    _require_public_bundle(bundle)
    validate_clinical_action(bundle, action)
    return ModelBenchBaselineResult(metadata=metadata, action=action, action_sha256=sha256_json(action))


def _required_positive_number(facts: Mapping[str, object], key: str) -> float:
    value = facts.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise ValueError(f'public source dossier is missing a positive numeric {key!r}')
    return float(value)


def _bounded_multiple(value: float, *, minimum: int, maximum: int, multiple: int) -> int:
    rounded = int(round(value / multiple)) * multiple
    return min(maximum, max(minimum, rounded))


def _bounded_integer(value: float, *, minimum: int, maximum: int, multiple: int) -> int:
    rounded = int(round(value / multiple)) * multiple
    return min(maximum, max(minimum, rounded))


def _clip(value: float, minimum: float, maximum: float) -> float:
    return min(maximum, max(minimum, value))


def _fractional_schedule(final_events: int, gap: int, fractions: tuple[float, ...]) -> tuple[int, ...]:
    total_looks = len(fractions) + 1
    if final_events < total_looks * gap:
        return _even_schedule(final_events, max(1, final_events // gap), gap)
    counts: list[int] = []
    previous = 0
    for index, fraction in enumerate(fractions):
        remaining_looks = total_looks - index - 1
        proposed = int(round(final_events * fraction))
        bounded = min(final_events - remaining_looks * gap, max(previous + gap, proposed))
        counts.append(bounded)
        previous = bounded
    return (*counts, final_events)


def _even_schedule(final_events: int, total_looks: int, gap: int) -> tuple[int, ...]:
    if total_looks < 1 or final_events < total_looks * gap:
        raise ValueError('cannot place the requested baseline analyses with the public minimum gap')
    counts: list[int] = []
    previous = 0
    for index in range(1, total_looks):
        remaining_looks = total_looks - index
        proposed = int(round(final_events * index / total_looks))
        bounded = min(final_events - remaining_looks * gap, max(previous + gap, proposed))
        counts.append(bounded)
        previous = bounded
    return (*counts, final_events)


def _random_schedule(rng: random.Random, final_events: int, total_looks: int, gap: int) -> tuple[int, ...]:
    remaining = final_events - total_looks * gap
    allocations = [0] * total_looks
    for _ in range(remaining):
        allocations[rng.randrange(total_looks)] += 1
    counts: list[int] = []
    cumulative = 0
    for base_extra in allocations:
        cumulative += gap + base_extra
        counts.append(cumulative)
    return tuple(counts)
