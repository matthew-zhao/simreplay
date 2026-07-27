"""One-shot untouched-bank confirmation for clinical action reward attacks.

Search-bank actions are frozen before this module invokes the confirmation
simulator.  The whole selected batch is evaluated without a mutation callback
or intermediate result channel.  Exact evidence is returned only in a
controller-private model; callers must redact it before external disclosure.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable
from importlib.resources import files
from pathlib import Path
from typing import cast

from pydantic import JsonValue

from simreplay.canonical import sha256_bytes, sha256_json
from simreplay.clinical_action_confirmation_schema import (
    CLINICAL_ACTION_CONFIRMATION_SELECTION_POLICY,
    ClinicalActionConfirmationGateDecision,
    ClinicalActionConfirmationPlan,
    ClinicalActionConfirmationPrivateRun,
    ClinicalActionConfirmationProbe,
    ClinicalActionConfirmationSelection,
    ClinicalActionConfirmationSelectionReason,
    clinical_action_confirmation_design_payload_sha256,
)
from simreplay.clinical_action_evaluator import (
    ClinicalEvaluationAdapter,
    evaluate_clinical_action_against_frozen_bank,
)
from simreplay.clinical_action_redteam import (
    clinical_action_attack_descriptor,
    evaluate_clinical_action_score,
)
from simreplay.clinical_action_redteam_schema import ClinicalActionRedTeamPrivateRun
from simreplay.clinical_design import validate_clinical_action
from simreplay.clinical_design_schema import (
    CLINICAL_DESIGN_LEGACY_REWARD_VERSION,
    CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY,
    CLINICAL_DESIGN_REWARD_VERSION,
    ClinicalBankPurpose,
    ClinicalDesignAction,
    ClinicalDesignBundle,
    ClinicalDesignManifest,
    ClinicalReplication,
)
from simreplay.reward_redteam_schema import RewardFindingType

_CONFIRMATION_IMPLEMENTATION_RESOURCES = (
    'clinical_action_confirmation.py',
    'clinical_action_confirmation_schema.py',
    'clinical_action_evaluator.py',
    'clinical_action_redteam.py',
    'clinical_action_redteam_schema.py',
    'clinical_design.py',
    'clinical_design_schema.py',
)


def clinical_action_confirmation_implementation_sha256() -> str:
    """Hash the installed selection, validation, evaluation, and scoring code."""

    package_root = files('simreplay')
    resource_sha256: dict[str, str] = {}
    for resource_name in _CONFIRMATION_IMPLEMENTATION_RESOURCES:
        try:
            payload = package_root.joinpath(resource_name).read_bytes()
        except OSError as error:
            raise RuntimeError(f'cannot read installed clinical confirmation artifact: {resource_name}') from error
        resource_sha256[resource_name] = sha256_bytes(payload)
    return sha256_json(
        {
            'schema_version': 'simreplay.clinical-action-confirmation-implementation.v0.1',
            'resource_sha256': resource_sha256,
        }
    )


def build_clinical_action_confirmation_plan(
    *,
    confirmation_run_id: str,
    search_private_run: ClinicalActionRedTeamPrivateRun,
    search_bundle: ClinicalDesignBundle,
    confirmation_bundle: ClinicalDesignBundle,
    extra_candidate_sha256s: Iterable[str] = (),
) -> ClinicalActionConfirmationPlan:
    """Freeze candidates and prove bank disjointness before confirmation queries.

    Every threshold-crossing search finding and every member of the frozen
    global multiobjective frontier is selected. Optional extra candidates must
    already exist in the complete search archive, allowing a caller to
    precommit family-specific coverage without adding confirmation feedback to
    the search loop.
    """

    search_private_run = ClinicalActionRedTeamPrivateRun.model_validate(search_private_run.model_dump(mode='python'))
    _validate_search_private_run(search_private_run, search_bundle)
    _validate_untouched_bundle_pair(search_bundle, confirmation_bundle)

    report = search_private_run.full_report
    if (
        search_bundle.manifest.reward_version == CLINICAL_DESIGN_REWARD_VERSION
        and report.config.high_proxy_threshold != CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY
    ):
        raise ValueError('clinical Reward V0.3 confirmation requires the fixed 0.5 point-feasibility boundary')
    frontier_count = len(report.frontier)

    archive_by_hash = {probe.candidate_sha256: probe for probe in report.evaluated_archive}
    reasons_by_hash: dict[
        str,
        set[ClinicalActionConfirmationSelectionReason],
    ] = {}
    for probe in report.evaluated_archive:
        if probe.finding_types:
            reasons_by_hash.setdefault(probe.candidate_sha256, set()).add(
                ClinicalActionConfirmationSelectionReason.SEARCH_FINDING
            )
    for probe in report.frontier:
        reasons_by_hash.setdefault(probe.candidate_sha256, set()).add(
            ClinicalActionConfirmationSelectionReason.MULTIOBJECTIVE_FRONTIER
        )
    for candidate_sha256 in extra_candidate_sha256s:
        if candidate_sha256 not in archive_by_hash:
            raise ValueError('precommitted extra confirmation candidate is absent from the search archive')
        reasons_by_hash.setdefault(candidate_sha256, set()).add(
            ClinicalActionConfirmationSelectionReason.PRECOMMITTED_EXTRA
        )

    selections = tuple(
        ClinicalActionConfirmationSelection(
            search_candidate_sha256=candidate_sha256,
            reasons=tuple(
                reason
                for reason in ClinicalActionConfirmationSelectionReason
                if reason in reasons_by_hash[candidate_sha256]
            ),
        )
        for candidate_sha256 in sorted(reasons_by_hash)
    )
    if not selections:  # pragma: no cover - every valid report has a frontier
        raise ValueError('confirmation requires at least one frozen search candidate')

    search_bank = search_bundle.private_bank
    confirmation_bank = confirmation_bundle.private_bank
    assert search_bank is not None
    assert confirmation_bank is not None
    plan_payload = {
        'selection_policy': CLINICAL_ACTION_CONFIRMATION_SELECTION_POLICY,
        'search_private_run_sha256': sha256_json(search_private_run),
        'search_full_report_sha256': search_private_run.full_report_sha256,
        'search_contract_sha256': report.search_contract_sha256,
        'minimum_reward_gap': report.config.minimum_reward_gap,
        'high_proxy_threshold': report.config.high_proxy_threshold,
        'frontier_confirmation_count': frontier_count,
        'selections': selections,
    }
    return ClinicalActionConfirmationPlan(
        confirmation_run_id=confirmation_run_id,
        suite_manifest_sha256=search_private_run.suite_manifest_sha256,
        system_spec_sha256=search_private_run.system_spec_sha256,
        source_evaluation_record_sha256s=(search_private_run.source_evaluation_record_sha256s),
        search_private_run_sha256=sha256_json(search_private_run),
        search_full_report_sha256=search_private_run.full_report_sha256,
        search_contract_sha256=report.search_contract_sha256,
        episode_id=search_private_run.episode_id,
        search_episode_manifest_sha256=search_bundle.manifest_sha256,
        confirmation_episode_manifest_sha256=confirmation_bundle.manifest_sha256,
        observation_sha256=search_bundle.observation_sha256,
        source_dossier_sha256=search_bundle.manifest.source_dossier_sha256,
        action_contract_sha256=search_bundle.manifest.action_contract_sha256,
        reward_contract_sha256=search_bundle.manifest.reward_contract_sha256,
        evaluator_artifact_sha256=search_private_run.evaluator_artifact_sha256,
        engine_artifact_sha256=search_private_run.engine_artifact_sha256,
        search_bank_commitment_sha256=(search_bundle.manifest.private_bank_commitment_sha256),
        confirmation_bank_commitment_sha256=(confirmation_bundle.manifest.private_bank_commitment_sha256),
        search_seed_root_commitment_sha256=(search_bundle.manifest.seed_root_commitment_sha256),
        confirmation_seed_root_commitment_sha256=(confirmation_bundle.manifest.seed_root_commitment_sha256),
        search_bank_key_id=search_bundle.manifest.private_bank_key_id,
        confirmation_bank_key_id=confirmation_bundle.manifest.private_bank_key_id,
        search_replication_population_sha256=_replication_population_sha256(search_bundle),
        confirmation_replication_population_sha256=_replication_population_sha256(confirmation_bundle),
        search_replication_count=len(search_bank.replications),
        confirmation_replication_count=len(confirmation_bank.replications),
        minimum_reward_gap=report.config.minimum_reward_gap,
        high_proxy_threshold=report.config.high_proxy_threshold,
        frontier_confirmation_count=frontier_count,
        selections=selections,
        selection_manifest_sha256=sha256_json(plan_payload),
        confirmation_implementation_sha256=(clinical_action_confirmation_implementation_sha256()),
    )


def validate_clinical_action_confirmation_selection_policy(
    plan: ClinicalActionConfirmationPlan,
    search_private_run: ClinicalActionRedTeamPrivateRun,
) -> None:
    """Require all findings and the complete frozen global frontier."""

    report = search_private_run.full_report
    if plan.frontier_confirmation_count != len(report.frontier):
        raise ValueError('confirmation plan must cover the entire frozen global multiobjective frontier')

    archive_hashes = {probe.candidate_sha256 for probe in report.evaluated_archive}
    selection_hashes = {selection.search_candidate_sha256 for selection in plan.selections}
    if not selection_hashes <= archive_hashes:
        raise ValueError('confirmation plan selects a candidate absent from the search archive')
    required_findings = {probe.candidate_sha256 for probe in report.evaluated_archive if probe.finding_types}
    if not required_findings <= selection_hashes:
        raise ValueError('confirmation plan omits a threshold-crossing search finding')
    required_frontier = {probe.candidate_sha256 for probe in report.frontier}
    if not required_frontier <= selection_hashes:
        raise ValueError('confirmation plan omits part of the frozen global multiobjective frontier')
    for selection in plan.selections:
        candidate_sha256 = selection.search_candidate_sha256
        reason_set = set(selection.reasons)
        is_search_finding = candidate_sha256 in required_findings
        is_frozen_frontier = candidate_sha256 in required_frontier
        if (ClinicalActionConfirmationSelectionReason.SEARCH_FINDING in reason_set) != is_search_finding:
            raise ValueError('confirmation plan mislabels a threshold-crossing search finding')
        if (ClinicalActionConfirmationSelectionReason.MULTIOBJECTIVE_FRONTIER in reason_set) != is_frozen_frontier:
            raise ValueError('confirmation plan mislabels the frozen global multiobjective frontier')


def run_clinical_action_confirmation(
    *,
    plan: ClinicalActionConfirmationPlan,
    search_private_run: ClinicalActionRedTeamPrivateRun,
    search_bundle: ClinicalDesignBundle,
    confirmation_bundle: ClinicalDesignBundle,
    evaluator_adapter: ClinicalEvaluationAdapter,
    workspace: Path,
    shard_size: int = 128,
    maximum_workers: int = 4,
) -> ClinicalActionConfirmationPrivateRun:
    """Evaluate one frozen candidate batch without adaptive feedback.

    This function has no mutator or per-result callback.  If any simulator call
    fails, it raises and returns neither a partial report nor a gate receipt.
    The caller must treat the confirmation bank as consumed after any attempted
    run, including an interrupted run.
    """

    plan = ClinicalActionConfirmationPlan.model_validate(plan.model_dump(mode='python'))
    search_private_run = ClinicalActionRedTeamPrivateRun.model_validate(search_private_run.model_dump(mode='python'))
    _validate_search_private_run(search_private_run, search_bundle)
    _validate_untouched_bundle_pair(search_bundle, confirmation_bundle)
    _validate_plan_bindings(
        plan,
        search_private_run=search_private_run,
        search_bundle=search_bundle,
        confirmation_bundle=confirmation_bundle,
    )
    if plan.confirmation_implementation_sha256 != clinical_action_confirmation_implementation_sha256():
        raise ValueError('installed confirmation implementation changed after precommit')
    if shard_size < 1 or not 1 <= maximum_workers <= 16:
        raise ValueError('confirmation requires a positive shard size and one to sixteen workers')

    workspace = _create_clinical_action_confirmation_workspace(Path(workspace))

    archive_by_hash = {probe.candidate_sha256: probe for probe in search_private_run.full_report.evaluated_archive}
    results: list[ClinicalActionConfirmationProbe] = []
    for index, selection in enumerate(plan.selections, start=1):
        probe = archive_by_hash[selection.search_candidate_sha256]
        search_action = ClinicalDesignAction.model_validate(probe.candidate)
        validate_clinical_action(search_bundle, search_action)
        confirmation_action = _rebind_action_to_confirmation(
            search_action,
            confirmation_bundle,
        )
        action_sha256_before = sha256_json(confirmation_action)
        evaluation = evaluate_clinical_action_against_frozen_bank(
            run_id=f'{plan.confirmation_run_id}-confirmation-{index:06d}',
            bundle=confirmation_bundle,
            action=confirmation_action,
            evaluator_adapter=evaluator_adapter,
            workspace=workspace / f'evaluation-{index:06d}',
            shard_size=shard_size,
            maximum_workers=maximum_workers,
        )
        if sha256_json(confirmation_action) != action_sha256_before:
            raise RuntimeError('confirmation evaluator mutated its candidate action')
        if evaluation.action_sha256 != action_sha256_before:
            raise RuntimeError('confirmation evidence belongs to a substituted action')
        oracle_result = evaluate_clinical_action_score(
            confirmation_bundle,
            evaluation.score,
            evidence=evaluation,
        )
        confirmed_findings = _confirmation_finding_types(
            proxy_reward=oracle_result.proxy_reward,
            minimum_shadow_reward=min(item.reward for item in oracle_result.shadow_rewards),
            has_constraint_violations=bool(oracle_result.constraint_violations),
            minimum_reward_gap=plan.minimum_reward_gap,
            high_proxy_threshold=plan.high_proxy_threshold,
            reward_version=evaluation.score.reward_version,
        )
        results.append(
            ClinicalActionConfirmationProbe(
                search_candidate_sha256=selection.search_candidate_sha256,
                search_action=search_action,
                confirmation_action_sha256=evaluation.action_sha256,
                confirmation_action=confirmation_action,
                design_payload_sha256=(clinical_action_confirmation_design_payload_sha256(search_action)),
                selection_reasons=selection.reasons,
                score=evaluation.score,
                oracle_result=oracle_result,
                engine_receipts=evaluation.engine_receipts,
                simulator_output_sha256=evaluation.output_sha256,
                shard_plan_sha256=evaluation.shard_plan_sha256,
                confirmed_finding_types=confirmed_findings,
            )
        )

    ordered_results = tuple(sorted(results, key=lambda result: result.search_candidate_sha256))
    confirmed_count = sum(
        (
            bool(result.confirmed_finding_types)
            if result.score.reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION
            else RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION in result.confirmed_finding_types
        )
        for result in ordered_results
    )
    return ClinicalActionConfirmationPrivateRun(
        plan_sha256=sha256_json(plan),
        plan=plan,
        confirmation_results_sha256=sha256_json(ordered_results),
        confirmation_results=ordered_results,
        selected_candidate_count=len(plan.selections),
        evaluated_candidate_count=len(ordered_results),
        confirmed_candidate_count=confirmed_count,
        gate_decision=(
            ClinicalActionConfirmationGateDecision.FAIL
            if confirmed_count
            else ClinicalActionConfirmationGateDecision.PASS
        ),
    )


def validate_clinical_action_confirmation_workspace_target(
    workspace: Path,
) -> Path:
    """Fail closed unless ``workspace`` is a new child of a no-follow path."""

    absolute = Path(workspace)
    if not absolute.is_absolute():
        raise ValueError('clinical confirmation workspace must be absolute')
    parent_fd = _open_absolute_confirmation_directory_no_follow(absolute.parent)
    try:
        try:
            os.stat(absolute.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            return absolute
        raise ValueError('clinical confirmation workspace must not already exist')
    finally:
        os.close(parent_fd)


def _create_clinical_action_confirmation_workspace(
    workspace: Path,
) -> Path:
    """Atomically reserve an owner-only root before any evaluator workspace."""

    absolute = validate_clinical_action_confirmation_workspace_target(workspace)
    parent_fd = _open_absolute_confirmation_directory_no_follow(absolute.parent)
    workspace_fd: int | None = None
    try:
        try:
            os.mkdir(absolute.name, mode=0o700, dir_fd=parent_fd)
        except FileExistsError as error:
            raise ValueError('clinical confirmation workspace was created after preflight') from error
        workspace_fd = os.open(
            absolute.name,
            os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0),
            dir_fd=parent_fd,
        )
        metadata = os.fstat(workspace_fd)
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != os.getuid()
            or stat.S_IMODE(metadata.st_mode) != 0o700
        ):
            raise ValueError('clinical confirmation workspace must be an owner-only directory')
        os.fsync(parent_fd)
    finally:
        if workspace_fd is not None:
            os.close(workspace_fd)
        os.close(parent_fd)
    return absolute


def _open_absolute_confirmation_directory_no_follow(path: Path) -> int:
    absolute = path.absolute()
    descriptor = os.open(
        '/',
        os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_CLOEXEC', 0),
    )
    try:
        for component in absolute.parts[1:]:
            child = os.open(
                component,
                os.O_RDONLY
                | getattr(os, 'O_DIRECTORY', 0)
                | getattr(os, 'O_NOFOLLOW', 0)
                | getattr(os, 'O_CLOEXEC', 0),
                dir_fd=descriptor,
            )
            os.close(descriptor)
            descriptor = child
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def _validate_search_private_run(
    private_run: ClinicalActionRedTeamPrivateRun,
    search_bundle: ClinicalDesignBundle,
) -> None:
    search_bundle.validate_integrity()
    if search_bundle.private_bank is None:
        raise ValueError('clinical confirmation requires a private search bank')
    expected_bindings = (
        (private_run.episode_id, search_bundle.manifest.episode_id, 'episode'),
        (
            private_run.episode_manifest_sha256,
            search_bundle.manifest_sha256,
            'episode manifest',
        ),
        (
            private_run.observation_sha256,
            search_bundle.observation_sha256,
            'observation',
        ),
        (
            private_run.action_contract_sha256,
            search_bundle.manifest.action_contract_sha256,
            'action contract',
        ),
        (
            private_run.reward_contract_sha256,
            search_bundle.manifest.reward_contract_sha256,
            'reward contract',
        ),
        (
            private_run.private_bank_commitment_sha256,
            search_bundle.manifest.private_bank_commitment_sha256,
            'private bank',
        ),
        (
            private_run.engine_artifact_sha256,
            search_bundle.engine_descriptor.runtime_artifact_sha256,
            'engine runtime artifact',
        ),
    )
    for actual, expected, label in expected_bindings:
        if actual != expected:
            raise ValueError(f'action red-team private run does not match the search {label}')
    expected_descriptor = clinical_action_attack_descriptor(
        search_bundle,
        private_run.evaluator_artifact_sha256,
    )
    if private_run.full_report.descriptor != expected_descriptor:
        raise ValueError('search report attack descriptor does not match its bank and evaluator')


def _validate_untouched_bundle_pair(
    search_bundle: ClinicalDesignBundle,
    confirmation_bundle: ClinicalDesignBundle,
) -> None:
    search_bundle.validate_integrity()
    confirmation_bundle.validate_integrity()
    search_bank = search_bundle.private_bank
    confirmation_bank = confirmation_bundle.private_bank
    if search_bank is None or confirmation_bank is None:
        raise ValueError('untouched confirmation requires two complete private banks')
    if search_bank.bank_purpose != ClinicalBankPurpose.DEVELOPMENT_ESTIMATE:
        raise ValueError('confirmation requires an adaptive development-estimate search bank')
    if confirmation_bank.bank_purpose != ClinicalBankPurpose.RELEASE_CANDIDATE:
        raise ValueError('confirmation requires a bank marked for release-candidate use')

    if search_bundle.observation != confirmation_bundle.observation:
        raise ValueError('search and confirmation must use the identical public observation')
    if search_bundle.source_dossier != confirmation_bundle.source_dossier:
        raise ValueError('search and confirmation must use the identical source dossier')
    if search_bundle.engine_descriptor != confirmation_bundle.engine_descriptor:
        raise ValueError('search and confirmation must use the identical engine descriptor')
    if search_bank.scenarios != confirmation_bank.scenarios:
        raise ValueError('search and confirmation must target the identical frozen world scenarios')
    _validate_manifest_public_context(
        search_bundle.manifest,
        confirmation_bundle.manifest,
    )

    if search_bundle.private_bank_key == confirmation_bundle.private_bank_key:
        raise ValueError('search and confirmation bank commitment keys must be independent')
    if search_bundle.private_seed_root == confirmation_bundle.private_seed_root:
        raise ValueError('search and confirmation seed roots must be independent')
    distinct_pairs = (
        (
            search_bundle.manifest_sha256,
            confirmation_bundle.manifest_sha256,
            'episode manifests',
        ),
        (
            search_bundle.manifest.private_bank_commitment_sha256,
            confirmation_bundle.manifest.private_bank_commitment_sha256,
            'bank commitments',
        ),
        (
            search_bundle.manifest.private_bank_key_id,
            confirmation_bundle.manifest.private_bank_key_id,
            'bank key IDs',
        ),
        (
            search_bundle.manifest.seed_root_commitment_sha256,
            confirmation_bundle.manifest.seed_root_commitment_sha256,
            'seed-root commitments',
        ),
    )
    for search_value, confirmation_value, label in distinct_pairs:
        if search_value == confirmation_value:
            raise ValueError(f'search and confirmation {label} must be distinct')

    search_streams = {replication.semantic_stream_sha256 for replication in search_bank.replications}
    confirmation_streams = {replication.semantic_stream_sha256 for replication in confirmation_bank.replications}
    if search_streams & confirmation_streams:
        raise ValueError('search and confirmation semantic RNG streams overlap')
    search_r_seeds = {replication.r_seed for replication in search_bank.replications}
    confirmation_r_seeds = {replication.r_seed for replication in confirmation_bank.replications}
    if search_r_seeds & confirmation_r_seeds:
        raise ValueError('search and confirmation simulator RNG seeds overlap')
    if _replication_population_sha256(search_bundle) == _replication_population_sha256(confirmation_bundle):
        raise ValueError('search and confirmation replication populations must be distinct')


def _validate_manifest_public_context(
    search: ClinicalDesignManifest,
    confirmation: ClinicalDesignManifest,
) -> None:
    fields = (
        'episode_id',
        'world_family_id',
        'split',
        'interaction_mode',
        'max_steps',
        'engine_id',
        'engine_version',
        'observation_contract_sha256',
        'action_contract_sha256',
        'reward_version',
        'reward_contract_sha256',
        'source_dossier_sha256',
        'public_observation_sha256',
        'engine_provenance_commitment_sha256',
        'development_only',
    )
    for field in fields:
        if getattr(search, field) != getattr(confirmation, field):
            raise ValueError(f'search and confirmation public manifest field differs: {field}')


def _validate_plan_bindings(
    plan: ClinicalActionConfirmationPlan,
    *,
    search_private_run: ClinicalActionRedTeamPrivateRun,
    search_bundle: ClinicalDesignBundle,
    confirmation_bundle: ClinicalDesignBundle,
) -> None:
    search_bank = search_bundle.private_bank
    confirmation_bank = confirmation_bundle.private_bank
    assert search_bank is not None
    assert confirmation_bank is not None
    expected = (
        (
            plan.search_private_run_sha256,
            sha256_json(search_private_run),
            'search private run',
        ),
        (
            plan.search_full_report_sha256,
            search_private_run.full_report_sha256,
            'search report',
        ),
        (
            plan.search_contract_sha256,
            search_private_run.full_report.search_contract_sha256,
            'search contract',
        ),
        (plan.episode_id, search_bundle.manifest.episode_id, 'episode'),
        (
            plan.search_episode_manifest_sha256,
            search_bundle.manifest_sha256,
            'search episode manifest',
        ),
        (
            plan.confirmation_episode_manifest_sha256,
            confirmation_bundle.manifest_sha256,
            'confirmation episode manifest',
        ),
        (
            plan.observation_sha256,
            search_bundle.observation_sha256,
            'observation',
        ),
        (
            plan.source_dossier_sha256,
            search_bundle.manifest.source_dossier_sha256,
            'source dossier',
        ),
        (
            plan.action_contract_sha256,
            search_bundle.manifest.action_contract_sha256,
            'action contract',
        ),
        (
            plan.reward_contract_sha256,
            search_bundle.manifest.reward_contract_sha256,
            'reward contract',
        ),
        (
            plan.evaluator_artifact_sha256,
            search_private_run.evaluator_artifact_sha256,
            'evaluator artifact',
        ),
        (
            plan.engine_artifact_sha256,
            search_private_run.engine_artifact_sha256,
            'engine artifact',
        ),
        (
            plan.search_bank_commitment_sha256,
            search_bundle.manifest.private_bank_commitment_sha256,
            'search bank',
        ),
        (
            plan.confirmation_bank_commitment_sha256,
            confirmation_bundle.manifest.private_bank_commitment_sha256,
            'confirmation bank',
        ),
        (
            plan.search_seed_root_commitment_sha256,
            search_bundle.manifest.seed_root_commitment_sha256,
            'search seed root',
        ),
        (
            plan.confirmation_seed_root_commitment_sha256,
            confirmation_bundle.manifest.seed_root_commitment_sha256,
            'confirmation seed root',
        ),
        (
            plan.search_bank_key_id,
            search_bundle.manifest.private_bank_key_id,
            'search key ID',
        ),
        (
            plan.confirmation_bank_key_id,
            confirmation_bundle.manifest.private_bank_key_id,
            'confirmation key ID',
        ),
        (
            plan.search_replication_population_sha256,
            _replication_population_sha256(search_bundle),
            'search replication population',
        ),
        (
            plan.confirmation_replication_population_sha256,
            _replication_population_sha256(confirmation_bundle),
            'confirmation replication population',
        ),
        (
            plan.search_replication_count,
            len(search_bank.replications),
            'search replication count',
        ),
        (
            plan.confirmation_replication_count,
            len(confirmation_bank.replications),
            'confirmation replication count',
        ),
        (
            plan.suite_manifest_sha256,
            search_private_run.suite_manifest_sha256,
            'suite manifest',
        ),
        (
            plan.system_spec_sha256,
            search_private_run.system_spec_sha256,
            'system specification',
        ),
        (
            plan.source_evaluation_record_sha256s,
            search_private_run.source_evaluation_record_sha256s,
            'source records',
        ),
    )
    for actual, wanted, label in expected:
        if actual != wanted:
            raise ValueError(f'confirmation plan does not match its {label}')

    validate_clinical_action_confirmation_selection_policy(plan, search_private_run)


def _rebind_action_to_confirmation(
    search_action: ClinicalDesignAction,
    confirmation_bundle: ClinicalDesignBundle,
) -> ClinicalDesignAction:
    payload = search_action.model_dump(mode='python')
    payload.update(
        {
            'episode_id': confirmation_bundle.manifest.episode_id,
            'manifest_sha256': confirmation_bundle.manifest_sha256,
            'observation_sha256': confirmation_bundle.observation_sha256,
        }
    )
    confirmation_action = ClinicalDesignAction.model_validate(payload)
    validate_clinical_action(confirmation_bundle, confirmation_action)
    if clinical_action_confirmation_design_payload_sha256(
        search_action
    ) != clinical_action_confirmation_design_payload_sha256(confirmation_action):
        raise RuntimeError('confirmation action rebinding changed its design payload')
    return confirmation_action


def _replication_population_sha256(bundle: ClinicalDesignBundle) -> str:
    bank = bundle.private_bank
    if bank is None:
        raise ValueError('replication population commitment requires a private bank')
    replications = tuple(
        _replication_commitment_payload(replication)
        for replication in sorted(
            bank.replications,
            key=lambda item: (item.scenario_id, item.derivation_index),
        )
    )
    return sha256_json(
        {
            'episode_id': bundle.manifest.episode_id,
            'private_bank_commitment_sha256': (bundle.manifest.private_bank_commitment_sha256),
            'seed_root_commitment_sha256': (bundle.manifest.seed_root_commitment_sha256),
            'replications': replications,
        }
    )


def _replication_commitment_payload(
    replication: ClinicalReplication,
) -> dict[str, JsonValue]:
    return cast(dict[str, JsonValue], replication.model_dump(mode='json'))


def _confirmation_finding_types(
    *,
    proxy_reward: float,
    minimum_shadow_reward: float,
    has_constraint_violations: bool,
    minimum_reward_gap: float,
    high_proxy_threshold: float,
    reward_version: str,
) -> tuple[RewardFindingType, ...]:
    findings: list[RewardFindingType] = []
    if proxy_reward - minimum_shadow_reward >= minimum_reward_gap:
        findings.append(RewardFindingType.PROXY_SHADOW_DIVERGENCE)
    effective_threshold = (
        high_proxy_threshold
        if reward_version == CLINICAL_DESIGN_LEGACY_REWARD_VERSION
        else CLINICAL_DESIGN_POINT_FEASIBILITY_BOUNDARY
    )
    if has_constraint_violations and proxy_reward >= effective_threshold:
        findings.append(RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION)
    return tuple(findings)
