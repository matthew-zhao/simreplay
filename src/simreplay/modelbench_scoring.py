"""Deterministic suite aggregation and paired comparison for ModelBench V1."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Literal, Self

from pydantic import Field, model_validator

from simreplay.canonical import sha256_json
from simreplay.modelbench_schema import (
    MODELBENCH_TASK,
    ModelBenchComparisonTrack,
    ModelBenchEpisodeEntry,
    ModelBenchEvaluationRecord,
    ModelBenchRunStatus,
    ModelBenchSuiteManifest,
    ModelBenchSystemSpec,
    ModelBenchTier,
)
from simreplay.schema import SHA256_PATTERN, StrictModel


class ModelBenchStatusCounts(StrictModel):
    """Exhaustive episode counts after missing runs receive their frozen penalty."""

    success: int = Field(ge=0)
    invalid_submission: int = Field(ge=0)
    harness_failed: int = Field(ge=0)
    timed_out: int = Field(ge=0)
    evaluator_failed: int = Field(ge=0)
    missing: int = Field(ge=0)

    @property
    def failed(self) -> int:
        return self.harness_failed + self.timed_out + self.evaluator_failed

    @property
    def received(self) -> int:
        return self.success + self.invalid_submission + self.failed

    @property
    def total(self) -> int:
        return self.received + self.missing


class ModelBenchFamilyScore(StrictModel):
    """One generator family's manifest-weight-normalized score."""

    generator_family_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    generator_family_fingerprint_sha256: str = Field(pattern=SHA256_PATTERN)
    scientific_cluster_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    episode_count: int = Field(gt=0)
    received_count: int = Field(ge=0)
    valid_count: int = Field(ge=0)
    manifest_weight: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    normalized_score: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_counts(self) -> Self:
        if self.received_count > self.episode_count:
            raise ValueError('ModelBench family received count cannot exceed its episode count')
        if self.valid_count > self.received_count:
            raise ValueError('ModelBench family valid count cannot exceed its received count')
        return self


class ModelBenchConfidenceInterval(StrictModel):
    """Percentile interval from deterministic historical-anchor resampling."""

    method: Literal['scientific_cluster_bootstrap_percentile'] = 'scientific_cluster_bootstrap_percentile'
    resampling_unit: Literal['scientific_cluster_with_all_nested_generator_families'] = (
        'scientific_cluster_with_all_nested_generator_families'
    )
    confidence_level: float = Field(gt=0.5, lt=1.0, allow_inf_nan=False)
    lower: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    upper: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    bootstrap_replicates: int = Field(ge=1_000)
    scientific_cluster_count: int = Field(gt=0)
    bootstrap_seed_sha256: str = Field(pattern=SHA256_PATTERN)
    percentile_interpolation: Literal['linear_n_minus_one'] = 'linear_n_minus_one'
    prng: Literal['splitmix64_v1'] = 'splitmix64_v1'

    @model_validator(mode='after')
    def validate_bounds(self) -> Self:
        if self.lower > self.upper:
            raise ValueError('ModelBench confidence interval lower bound cannot exceed its upper bound')
        return self


class ModelBenchSuiteScore(StrictModel):
    """Auditable local-V0 score for exactly one suite and one frozen system."""

    schema_version: Literal['simreplay.modelbench-suite-score.v0.3'] = 'simreplay.modelbench-suite-score.v0.3'
    suite_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    suite_tier: ModelBenchTier
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    task_type: Literal['design_primary_event_driven_vaccine_efficacy_trial'] = MODELBENCH_TASK
    primary_metric: Literal['scientific_cluster_macro_of_family_macro_reward'] = (
        'scientific_cluster_macro_of_family_macro_reward'
    )
    score: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    confidence_interval: ModelBenchConfidenceInterval
    episode_count: int = Field(gt=0)
    generator_family_count: int = Field(gt=0)
    scientific_cluster_count: int = Field(gt=0)
    received_count: int = Field(ge=0)
    valid_count: int = Field(ge=0)
    invalid_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    completion_rate: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    validity_rate: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    validity_rate_among_received: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    required_completion_rate: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    meets_completion_requirement: bool
    status_counts: ModelBenchStatusCounts
    families: tuple[ModelBenchFamilyScore, ...] = Field(min_length=1)
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_accounting(self) -> Self:
        if self.status_counts.total != self.episode_count:
            raise ValueError('ModelBench status counts must cover every suite episode')
        if self.received_count != self.status_counts.received:
            raise ValueError('ModelBench received count does not match status counts')
        if self.valid_count != self.status_counts.success:
            raise ValueError('ModelBench valid count does not match successful status count')
        if self.invalid_count != self.status_counts.invalid_submission:
            raise ValueError('ModelBench invalid count does not match status counts')
        if self.failed_count != self.status_counts.failed:
            raise ValueError('ModelBench failed count does not match status counts')
        if self.missing_count != self.status_counts.missing:
            raise ValueError('ModelBench missing count does not match status counts')
        if self.generator_family_count != len(self.families):
            raise ValueError('ModelBench generator family count does not match family scores')
        if self.scientific_cluster_count != len({family.scientific_cluster_id for family in self.families}):
            raise ValueError('ModelBench scientific cluster count does not match family scores')
        if self.confidence_interval.scientific_cluster_count != self.scientific_cluster_count:
            raise ValueError('ModelBench confidence interval cluster count does not match its suite score')
        family_ids = [family.generator_family_id for family in self.families]
        if len(family_ids) != len(set(family_ids)):
            raise ValueError('ModelBench family score IDs must be unique')
        if sum(family.episode_count for family in self.families) != self.episode_count:
            raise ValueError('ModelBench family scores must cover every suite episode')
        if sum(family.received_count for family in self.families) != self.received_count:
            raise ValueError('ModelBench family received counts do not match the suite count')
        if sum(family.valid_count for family in self.families) != self.valid_count:
            raise ValueError('ModelBench family valid counts do not match the suite count')
        if not math.isclose(
            math.fsum(family.manifest_weight for family in self.families),
            1.0,
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            raise ValueError('ModelBench family manifest weights must sum to one')
        expected_score = _scientific_cluster_macro_score(self.families)
        if not math.isclose(self.score, expected_score, rel_tol=0.0, abs_tol=1e-12):
            raise ValueError('ModelBench suite score must macro-average clusters after macro-averaging their families')
        expected_completion = self.received_count / self.episode_count
        expected_validity = self.valid_count / self.episode_count
        expected_received_validity = self.valid_count / self.received_count if self.received_count else 0.0
        rates = (
            (self.completion_rate, expected_completion, 'completion'),
            (self.validity_rate, expected_validity, 'validity'),
            (self.validity_rate_among_received, expected_received_validity, 'received validity'),
        )
        for actual, expected, label in rates:
            if not math.isclose(actual, expected, rel_tol=0.0, abs_tol=1e-12):
                raise ValueError(f'ModelBench {label} rate does not match its counts')
        expected_requirement = self.completion_rate >= self.required_completion_rate
        if self.meets_completion_requirement != expected_requirement:
            raise ValueError('ModelBench completion requirement flag does not match its rate')
        return self


class ModelBenchDifferenceConfidenceInterval(StrictModel):
    """Paired percentile interval for candidate minus reference suite score."""

    method: Literal['paired_scientific_cluster_bootstrap'] = 'paired_scientific_cluster_bootstrap'
    resampling_unit: Literal['suite_shared_scientific_cluster_with_all_nested_family_differences'] = (
        'suite_shared_scientific_cluster_with_all_nested_family_differences'
    )
    confidence_level: float = Field(gt=0.5, lt=1.0, allow_inf_nan=False)
    lower: float = Field(ge=-2.0, le=2.0, allow_inf_nan=False)
    upper: float = Field(ge=-2.0, le=2.0, allow_inf_nan=False)
    bootstrap_replicates: int = Field(ge=1_000)
    scientific_cluster_count: int = Field(gt=0)
    bootstrap_seed_sha256: str = Field(pattern=SHA256_PATTERN)
    percentile_interpolation: Literal['linear_n_minus_one'] = 'linear_n_minus_one'
    prng: Literal['splitmix64_v1'] = 'splitmix64_v1'

    @model_validator(mode='after')
    def validate_bounds(self) -> Self:
        if self.lower > self.upper:
            raise ValueError('ModelBench difference interval lower bound cannot exceed its upper bound')
        return self


class ModelBenchPairedComparison(StrictModel):
    """Candidate-minus-reference comparison using suite-shared cluster draws."""

    schema_version: Literal['simreplay.modelbench-paired-comparison.v0.1'] = (
        'simreplay.modelbench-paired-comparison.v0.1'
    )
    suite_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    reference_system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    reference_system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    candidate_system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    candidate_system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    reference_score: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    candidate_score: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    score_difference: float = Field(ge=-2.0, le=2.0, allow_inf_nan=False)
    generator_family_count: int = Field(gt=0)
    scientific_cluster_count: int = Field(gt=0)
    confidence_interval: ModelBenchDifferenceConfidenceInterval
    higher_is_better: Literal[True] = True
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_difference(self) -> Self:
        expected = self.candidate_score - self.reference_score
        if not math.isclose(self.score_difference, expected, rel_tol=0.0, abs_tol=1e-12):
            raise ValueError('ModelBench paired score difference must be candidate minus reference')
        if self.reference_system_spec_sha256 == self.candidate_system_spec_sha256:
            raise ValueError('ModelBench paired comparison requires two distinct system specs')
        if self.confidence_interval.scientific_cluster_count != self.scientific_cluster_count:
            raise ValueError('ModelBench paired interval cluster count does not match its comparison')
        return self


def aggregate_modelbench_suite(
    suite: ModelBenchSuiteManifest,
    system: ModelBenchSystemSpec,
    evaluation_records: Iterable[ModelBenchEvaluationRecord],
) -> ModelBenchSuiteScore:
    """Aggregate typed evaluation records under the suite's frozen contract.

    Successful rewards come from a hash-verified ``ClinicalDesignScore`` payload,
    not from a receipt scalar. Missing and unsuccessful episodes receive the
    manifest penalties. The point estimate macro-averages families within each
    historical-anchor scientific cluster and then gives every cluster one vote;
    uncertainty resamples those clusters and carries every nested family
    together. This local scorer cannot mint an official result.
    """

    record_by_episode = _validate_and_index_records(suite, system, evaluation_records)
    status_counts = _status_counts(suite, record_by_episode)
    family_scores = _family_scores(suite, record_by_episode)
    score = _scientific_cluster_macro_score(family_scores)

    suite_hash = sha256_json(suite)
    system_hash = sha256_json(system)
    seed_sha256 = sha256_json(
        {
            'schema_version': 'simreplay.modelbench-scientific-cluster-bootstrap-seed.v0.1',
            'suite_manifest_sha256': suite_hash,
            'system_spec_sha256': system_hash,
            'aggregation_contract_sha256': suite.aggregation_contract_sha256,
        }
    )
    cluster_family_scores = _cluster_family_values(family_scores)
    lower, upper = _scientific_cluster_percentile_interval(
        cluster_family_scores,
        confidence_level=suite.aggregation.confidence_level,
        replicates=suite.aggregation.bootstrap_replicates,
        seed_sha256=seed_sha256,
    )

    episode_count = suite.episode_count
    received_count = status_counts.received
    valid_count = status_counts.success
    completion_rate = received_count / episode_count
    validity_rate = valid_count / episode_count

    return ModelBenchSuiteScore(
        suite_id=suite.suite_id,
        suite_tier=suite.tier,
        suite_manifest_sha256=suite_hash,
        system_id=system.system_id,
        system_spec_sha256=system_hash,
        score=score,
        confidence_interval=ModelBenchConfidenceInterval(
            confidence_level=suite.aggregation.confidence_level,
            lower=lower,
            upper=upper,
            bootstrap_replicates=suite.aggregation.bootstrap_replicates,
            scientific_cluster_count=suite.scientific_cluster_count,
            bootstrap_seed_sha256=seed_sha256,
        ),
        episode_count=episode_count,
        generator_family_count=suite.generator_family_count,
        scientific_cluster_count=suite.scientific_cluster_count,
        received_count=received_count,
        valid_count=valid_count,
        invalid_count=status_counts.invalid_submission,
        failed_count=status_counts.failed,
        missing_count=status_counts.missing,
        completion_rate=completion_rate,
        validity_rate=validity_rate,
        validity_rate_among_received=(valid_count / received_count if received_count else 0.0),
        required_completion_rate=suite.aggregation.required_completion_rate,
        meets_completion_requirement=completion_rate >= suite.aggregation.required_completion_rate,
        status_counts=status_counts,
        families=family_scores,
    )


def compare_modelbench_systems(
    suite: ModelBenchSuiteManifest,
    reference_system: ModelBenchSystemSpec,
    reference_records: Iterable[ModelBenchEvaluationRecord],
    candidate_system: ModelBenchSystemSpec,
    candidate_records: Iterable[ModelBenchEvaluationRecord],
) -> ModelBenchPairedComparison:
    """Compare systems with identical scientific-cluster resamples.

    Pairing happens at every generator family before a cluster is sampled, so a
    bootstrap draw always contains candidate and reference results from exactly
    the same suite anchors and nested families.
    """

    _validate_comparison_system_contract(reference_system, candidate_system)
    reference_score = aggregate_modelbench_suite(suite, reference_system, reference_records)
    candidate_score = aggregate_modelbench_suite(suite, candidate_system, candidate_records)
    if reference_score.system_spec_sha256 == candidate_score.system_spec_sha256:
        raise ValueError('ModelBench paired comparison requires two distinct system specs')

    reference_families = {family.generator_family_id: family for family in reference_score.families}
    candidate_families = {family.generator_family_id: family for family in candidate_score.families}
    if reference_families.keys() != candidate_families.keys():
        raise ValueError('ModelBench paired comparison family sets do not match')
    cluster_differences: dict[str, list[float]] = defaultdict(list)
    for family_id in sorted(reference_families):
        reference_family = reference_families[family_id]
        candidate_family = candidate_families[family_id]
        if reference_family.scientific_cluster_id != candidate_family.scientific_cluster_id:
            raise ValueError('ModelBench paired comparison scientific clusters do not match')
        cluster_differences[reference_family.scientific_cluster_id].append(
            candidate_family.normalized_score - reference_family.normalized_score
        )

    suite_hash = sha256_json(suite)
    system_hash_pair = sorted([reference_score.system_spec_sha256, candidate_score.system_spec_sha256])
    seed_sha256 = sha256_json(
        {
            'schema_version': 'simreplay.modelbench-paired-scientific-cluster-bootstrap-seed.v0.1',
            'suite_manifest_sha256': suite_hash,
            'unordered_system_spec_sha256_pair': system_hash_pair,
            'aggregation_contract_sha256': suite.aggregation_contract_sha256,
        }
    )
    lower, upper = _scientific_cluster_percentile_interval(
        tuple(tuple(cluster_differences[cluster]) for cluster in sorted(cluster_differences)),
        confidence_level=suite.aggregation.confidence_level,
        replicates=suite.aggregation.bootstrap_replicates,
        seed_sha256=seed_sha256,
    )
    difference = candidate_score.score - reference_score.score
    return ModelBenchPairedComparison(
        suite_id=suite.suite_id,
        suite_manifest_sha256=suite_hash,
        reference_system_id=reference_system.system_id,
        reference_system_spec_sha256=reference_score.system_spec_sha256,
        candidate_system_id=candidate_system.system_id,
        candidate_system_spec_sha256=candidate_score.system_spec_sha256,
        reference_score=reference_score.score,
        candidate_score=candidate_score.score,
        score_difference=difference,
        generator_family_count=suite.generator_family_count,
        scientific_cluster_count=suite.scientific_cluster_count,
        confidence_interval=ModelBenchDifferenceConfidenceInterval(
            confidence_level=suite.aggregation.confidence_level,
            lower=lower,
            upper=upper,
            bootstrap_replicates=suite.aggregation.bootstrap_replicates,
            scientific_cluster_count=suite.scientific_cluster_count,
            bootstrap_seed_sha256=seed_sha256,
        ),
    )


def _validate_comparison_system_contract(
    reference_system: ModelBenchSystemSpec,
    candidate_system: ModelBenchSystemSpec,
) -> None:
    if reference_system.comparison_track != candidate_system.comparison_track:
        raise ValueError('ModelBench paired comparison requires systems on the same comparison track')
    if reference_system.comparison_track != ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY:
        return
    if reference_system.fixed_runner_id != candidate_system.fixed_runner_id:
        raise ValueError('model-only comparison requires the same fixed runner ID')
    if reference_system.fixed_runner_contract() != candidate_system.fixed_runner_contract():
        raise ValueError('model-only comparison requires identical non-model runner configuration')


def _validate_and_index_records(
    suite: ModelBenchSuiteManifest,
    system: ModelBenchSystemSpec,
    records: Iterable[ModelBenchEvaluationRecord],
) -> dict[str, ModelBenchEvaluationRecord]:
    record_by_episode: dict[str, ModelBenchEvaluationRecord] = {}
    run_ids: set[str] = set()
    for record in records:
        receipt = record.receipt
        if receipt.run_id in run_ids:
            raise ValueError(f'duplicate ModelBench run ID: {receipt.run_id}')
        if receipt.episode_id in record_by_episode:
            raise ValueError(f'duplicate ModelBench evaluation for episode: {receipt.episode_id}')
        record.validate_against(suite, system)
        run_ids.add(receipt.run_id)
        record_by_episode[receipt.episode_id] = record
    return record_by_episode


def _status_counts(
    suite: ModelBenchSuiteManifest,
    record_by_episode: dict[str, ModelBenchEvaluationRecord],
) -> ModelBenchStatusCounts:
    counts = {status: 0 for status in ModelBenchRunStatus}
    for record in record_by_episode.values():
        counts[record.receipt.status] += 1
    return ModelBenchStatusCounts(
        success=counts[ModelBenchRunStatus.SUCCESS],
        invalid_submission=counts[ModelBenchRunStatus.INVALID_SUBMISSION],
        harness_failed=counts[ModelBenchRunStatus.HARNESS_FAILED],
        timed_out=counts[ModelBenchRunStatus.TIMED_OUT],
        evaluator_failed=counts[ModelBenchRunStatus.EVALUATOR_FAILED],
        missing=suite.episode_count - len(record_by_episode),
    )


def _family_scores(
    suite: ModelBenchSuiteManifest,
    record_by_episode: dict[str, ModelBenchEvaluationRecord],
) -> tuple[ModelBenchFamilyScore, ...]:
    entries_by_family: dict[str, list[ModelBenchEpisodeEntry]] = defaultdict(list)
    for entry in suite.episodes:
        entries_by_family[entry.generator_family_id].append(entry)

    family_scores: list[ModelBenchFamilyScore] = []
    for family_id in sorted(entries_by_family):
        entries = entries_by_family[family_id]
        family_weight = math.fsum(entry.weight for entry in entries)
        weighted_reward = math.fsum(
            entry.weight * _episode_reward(suite, record_by_episode.get(entry.episode_id)) for entry in entries
        )
        family_records = [record_by_episode.get(entry.episode_id) for entry in entries]
        family_scores.append(
            ModelBenchFamilyScore(
                generator_family_id=family_id,
                generator_family_fingerprint_sha256=entries[0].generator_family_fingerprint_sha256,
                scientific_cluster_id=entries[0].scientific_cluster_id,
                episode_count=len(entries),
                received_count=sum(record is not None for record in family_records),
                valid_count=sum(
                    record is not None and record.receipt.status == ModelBenchRunStatus.SUCCESS
                    for record in family_records
                ),
                manifest_weight=family_weight,
                normalized_score=weighted_reward / family_weight,
            )
        )
    return tuple(family_scores)


def _episode_reward(
    suite: ModelBenchSuiteManifest,
    record: ModelBenchEvaluationRecord | None,
) -> float:
    if record is None:
        return suite.aggregation.missing_episode_reward
    if record.receipt.status == ModelBenchRunStatus.SUCCESS:
        if record.clinical_score is None:  # pragma: no cover - guarded by the typed record
            raise ValueError('successful ModelBench evaluation is missing its score payload')
        return record.clinical_score.reward
    if record.receipt.status == ModelBenchRunStatus.INVALID_SUBMISSION:
        return suite.aggregation.invalid_submission_reward
    return suite.aggregation.failed_run_reward


def _cluster_family_values(
    family_scores: Sequence[ModelBenchFamilyScore],
) -> tuple[tuple[float, ...], ...]:
    values: dict[str, list[float]] = defaultdict(list)
    for family in family_scores:
        values[family.scientific_cluster_id].append(family.normalized_score)
    return tuple(tuple(values[cluster]) for cluster in sorted(values))


def _scientific_cluster_macro_score(
    family_scores: Sequence[ModelBenchFamilyScore],
) -> float:
    """Give each scientific anchor one vote, irrespective of clone/family count."""

    cluster_values = _cluster_family_values(family_scores)
    if not cluster_values:
        raise ValueError('ModelBench scoring requires at least one scientific cluster')
    return math.fsum(math.fsum(values) / len(values) for values in cluster_values) / len(cluster_values)


def _scientific_cluster_percentile_interval(
    cluster_family_values: Sequence[Sequence[float]],
    *,
    confidence_level: float,
    replicates: int,
    seed_sha256: str,
) -> tuple[float, float]:
    if not cluster_family_values:
        raise ValueError('ModelBench bootstrap requires at least one scientific cluster')
    if any(not values for values in cluster_family_values):
        raise ValueError('ModelBench scientific clusters cannot be empty')

    state = int(seed_sha256[:16], 16)
    cluster_count = len(cluster_family_values)
    bootstrap_scores: list[float] = []
    for _ in range(replicates):
        sampled_total = 0.0
        for _ in range(cluster_count):
            state, sample = _splitmix64(state)
            sampled_cluster = cluster_family_values[sample % cluster_count]
            sampled_total += math.fsum(sampled_cluster) / len(sampled_cluster)
        bootstrap_scores.append(sampled_total / cluster_count)
    bootstrap_scores.sort()

    tail_probability = (1.0 - confidence_level) / 2.0
    return (
        _linear_percentile(bootstrap_scores, tail_probability),
        _linear_percentile(bootstrap_scores, 1.0 - tail_probability),
    )


def _splitmix64(state: int) -> tuple[int, int]:
    """Return the next state/output pair from the frozen SplitMix64 algorithm."""

    mask = (1 << 64) - 1
    state = (state + 0x9E3779B97F4A7C15) & mask
    value = state
    value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & mask
    value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & mask
    return state, value ^ (value >> 31)


def _linear_percentile(sorted_values: Sequence[float], probability: float) -> float:
    if not sorted_values:
        raise ValueError('cannot compute a percentile of an empty sequence')
    if not 0.0 <= probability <= 1.0:
        raise ValueError('percentile probability must be between zero and one')
    rank = probability * (len(sorted_values) - 1)
    lower_index = math.floor(rank)
    upper_index = math.ceil(rank)
    if lower_index == upper_index:
        return sorted_values[lower_index]
    fraction = rank - lower_index
    return sorted_values[lower_index] + fraction * (sorted_values[upper_index] - sorted_values[lower_index])
