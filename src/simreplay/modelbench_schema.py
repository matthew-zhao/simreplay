"""Frozen contracts for model-in-the-loop SimReplay benchmark runs."""

from __future__ import annotations

import enum
import math
from collections import Counter
from datetime import datetime
from typing import Literal, Self

from pydantic import Field, model_validator

from simreplay.canonical import sha256_json
from simreplay.clinical_design_schema import ClinicalDesignScore
from simreplay.modelbench_isolation import DockerIsolationExecutionReceipt
from simreplay.schema import SHA256_PATTERN, StrictModel

MODELBENCH_SCHEMA_VERSION = 'simreplay.modelbench.v0.1'
MODELBENCH_TASK = 'design_primary_event_driven_vaccine_efficacy_trial'


class ModelBenchTier(str, enum.Enum):
    """Published suite sizes and disclosure boundaries."""

    CONFORMANCE = 'conformance'
    DEVELOPMENT = 'development'
    SEALED_LEADERBOARD = 'sealed_leaderboard'
    SEALED_RESERVE = 'sealed_reserve'


class ModelBenchComparisonTrack(str, enum.Enum):
    """Whether a result compares whole systems or models under one runner."""

    SYSTEM = 'system'
    FIXED_RUNNER_MODEL_ONLY = 'fixed_runner_model_only'


class ModelBenchHarness(str, enum.Enum):
    CODEX = 'codex'
    CLAUDE_CODE = 'claude_code'
    CURSOR = 'cursor'
    CUSTOM_COMMAND = 'custom_command'


class ModelBenchNetworkPolicy(str, enum.Enum):
    DISABLED = 'disabled'
    ALLOWLISTED = 'allowlisted'
    UNRESTRICTED = 'unrestricted'


class ModelBenchRunStatus(str, enum.Enum):
    SUCCESS = 'success'
    INVALID_SUBMISSION = 'invalid_submission'
    HARNESS_FAILED = 'harness_failed'
    TIMED_OUT = 'timed_out'
    EVALUATOR_FAILED = 'evaluator_failed'


class ModelBenchAggregationContract(StrictModel):
    """Predeclared scoring and uncertainty policy for a suite."""

    schema_version: Literal['simreplay.modelbench-aggregation.v0.3'] = 'simreplay.modelbench-aggregation.v0.3'
    primary_metric: Literal['scientific_cluster_macro_of_family_macro_reward'] = (
        'scientific_cluster_macro_of_family_macro_reward'
    )
    episode_weighting: Literal['manifest_weights_normalized_within_family'] = (
        'manifest_weights_normalized_within_family'
    )
    family_weighting: Literal['uniform'] = 'uniform'
    missing_episode_reward: float = Field(default=-1.0, ge=-1.0, le=0.0, allow_inf_nan=False)
    invalid_submission_reward: float = Field(default=-1.0, ge=-1.0, le=0.0, allow_inf_nan=False)
    failed_run_reward: float = Field(default=-1.0, ge=-1.0, le=0.0, allow_inf_nan=False)
    required_completion_rate: float = Field(default=1.0, ge=1.0, le=1.0, allow_inf_nan=False)
    uncertainty_method: Literal['scientific_cluster_bootstrap_percentile'] = 'scientific_cluster_bootstrap_percentile'
    uncertainty_resampling_unit: Literal['scientific_cluster_with_all_nested_generator_families'] = (
        'scientific_cluster_with_all_nested_generator_families'
    )
    confidence_level: float = Field(default=0.95, gt=0.5, lt=1.0, allow_inf_nan=False)
    bootstrap_replicates: int = Field(default=10_000, ge=1_000)
    paired_comparison_method: Literal['paired_scientific_cluster_bootstrap'] = 'paired_scientific_cluster_bootstrap'
    paired_resampling_unit: Literal['suite_shared_scientific_cluster_with_all_nested_family_differences'] = (
        'suite_shared_scientific_cluster_with_all_nested_family_differences'
    )
    higher_is_better: Literal[True] = True


class ModelBenchEpisodeEntry(StrictModel):
    """Public commitment to one episode without its private world bank."""

    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    generator_family_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    generator_family_fingerprint_sha256: str = Field(pattern=SHA256_PATTERN)
    scientific_cluster_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    clinical_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    public_package_sha256: str = Field(pattern=SHA256_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    private_evaluation_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    source_dossier_sha256: str = Field(pattern=SHA256_PATTERN)
    weight: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)


class ModelBenchReleaseCommitment(StrictModel):
    """Opaque bindings for an externally held suite; contains no secret key material."""

    schema_version: Literal['simreplay.modelbench-release-commitment.v0.1'] = (
        'simreplay.modelbench-release-commitment.v0.1'
    )
    private_suite_hmac_sha256: str = Field(pattern=SHA256_PATTERN)
    hmac_key_id: str = Field(pattern=SHA256_PATTERN)
    evaluator_image_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_protocol_sha256: str = Field(pattern=SHA256_PATTERN)
    release_attestation_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)


class ModelBenchSuiteManifest(StrictModel):
    """A content-bound benchmark suite with tier-specific scale requirements."""

    schema_version: Literal['simreplay.modelbench-suite.v0.1'] = 'simreplay.modelbench-suite.v0.1'
    suite_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    suite_version: str = Field(pattern=r'^[0-9]+\.[0-9]+\.[0-9]+$')
    tier: ModelBenchTier
    task_type: Literal['design_primary_event_driven_vaccine_efficacy_trial'] = MODELBENCH_TASK
    episode_count: int = Field(gt=0)
    generator_family_count: int = Field(gt=0)
    scientific_cluster_count: int = Field(gt=0)
    episodes: tuple[ModelBenchEpisodeEntry, ...] = Field(min_length=1)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    system_protocol_sha256: str = Field(pattern=SHA256_PATTERN)
    aggregation: ModelBenchAggregationContract
    aggregation_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    release_commitment: ModelBenchReleaseCommitment | None = None
    official_score_eligible: bool = False

    @model_validator(mode='after')
    def validate_suite(self) -> Self:
        if self.episode_count != len(self.episodes):
            raise ValueError('ModelBench episode count does not match its entries')
        episode_ids = [episode.episode_id for episode in self.episodes]
        if len(episode_ids) != len(set(episode_ids)):
            raise ValueError('ModelBench episode IDs must be unique')
        public_package_hashes = [episode.public_package_sha256 for episode in self.episodes]
        if len(public_package_hashes) != len(set(public_package_hashes)):
            raise ValueError('ModelBench public package hashes must be unique')
        clinical_manifest_hashes = [episode.clinical_manifest_sha256 for episode in self.episodes]
        if len(clinical_manifest_hashes) != len(set(clinical_manifest_hashes)):
            raise ValueError('ModelBench clinical manifest hashes must be unique')
        private_commitments = [episode.private_evaluation_commitment_sha256 for episode in self.episodes]
        if len(private_commitments) != len(set(private_commitments)):
            raise ValueError('ModelBench private evaluation commitments must be unique')

        family_sizes = Counter(episode.generator_family_id for episode in self.episodes)
        if self.generator_family_count != len(family_sizes):
            raise ValueError('ModelBench generator family count does not match its entries')
        if max(family_sizes.values()) > 5:
            raise ValueError('ModelBench generator families may contribute at most five episodes')
        if not math.isclose(sum(episode.weight for episode in self.episodes), 1.0, abs_tol=1e-12):
            raise ValueError('ModelBench episode weights must sum to one')

        cluster_ids = {episode.scientific_cluster_id for episode in self.episodes}
        if self.scientific_cluster_count != len(cluster_ids):
            raise ValueError('ModelBench scientific cluster count does not match its entries')
        family_fingerprints: dict[str, set[str]] = {}
        family_clusters: dict[str, set[str]] = {}
        fingerprint_families: dict[str, set[str]] = {}
        for episode in self.episodes:
            family_fingerprints.setdefault(episode.generator_family_id, set()).add(
                episode.generator_family_fingerprint_sha256
            )
            family_clusters.setdefault(episode.generator_family_id, set()).add(episode.scientific_cluster_id)
            fingerprint_families.setdefault(episode.generator_family_fingerprint_sha256, set()).add(
                episode.generator_family_id
            )
        if any(len(fingerprints) != 1 for fingerprints in family_fingerprints.values()):
            raise ValueError('ModelBench generator families must have one reviewed fingerprint')
        if any(len(clusters) != 1 for clusters in family_clusters.values()):
            raise ValueError('ModelBench generator families cannot span scientific clusters')
        if any(len(families) != 1 for families in fingerprint_families.values()):
            raise ValueError('ModelBench generator-family fingerprints must be unique across families')

        expected_aggregation_hash = sha256_json(self.aggregation)
        if self.aggregation_contract_sha256 != expected_aggregation_hash:
            raise ValueError('ModelBench aggregation hash does not match its contract')

        self._validate_tier_shape(family_sizes)
        self._validate_release_claims()
        return self

    def _validate_tier_shape(self, family_sizes: Counter[str]) -> None:
        minimum_diverse_families = math.ceil(self.episode_count / 5)
        if len(family_sizes) < minimum_diverse_families:
            raise ValueError('ModelBench suite does not contain enough distinct generator families')
        if self.tier == ModelBenchTier.CONFORMANCE:
            if self.episode_count != 5 or len(family_sizes) != 5 or self.scientific_cluster_count != 5:
                raise ValueError('ModelBench conformance suites require five one-family, one-cluster episodes')
        elif self.tier == ModelBenchTier.DEVELOPMENT:
            if self.episode_count != 200:
                raise ValueError('ModelBench development suites require exactly 200 episodes')
            if self.scientific_cluster_count < 8:
                raise ValueError('ModelBench development suites require at least eight scientific clusters')
        elif self.tier == ModelBenchTier.SEALED_LEADERBOARD:
            if self.episode_count < 1_000:
                raise ValueError('ModelBench sealed leaderboard suites require at least 1000 episodes')
            if self.scientific_cluster_count < 30:
                raise ValueError('ModelBench sealed leaderboard suites require at least thirty scientific clusters')
        elif self.tier == ModelBenchTier.SEALED_RESERVE:
            if self.episode_count < 250:
                raise ValueError('ModelBench sealed reserve suites require at least 250 episodes')
            if self.scientific_cluster_count < 30:
                raise ValueError('ModelBench sealed reserve suites require at least thirty scientific clusters')

    def _validate_release_claims(self) -> None:
        local_tiers = {ModelBenchTier.CONFORMANCE, ModelBenchTier.DEVELOPMENT}
        if self.tier in local_tiers:
            if self.release_commitment is not None:
                raise ValueError('local ModelBench suites cannot carry a sealed release commitment')
            if self.official_score_eligible:
                raise ValueError('local ModelBench suites cannot claim official-score eligibility')
            return
        if self.release_commitment is None:
            raise ValueError('sealed ModelBench suites require an opaque release commitment')
        if self.tier == ModelBenchTier.SEALED_RESERVE and self.official_score_eligible:
            raise ValueError('sealed reserve suites cannot directly claim official-score eligibility')
        if self.official_score_eligible and self.release_commitment.release_attestation_sha256 is None:
            raise ValueError('official-score eligibility requires a release attestation')


class ModelBenchFixedRunnerContract(StrictModel):
    """Non-model configuration that must be identical on the model-only track."""

    schema_version: Literal['simreplay.modelbench-fixed-runner-contract.v0.2'] = (
        'simreplay.modelbench-fixed-runner-contract.v0.2'
    )
    comparison_track: Literal[ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY] = (
        ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY
    )
    fixed_runner_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    harness: ModelBenchHarness
    harness_version: str = Field(min_length=1)
    adapter_version: str = Field(min_length=1)
    executable: str = Field(min_length=1)
    maximum_turns: int = Field(gt=0, le=1_000)
    maximum_turns_enforced: bool
    wall_timeout_seconds: int = Field(gt=0, le=86_400)
    network_policy: ModelBenchNetworkPolicy
    tool_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    harness_configuration_sha256: str = Field(pattern=SHA256_PATTERN)
    invocation_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    harness_executable_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    environment_artifact_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)


class ModelBenchSystemSpec(StrictModel):
    """Frozen harness + model configuration submitted to a ModelBench suite."""

    schema_version: Literal['simreplay.modelbench-system.v0.2'] = 'simreplay.modelbench-system.v0.2'
    system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    comparison_track: ModelBenchComparisonTrack = ModelBenchComparisonTrack.SYSTEM
    harness: ModelBenchHarness
    harness_version: str = Field(min_length=1)
    adapter_version: str = Field(min_length=1)
    executable: str = Field(min_length=1)
    requested_model: str = Field(min_length=1)
    reasoning_effort: str | None = Field(default=None, min_length=1)
    maximum_turns: int = Field(gt=0, le=1_000)
    maximum_turns_enforced: bool = False
    wall_timeout_seconds: int = Field(gt=0, le=86_400)
    network_policy: ModelBenchNetworkPolicy = ModelBenchNetworkPolicy.DISABLED
    fixed_runner_id: str | None = Field(default=None, pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    tool_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    harness_configuration_sha256: str = Field(pattern=SHA256_PATTERN)
    model_configuration_sha256: str = Field(pattern=SHA256_PATTERN)
    invocation_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    harness_executable_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    environment_artifact_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    allowed_resolved_models: tuple[str, ...] = ()
    allow_model_fallback: Literal[False] = False

    @model_validator(mode='after')
    def validate_comparison_track(self) -> Self:
        if self.comparison_track == ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY:
            if self.fixed_runner_id is None:
                raise ValueError('model-only comparisons require a fixed runner ID')
        elif self.fixed_runner_id is not None:
            raise ValueError('whole-system comparisons cannot claim a fixed runner ID')
        if any(not model.strip() for model in self.allowed_resolved_models):
            raise ValueError('allowed resolved model identifiers must be nonempty')
        if len(self.allowed_resolved_models) != len(set(self.allowed_resolved_models)):
            raise ValueError('allowed resolved model identifiers must be unique')
        return self

    def fixed_runner_contract(self) -> ModelBenchFixedRunnerContract:
        """Project this system onto the frozen non-model runner configuration.

        Model identity, reasoning effort, alias declarations, model configuration,
        and the participant-facing system ID are intentionally excluded.
        """

        if self.comparison_track != ModelBenchComparisonTrack.FIXED_RUNNER_MODEL_ONLY:
            raise ValueError('only model-only systems have a fixed-runner contract')
        if self.fixed_runner_id is None:  # pragma: no cover - guarded by system validation
            raise ValueError('model-only systems require a fixed runner ID')
        return ModelBenchFixedRunnerContract(
            fixed_runner_id=self.fixed_runner_id,
            harness=self.harness,
            harness_version=self.harness_version,
            adapter_version=self.adapter_version,
            executable=self.executable,
            maximum_turns=self.maximum_turns,
            maximum_turns_enforced=self.maximum_turns_enforced,
            wall_timeout_seconds=self.wall_timeout_seconds,
            network_policy=self.network_policy,
            tool_policy_sha256=self.tool_policy_sha256,
            harness_configuration_sha256=self.harness_configuration_sha256,
            invocation_contract_sha256=self.invocation_contract_sha256,
            harness_executable_sha256=self.harness_executable_sha256,
            environment_artifact_sha256=self.environment_artifact_sha256,
        )


class ModelBenchTokenUsage(StrictModel):
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cached_input_tokens: int | None = Field(default=None, ge=0)


class ModelBenchRunReceipt(StrictModel):
    """Tamper-evident terminal record for one system on one episode."""

    schema_version: Literal['simreplay.modelbench-run-receipt.v0.2'] = 'simreplay.modelbench-run-receipt.v0.2'
    run_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    suite_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    suite_tier: ModelBenchTier
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    public_package_sha256: str = Field(pattern=SHA256_PATTERN)
    system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    requested_model: str = Field(min_length=1)
    resolved_model: str | None = Field(default=None, min_length=1)
    status: ModelBenchRunStatus
    started_at: datetime
    finished_at: datetime
    duration_seconds: float = Field(ge=0.0, allow_inf_nan=False)
    exit_code: int | None = None
    trace_sha256: str = Field(pattern=SHA256_PATTERN)
    stdout_sha256: str = Field(pattern=SHA256_PATTERN)
    stderr_sha256: str = Field(pattern=SHA256_PATTERN)
    raw_submission_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    validated_action_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    score_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    applied_reward: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    token_usage: ModelBenchTokenUsage = Field(default_factory=ModelBenchTokenUsage)
    failure_reason: str | None = Field(default=None, min_length=1)
    evaluator_attestation_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    isolation_receipt_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    official_score_eligible: bool = False

    @model_validator(mode='after')
    def validate_receipt(self) -> Self:
        if self.started_at.tzinfo is None or self.finished_at.tzinfo is None:
            raise ValueError('ModelBench run timestamps must be timezone-aware')
        if self.finished_at < self.started_at:
            raise ValueError('ModelBench run cannot finish before it starts')

        if self.status == ModelBenchRunStatus.SUCCESS:
            self._validate_success()
        elif self.status == ModelBenchRunStatus.INVALID_SUBMISSION:
            if self.exit_code != 0 or self.raw_submission_sha256 is None:
                raise ValueError('invalid submissions require a completed harness submission')
            self._require_failure()
            if self.validated_action_sha256 is not None or self.score_sha256 is not None:
                raise ValueError('invalid submissions cannot publish a validated action or score')
        elif self.status == ModelBenchRunStatus.EVALUATOR_FAILED:
            if self.exit_code != 0 or self.raw_submission_sha256 is None or self.validated_action_sha256 is None:
                raise ValueError('evaluator failures require a completed, validated harness submission')
            self._require_failure()
            if self.score_sha256 is not None:
                raise ValueError('evaluator failures cannot publish a score')
        else:
            if self.raw_submission_sha256 is not None or self.validated_action_sha256 is not None:
                raise ValueError('failed harness runs cannot publish a submission or validated action')
            if self.score_sha256 is not None:
                raise ValueError('failed harness runs cannot publish a score')
            if not self.failure_reason:
                raise ValueError('failed ModelBench runs require a failure reason')
            if self.status == ModelBenchRunStatus.TIMED_OUT and self.exit_code == 0:
                raise ValueError('timed-out ModelBench runs cannot report exit code zero')

        if self.status != ModelBenchRunStatus.SUCCESS and self.applied_reward > 0.0:
            raise ValueError('unsuccessful ModelBench runs cannot receive positive reward')
        self._validate_official_claim()
        return self

    def _validate_success(self) -> None:
        if self.exit_code != 0:
            raise ValueError('successful ModelBench runs require exit code zero')
        if self.raw_submission_sha256 is None or self.validated_action_sha256 is None or self.score_sha256 is None:
            raise ValueError('successful ModelBench runs require submission, action, and score hashes')
        if self.failure_reason is not None:
            raise ValueError('successful ModelBench runs cannot carry a failure reason')

    def _require_failure(self) -> None:
        if not self.failure_reason:
            raise ValueError('unsuccessful ModelBench runs require a failure reason')

    def _validate_official_claim(self) -> None:
        local_tiers = {ModelBenchTier.CONFORMANCE, ModelBenchTier.DEVELOPMENT}
        if self.suite_tier in local_tiers:
            if self.evaluator_attestation_sha256 is not None:
                raise ValueError('local ModelBench runs cannot carry an evaluator attestation')
            if self.official_score_eligible:
                raise ValueError('local ModelBench runs cannot claim official-score eligibility')
            return
        if self.official_score_eligible:
            if self.suite_tier != ModelBenchTier.SEALED_LEADERBOARD:
                raise ValueError('only sealed leaderboard runs can claim official-score eligibility')
            if (
                self.status != ModelBenchRunStatus.SUCCESS
                or self.evaluator_attestation_sha256 is None
                or self.resolved_model is None
            ):
                raise ValueError(
                    'official ModelBench runs require success, resolved model identity, and an evaluator attestation'
                )

    def validate_against(
        self,
        suite: ModelBenchSuiteManifest,
        system: ModelBenchSystemSpec,
    ) -> None:
        """Reject substitution of another suite, episode package, or system spec."""

        if self.suite_id != suite.suite_id or self.suite_tier != suite.tier:
            raise ValueError('ModelBench receipt suite identity does not match its suite manifest')
        if self.suite_manifest_sha256 != sha256_json(suite):
            raise ValueError('ModelBench receipt suite hash does not match its suite manifest')
        if self.system_id != system.system_id:
            raise ValueError('ModelBench receipt system ID does not match its system spec')
        if self.system_spec_sha256 != sha256_json(system):
            raise ValueError('ModelBench receipt system hash does not match its system spec')
        if self.requested_model != system.requested_model:
            raise ValueError('ModelBench receipt requested model does not match its system spec')
        if self.status == ModelBenchRunStatus.SUCCESS:
            if (
                self.resolved_model is not None
                and self.resolved_model != self.requested_model
                and self.resolved_model not in system.allowed_resolved_models
            ):
                raise ValueError('ModelBench receipt resolved model was not predeclared by its system spec')
            if suite.official_score_eligible and self.resolved_model is None:
                raise ValueError('official successful ModelBench runs require resolved model identity')
        matching_entries = [entry for entry in suite.episodes if entry.episode_id == self.episode_id]
        if len(matching_entries) != 1:
            raise ValueError('ModelBench receipt episode is not present exactly once in its suite')
        entry = matching_entries[0]
        if self.episode_manifest_sha256 != entry.clinical_manifest_sha256:
            raise ValueError('ModelBench receipt episode manifest does not match its suite entry')
        if self.public_package_sha256 != entry.public_package_sha256:
            raise ValueError('ModelBench receipt public package does not match its suite entry')
        if self.official_score_eligible and not suite.official_score_eligible:
            raise ValueError('ModelBench receipt cannot be official when its suite is not eligible')


class ModelBenchEvaluationRecord(StrictModel):
    """One run receipt plus the evaluator-produced score payload, when successful.

    The receipt alone is not authoritative for reward aggregation. This record
    binds a successful receipt to the complete typed clinical score and rejects
    any score payload attached to an unsuccessful run.
    """

    schema_version: Literal['simreplay.modelbench-evaluation-record.v0.2'] = (
        'simreplay.modelbench-evaluation-record.v0.2'
    )
    receipt: ModelBenchRunReceipt
    clinical_score: ClinicalDesignScore | None = None
    isolation_receipt: DockerIsolationExecutionReceipt | None = None

    @model_validator(mode='after')
    def validate_score_payload(self) -> Self:
        receipt = self.receipt
        score = self.clinical_score
        isolation_receipt = self.isolation_receipt
        if isolation_receipt is None:
            if receipt.isolation_receipt_sha256 is not None:
                raise ValueError('ModelBench run receipt names a missing isolation receipt')
        else:
            if receipt.isolation_receipt_sha256 != sha256_json(isolation_receipt):
                raise ValueError('ModelBench isolation receipt hash does not match its run receipt')
            if isolation_receipt.run_id != receipt.run_id or isolation_receipt.episode_id != receipt.episode_id:
                raise ValueError('ModelBench isolation receipt run identity does not match its run receipt')
        if receipt.status != ModelBenchRunStatus.SUCCESS:
            if score is not None:
                raise ValueError('unsuccessful ModelBench evaluation records cannot carry a score payload')
            return self
        if score is None:
            raise ValueError('successful ModelBench evaluation records require the clinical score payload')
        if receipt.score_sha256 != sha256_json(score):
            raise ValueError('ModelBench clinical score hash does not match its run receipt')
        if not math.isclose(receipt.applied_reward, score.reward, rel_tol=0.0, abs_tol=1e-12):
            raise ValueError('ModelBench applied reward does not match its clinical score')
        if score.episode_id != receipt.episode_id:
            raise ValueError('ModelBench clinical score episode does not match its run receipt')
        if score.manifest_sha256 != receipt.episode_manifest_sha256:
            raise ValueError('ModelBench clinical score manifest does not match its run receipt')
        return self

    def validate_against(
        self,
        suite: ModelBenchSuiteManifest,
        system: ModelBenchSystemSpec,
    ) -> None:
        """Reject suite, system, episode, or private-bank substitution."""

        self.receipt.validate_against(suite, system)
        if system.network_policy == ModelBenchNetworkPolicy.ALLOWLISTED:
            if self.isolation_receipt is None:
                raise ValueError('allowlisted ModelBench systems require a persisted isolation receipt')
            if self.isolation_receipt.contract_sha256 != system.environment_artifact_sha256:
                raise ValueError('ModelBench isolation receipt does not match the frozen system contract')
        elif self.isolation_receipt is not None:
            raise ValueError('unrestricted ModelBench systems cannot attach a Docker isolation receipt')
        if self.clinical_score is None:
            return
        matching_entries = [entry for entry in suite.episodes if entry.episode_id == self.receipt.episode_id]
        if len(matching_entries) != 1:
            raise ValueError('ModelBench evaluation episode is not present exactly once in its suite')
        entry = matching_entries[0]
        if self.clinical_score.episode_id != entry.episode_id:
            raise ValueError('ModelBench clinical score episode does not match its suite entry')
        if self.clinical_score.manifest_sha256 != entry.clinical_manifest_sha256:
            raise ValueError('ModelBench clinical score manifest does not match its suite entry')
        if self.clinical_score.private_bank_commitment_sha256 != entry.private_bank_commitment_sha256:
            raise ValueError('ModelBench clinical score private-bank commitment does not match its suite entry')
