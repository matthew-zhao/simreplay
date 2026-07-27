"""Deterministic construction of local ModelBench V1 suite manifests."""

from __future__ import annotations

import copy
import inspect
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache

import simreplay.modelbench_clinical as modelbench_clinical
from simreplay.canonical import sha256_json
from simreplay.clinical_design import clinical_reward_contract
from simreplay.clinical_design_schema import ClinicalDesignAction
from simreplay.modelbench_clinical import (
    CALIBRATION_VARIANTS,
    ClinicalAnchorId,
    HistoricalClinicalAnchor,
    ModelBenchClinicalEpisode,
    ModelBenchClinicalEpisodeSpec,
    build_modelbench_clinical_episode,
    derive_modelbench_episode_private_material,
    historical_anchor_catalog,
    modelbench_specs_for_tier,
)
from simreplay.modelbench_package import build_modelbench_public_package
from simreplay.modelbench_schema import (
    MODELBENCH_TASK,
    ModelBenchAggregationContract,
    ModelBenchEpisodeEntry,
    ModelBenchSuiteManifest,
    ModelBenchTier,
)
from simreplay.schema import EngineDescriptor

MODELBENCH_SUITE_VERSION = '1.1.0'
MODELBENCH_GENERATOR_FAMILY_FINGERPRINT_VERSION = 'simreplay.modelbench-generator-family-fingerprint.v1.0'
MODELBENCH_GENERATOR_IMPLEMENTATION_CONTRACT_VERSION = (
    'simreplay.modelbench-clinical-generator-implementation-contract.v0.1'
)

_GENERATOR_IMPLEMENTATION_CALLABLES = (
    'build_modelbench_clinical_episode',
    '_build_source_dossier',
    '_build_observation',
    '_design_bounds',
    '_planning_strata',
    '_scenario_strata',
    '_build_scenarios',
    '_robustness_scenarios',
    '_scenario',
    '_effect_periods',
    '_efficiency_weights',
    '_derive_replications',
    '_round_to_multiple',
    '_ceil_to_multiple',
)


@dataclass(frozen=True)
class GeneratedModelBenchSuite:
    manifest: ModelBenchSuiteManifest
    episode_specs: tuple[ModelBenchClinicalEpisodeSpec, ...]

    def spec_for_episode(self, episode_id: str) -> ModelBenchClinicalEpisodeSpec:
        matches = [spec for spec in self.episode_specs if spec.episode_id == episode_id]
        if len(matches) != 1:
            raise ValueError(f'episode is not present exactly once in ModelBench suite: {episode_id}')
        return matches[0]

    def build_episode(
        self,
        episode_id: str,
        *,
        engine_descriptor: EngineDescriptor,
        suite_secret_root: bytes | None = None,
    ) -> ModelBenchClinicalEpisode:
        """Rebuild one episode and prove it belongs to this frozen suite."""

        spec = self.spec_for_episode(episode_id)
        private_material = (
            derive_modelbench_episode_private_material(
                episode_id=episode_id,
                suite_secret_root=suite_secret_root,
            )
            if suite_secret_root is not None
            else (None, None)
        )
        episode = build_modelbench_clinical_episode(
            spec,
            engine_descriptor=engine_descriptor,
            private_bank_key=private_material[0],
            private_seed_root=private_material[1],
        )
        entry = next(entry for entry in self.manifest.episodes if entry.episode_id == episode_id)
        if episode.cohort.bundle.manifest_sha256 != entry.clinical_manifest_sha256:
            raise ValueError('ModelBench suite secret or engine does not reproduce the frozen episode')
        return episode


def modelbench_system_protocol() -> dict[str, object]:
    """Frozen cross-harness interaction contract committed by every local suite."""

    return {
        'protocol_version': 'simreplay.modelbench-system-protocol.v0.1',
        'interaction': 'one model process per episode; one terminal structured action',
        'public_files': [
            'TASK.md',
            'prompt.json',
            'clinical-manifest.json',
            'source-dossier.json',
            'action.schema.json',
        ],
        'private_files_visible_to_model': False,
        'submission': 'exactly one JSON object conforming to action.schema.json',
        'invalid_submission_reward': -1.0,
        'model_identity': 'record requested identifier and trace-reported resolved identifier separately',
        'comparison_tracks': {
            'primary': 'whole harness plus model system',
            'secondary': 'model-only under a predeclared fixed runner',
        },
        'local_isolation_limit': (
            'transparent local tiers exercise plumbing but do not constitute a sealed evaluator boundary'
        ),
    }


@cache
def _modelbench_generator_implementation_contract() -> dict[str, object]:
    """Bind the source of every callable that determines public or hidden worlds.

    The human-readable callable list makes the review surface explicit. The
    normalized source artifact catches coefficient or control-flow changes even
    when a developer forgets to update a prose contract. Per-episode secrets and
    the diagnostic reference action are deliberately outside this artifact.
    """

    sources: dict[str, str] = {}
    for name in _GENERATOR_IMPLEMENTATION_CALLABLES:
        implementation = getattr(modelbench_clinical, name)
        try:
            source = inspect.getsource(implementation)
        except (OSError, TypeError) as error:  # pragma: no cover - source distributions are required
            raise RuntimeError(f'cannot inspect ModelBench generator implementation: {name}') from error
        sources[name] = source.replace('\r\n', '\n').rstrip() + '\n'
    code_artifact_sha256 = sha256_json(
        {
            'schema_version': MODELBENCH_GENERATOR_IMPLEMENTATION_CONTRACT_VERSION,
            'module': modelbench_clinical.__name__,
            'callable_sources': sources,
        }
    )
    return {
        'schema_version': MODELBENCH_GENERATOR_IMPLEMENTATION_CONTRACT_VERSION,
        'module': modelbench_clinical.__name__,
        'bound_callable_names': _GENERATOR_IMPLEMENTATION_CALLABLES,
        'code_artifact_sha256': code_artifact_sha256,
        'explicit_exclusions': {
            'episode_id_and_family_label': 'presentation identifiers do not define scientific lineage',
            'calibration_variant_choice': 'the complete five-variant grid is bound separately',
            'private_bank_keys_and_seed_roots': 'per-episode secrets vary within a family',
            'reference_action': 'transparent diagnostic policy, not a world-generation input',
        },
    }


def modelbench_generator_family_lineage_descriptor(
    spec: ModelBenchClinicalEpisodeSpec,
    *,
    engine_descriptor: EngineDescriptor,
    anchor_catalog: Mapping[ClinicalAnchorId, HistoricalClinicalAnchor] | None = None,
) -> dict[str, object]:
    """Return the canonical reviewed lineage descriptor for a family.

    The descriptor binds all anchor fields (including source bytes and surrogate
    limitations), the whole public calibration grid rather than one member's
    variant, the implementation artifact, reward contract, and execution engine.
    """

    catalog = historical_anchor_catalog() if anchor_catalog is None else dict(anchor_catalog)
    try:
        anchor = catalog[spec.anchor_id]
    except KeyError as error:
        raise ValueError(f'unknown ModelBench clinical anchor: {spec.anchor_id.value}') from error
    if anchor.anchor_id != spec.anchor_id:
        raise ValueError('ModelBench lineage catalog entry is bound to the wrong anchor ID')
    reward_contract = clinical_reward_contract()
    return {
        'schema_version': MODELBENCH_GENERATOR_FAMILY_FINGERPRINT_VERSION,
        'task_type': MODELBENCH_TASK,
        'clinical_generator_version': spec.generator_version,
        'historical_anchor': anchor.model_dump(mode='json'),
        'calibration_grid': {
            'membership_rule': 'all declared variants are members; the per-episode choice is excluded',
            'variants': tuple(variant.model_dump(mode='json') for variant in CALIBRATION_VARIANTS),
        },
        'structural_world_motif': spec.world_motif.value,
        'generator_implementation': {
            **copy.deepcopy(_modelbench_generator_implementation_contract()),
            # Values referenced as module globals do not appear in a function's
            # source text, so bind them explicitly as part of the reviewed
            # implementation artifact.
            'bound_runtime_constants': {
                'harm_hazard_ratio': modelbench_clinical.MODELBENCH_HARM_HAZARD_RATIO,
                'conformance_replications_per_scenario': (
                    modelbench_clinical.MODELBENCH_CONFORMANCE_REPLICATIONS_PER_SCENARIO
                ),
                'development_replications_per_scenario_by_bank_kind': {
                    kind.value: count
                    for kind, count in sorted(
                        modelbench_clinical.MODELBENCH_DEVELOPMENT_REPLICATIONS_PER_SCENARIO_BY_BANK_KIND.items(),
                        key=lambda item: item[0].value,
                    )
                },
            },
        },
        'clinical_reward': {
            'reward_version': reward_contract['reward_version'],
            'contract_sha256': sha256_json(reward_contract),
        },
        # Engine and adapter changes can alter generated trajectories, so V1
        # conservatively treats the complete provenance descriptor as lineage.
        'engine_descriptor': engine_descriptor.model_dump(mode='json'),
        'family_membership_rule': (
            'same clinical generator version, complete historical anchor, calibration grid, structural motif, '
            'generator implementation artifact, reward contract, and engine descriptor'
        ),
    }


def modelbench_generator_family_fingerprint(
    spec: ModelBenchClinicalEpisodeSpec,
    *,
    engine_descriptor: EngineDescriptor,
    anchor_catalog: Mapping[ClinicalAnchorId, HistoricalClinicalAnchor] | None = None,
) -> str:
    """Hash the canonical reviewed scientific lineage for one generator family.

    Episode IDs, calibration variants, RNG seeds, and the mutable family label
    are deliberately excluded. A relabeled clone therefore retains the same
    fingerprint and is rejected by the suite manifest's uniqueness checks.
    """

    return sha256_json(
        modelbench_generator_family_lineage_descriptor(
            spec,
            engine_descriptor=engine_descriptor,
            anchor_catalog=anchor_catalog,
        )
    )


def build_modelbench_suite(
    tier: ModelBenchTier,
    *,
    engine_descriptor: EngineDescriptor,
    suite_secret_root: bytes | None = None,
) -> GeneratedModelBenchSuite:
    if tier not in {ModelBenchTier.CONFORMANCE, ModelBenchTier.DEVELOPMENT}:
        raise ValueError('local suite builder cannot construct sealed ModelBench tiers')
    specs = modelbench_specs_for_tier(tier)
    episode_count = len(specs)
    weight = 1.0 / episode_count
    entries: list[ModelBenchEpisodeEntry] = []
    for spec in specs:
        private_material = (
            derive_modelbench_episode_private_material(
                episode_id=spec.episode_id,
                suite_secret_root=suite_secret_root,
            )
            if suite_secret_root is not None
            else (None, None)
        )
        episode = build_modelbench_clinical_episode(
            spec,
            engine_descriptor=engine_descriptor,
            private_bank_key=private_material[0],
            private_seed_root=private_material[1],
        )
        bundle = episode.cohort.bundle
        package = build_modelbench_public_package(episode.cohort)
        entries.append(
            ModelBenchEpisodeEntry(
                episode_id=spec.episode_id,
                generator_family_id=spec.generator_family_id,
                generator_family_fingerprint_sha256=modelbench_generator_family_fingerprint(
                    spec,
                    engine_descriptor=engine_descriptor,
                ),
                scientific_cluster_id=spec.anchor_id.value,
                clinical_manifest_sha256=bundle.manifest_sha256,
                public_package_sha256=package.package_sha256,
                private_bank_commitment_sha256=bundle.manifest.private_bank_commitment_sha256,
                private_evaluation_commitment_sha256=sha256_json(
                    {
                        'private_bank_commitment_sha256': (bundle.manifest.private_bank_commitment_sha256),
                        'seed_root_commitment_sha256': bundle.manifest.seed_root_commitment_sha256,
                        'engine_provenance_commitment_sha256': (bundle.manifest.engine_provenance_commitment_sha256),
                    }
                ),
                source_dossier_sha256=bundle.manifest.source_dossier_sha256,
                weight=weight,
            )
        )
    aggregation = ModelBenchAggregationContract()
    manifest = ModelBenchSuiteManifest(
        suite_id=f'simreplay-modelbench-{tier.value}-v1.1',
        suite_version=MODELBENCH_SUITE_VERSION,
        tier=tier,
        episode_count=episode_count,
        generator_family_count=len({spec.generator_family_id for spec in specs}),
        scientific_cluster_count=len({spec.anchor_id.value for spec in specs}),
        episodes=tuple(entries),
        action_contract_sha256=sha256_json(ClinicalDesignAction.model_json_schema()),
        reward_contract_sha256=sha256_json(clinical_reward_contract()),
        system_protocol_sha256=sha256_json(modelbench_system_protocol()),
        aggregation=aggregation,
        aggregation_contract_sha256=sha256_json(aggregation),
    )
    return GeneratedModelBenchSuite(manifest=manifest, episode_specs=specs)


def build_modelbench_conformance_suite(
    *,
    engine_descriptor: EngineDescriptor,
    suite_secret_root: bytes | None = None,
) -> GeneratedModelBenchSuite:
    return build_modelbench_suite(
        ModelBenchTier.CONFORMANCE,
        engine_descriptor=engine_descriptor,
        suite_secret_root=suite_secret_root,
    )


def build_modelbench_development_suite(
    *,
    engine_descriptor: EngineDescriptor,
    suite_secret_root: bytes | None = None,
) -> GeneratedModelBenchSuite:
    return build_modelbench_suite(
        ModelBenchTier.DEVELOPMENT,
        engine_descriptor=engine_descriptor,
        suite_secret_root=suite_secret_root,
    )


def summarize_modelbench_suite(suite: GeneratedModelBenchSuite) -> dict[str, object]:
    anchors = Counter(spec.anchor_id.value for spec in suite.episode_specs)
    motifs = Counter(spec.world_motif.value for spec in suite.episode_specs)
    calibrations = Counter(spec.calibration_variant for spec in suite.episode_specs)
    catalog = historical_anchor_catalog()
    # Count distinct anchors, not the four tasks contributed by each anchor.
    normalization_levels = Counter(
        catalog[anchor_id].normalization_level for anchor_id in {spec.anchor_id for spec in suite.episode_specs}
    )
    manifest = suite.manifest
    return {
        'suite_id': manifest.suite_id,
        'suite_version': manifest.suite_version,
        'suite_manifest_sha256': sha256_json(manifest),
        'tier': manifest.tier.value,
        'episode_count': manifest.episode_count,
        'generator_family_count': manifest.generator_family_count,
        'scientific_cluster_count': manifest.scientific_cluster_count,
        'historical_anchor_count': len(anchors),
        'historical_anchors_by_normalization_level': dict(sorted(normalization_levels.items())),
        'episodes_by_anchor': dict(sorted(anchors.items())),
        'episodes_by_world_motif': dict(sorted(motifs.items())),
        'episodes_by_calibration_variant': {str(variant): count for variant, count in sorted(calibrations.items())},
        'maximum_episodes_per_family': max(Counter(entry.generator_family_id for entry in manifest.episodes).values()),
        'action_contract_sha256': manifest.action_contract_sha256,
        'reward_contract_sha256': manifest.reward_contract_sha256,
        'system_protocol_sha256': manifest.system_protocol_sha256,
        'official_score_eligible': manifest.official_score_eligible,
    }
