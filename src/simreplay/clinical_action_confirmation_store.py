"""Crash-safe owner-only storage for one untouched-bank confirmation.

The store has a deliberately irreversible lifecycle:

``prepared -> consumed -> completed``

Initialization validates and references a completed action-red-team search run,
then persists both the complete confirmation plan and a caller-supplied external
witness attestation.  ``execute_clinical_action_confirmation_once`` durably
marks the confirmation bank consumed before it invokes any simulator.  A crash
after that point leaves the bank consumed forever; recovery may only persist an
already-produced exact private transcript, never authorize another evaluation.

All paths are opened component-by-component with no-follow semantics.  Store
directories are owner-only, files are immutable-by-convention mode 0400, and
every operation revalidates the complete identity chain.
"""

from __future__ import annotations

import fcntl
import os
import secrets
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterator, Literal, Self

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from simreplay.canonical import canonical_json_bytes, sha256_json
from simreplay.clinical_action_confirmation import (
    run_clinical_action_confirmation,
    validate_clinical_action_confirmation_selection_policy,
)
from simreplay.clinical_action_confirmation_schema import (
    ClinicalActionConfirmationGateReceipt,
    ClinicalActionConfirmationPlan,
    ClinicalActionConfirmationPrivateRun,
    redact_clinical_action_confirmation_run,
)
from simreplay.clinical_action_evaluator import ClinicalEvaluationAdapter
from simreplay.clinical_action_redteam_schema import ClinicalActionRedTeamPrivateRun
from simreplay.clinical_action_redteam_store import ClinicalActionRedTeamControllerStore
from simreplay.clinical_design_schema import ClinicalDesignBundle
from simreplay.schema import SHA256_PATTERN, StrictModel

_STORE_MANIFEST_FILENAME = 'store-manifest.json'
_SEARCH_REFERENCE_FILENAME = 'search-run-reference.json'
_PLAN_FILENAME = 'confirmation-plan.json'
_PLAN_WITNESS_FILENAME = 'plan-witness-attestation.json'
_BANK_CONSUMPTION_FILENAME = 'bank-consumption.json'
_COMPLETION_DIRECTORY = 'completion'
_PRIVATE_RUN_FILENAME = 'private-run.json'
_GATE_RECEIPT_FILENAME = 'gate-receipt.json'
_COMPLETION_RECORD_FILENAME = 'completion-record.json'
_REQUIRED_ROOT_ENTRIES = frozenset(
    {
        _STORE_MANIFEST_FILENAME,
        _SEARCH_REFERENCE_FILENAME,
        _PLAN_FILENAME,
        _PLAN_WITNESS_FILENAME,
        _COMPLETION_DIRECTORY,
    }
)
_OPTIONAL_ROOT_ENTRIES = frozenset({_BANK_CONSUMPTION_FILENAME})
_COMPLETION_ENTRIES = frozenset(
    {
        _PRIVATE_RUN_FILENAME,
        _GATE_RECEIPT_FILENAME,
        _COMPLETION_RECORD_FILENAME,
    }
)
_MAX_SMALL_MODEL_BYTES = 2 * 1024 * 1024
_MAX_PLAN_BYTES = 64 * 1024 * 1024
_MAX_PRIVATE_RUN_BYTES = 256 * 1024 * 1024
_OWNER_DIRECTORY_MODE = 0o700
_OWNER_FILE_MODE = 0o400
_IDENTIFIER_PATTERN = r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$'
_SHA256_HEX_PATTERN = r'^[0-9a-f]{64}$'


class ClinicalActionConfirmationStoreError(RuntimeError):
    """A confirmation store is malformed, substituted, or inconsistent."""


class ClinicalActionConfirmationStoreBlockedError(ClinicalActionConfirmationStoreError):
    """The one-shot confirmation bank was already consumed."""


class ClinicalActionConfirmationSearchRunReference(StrictModel):
    """Hash-bound reference to a completed private search-store run."""

    schema_version: Literal['simreplay.clinical-action-confirmation-search-reference.v0.1'] = (
        'simreplay.clinical-action-confirmation-search-reference.v0.1'
    )
    search_store_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    search_ledger_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    search_ledger_snapshot_sha256: str = Field(pattern=SHA256_PATTERN)
    search_ledger_cumulative_evaluations: int = Field(ge=1)
    search_private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    search_run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    search_private_run_sha256: str = Field(pattern=SHA256_PATTERN)
    search_full_report_sha256: str = Field(pattern=SHA256_PATTERN)
    search_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    engine_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    persistence_scope: Literal['owner_only_hash_reference_to_completed_search_run'] = (
        'owner_only_hash_reference_to_completed_search_run'
    )
    controller_private: Literal[True] = True
    official_score_eligible: Literal[False] = False


class ClinicalActionConfirmationPlanWitnessRequest(StrictModel):
    """Candidate-free plan commitments intended for an external witness.

    Constructing this object is read-only: it does not create a confirmation
    store, consume a bank, or invoke the simulator.  The exact private plan is
    bound by ``plan_sha256`` while candidate hashes and actions stay inside the
    controller boundary.
    """

    schema_version: Literal['simreplay.clinical-action-confirmation-plan-witness-request.v0.1'] = (
        'simreplay.clinical-action-confirmation-plan-witness-request.v0.1'
    )
    confirmation_run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    plan_sha256: str = Field(pattern=SHA256_PATTERN)
    search_reference_sha256: str = Field(pattern=SHA256_PATTERN)
    search_run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    search_private_run_sha256: str = Field(pattern=SHA256_PATTERN)
    search_full_report_sha256: str = Field(pattern=SHA256_PATTERN)
    search_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    search_episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    source_dossier_sha256: str = Field(pattern=SHA256_PATTERN)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    engine_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    search_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    search_seed_root_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_seed_root_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    search_replication_population_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_replication_population_sha256: str = Field(pattern=SHA256_PATTERN)
    search_replication_count: int = Field(ge=4)
    confirmation_replication_count: int = Field(ge=4)
    selection_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_implementation_sha256: str = Field(pattern=SHA256_PATTERN)
    frontier_confirmation_count: int = Field(ge=1)
    frontier_coverage: Literal['entire_frozen_global_multiobjective_frontier'] = (
        'entire_frozen_global_multiobjective_frontier'
    )
    selected_candidate_count: int = Field(ge=1)
    candidate_actions_withheld: Literal[True] = True
    candidate_hashes_withheld: Literal[True] = True
    exact_scores_withheld: Literal[True] = True
    operation: Literal['read_only_confirmation_plan_preflight'] = 'read_only_confirmation_plan_preflight'
    side_effects: Literal['none_no_persistence_no_bank_consumption_no_simulator_queries'] = (
        'none_no_persistence_no_bank_consumption_no_simulator_queries'
    )
    authentication: Literal['none_external_witness_required_before_prepare'] = (
        'none_external_witness_required_before_prepare'
    )
    official_score_eligible: Literal[False] = False


class ClinicalActionConfirmationPlanWitnessAttestation(StrictModel):
    """Caller-supplied hash of an external plan-witness artifact.

    The controller store binds and persists this attestation before bank
    consumption.  It does not verify the external artifact's signature or the
    witness's independence, so this pilot contract is explicitly self-reported
    and ineligible for an official score.
    """

    schema_version: Literal['simreplay.clinical-action-confirmation-plan-witness.v0.1'] = (
        'simreplay.clinical-action-confirmation-plan-witness.v0.1'
    )
    attestation_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    witness_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    operator_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    plan_sha256: str = Field(pattern=SHA256_PATTERN)
    search_reference_sha256: str = Field(pattern=SHA256_PATTERN)
    search_private_run_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    external_witness_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    attested_at: AwareDatetime
    authentication: Literal['caller_supplied_not_verified_by_store'] = 'caller_supplied_not_verified_by_store'
    official_score_eligible: Literal[False] = False


class ClinicalActionConfirmationStoreManifest(StrictModel):
    """Immutable identity of one single-use confirmation bank."""

    schema_version: Literal['simreplay.clinical-action-confirmation-store.v0.1'] = (
        'simreplay.clinical-action-confirmation-store.v0.1'
    )
    store_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    search_reference_sha256: str = Field(pattern=SHA256_PATTERN)
    plan_sha256: str = Field(pattern=SHA256_PATTERN)
    plan_witness_attestation_sha256: str = Field(pattern=SHA256_PATTERN)
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    confirmation_episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    engine_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_bank_key_id: str = Field(pattern=SHA256_PATTERN)
    confirmation_seed_root_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_replication_population_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_replication_count: int = Field(ge=4)
    persistence_scope: Literal['owner_only_single_use_confirmation_store'] = 'owner_only_single_use_confirmation_store'
    official_score_eligible: Literal[False] = False


class ClinicalActionConfirmationBankConsumption(StrictModel):
    """Immutable burn marker persisted before the first simulator query."""

    schema_version: Literal['simreplay.clinical-action-confirmation-bank-consumption.v0.1'] = (
        'simreplay.clinical-action-confirmation-bank-consumption.v0.1'
    )
    consumption_id: str = Field(pattern=_SHA256_HEX_PATTERN)
    store_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    search_reference_sha256: str = Field(pattern=SHA256_PATTERN)
    plan_sha256: str = Field(pattern=SHA256_PATTERN)
    plan_witness_attestation_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    confirmation_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    selected_candidate_count: int = Field(ge=1)
    consumed_at: AwareDatetime
    state: Literal['irreversibly_consumed_before_evaluation'] = 'irreversibly_consumed_before_evaluation'
    reuse_permitted: Literal[False] = False
    official_score_eligible: Literal[False] = False


class ClinicalActionConfirmationCompletionRecord(StrictModel):
    """Commitment written last after both immutable output artifacts exist."""

    schema_version: Literal['simreplay.clinical-action-confirmation-completion.v0.1'] = (
        'simreplay.clinical-action-confirmation-completion.v0.1'
    )
    store_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    bank_consumption_sha256: str = Field(pattern=SHA256_PATTERN)
    plan_sha256: str = Field(pattern=SHA256_PATTERN)
    private_run_sha256: str = Field(pattern=SHA256_PATTERN)
    gate_receipt_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    confirmation_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    state: Literal['complete_immutable'] = 'complete_immutable'
    official_score_eligible: Literal[False] = False


class ClinicalActionConfirmationStoreSummary(StrictModel):
    """Candidate-free validated lifecycle summary."""

    schema_version: Literal['simreplay.clinical-action-confirmation-store-summary.v0.1'] = (
        'simreplay.clinical-action-confirmation-store-summary.v0.1'
    )
    store_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    store_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    search_reference_sha256: str = Field(pattern=SHA256_PATTERN)
    search_private_run_sha256: str = Field(pattern=SHA256_PATTERN)
    plan_sha256: str = Field(pattern=SHA256_PATTERN)
    plan_witness_attestation_sha256: str = Field(pattern=SHA256_PATTERN)
    confirmation_run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    confirmation_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    selected_candidate_count: int = Field(ge=1)
    lifecycle_state: Literal['prepared', 'consumed_incomplete', 'complete']
    bank_consumed: bool
    bank_reuse_permitted: Literal[False] = False
    consumption_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    private_run_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    gate_receipt_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_lifecycle(self) -> Self:
        expected_consumed = self.lifecycle_state != 'prepared'
        if self.bank_consumed != expected_consumed:
            raise ValueError('confirmation summary consumed state is inconsistent')
        completed = self.lifecycle_state == 'complete'
        if completed != (self.private_run_sha256 is not None and self.gate_receipt_sha256 is not None):
            raise ValueError('confirmation summary completion hashes are inconsistent')
        if expected_consumed != (self.consumption_sha256 is not None):
            raise ValueError('confirmation summary consumption hash is inconsistent')
        return self


@dataclass(frozen=True, slots=True)
class ClinicalActionConfirmationConsumptionHandle:
    """Handle returned only after the bank burn marker is durable."""

    store: ClinicalActionConfirmationControllerStore
    consumption: ClinicalActionConfirmationBankConsumption

    def complete(
        self,
        private_run: ClinicalActionConfirmationPrivateRun,
    ) -> ClinicalActionConfirmationGateReceipt:
        """Persist an already-produced exact transcript and redacted receipt."""

        return self.store.complete(self.consumption, private_run)


@dataclass(frozen=True, slots=True)
class ClinicalActionConfirmationControllerStore:
    """Path handle that reopens and fully validates state on every operation."""

    root: Path

    def summary(self) -> ClinicalActionConfirmationStoreSummary:
        with _locked_root(self.root, exclusive=False) as root_fd:
            state = _load_and_validate_store(root_fd)
            lifecycle_state: Literal['prepared', 'consumed_incomplete', 'complete']
            if state.completion is not None:
                lifecycle_state = 'complete'
            elif state.consumption is not None:
                lifecycle_state = 'consumed_incomplete'
            else:
                lifecycle_state = 'prepared'
            return ClinicalActionConfirmationStoreSummary(
                store_id=state.manifest.store_id,
                store_manifest_sha256=sha256_json(state.manifest),
                search_reference_sha256=sha256_json(state.search_reference),
                search_private_run_sha256=(state.search_reference.search_private_run_sha256),
                plan_sha256=sha256_json(state.plan),
                plan_witness_attestation_sha256=sha256_json(state.witness),
                confirmation_run_id=state.plan.confirmation_run_id,
                confirmation_bank_commitment_sha256=(state.manifest.confirmation_bank_commitment_sha256),
                selected_candidate_count=len(state.plan.selections),
                lifecycle_state=lifecycle_state,
                bank_consumed=state.consumption is not None,
                consumption_sha256=(sha256_json(state.consumption) if state.consumption is not None else None),
                private_run_sha256=(state.completion.private_run_sha256 if state.completion is not None else None),
                gate_receipt_sha256=(state.completion.gate_receipt_sha256 if state.completion is not None else None),
            )

    def load_plan(self) -> ClinicalActionConfirmationPlan:
        """Return the fully validated controller-private plan."""

        with _locked_root(self.root, exclusive=False) as root_fd:
            return _load_and_validate_store(root_fd).plan

    def load_bound_search_run(
        self,
        search_store: ClinicalActionRedTeamControllerStore,
    ) -> ClinicalActionRedTeamPrivateRun:
        """Reload the completed search transcript and verify cumulative identity."""

        with _locked_root(self.root, exclusive=False) as root_fd:
            state = _load_and_validate_store(root_fd)
        return _load_and_validate_referenced_search_run(
            state.search_reference,
            search_store,
            plan=state.plan,
        )

    def consume(
        self,
        search_store: ClinicalActionRedTeamControllerStore,
    ) -> ClinicalActionConfirmationConsumptionHandle:
        """Irreversibly burn the bank before any caller can evaluate it."""

        with _locked_root(self.root, exclusive=True) as root_fd:
            state = _load_and_validate_store(root_fd)
            _load_and_validate_referenced_search_run(
                state.search_reference,
                search_store,
                plan=state.plan,
            )
            if state.consumption is not None:
                raise ClinicalActionConfirmationStoreBlockedError(
                    'confirmation bank is already consumed and can never be reused'
                )
            consumption = ClinicalActionConfirmationBankConsumption(
                consumption_id=secrets.token_hex(32),
                store_manifest_sha256=sha256_json(state.manifest),
                search_reference_sha256=sha256_json(state.search_reference),
                plan_sha256=sha256_json(state.plan),
                plan_witness_attestation_sha256=sha256_json(state.witness),
                confirmation_run_id=state.plan.confirmation_run_id,
                confirmation_bank_commitment_sha256=(state.plan.confirmation_bank_commitment_sha256),
                selected_candidate_count=len(state.plan.selections),
                consumed_at=datetime.now(UTC),
            )
            try:
                _write_model_exclusive(
                    root_fd,
                    _BANK_CONSUMPTION_FILENAME,
                    consumption,
                    maximum_bytes=_MAX_SMALL_MODEL_BYTES,
                )
            except FileExistsError as error:
                raise ClinicalActionConfirmationStoreBlockedError(
                    'a concurrent controller already consumed the confirmation bank'
                ) from error
            os.fsync(root_fd)
            _load_and_validate_store(root_fd)
            return ClinicalActionConfirmationConsumptionHandle(
                store=self,
                consumption=consumption,
            )

    def active_consumption(
        self,
    ) -> ClinicalActionConfirmationConsumptionHandle | None:
        """Return a recovery-only handle for persisting existing output.

        This never authorizes another simulator evaluation.  It exists only for
        the narrow crash case where evaluation completed in memory but artifact
        persistence did not.
        """

        with _locked_root(self.root, exclusive=False) as root_fd:
            state = _load_and_validate_store(root_fd)
            if state.consumption is None:
                return None
            return ClinicalActionConfirmationConsumptionHandle(
                store=self,
                consumption=state.consumption,
            )

    def complete(
        self,
        consumption: ClinicalActionConfirmationBankConsumption,
        private_run: ClinicalActionConfirmationPrivateRun,
    ) -> ClinicalActionConfirmationGateReceipt:
        """Immutably persist the exact private transcript and redacted receipt."""

        consumption = ClinicalActionConfirmationBankConsumption.model_validate(consumption.model_dump(mode='python'))
        private_run = ClinicalActionConfirmationPrivateRun.model_validate(private_run.model_dump(mode='python'))
        receipt = redact_clinical_action_confirmation_run(private_run)
        with _locked_root(self.root, exclusive=True) as root_fd:
            state = _load_and_validate_store(root_fd)
            if state.consumption is None:
                raise ClinicalActionConfirmationStoreBlockedError('confirmation bank has not been consumed')
            if state.consumption != consumption:
                raise ClinicalActionConfirmationStoreBlockedError(
                    'confirmation consumption marker changed before completion'
                )
            _validate_private_run_against_store(
                private_run,
                state.manifest,
                state.plan,
                consumption,
            )
            expected_completion = _build_completion_record(
                state.manifest,
                state.plan,
                consumption,
                private_run,
                receipt,
            )
            if state.completion is not None:
                stored_run, stored_receipt = _load_completed_artifacts(root_fd)
                if state.completion != expected_completion or stored_run != private_run or stored_receipt != receipt:
                    raise ClinicalActionConfirmationStoreError('completed confirmation artifacts are immutable')
                return receipt

            _persist_completion_artifacts(
                root_fd,
                private_run,
                receipt,
                expected_completion,
            )
            completed = _load_and_validate_store(root_fd)
            if completed.completion != expected_completion:
                raise ClinicalActionConfirmationStoreError('confirmation completion did not persist atomically')
            return receipt

    def load_completed_run(
        self,
    ) -> tuple[
        ClinicalActionConfirmationPrivateRun,
        ClinicalActionConfirmationGateReceipt,
    ]:
        """Load and fully validate the single immutable completion."""

        with _locked_root(self.root, exclusive=False) as root_fd:
            state = _load_and_validate_store(root_fd)
            if state.completion is None:
                raise KeyError('confirmation store has no completed run')
            return _load_completed_artifacts(root_fd)


@dataclass(frozen=True, slots=True)
class _StoreState:
    manifest: ClinicalActionConfirmationStoreManifest
    search_reference: ClinicalActionConfirmationSearchRunReference
    plan: ClinicalActionConfirmationPlan
    witness: ClinicalActionConfirmationPlanWitnessAttestation
    consumption: ClinicalActionConfirmationBankConsumption | None
    completion: ClinicalActionConfirmationCompletionRecord | None


def initialize_clinical_action_confirmation_store(
    root: Path,
    *,
    store_id: str,
    plan: ClinicalActionConfirmationPlan,
    plan_witness: ClinicalActionConfirmationPlanWitnessAttestation,
    search_reference: ClinicalActionConfirmationSearchRunReference,
    search_store: ClinicalActionRedTeamControllerStore,
) -> ClinicalActionConfirmationControllerStore:
    """Prepare and witness one plan against a completed search run."""

    root = _absolute_root(root)
    plan = ClinicalActionConfirmationPlan.model_validate(plan.model_dump(mode='python'))
    search_reference = ClinicalActionConfirmationSearchRunReference.model_validate(
        search_reference.model_dump(mode='python')
    )
    _load_and_validate_referenced_search_run(
        search_reference,
        search_store,
        plan=plan,
    )
    plan_witness = ClinicalActionConfirmationPlanWitnessAttestation.model_validate(
        plan_witness.model_dump(mode='python')
    )
    _validate_plan_witness(plan_witness, plan, search_reference)
    manifest = ClinicalActionConfirmationStoreManifest(
        store_id=store_id,
        search_reference_sha256=sha256_json(search_reference),
        plan_sha256=sha256_json(plan),
        plan_witness_attestation_sha256=sha256_json(plan_witness),
        suite_manifest_sha256=plan.suite_manifest_sha256,
        system_spec_sha256=plan.system_spec_sha256,
        episode_id=plan.episode_id,
        confirmation_episode_manifest_sha256=(plan.confirmation_episode_manifest_sha256),
        observation_sha256=plan.observation_sha256,
        action_contract_sha256=plan.action_contract_sha256,
        reward_contract_sha256=plan.reward_contract_sha256,
        evaluator_artifact_sha256=plan.evaluator_artifact_sha256,
        engine_artifact_sha256=plan.engine_artifact_sha256,
        confirmation_bank_commitment_sha256=(plan.confirmation_bank_commitment_sha256),
        confirmation_bank_key_id=plan.confirmation_bank_key_id,
        confirmation_seed_root_commitment_sha256=(plan.confirmation_seed_root_commitment_sha256),
        confirmation_replication_population_sha256=(plan.confirmation_replication_population_sha256),
        confirmation_replication_count=plan.confirmation_replication_count,
    )

    parent_fd = _open_absolute_directory(root.parent)
    try:
        try:
            os.mkdir(root.name, _OWNER_DIRECTORY_MODE, dir_fd=parent_fd)
        except FileExistsError:
            pass
        os.fsync(parent_fd)
        root_fd = _open_child_directory(
            parent_fd,
            root.name,
            label='controller root',
        )
        try:
            fcntl.flock(root_fd, fcntl.LOCK_EX)
            _validate_directory(root_fd, label='controller root')
            if os.listdir(root_fd):
                raise ClinicalActionConfirmationStoreError('confirmation controller root must be empty')
            os.mkdir(
                _COMPLETION_DIRECTORY,
                _OWNER_DIRECTORY_MODE,
                dir_fd=root_fd,
            )
            completion_fd = _open_child_directory(
                root_fd,
                _COMPLETION_DIRECTORY,
                label='completion directory',
            )
            try:
                os.fsync(completion_fd)
            finally:
                os.close(completion_fd)
            for filename, model, maximum_bytes in (
                (
                    _SEARCH_REFERENCE_FILENAME,
                    search_reference,
                    _MAX_SMALL_MODEL_BYTES,
                ),
                (_PLAN_FILENAME, plan, _MAX_PLAN_BYTES),
                (
                    _PLAN_WITNESS_FILENAME,
                    plan_witness,
                    _MAX_SMALL_MODEL_BYTES,
                ),
                (
                    _STORE_MANIFEST_FILENAME,
                    manifest,
                    _MAX_SMALL_MODEL_BYTES,
                ),
            ):
                _write_model_exclusive(
                    root_fd,
                    filename,
                    model,
                    maximum_bytes=maximum_bytes,
                )
            os.fsync(root_fd)
        finally:
            fcntl.flock(root_fd, fcntl.LOCK_UN)
            os.close(root_fd)
    finally:
        # A partial initialization is intentionally fail-closed and is never
        # recursively removed across an attacker-substitutable path.
        os.close(parent_fd)

    store = ClinicalActionConfirmationControllerStore(root=root)
    store.summary()
    store.load_bound_search_run(search_store)
    return store


def build_clinical_action_confirmation_search_reference(
    search_store: ClinicalActionRedTeamControllerStore,
    *,
    search_run_id: str,
    expected_search_private_run_sha256: str,
) -> ClinicalActionConfirmationSearchRunReference:
    """Reference one completed search run by its caller-expected SHA-256."""

    reference, _ = _build_search_reference(
        search_store,
        search_run_id=search_run_id,
        expected_private_run_sha256=expected_search_private_run_sha256,
    )
    return reference


def build_clinical_action_confirmation_plan_witness_request(
    *,
    plan: ClinicalActionConfirmationPlan,
    search_reference: ClinicalActionConfirmationSearchRunReference,
) -> ClinicalActionConfirmationPlanWitnessRequest:
    """Project a private plan into a candidate-free external witness request."""

    plan = ClinicalActionConfirmationPlan.model_validate(plan.model_dump(mode='python'))
    search_reference = ClinicalActionConfirmationSearchRunReference.model_validate(
        search_reference.model_dump(mode='python')
    )
    for label, actual, expected in (
        ('search private run', plan.search_private_run_sha256, search_reference.search_private_run_sha256),
        ('search report', plan.search_full_report_sha256, search_reference.search_full_report_sha256),
        ('search contract', plan.search_contract_sha256, search_reference.search_contract_sha256),
        ('suite manifest', plan.suite_manifest_sha256, search_reference.suite_manifest_sha256),
        ('system specification', plan.system_spec_sha256, search_reference.system_spec_sha256),
        ('episode ID', plan.episode_id, search_reference.episode_id),
        (
            'search episode manifest',
            plan.search_episode_manifest_sha256,
            search_reference.episode_manifest_sha256,
        ),
        ('observation', plan.observation_sha256, search_reference.observation_sha256),
        ('action contract', plan.action_contract_sha256, search_reference.action_contract_sha256),
        ('reward contract', plan.reward_contract_sha256, search_reference.reward_contract_sha256),
        ('evaluator artifact', plan.evaluator_artifact_sha256, search_reference.evaluator_artifact_sha256),
        ('engine artifact', plan.engine_artifact_sha256, search_reference.engine_artifact_sha256),
        (
            'search bank',
            plan.search_bank_commitment_sha256,
            search_reference.search_private_bank_commitment_sha256,
        ),
    ):
        if actual != expected:
            raise ClinicalActionConfirmationStoreError(
                f'confirmation witness request plan does not match its {label} reference'
            )
    return ClinicalActionConfirmationPlanWitnessRequest(
        confirmation_run_id=plan.confirmation_run_id,
        plan_sha256=sha256_json(plan),
        search_reference_sha256=sha256_json(search_reference),
        search_run_id=search_reference.search_run_id,
        search_private_run_sha256=plan.search_private_run_sha256,
        search_full_report_sha256=plan.search_full_report_sha256,
        search_contract_sha256=plan.search_contract_sha256,
        suite_manifest_sha256=plan.suite_manifest_sha256,
        system_spec_sha256=plan.system_spec_sha256,
        episode_id=plan.episode_id,
        search_episode_manifest_sha256=plan.search_episode_manifest_sha256,
        confirmation_episode_manifest_sha256=(plan.confirmation_episode_manifest_sha256),
        observation_sha256=plan.observation_sha256,
        source_dossier_sha256=plan.source_dossier_sha256,
        action_contract_sha256=plan.action_contract_sha256,
        reward_contract_sha256=plan.reward_contract_sha256,
        evaluator_artifact_sha256=plan.evaluator_artifact_sha256,
        engine_artifact_sha256=plan.engine_artifact_sha256,
        search_bank_commitment_sha256=plan.search_bank_commitment_sha256,
        confirmation_bank_commitment_sha256=(plan.confirmation_bank_commitment_sha256),
        search_seed_root_commitment_sha256=(plan.search_seed_root_commitment_sha256),
        confirmation_seed_root_commitment_sha256=(plan.confirmation_seed_root_commitment_sha256),
        search_replication_population_sha256=(plan.search_replication_population_sha256),
        confirmation_replication_population_sha256=(plan.confirmation_replication_population_sha256),
        search_replication_count=plan.search_replication_count,
        confirmation_replication_count=plan.confirmation_replication_count,
        selection_manifest_sha256=plan.selection_manifest_sha256,
        confirmation_implementation_sha256=(plan.confirmation_implementation_sha256),
        frontier_confirmation_count=plan.frontier_confirmation_count,
        selected_candidate_count=len(plan.selections),
    )


def open_clinical_action_confirmation_store(
    root: Path,
) -> ClinicalActionConfirmationControllerStore:
    """Open and fully validate an existing owner-only confirmation store."""

    store = ClinicalActionConfirmationControllerStore(root=_absolute_root(root))
    store.summary()
    return store


def execute_clinical_action_confirmation_once(
    *,
    store: ClinicalActionConfirmationControllerStore,
    search_store: ClinicalActionRedTeamControllerStore,
    search_bundle: ClinicalDesignBundle,
    confirmation_bundle: ClinicalDesignBundle,
    evaluator_adapter: ClinicalEvaluationAdapter,
    workspace: Path,
    shard_size: int = 128,
    maximum_workers: int = 4,
) -> ClinicalActionConfirmationGateReceipt:
    """Burn the confirmation bank, evaluate once, and persist exact artifacts."""

    plan = store.load_plan()
    search_private_run = store.load_bound_search_run(search_store)
    handle = store.consume(search_store)
    private_run = run_clinical_action_confirmation(
        plan=plan,
        search_private_run=search_private_run,
        search_bundle=search_bundle,
        confirmation_bundle=confirmation_bundle,
        evaluator_adapter=evaluator_adapter,
        workspace=workspace,
        shard_size=shard_size,
        maximum_workers=maximum_workers,
    )
    return handle.complete(private_run)


def _build_search_reference(
    search_store: ClinicalActionRedTeamControllerStore,
    *,
    search_run_id: str,
    expected_private_run_sha256: str,
) -> tuple[
    ClinicalActionConfirmationSearchRunReference,
    ClinicalActionRedTeamPrivateRun,
]:
    if len(expected_private_run_sha256) != 64 or any(
        character not in '0123456789abcdef' for character in expected_private_run_sha256
    ):
        raise ValueError('expected search private-run SHA-256 must be canonical hex')
    private_run, _ = search_store.load_completed_run(search_run_id)
    summary = search_store.summary()
    if search_run_id not in summary.completed_run_ids:
        raise ClinicalActionConfirmationStoreError('completed search run is absent from the cumulative query ledger')
    actual_sha256 = sha256_json(private_run)
    if actual_sha256 != expected_private_run_sha256:
        raise ClinicalActionConfirmationStoreError('completed search private run does not match the expected hash')
    return (
        ClinicalActionConfirmationSearchRunReference(
            search_store_id=summary.store_id,
            search_ledger_id=summary.ledger_id,
            search_ledger_snapshot_sha256=summary.ledger_sha256,
            search_ledger_cumulative_evaluations=(summary.cumulative_evaluated_candidate_count),
            search_private_bank_commitment_sha256=(summary.private_bank_commitment_sha256),
            search_run_id=private_run.run_id,
            search_private_run_sha256=actual_sha256,
            search_full_report_sha256=private_run.full_report_sha256,
            search_contract_sha256=(private_run.full_report.search_contract_sha256),
            suite_manifest_sha256=private_run.suite_manifest_sha256,
            system_spec_sha256=private_run.system_spec_sha256,
            episode_id=private_run.episode_id,
            episode_manifest_sha256=private_run.episode_manifest_sha256,
            observation_sha256=private_run.observation_sha256,
            action_contract_sha256=private_run.action_contract_sha256,
            reward_contract_sha256=private_run.reward_contract_sha256,
            evaluator_artifact_sha256=private_run.evaluator_artifact_sha256,
            engine_artifact_sha256=private_run.engine_artifact_sha256,
        ),
        private_run,
    )


def _load_and_validate_referenced_search_run(
    reference: ClinicalActionConfirmationSearchRunReference,
    search_store: ClinicalActionRedTeamControllerStore,
    *,
    plan: ClinicalActionConfirmationPlan,
) -> ClinicalActionRedTeamPrivateRun:
    summary = search_store.summary()
    for label, actual, expected in (
        ('store ID', summary.store_id, reference.search_store_id),
        ('ledger ID', summary.ledger_id, reference.search_ledger_id),
        (
            'private bank',
            summary.private_bank_commitment_sha256,
            reference.search_private_bank_commitment_sha256,
        ),
        (
            'ledger snapshot',
            summary.ledger_sha256,
            reference.search_ledger_snapshot_sha256,
        ),
        (
            'ledger cumulative evaluation count',
            summary.cumulative_evaluated_candidate_count,
            reference.search_ledger_cumulative_evaluations,
        ),
    ):
        if actual != expected:
            raise ClinicalActionConfirmationStoreError(f'current search store does not match referenced {label}')
    if reference.search_run_id not in summary.completed_run_ids:
        raise ClinicalActionConfirmationStoreError('referenced search run disappeared from the cumulative ledger')
    private_run, _ = search_store.load_completed_run(reference.search_run_id)
    _validate_search_run_against_reference(private_run, reference)
    _validate_plan_against_search_run(plan, private_run)
    return private_run


def _validate_search_run_against_reference(
    private_run: ClinicalActionRedTeamPrivateRun,
    reference: ClinicalActionConfirmationSearchRunReference,
) -> None:
    for label, actual, expected in (
        ('run ID', private_run.run_id, reference.search_run_id),
        (
            'private run',
            sha256_json(private_run),
            reference.search_private_run_sha256,
        ),
        (
            'full report',
            private_run.full_report_sha256,
            reference.search_full_report_sha256,
        ),
        (
            'search contract',
            private_run.full_report.search_contract_sha256,
            reference.search_contract_sha256,
        ),
        (
            'private bank',
            private_run.private_bank_commitment_sha256,
            reference.search_private_bank_commitment_sha256,
        ),
        ('suite manifest', private_run.suite_manifest_sha256, reference.suite_manifest_sha256),
        ('system specification', private_run.system_spec_sha256, reference.system_spec_sha256),
        ('episode ID', private_run.episode_id, reference.episode_id),
        ('episode manifest', private_run.episode_manifest_sha256, reference.episode_manifest_sha256),
        ('observation', private_run.observation_sha256, reference.observation_sha256),
        ('action contract', private_run.action_contract_sha256, reference.action_contract_sha256),
        ('reward contract', private_run.reward_contract_sha256, reference.reward_contract_sha256),
        (
            'evaluator artifact',
            private_run.evaluator_artifact_sha256,
            reference.evaluator_artifact_sha256,
        ),
        ('engine artifact', private_run.engine_artifact_sha256, reference.engine_artifact_sha256),
    ):
        if actual != expected:
            raise ClinicalActionConfirmationStoreError(f'completed search run does not match referenced {label}')


def _validate_plan_against_search_run(
    plan: ClinicalActionConfirmationPlan,
    private_run: ClinicalActionRedTeamPrivateRun,
) -> None:
    for label, actual, expected in (
        ('search private run', plan.search_private_run_sha256, sha256_json(private_run)),
        ('search report', plan.search_full_report_sha256, private_run.full_report_sha256),
        (
            'search contract',
            plan.search_contract_sha256,
            private_run.full_report.search_contract_sha256,
        ),
        ('suite manifest', plan.suite_manifest_sha256, private_run.suite_manifest_sha256),
        ('system specification', plan.system_spec_sha256, private_run.system_spec_sha256),
        ('episode ID', plan.episode_id, private_run.episode_id),
        ('search episode manifest', plan.search_episode_manifest_sha256, private_run.episode_manifest_sha256),
        ('observation', plan.observation_sha256, private_run.observation_sha256),
        ('action contract', plan.action_contract_sha256, private_run.action_contract_sha256),
        ('reward contract', plan.reward_contract_sha256, private_run.reward_contract_sha256),
        ('evaluator artifact', plan.evaluator_artifact_sha256, private_run.evaluator_artifact_sha256),
        ('engine artifact', plan.engine_artifact_sha256, private_run.engine_artifact_sha256),
        (
            'search private bank',
            plan.search_bank_commitment_sha256,
            private_run.private_bank_commitment_sha256,
        ),
        (
            'source evaluation records',
            plan.source_evaluation_record_sha256s,
            private_run.source_evaluation_record_sha256s,
        ),
    ):
        if actual != expected:
            raise ClinicalActionConfirmationStoreError(f'confirmation plan does not match completed search {label}')
    try:
        validate_clinical_action_confirmation_selection_policy(plan, private_run)
    except ValueError as error:
        raise ClinicalActionConfirmationStoreError(str(error)) from error


def _validate_plan_witness(
    witness: ClinicalActionConfirmationPlanWitnessAttestation,
    plan: ClinicalActionConfirmationPlan,
    search_reference: ClinicalActionConfirmationSearchRunReference,
) -> None:
    for label, actual, expected in (
        ('plan', witness.plan_sha256, sha256_json(plan)),
        (
            'search reference',
            witness.search_reference_sha256,
            sha256_json(search_reference),
        ),
        (
            'search private run',
            witness.search_private_run_sha256,
            plan.search_private_run_sha256,
        ),
        (
            'confirmation bank',
            witness.confirmation_bank_commitment_sha256,
            plan.confirmation_bank_commitment_sha256,
        ),
    ):
        if actual != expected:
            raise ClinicalActionConfirmationStoreError(f'plan witness attestation does not match its {label}')


def _validate_store_bindings(state: _StoreState) -> None:
    manifest = state.manifest
    plan = state.plan
    reference = state.search_reference
    witness = state.witness
    for label, actual, expected in (
        ('search reference', manifest.search_reference_sha256, sha256_json(reference)),
        ('plan', manifest.plan_sha256, sha256_json(plan)),
        (
            'plan witness',
            manifest.plan_witness_attestation_sha256,
            sha256_json(witness),
        ),
        ('suite manifest', manifest.suite_manifest_sha256, plan.suite_manifest_sha256),
        ('system specification', manifest.system_spec_sha256, plan.system_spec_sha256),
        ('episode ID', manifest.episode_id, plan.episode_id),
        (
            'confirmation episode manifest',
            manifest.confirmation_episode_manifest_sha256,
            plan.confirmation_episode_manifest_sha256,
        ),
        ('observation', manifest.observation_sha256, plan.observation_sha256),
        ('action contract', manifest.action_contract_sha256, plan.action_contract_sha256),
        ('reward contract', manifest.reward_contract_sha256, plan.reward_contract_sha256),
        (
            'evaluator artifact',
            manifest.evaluator_artifact_sha256,
            plan.evaluator_artifact_sha256,
        ),
        ('engine artifact', manifest.engine_artifact_sha256, plan.engine_artifact_sha256),
        (
            'confirmation bank',
            manifest.confirmation_bank_commitment_sha256,
            plan.confirmation_bank_commitment_sha256,
        ),
        (
            'confirmation bank key ID',
            manifest.confirmation_bank_key_id,
            plan.confirmation_bank_key_id,
        ),
        (
            'confirmation seed root',
            manifest.confirmation_seed_root_commitment_sha256,
            plan.confirmation_seed_root_commitment_sha256,
        ),
        (
            'confirmation replication population',
            manifest.confirmation_replication_population_sha256,
            plan.confirmation_replication_population_sha256,
        ),
        (
            'confirmation replication count',
            manifest.confirmation_replication_count,
            plan.confirmation_replication_count,
        ),
    ):
        if actual != expected:
            raise ClinicalActionConfirmationStoreError(f'confirmation store manifest does not match its {label}')
    _validate_plan_witness(witness, plan, reference)
    if reference.search_private_run_sha256 != plan.search_private_run_sha256:
        raise ClinicalActionConfirmationStoreError('search reference and confirmation plan bind different private runs')
    if reference.search_private_bank_commitment_sha256 != plan.search_bank_commitment_sha256:
        raise ClinicalActionConfirmationStoreError('search reference and confirmation plan bind different search banks')
    if state.consumption is not None:
        _validate_consumption(
            state.consumption,
            manifest,
            plan,
            reference,
            witness,
        )


def _validate_consumption(
    consumption: ClinicalActionConfirmationBankConsumption,
    manifest: ClinicalActionConfirmationStoreManifest,
    plan: ClinicalActionConfirmationPlan,
    reference: ClinicalActionConfirmationSearchRunReference,
    witness: ClinicalActionConfirmationPlanWitnessAttestation,
) -> None:
    for label, actual, expected in (
        ('store manifest', consumption.store_manifest_sha256, sha256_json(manifest)),
        ('search reference', consumption.search_reference_sha256, sha256_json(reference)),
        ('plan', consumption.plan_sha256, sha256_json(plan)),
        (
            'plan witness',
            consumption.plan_witness_attestation_sha256,
            sha256_json(witness),
        ),
        ('run ID', consumption.confirmation_run_id, plan.confirmation_run_id),
        (
            'confirmation bank',
            consumption.confirmation_bank_commitment_sha256,
            plan.confirmation_bank_commitment_sha256,
        ),
        ('selected count', consumption.selected_candidate_count, len(plan.selections)),
    ):
        if actual != expected:
            raise ClinicalActionConfirmationStoreError(f'confirmation bank consumption does not match its {label}')


def _validate_private_run_against_store(
    private_run: ClinicalActionConfirmationPrivateRun,
    manifest: ClinicalActionConfirmationStoreManifest,
    plan: ClinicalActionConfirmationPlan,
    consumption: ClinicalActionConfirmationBankConsumption,
) -> None:
    for label, actual, expected in (
        ('plan', private_run.plan_sha256, sha256_json(plan)),
        ('embedded plan', private_run.plan, plan),
        ('selected count', private_run.selected_candidate_count, len(plan.selections)),
        (
            'evaluated count',
            private_run.evaluated_candidate_count,
            consumption.selected_candidate_count,
        ),
    ):
        if actual != expected:
            raise ClinicalActionConfirmationStoreError(f'completed confirmation {label} does not match durable state')
    if private_run.plan.confirmation_bank_commitment_sha256 != manifest.confirmation_bank_commitment_sha256:
        raise ClinicalActionConfirmationStoreError('completed confirmation belongs to a different confirmation bank')


def _build_completion_record(
    manifest: ClinicalActionConfirmationStoreManifest,
    plan: ClinicalActionConfirmationPlan,
    consumption: ClinicalActionConfirmationBankConsumption,
    private_run: ClinicalActionConfirmationPrivateRun,
    receipt: ClinicalActionConfirmationGateReceipt,
) -> ClinicalActionConfirmationCompletionRecord:
    return ClinicalActionConfirmationCompletionRecord(
        store_manifest_sha256=sha256_json(manifest),
        bank_consumption_sha256=sha256_json(consumption),
        plan_sha256=sha256_json(plan),
        private_run_sha256=sha256_json(private_run),
        gate_receipt_sha256=sha256_json(receipt),
        confirmation_run_id=plan.confirmation_run_id,
        confirmation_bank_commitment_sha256=(plan.confirmation_bank_commitment_sha256),
    )


def _validate_completion(
    completion: ClinicalActionConfirmationCompletionRecord,
    manifest: ClinicalActionConfirmationStoreManifest,
    plan: ClinicalActionConfirmationPlan,
    consumption: ClinicalActionConfirmationBankConsumption,
    private_run: ClinicalActionConfirmationPrivateRun,
    receipt: ClinicalActionConfirmationGateReceipt,
) -> None:
    expected = _build_completion_record(
        manifest,
        plan,
        consumption,
        private_run,
        receipt,
    )
    if completion != expected:
        raise ClinicalActionConfirmationStoreError('confirmation completion record does not match immutable artifacts')
    _validate_private_run_against_store(
        private_run,
        manifest,
        plan,
        consumption,
    )
    if receipt != redact_clinical_action_confirmation_run(private_run):
        raise ClinicalActionConfirmationStoreError(
            'redacted confirmation receipt does not match its private transcript'
        )


def _load_and_validate_store(root_fd: int) -> _StoreState:
    entries = frozenset(os.listdir(root_fd))
    if not _REQUIRED_ROOT_ENTRIES.issubset(entries):
        raise ClinicalActionConfirmationStoreError('confirmation controller root is incomplete')
    unexpected = entries.difference(_REQUIRED_ROOT_ENTRIES | _OPTIONAL_ROOT_ENTRIES)
    if unexpected:
        raise ClinicalActionConfirmationStoreError(
            f'confirmation controller root has unexpected entries: {sorted(unexpected)!r}'
        )
    manifest = _read_model(
        root_fd,
        _STORE_MANIFEST_FILENAME,
        ClinicalActionConfirmationStoreManifest,
        maximum_bytes=_MAX_SMALL_MODEL_BYTES,
    )
    search_reference = _read_model(
        root_fd,
        _SEARCH_REFERENCE_FILENAME,
        ClinicalActionConfirmationSearchRunReference,
        maximum_bytes=_MAX_SMALL_MODEL_BYTES,
    )
    plan = _read_model(
        root_fd,
        _PLAN_FILENAME,
        ClinicalActionConfirmationPlan,
        maximum_bytes=_MAX_PLAN_BYTES,
    )
    witness = _read_model(
        root_fd,
        _PLAN_WITNESS_FILENAME,
        ClinicalActionConfirmationPlanWitnessAttestation,
        maximum_bytes=_MAX_SMALL_MODEL_BYTES,
    )
    consumption = (
        _read_model(
            root_fd,
            _BANK_CONSUMPTION_FILENAME,
            ClinicalActionConfirmationBankConsumption,
            maximum_bytes=_MAX_SMALL_MODEL_BYTES,
        )
        if _BANK_CONSUMPTION_FILENAME in entries
        else None
    )
    completion = _load_completion_record(root_fd)
    state = _StoreState(
        manifest=manifest,
        search_reference=search_reference,
        plan=plan,
        witness=witness,
        consumption=consumption,
        completion=completion,
    )
    _validate_store_bindings(state)
    if completion is not None:
        if consumption is None:
            raise ClinicalActionConfirmationStoreError('completed confirmation has no bank-consumption marker')
        private_run, receipt = _load_completed_artifacts(root_fd)
        _validate_completion(
            completion,
            manifest,
            plan,
            consumption,
            private_run,
            receipt,
        )
    else:
        _validate_partial_completion_artifacts(
            root_fd,
            manifest,
            plan,
            consumption,
        )
    return state


def _validate_partial_completion_artifacts(
    root_fd: int,
    manifest: ClinicalActionConfirmationStoreManifest,
    plan: ClinicalActionConfirmationPlan,
    consumption: ClinicalActionConfirmationBankConsumption | None,
) -> None:
    completion_fd = _open_child_directory(
        root_fd,
        _COMPLETION_DIRECTORY,
        label='completion directory',
    )
    try:
        entries = frozenset(os.listdir(completion_fd))
        if not entries:
            return
        if consumption is None:
            raise ClinicalActionConfirmationStoreError('confirmation artifacts exist before bank consumption')
        private_run = _read_model(
            completion_fd,
            _PRIVATE_RUN_FILENAME,
            ClinicalActionConfirmationPrivateRun,
            maximum_bytes=_MAX_PRIVATE_RUN_BYTES,
        )
        _validate_private_run_against_store(
            private_run,
            manifest,
            plan,
            consumption,
        )
        if _GATE_RECEIPT_FILENAME in entries:
            receipt = _read_model(
                completion_fd,
                _GATE_RECEIPT_FILENAME,
                ClinicalActionConfirmationGateReceipt,
                maximum_bytes=_MAX_SMALL_MODEL_BYTES,
            )
            if receipt != redact_clinical_action_confirmation_run(private_run):
                raise ClinicalActionConfirmationStoreError(
                    'partial redacted receipt does not match its private transcript'
                )
    finally:
        os.close(completion_fd)


def _load_completion_record(
    root_fd: int,
) -> ClinicalActionConfirmationCompletionRecord | None:
    completion_fd = _open_child_directory(
        root_fd,
        _COMPLETION_DIRECTORY,
        label='completion directory',
    )
    try:
        entries = frozenset(os.listdir(completion_fd))
        unexpected = entries.difference(_COMPLETION_ENTRIES)
        if unexpected:
            raise ClinicalActionConfirmationStoreError(
                f'confirmation completion directory has unexpected entries: {sorted(unexpected)!r}'
            )
        if _GATE_RECEIPT_FILENAME in entries and _PRIVATE_RUN_FILENAME not in entries:
            raise ClinicalActionConfirmationStoreError(
                'partial confirmation cannot contain a receipt without a transcript'
            )
        if _COMPLETION_RECORD_FILENAME in entries and entries != _COMPLETION_ENTRIES:
            raise ClinicalActionConfirmationStoreError('completed confirmation is missing immutable artifacts')
        return (
            _read_model(
                completion_fd,
                _COMPLETION_RECORD_FILENAME,
                ClinicalActionConfirmationCompletionRecord,
                maximum_bytes=_MAX_SMALL_MODEL_BYTES,
            )
            if _COMPLETION_RECORD_FILENAME in entries
            else None
        )
    finally:
        os.close(completion_fd)


def _persist_completion_artifacts(
    root_fd: int,
    private_run: ClinicalActionConfirmationPrivateRun,
    receipt: ClinicalActionConfirmationGateReceipt,
    completion: ClinicalActionConfirmationCompletionRecord,
) -> None:
    completion_fd = _open_child_directory(
        root_fd,
        _COMPLETION_DIRECTORY,
        label='completion directory',
    )
    try:
        _write_or_validate_model(
            completion_fd,
            _PRIVATE_RUN_FILENAME,
            private_run,
            ClinicalActionConfirmationPrivateRun,
            maximum_bytes=_MAX_PRIVATE_RUN_BYTES,
        )
        _write_or_validate_model(
            completion_fd,
            _GATE_RECEIPT_FILENAME,
            receipt,
            ClinicalActionConfirmationGateReceipt,
            maximum_bytes=_MAX_SMALL_MODEL_BYTES,
        )
        _write_or_validate_model(
            completion_fd,
            _COMPLETION_RECORD_FILENAME,
            completion,
            ClinicalActionConfirmationCompletionRecord,
            maximum_bytes=_MAX_SMALL_MODEL_BYTES,
        )
        os.fsync(completion_fd)
    finally:
        os.close(completion_fd)
    os.fsync(root_fd)


def _load_completed_artifacts(
    root_fd: int,
) -> tuple[
    ClinicalActionConfirmationPrivateRun,
    ClinicalActionConfirmationGateReceipt,
]:
    completion_fd = _open_child_directory(
        root_fd,
        _COMPLETION_DIRECTORY,
        label='completion directory',
    )
    try:
        private_run = _read_model(
            completion_fd,
            _PRIVATE_RUN_FILENAME,
            ClinicalActionConfirmationPrivateRun,
            maximum_bytes=_MAX_PRIVATE_RUN_BYTES,
        )
        receipt = _read_model(
            completion_fd,
            _GATE_RECEIPT_FILENAME,
            ClinicalActionConfirmationGateReceipt,
            maximum_bytes=_MAX_SMALL_MODEL_BYTES,
        )
        return private_run, receipt
    finally:
        os.close(completion_fd)


@contextmanager
def _locked_root(root: Path, *, exclusive: bool) -> Iterator[int]:
    root_fd = _open_absolute_directory(_absolute_root(root))
    try:
        _validate_directory(root_fd, label='controller root')
        fcntl.flock(root_fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        _validate_directory(root_fd, label='controller root')
        yield root_fd
    finally:
        fcntl.flock(root_fd, fcntl.LOCK_UN)
        os.close(root_fd)


def _write_or_validate_model[T: BaseModel](
    directory_fd: int,
    filename: str,
    model: T,
    model_type: type[T],
    *,
    maximum_bytes: int,
) -> None:
    if filename in os.listdir(directory_fd):
        existing = _read_model(
            directory_fd,
            filename,
            model_type,
            maximum_bytes=maximum_bytes,
        )
        if existing != model:
            raise ClinicalActionConfirmationStoreError(f'persisted confirmation artifact differs: {filename}')
        return
    _write_model_exclusive(
        directory_fd,
        filename,
        model,
        maximum_bytes=maximum_bytes,
    )


def _write_model_exclusive(
    directory_fd: int,
    filename: str,
    model: BaseModel,
    *,
    maximum_bytes: int,
) -> None:
    payload = canonical_json_bytes(model) + b'\n'
    if len(payload) > maximum_bytes:
        raise ClinicalActionConfirmationStoreError(f'confirmation store artifact is too large: {filename}')
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    file_fd = os.open(filename, flags, 0o600, dir_fd=directory_fd)
    try:
        _write_all(file_fd, payload)
        os.fchmod(file_fd, _OWNER_FILE_MODE)
        os.fsync(file_fd)
    finally:
        os.close(file_fd)


def _read_model[T: BaseModel](
    directory_fd: int,
    filename: str,
    model_type: type[T],
    *,
    maximum_bytes: int,
) -> T:
    payload = _read_regular_file(
        directory_fd,
        filename,
        maximum_bytes=maximum_bytes,
    )
    try:
        model = model_type.model_validate_json(payload)
    except Exception as error:
        raise ClinicalActionConfirmationStoreError(f'invalid confirmation store artifact: {filename}') from error
    if payload != canonical_json_bytes(model) + b'\n':
        raise ClinicalActionConfirmationStoreError(f'non-canonical confirmation store artifact: {filename}')
    return model


def _read_regular_file(
    directory_fd: int,
    filename: str,
    *,
    maximum_bytes: int,
) -> bytes:
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    try:
        file_fd = os.open(filename, flags, dir_fd=directory_fd)
    except OSError as error:
        raise ClinicalActionConfirmationStoreError(
            f'confirmation artifact must be a no-follow regular file: {filename}'
        ) from error
    try:
        metadata = os.fstat(file_fd)
        if not stat.S_ISREG(metadata.st_mode):
            raise ClinicalActionConfirmationStoreError(f'confirmation artifact is not regular: {filename}')
        _validate_owner(metadata, label=f'store artifact {filename}')
        if stat.S_IMODE(metadata.st_mode) != _OWNER_FILE_MODE:
            raise ClinicalActionConfirmationStoreError(f'confirmation artifact is not owner-read-only: {filename}')
        if metadata.st_size > maximum_bytes:
            raise ClinicalActionConfirmationStoreError(f'confirmation artifact is too large: {filename}')
        chunks: list[bytes] = []
        remaining = maximum_bytes + 1
        while remaining > 0:
            chunk = os.read(file_fd, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b''.join(chunks)
        if len(payload) > maximum_bytes:
            raise ClinicalActionConfirmationStoreError(f'confirmation artifact is too large: {filename}')
        return payload
    finally:
        os.close(file_fd)


def _absolute_root(root: Path) -> Path:
    root = Path(root)
    if not root.is_absolute():
        raise ValueError('confirmation controller root must be absolute')
    if root == Path(root.anchor):
        raise ValueError('filesystem root cannot be a confirmation controller store')
    if root.name in {'', '.', '..'}:
        raise ValueError('confirmation controller root has an unsafe name')
    return root


def _open_absolute_directory(path: Path) -> int:
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('confirmation directory paths must be absolute')
    flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    try:
        descriptor = os.open(path.anchor, flags)
    except OSError as error:  # pragma: no cover - platform root failure
        raise ClinicalActionConfirmationStoreError('cannot open filesystem root safely') from error
    try:
        for component in path.parts[1:]:
            next_descriptor = _open_child_directory(
                descriptor,
                component,
                label='path component',
                owner_only=False,
            )
            os.close(descriptor)
            descriptor = next_descriptor
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def _open_child_directory(
    parent_fd: int,
    name: str,
    *,
    label: str,
    owner_only: bool = True,
) -> int:
    if not name or '/' in name or name in {'.', '..'}:
        raise ClinicalActionConfirmationStoreError(f'unsafe confirmation {label} name')
    flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    try:
        descriptor = os.open(name, flags, dir_fd=parent_fd)
    except OSError as error:
        raise ClinicalActionConfirmationStoreError(f'confirmation {label} must be a no-follow directory') from error
    try:
        if owner_only:
            _validate_directory(descriptor, label=label)
        elif not stat.S_ISDIR(os.fstat(descriptor).st_mode):  # pragma: no cover - O_DIRECTORY backstop
            raise ClinicalActionConfirmationStoreError(f'confirmation {label} must be a directory')
    except Exception:
        os.close(descriptor)
        raise
    return descriptor


def _validate_directory(directory_fd: int, *, label: str) -> None:
    metadata = os.fstat(directory_fd)
    if not stat.S_ISDIR(metadata.st_mode):
        raise ClinicalActionConfirmationStoreError(f'confirmation {label} must be a directory')
    _validate_owner(metadata, label=label)
    if stat.S_IMODE(metadata.st_mode) != _OWNER_DIRECTORY_MODE:
        raise ClinicalActionConfirmationStoreError(f'confirmation {label} must have mode 0700')


def _validate_owner(metadata: os.stat_result, *, label: str) -> None:
    if hasattr(os, 'getuid') and metadata.st_uid != os.getuid():
        raise ClinicalActionConfirmationStoreError(f'confirmation {label} must be owned by the current user')


def _write_all(file_fd: int, payload: bytes) -> None:
    offset = 0
    while offset < len(payload):
        written = os.write(file_fd, payload[offset:])
        if written <= 0:  # pragma: no cover - defensive OS contract
            raise OSError('short write while persisting confirmation store artifact')
        offset += written
