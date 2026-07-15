"""Deterministic partitioning and verified aggregation for clinical simulation banks."""

from __future__ import annotations

import math
from typing import Literal, Self

from pydantic import Field, model_validator

from simreplay.canonical import sha256_json
from simreplay.clinical_design_schema import (
    ClinicalBankPurpose,
    ClinicalDesignAction,
    ClinicalDesignBundle,
    ClinicalDesignEngineOutput,
    ClinicalDesignWorldBank,
    ClinicalReplication,
    ClinicalReplicationOutcome,
    ClinicalSimulationScenario,
)
from simreplay.schema import SHA256_PATTERN, StrictModel


class ClinicalReplicationShard(StrictModel):
    schema_version: Literal['simreplay.clinical-replication-shard.v0.1'] = 'simreplay.clinical-replication-shard.v0.1'
    shard_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    shard_index: int = Field(ge=0)
    shard_count: int = Field(gt=0)
    full_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    replication_ids: tuple[str, ...] = Field(min_length=1)
    replication_ids_sha256: str = Field(pattern=SHA256_PATTERN)

    @model_validator(mode='after')
    def validate_shard(self) -> Self:
        if self.shard_index >= self.shard_count:
            raise ValueError('clinical shard index must be below shard count')
        if len(self.replication_ids) != len(set(self.replication_ids)):
            raise ValueError('clinical shard replication IDs must be unique')
        if sha256_json(self.replication_ids) != self.replication_ids_sha256:
            raise ValueError('clinical shard replication ID hash does not match its IDs')
        return self


class ClinicalShardPlan(StrictModel):
    schema_version: Literal['simreplay.clinical-shard-plan.v0.1'] = 'simreplay.clinical-shard-plan.v0.1'
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    full_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    partition_strategy: Literal['scenario_interleaved_contiguous_v1'] = 'scenario_interleaved_contiguous_v1'
    maximum_replications_per_shard: int = Field(gt=0, le=10_000)
    total_replications: int = Field(gt=0)
    shards: tuple[ClinicalReplicationShard, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_plan_shape(self) -> Self:
        expected_indices = list(range(len(self.shards)))
        if [shard.shard_index for shard in self.shards] != expected_indices:
            raise ValueError('clinical shard indices must be contiguous and ordered')
        if any(shard.shard_count != len(self.shards) for shard in self.shards):
            raise ValueError('clinical shard count must agree with its containing plan')
        if any(shard.episode_id != self.episode_id for shard in self.shards):
            raise ValueError('clinical shard episode must agree with its containing plan')
        if any(shard.full_bank_commitment_sha256 != self.full_bank_commitment_sha256 for shard in self.shards):
            raise ValueError('clinical shards must bind the plan full-bank commitment')
        all_ids = [replication_id for shard in self.shards for replication_id in shard.replication_ids]
        if len(all_ids) != self.total_replications:
            raise ValueError('clinical shard plan total does not match its replication IDs')
        if len(all_ids) != len(set(all_ids)):
            raise ValueError('clinical shard plan assigns a replication more than once')
        if any(len(shard.replication_ids) > self.maximum_replications_per_shard for shard in self.shards):
            raise ValueError('clinical shard exceeds the plan maximum shard size')
        return self

    def validate_against(self, bundle: ClinicalDesignBundle) -> None:
        bundle.validate_integrity()
        if bundle.private_bank is None:
            raise ValueError('clinical shard plan validation requires the private bank')
        if self.episode_id != bundle.manifest.episode_id:
            raise ValueError('clinical shard plan episode does not match the bundle')
        if self.manifest_sha256 != bundle.manifest_sha256:
            raise ValueError('clinical shard plan manifest hash does not match the bundle')
        if self.full_bank_commitment_sha256 != bundle.manifest.private_bank_commitment_sha256:
            raise ValueError('clinical shard plan does not bind the bundle private bank')
        expected_ids = [item.replication_id for item in bundle.private_bank.replications]
        observed_ids = [item for shard in self.shards for item in shard.replication_ids]
        if set(observed_ids) != set(expected_ids) or len(observed_ids) != len(expected_ids):
            raise ValueError('clinical shard plan must cover every bank replication exactly once')


class ClinicalDesignShardBank(StrictModel):
    schema_version: Literal['simreplay.clinical-design-shard-bank.v0.1'] = 'simreplay.clinical-design-shard-bank.v0.1'
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    bank_purpose: ClinicalBankPurpose
    full_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    shard_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    scenarios: tuple[ClinicalSimulationScenario, ...] = Field(min_length=4)
    replications: tuple[ClinicalReplication, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_subset(self) -> Self:
        scenario_ids = {scenario.scenario_id for scenario in self.scenarios}
        if len(scenario_ids) != len(self.scenarios):
            raise ValueError('clinical shard scenario IDs must be unique')
        if any(replication.scenario_id not in scenario_ids for replication in self.replications):
            raise ValueError('clinical shard replication references an unknown scenario')
        return self


class ClinicalShardOutputBinding(StrictModel):
    shard_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    engine_output_sha256: str = Field(pattern=SHA256_PATTERN)
    payload_sha256: str = Field(pattern=SHA256_PATTERN)


class ClinicalDesignAggregateOutput(StrictModel):
    schema_version: Literal['simreplay.clinical-design-aggregate-output.v0.1'] = (
        'simreplay.clinical-design-aggregate-output.v0.1'
    )
    package_version: Literal['1.0.2']
    runner_version: Literal['0.1.1']
    benefit_sign_convention: Literal['positive_favors_experimental']
    manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    action_sha256: str = Field(pattern=SHA256_PATTERN)
    shard_plan_sha256: str = Field(pattern=SHA256_PATTERN)
    shard_outputs: tuple[ClinicalShardOutputBinding, ...] = Field(min_length=1)
    outcomes: tuple[ClinicalReplicationOutcome, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_aggregate_shape(self) -> Self:
        shard_ids = [item.shard_id for item in self.shard_outputs]
        if len(shard_ids) != len(set(shard_ids)):
            raise ValueError('aggregate clinical output shard IDs must be unique')
        replication_ids = [item.replication_id for item in self.outcomes]
        if len(replication_ids) != len(set(replication_ids)):
            raise ValueError('aggregate clinical output replication IDs must be unique')
        return self


def build_clinical_shard_plan(
    bundle: ClinicalDesignBundle,
    *,
    maximum_replications_per_shard: int,
) -> ClinicalShardPlan:
    """Partition a full frozen bank into deterministic, scenario-interleaved shards."""

    bundle.validate_integrity()
    if bundle.private_bank is None:
        raise ValueError('clinical sharding requires a private replication bank')
    if maximum_replications_per_shard < 1:
        raise ValueError('maximum_replications_per_shard must be positive')
    by_scenario: dict[str, list[ClinicalReplication]] = {
        scenario.scenario_id: [] for scenario in bundle.private_bank.scenarios
    }
    for replication in bundle.private_bank.replications:
        by_scenario[replication.scenario_id].append(replication)
    interleaved: list[ClinicalReplication] = []
    maximum_scenario_count = max(len(items) for items in by_scenario.values())
    for replication_index in range(maximum_scenario_count):
        for scenario in bundle.private_bank.scenarios:
            items = by_scenario[scenario.scenario_id]
            if replication_index < len(items):
                interleaved.append(items[replication_index])
    shard_count = math.ceil(len(interleaved) / maximum_replications_per_shard)
    shards = []
    for shard_index in range(shard_count):
        start = shard_index * maximum_replications_per_shard
        items = interleaved[start : start + maximum_replications_per_shard]
        replication_ids = tuple(item.replication_id for item in items)
        shards.append(
            ClinicalReplicationShard(
                shard_id=f'{bundle.manifest.episode_id}-shard-{shard_index:05d}',
                episode_id=bundle.manifest.episode_id,
                shard_index=shard_index,
                shard_count=shard_count,
                full_bank_commitment_sha256=(bundle.manifest.private_bank_commitment_sha256),
                replication_ids=replication_ids,
                replication_ids_sha256=sha256_json(replication_ids),
            )
        )
    plan = ClinicalShardPlan(
        episode_id=bundle.manifest.episode_id,
        manifest_sha256=bundle.manifest_sha256,
        full_bank_commitment_sha256=bundle.manifest.private_bank_commitment_sha256,
        maximum_replications_per_shard=maximum_replications_per_shard,
        total_replications=len(interleaved),
        shards=tuple(shards),
    )
    plan.validate_against(bundle)
    return plan


def make_clinical_shard_bank(
    bundle: ClinicalDesignBundle,
    plan: ClinicalShardPlan,
    shard: ClinicalReplicationShard,
) -> ClinicalDesignShardBank:
    plan.validate_against(bundle)
    if bundle.private_bank is None:
        raise AssertionError('validated private clinical bundle lost its bank')
    expected_shard = plan.shards[shard.shard_index]
    if shard != expected_shard:
        raise ValueError('clinical shard does not match its canonical plan entry')
    replications = {item.replication_id: item for item in bundle.private_bank.replications}
    return ClinicalDesignShardBank(
        episode_id=bundle.manifest.episode_id,
        bank_purpose=bundle.private_bank.bank_purpose,
        full_bank_commitment_sha256=bundle.manifest.private_bank_commitment_sha256,
        shard_id=shard.shard_id,
        scenarios=tuple(bundle.private_bank.scenarios),
        replications=tuple(replications[item] for item in shard.replication_ids),
    )


def clinical_design_engine_payload(
    bundle: ClinicalDesignBundle,
    action: ClinicalDesignAction,
    bank: ClinicalDesignWorldBank | ClinicalDesignShardBank,
) -> dict[str, object]:
    """Build the exact payload whose hash is echoed by the R runner."""

    return {
        'episode_id': bundle.manifest.episode_id,
        'null_hazard_ratio': bundle.observation.endpoint.null_hazard_ratio,
        'action': action.model_dump(mode='json'),
        'bank': bank.model_dump(mode='json'),
    }


def aggregate_clinical_shard_outputs(
    *,
    bundle: ClinicalDesignBundle,
    action: ClinicalDesignAction,
    plan: ClinicalShardPlan,
    outputs_by_shard_id: dict[str, ClinicalDesignEngineOutput],
) -> ClinicalDesignAggregateOutput:
    """Fail closed unless shard outputs exactly reconstruct the committed full bank."""

    plan.validate_against(bundle)
    expected_shard_ids = {shard.shard_id for shard in plan.shards}
    if set(outputs_by_shard_id) != expected_shard_ids:
        raise ValueError('clinical shard outputs must cover every planned shard exactly once')
    outcome_by_replication: dict[str, ClinicalReplicationOutcome] = {}
    bindings = []
    for shard in plan.shards:
        shard_bank = make_clinical_shard_bank(bundle, plan, shard)
        expected_payload_sha256 = sha256_json(clinical_design_engine_payload(bundle, action, shard_bank))
        output = outputs_by_shard_id[shard.shard_id]
        if output.payload_sha256 != expected_payload_sha256:
            raise ValueError('clinical shard output is not bound to its action and shard payload')
        expected_replication_ids = set(shard.replication_ids)
        observed_replication_ids = {item.replication_id for item in output.outcomes}
        if observed_replication_ids != expected_replication_ids or len(output.outcomes) != len(
            expected_replication_ids
        ):
            raise ValueError('clinical shard output does not cover its planned replications')
        for outcome in output.outcomes:
            if outcome.replication_id in outcome_by_replication:
                raise ValueError('clinical aggregate received a duplicate replication outcome')
            outcome_by_replication[outcome.replication_id] = outcome
        bindings.append(
            ClinicalShardOutputBinding(
                shard_id=shard.shard_id,
                engine_output_sha256=sha256_json(output),
                payload_sha256=output.payload_sha256,
            )
        )
    assert bundle.private_bank is not None
    ordered_outcomes = tuple(outcome_by_replication[item.replication_id] for item in bundle.private_bank.replications)
    return ClinicalDesignAggregateOutput(
        package_version='1.0.2',
        runner_version='0.1.1',
        benefit_sign_convention='positive_favors_experimental',
        manifest_sha256=bundle.manifest_sha256,
        action_sha256=sha256_json(action),
        shard_plan_sha256=sha256_json(plan),
        shard_outputs=tuple(bindings),
        outcomes=ordered_outcomes,
    )
