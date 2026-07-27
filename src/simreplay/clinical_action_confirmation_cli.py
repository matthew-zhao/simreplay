"""Operational orchestration for one-shot clinical action confirmation.

This module keeps the high-risk command-line workflow small and testable:

* preflight reconstructs an exact plan and emits only candidate-free
  commitments for an external witness, without persistence or queries;
* preparation reconstructs the same plan and search-ledger reference, rejects
  drift from either externally witnessed hash, and only then persists the
  immutable plan;
* execution reconstructs and validates that exact plan before the store burns
  the confirmation bank and dispatches the first simulator query.

The 256-bit confirmation root is read from an owner-only regular file and is
never persisted by SimReplay.  Bank and seed material are domain-separated by
the ModelBench private-material derivation contract.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from simreplay.canonical import sha256_json
from simreplay.clinical_action_confirmation import (
    build_clinical_action_confirmation_plan,
    validate_clinical_action_confirmation_workspace_target,
)
from simreplay.clinical_action_confirmation_schema import (
    ClinicalActionConfirmationGateReceipt,
    ClinicalActionConfirmationPlan,
    ClinicalActionConfirmationSelectionReason,
)
from simreplay.clinical_action_confirmation_store import (
    ClinicalActionConfirmationControllerStore,
    ClinicalActionConfirmationPlanWitnessAttestation,
    ClinicalActionConfirmationPlanWitnessRequest,
    ClinicalActionConfirmationSearchRunReference,
    ClinicalActionConfirmationStoreSummary,
    build_clinical_action_confirmation_plan_witness_request,
    build_clinical_action_confirmation_search_reference,
    execute_clinical_action_confirmation_once,
    initialize_clinical_action_confirmation_store,
    open_clinical_action_confirmation_store,
)
from simreplay.clinical_action_evaluator import ClinicalEvaluationAdapter
from simreplay.clinical_action_redteam_schema import ClinicalActionRedTeamPrivateRun
from simreplay.clinical_action_redteam_store import (
    ClinicalActionRedTeamControllerStore,
    open_clinical_action_redteam_store,
)
from simreplay.clinical_design_schema import (
    ClinicalBankPurpose,
    ClinicalDesignBundle,
)
from simreplay.modelbench_clinical import (
    build_modelbench_clinical_episode,
    derive_modelbench_episode_private_material,
)
from simreplay.modelbench_private import (
    read_owner_only_modelbench_suite_root,
    require_distinct_modelbench_roots,
)
from simreplay.modelbench_results import (
    ModelBenchResultStore,
    open_modelbench_result_store,
)
from simreplay.modelbench_schema import ModelBenchRunStatus, ModelBenchTier
from simreplay.modelbench_suite import build_modelbench_suite
from simreplay.schema import EngineDescriptor

_CONFIRMATION_ROOT_BYTES = 32


@dataclass(frozen=True, slots=True)
class _ConfirmationContext:
    result_store: ModelBenchResultStore
    search_store: ClinicalActionRedTeamControllerStore
    search_private_run: ClinicalActionRedTeamPrivateRun
    search_bundle: ClinicalDesignBundle
    confirmation_bundle: ClinicalDesignBundle


def preflight_clinical_action_confirmation(
    *,
    result_directory: Path,
    search_controller_directory: Path,
    search_run_id: str,
    expected_search_private_run_sha256: str,
    source_suite_secret_root_file: Path | None = None,
    search_secret_root_file: Path,
    confirmation_secret_root_file: Path,
    confirmation_run_id: str,
    engine_descriptor: EngineDescriptor,
) -> ClinicalActionConfirmationPlanWitnessRequest:
    """Return candidate-free commitments for external witnessing.

    This reconstructs the same private plan used by preparation but does not
    initialize a confirmation store, persist an artifact, consume a bank, or
    dispatch a simulator query.
    """

    _context, plan, reference = _reconstruct_confirmation_plan(
        result_directory=result_directory,
        search_controller_directory=search_controller_directory,
        search_run_id=search_run_id,
        expected_search_private_run_sha256=expected_search_private_run_sha256,
        source_suite_secret_root_file=source_suite_secret_root_file,
        search_secret_root_file=search_secret_root_file,
        confirmation_secret_root_file=confirmation_secret_root_file,
        confirmation_run_id=confirmation_run_id,
        engine_descriptor=engine_descriptor,
    )
    return build_clinical_action_confirmation_plan_witness_request(
        plan=plan,
        search_reference=reference,
    )


def prepare_clinical_action_confirmation(
    *,
    result_directory: Path,
    search_controller_directory: Path,
    search_run_id: str,
    expected_search_private_run_sha256: str,
    expected_plan_sha256: str,
    expected_search_reference_sha256: str,
    confirmation_controller_directory: Path,
    source_suite_secret_root_file: Path | None = None,
    search_secret_root_file: Path,
    confirmation_secret_root_file: Path,
    confirmation_run_id: str,
    confirmation_store_id: str,
    witness_attestation_id: str,
    witness_id: str,
    operator_id: str,
    external_witness_artifact_sha256: str,
    witness_attested_at: datetime,
    engine_descriptor: EngineDescriptor,
) -> ClinicalActionConfirmationStoreSummary:
    """Persist an externally witnessed untouched-bank confirmation plan."""

    context, plan, reference = _reconstruct_confirmation_plan(
        result_directory=result_directory,
        search_controller_directory=search_controller_directory,
        search_run_id=search_run_id,
        expected_search_private_run_sha256=expected_search_private_run_sha256,
        source_suite_secret_root_file=source_suite_secret_root_file,
        search_secret_root_file=search_secret_root_file,
        confirmation_secret_root_file=confirmation_secret_root_file,
        confirmation_run_id=confirmation_run_id,
        engine_descriptor=engine_descriptor,
    )
    _require_canonical_sha256(expected_plan_sha256, label='expected witnessed plan')
    _require_canonical_sha256(
        expected_search_reference_sha256,
        label='expected witnessed search reference',
    )
    actual_plan_sha256 = sha256_json(plan)
    if actual_plan_sha256 != expected_plan_sha256:
        raise ValueError(
            'reconstructed confirmation plan does not match the externally witnessed expected plan SHA-256'
        )
    actual_search_reference_sha256 = sha256_json(reference)
    if actual_search_reference_sha256 != expected_search_reference_sha256:
        raise ValueError(
            'reconstructed search reference does not match the externally witnessed expected search-reference SHA-256'
        )
    witness = ClinicalActionConfirmationPlanWitnessAttestation(
        attestation_id=witness_attestation_id,
        witness_id=witness_id,
        operator_id=operator_id,
        plan_sha256=expected_plan_sha256,
        search_reference_sha256=expected_search_reference_sha256,
        search_private_run_sha256=expected_search_private_run_sha256,
        confirmation_bank_commitment_sha256=(plan.confirmation_bank_commitment_sha256),
        external_witness_artifact_sha256=external_witness_artifact_sha256,
        attested_at=witness_attested_at,
    )
    store = initialize_clinical_action_confirmation_store(
        confirmation_controller_directory.expanduser().absolute(),
        store_id=confirmation_store_id,
        plan=plan,
        plan_witness=witness,
        search_reference=reference,
        search_store=context.search_store,
    )
    return store.summary()


def _reconstruct_confirmation_plan(
    *,
    result_directory: Path,
    search_controller_directory: Path,
    search_run_id: str,
    expected_search_private_run_sha256: str,
    source_suite_secret_root_file: Path | None = None,
    search_secret_root_file: Path,
    confirmation_secret_root_file: Path,
    confirmation_run_id: str,
    engine_descriptor: EngineDescriptor,
) -> tuple[
    _ConfirmationContext,
    ClinicalActionConfirmationPlan,
    ClinicalActionConfirmationSearchRunReference,
]:
    context = _load_confirmation_context(
        result_directory=result_directory,
        search_controller_directory=search_controller_directory,
        search_run_id=search_run_id,
        expected_search_private_run_sha256=expected_search_private_run_sha256,
        source_suite_secret_root_file=source_suite_secret_root_file,
        search_secret_root_file=search_secret_root_file,
        confirmation_secret_root_file=confirmation_secret_root_file,
        engine_descriptor=engine_descriptor,
    )
    plan = build_clinical_action_confirmation_plan(
        confirmation_run_id=confirmation_run_id,
        search_private_run=context.search_private_run,
        search_bundle=context.search_bundle,
        confirmation_bundle=context.confirmation_bundle,
    )
    reference = build_clinical_action_confirmation_search_reference(
        context.search_store,
        search_run_id=search_run_id,
        expected_search_private_run_sha256=expected_search_private_run_sha256,
    )
    return context, plan, reference


def execute_prepared_clinical_action_confirmation(
    *,
    result_directory: Path,
    search_controller_directory: Path,
    search_run_id: str,
    expected_search_private_run_sha256: str,
    confirmation_controller_directory: Path,
    source_suite_secret_root_file: Path | None = None,
    search_secret_root_file: Path,
    confirmation_secret_root_file: Path,
    evaluator_adapter: ClinicalEvaluationAdapter,
    engine_descriptor: EngineDescriptor,
    workspace: Path,
    shard_size: int = 128,
    maximum_workers: int = 4,
) -> ClinicalActionConfirmationGateReceipt:
    """Validate exact prepared bindings, burn the bank, and execute once."""

    store = open_clinical_action_confirmation_store(confirmation_controller_directory.expanduser().absolute())
    if store.summary().lifecycle_state != 'prepared':
        raise ValueError('confirmation execution requires a prepared, never-consumed controller store')
    context = _load_confirmation_context(
        result_directory=result_directory,
        search_controller_directory=search_controller_directory,
        search_run_id=search_run_id,
        expected_search_private_run_sha256=expected_search_private_run_sha256,
        source_suite_secret_root_file=source_suite_secret_root_file,
        search_secret_root_file=search_secret_root_file,
        confirmation_secret_root_file=confirmation_secret_root_file,
        engine_descriptor=engine_descriptor,
    )
    plan = store.load_plan()
    _validate_reconstructed_plan(
        plan=plan,
        store=store,
        context=context,
        search_run_id=search_run_id,
        expected_search_private_run_sha256=expected_search_private_run_sha256,
    )
    private_workspace = validate_clinical_action_confirmation_workspace_target(workspace.expanduser().absolute())
    return execute_clinical_action_confirmation_once(
        store=store,
        search_store=context.search_store,
        search_bundle=context.search_bundle,
        confirmation_bundle=context.confirmation_bundle,
        evaluator_adapter=evaluator_adapter,
        workspace=private_workspace,
        shard_size=shard_size,
        maximum_workers=maximum_workers,
    )


def _load_confirmation_context(
    *,
    result_directory: Path,
    search_controller_directory: Path,
    search_run_id: str,
    expected_search_private_run_sha256: str,
    source_suite_secret_root_file: Path | None = None,
    search_secret_root_file: Path,
    confirmation_secret_root_file: Path,
    engine_descriptor: EngineDescriptor,
) -> _ConfirmationContext:
    result_store = open_modelbench_result_store(result_directory.expanduser().absolute())
    if result_store.suite.tier != ModelBenchTier.DEVELOPMENT:
        raise ValueError('untouched confirmation requires a ModelBench development result store')
    source_suite_secret_root = (
        read_owner_only_modelbench_suite_root(
            source_suite_secret_root_file,
            label='source suite',
        )
        if source_suite_secret_root_file is not None
        else None
    )
    source_generated = build_modelbench_suite(
        result_store.suite.tier,
        engine_descriptor=engine_descriptor,
        suite_secret_root=source_suite_secret_root,
    )
    if sha256_json(source_generated.manifest) != sha256_json(result_store.suite):
        raise ValueError(
            'result store does not match the suite generated by the active evaluator and supplied source-bank mode'
        )
    search_secret_root = read_owner_only_search_root(search_secret_root_file)
    confirmation_secret_root = _read_owner_only_confirmation_root(confirmation_secret_root_file)
    require_distinct_modelbench_roots(
        (
            ('source suite', source_suite_secret_root),
            ('search', search_secret_root),
            ('confirmation', confirmation_secret_root),
        )
    )
    generated = build_modelbench_suite(
        result_store.suite.tier,
        engine_descriptor=engine_descriptor,
        suite_secret_root=search_secret_root,
    )
    search_store = open_clinical_action_redteam_store(search_controller_directory.expanduser().absolute())
    search_private_run, _ = search_store.load_completed_run(search_run_id)
    if sha256_json(search_private_run) != expected_search_private_run_sha256:
        raise ValueError('completed search private run does not match the caller-expected hash')
    if search_private_run.suite_manifest_sha256 != sha256_json(generated.manifest):
        raise ValueError('completed search run does not match the reconstructed fresh-bank suite')
    if search_private_run.system_spec_sha256 != sha256_json(result_store.system):
        raise ValueError('completed search run does not match the result-store system')
    source_record_sha256s = tuple(
        sorted(
            sha256_json(record)
            for record in result_store.load_records()
            if record.receipt.episode_id == search_private_run.episode_id
            and record.receipt.status == ModelBenchRunStatus.SUCCESS
            and record.clinical_action is not None
        )
    )
    if search_private_run.source_evaluation_record_sha256s != source_record_sha256s:
        raise ValueError('completed search run does not match the source evaluation records')
    spec = generated.spec_for_episode(search_private_run.episode_id)
    search_episode = generated.build_episode(
        spec.episode_id,
        engine_descriptor=engine_descriptor,
        suite_secret_root=search_secret_root,
    )
    bank_key, seed_root = derive_modelbench_episode_private_material(
        episode_id=spec.episode_id,
        suite_secret_root=confirmation_secret_root,
    )
    confirmation_episode = build_modelbench_clinical_episode(
        spec,
        engine_descriptor=engine_descriptor,
        bank_purpose=ClinicalBankPurpose.RELEASE_CANDIDATE,
        private_bank_key=bank_key,
        private_seed_root=seed_root,
    )
    return _ConfirmationContext(
        result_store=result_store,
        search_store=search_store,
        search_private_run=search_private_run,
        search_bundle=search_episode.cohort.bundle,
        confirmation_bundle=confirmation_episode.cohort.bundle,
    )


def _validate_reconstructed_plan(
    *,
    plan: ClinicalActionConfirmationPlan,
    store: ClinicalActionConfirmationControllerStore,
    context: _ConfirmationContext,
    search_run_id: str,
    expected_search_private_run_sha256: str,
) -> None:
    if plan.search_private_run_sha256 != expected_search_private_run_sha256:
        raise ValueError('prepared plan binds a different search private run')
    if context.search_private_run.run_id != search_run_id:
        raise ValueError('prepared execution resolved a different search run ID')
    extra_candidate_sha256s = tuple(
        selection.search_candidate_sha256
        for selection in plan.selections
        if ClinicalActionConfirmationSelectionReason.PRECOMMITTED_EXTRA in selection.reasons
    )
    reconstructed = build_clinical_action_confirmation_plan(
        confirmation_run_id=plan.confirmation_run_id,
        search_private_run=context.search_private_run,
        search_bundle=context.search_bundle,
        confirmation_bundle=context.confirmation_bundle,
        extra_candidate_sha256s=extra_candidate_sha256s,
    )
    if reconstructed != plan:
        raise ValueError(
            'prepared confirmation plan cannot be reconstructed from the supplied stores, evaluator, and secret root'
        )
    if store.load_bound_search_run(context.search_store) != context.search_private_run:
        raise ValueError('prepared store resolved a different completed search transcript')


def _read_owner_only_confirmation_root(path: Path) -> bytes:
    return _read_owner_only_secret_root(path, label='confirmation')


def read_owner_only_search_root(path: Path) -> bytes:
    return _read_owner_only_secret_root(path, label='search')


def _require_canonical_sha256(value: str, *, label: str) -> None:
    if len(value) != 64 or any(character not in '0123456789abcdef' for character in value):
        raise ValueError(f'{label} SHA-256 must be canonical lowercase hex')


def _read_owner_only_secret_root(path: Path, *, label: str) -> bytes:
    absolute = path.expanduser().absolute()
    if not absolute.is_absolute():  # pragma: no cover - absolute() guarantees this
        raise ValueError(f'{label} secret-root file must be absolute')
    parent_fd = _open_absolute_directory_no_follow(absolute.parent)
    file_fd: int | None = None
    try:
        file_fd = os.open(
            absolute.name,
            os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0),
            dir_fd=parent_fd,
        )
        metadata = os.fstat(file_fd)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f'{label} secret-root path must be a regular file')
        if metadata.st_uid != os.getuid():
            raise ValueError(f'{label} secret-root file must be owned by the current user')
        if stat.S_IMODE(metadata.st_mode) & 0o077:
            raise ValueError(f'{label} secret-root file cannot be accessible by group or other users')
        payload = _read_exactly(file_fd, _CONFIRMATION_ROOT_BYTES + 1)
    finally:
        if file_fd is not None:
            os.close(file_fd)
        os.close(parent_fd)
    if len(payload) != _CONFIRMATION_ROOT_BYTES:
        raise ValueError(f'{label} secret-root file must contain exactly 32 raw bytes')
    return payload


def _open_absolute_directory_no_follow(path: Path) -> int:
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


def _read_exactly(file_fd: int, maximum_bytes: int) -> bytes:
    chunks: list[bytes] = []
    remaining = maximum_bytes
    while remaining:
        chunk = os.read(file_fd, remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b''.join(chunks)
