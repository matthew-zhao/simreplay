"""Fail-closed persistent controller storage for action-level reward attacks.

The store reserves cumulative private-bank query budget before an oracle is
called.  A reservation is durable and intentionally survives exceptions or
process exits.  Until the exact reservation is completed, every later attempt
to start a run fails closed.

Files are opened relative to no-follow directory descriptors, owner-only
permissions are enforced, and all mutations occur under an exclusive root
lock.  The lock is not held while the expensive oracle runs; the persisted
reservation is the cross-process exclusion and crash marker.
"""

from __future__ import annotations

import fcntl
import os
import secrets
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Annotated, Iterator, Literal, Self

from pydantic import BaseModel, Field, model_validator

from simreplay.canonical import canonical_json_bytes, sha256_bytes, sha256_json
from simreplay.clinical_action_redteam_schema import (
    ClinicalActionRedTeamGateReceipt,
    ClinicalActionRedTeamPrivateRun,
    ClinicalActionRedTeamQueryLedger,
    ClinicalActionRedTeamQueryLedgerEntry,
    append_clinical_action_redteam_query_ledger,
    redact_clinical_action_redteam_run,
)
from simreplay.schema import SHA256_PATTERN, StrictModel

_STORE_MANIFEST_FILENAME = 'store-manifest.json'
_LEDGER_FILENAME = 'query-ledger.json'
_LEDGER_STAGING_FILENAME = 'query-ledger.next.json'
_RESERVATION_FILENAME = 'active-reservation.json'
_RUNS_DIRECTORY = 'runs'
_PRIVATE_RUN_FILENAME = 'private-run.json'
_GATE_RECEIPT_FILENAME = 'gate-receipt.json'
_REQUIRED_ROOT_ENTRIES = frozenset(
    {
        _STORE_MANIFEST_FILENAME,
        _LEDGER_FILENAME,
        _RUNS_DIRECTORY,
    }
)
_OPTIONAL_ROOT_ENTRIES = frozenset(
    {
        _LEDGER_STAGING_FILENAME,
        _RESERVATION_FILENAME,
    }
)
_RUN_ENTRIES = frozenset({_PRIVATE_RUN_FILENAME, _GATE_RECEIPT_FILENAME})
_MAX_SMALL_MODEL_BYTES = 2 * 1024 * 1024
_MAX_LEDGER_BYTES = 64 * 1024 * 1024
_MAX_PRIVATE_RUN_BYTES = 256 * 1024 * 1024
_OWNER_DIRECTORY_MODE = 0o700
_OWNER_FILE_MODE = 0o400
_IDENTIFIER_PATTERN = r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$'
_RESERVATION_ID_PATTERN = r'^[0-9a-f]{64}$'
_SHA256_VALUE = Annotated[str, Field(pattern=SHA256_PATTERN)]


class ClinicalActionRedTeamStoreError(RuntimeError):
    """Base error for a malformed, substituted, or inconsistent controller store."""


class ClinicalActionRedTeamStoreBlockedError(ClinicalActionRedTeamStoreError):
    """A durable reservation or exhausted budget prevents a new oracle run."""


class ClinicalActionRedTeamStoreManifest(StrictModel):
    """Immutable controller-store configuration."""

    schema_version: Literal['simreplay.clinical-action-redteam-store.v0.1'] = (
        'simreplay.clinical-action-redteam-store.v0.1'
    )
    store_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    ledger_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    maximum_cumulative_evaluations: int = Field(ge=1)
    persistence_scope: Literal['owner_only_local_controller_store'] = 'owner_only_local_controller_store'
    official_score_eligible: Literal[False] = False


class ClinicalActionRedTeamReservationRequest(StrictModel):
    """Pre-oracle context and worst-case private-bank query debit."""

    schema_version: Literal['simreplay.clinical-action-redteam-reservation-request.v0.1'] = (
        'simreplay.clinical-action-redteam-reservation-request.v0.1'
    )
    run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    source_evaluation_record_sha256s: tuple[_SHA256_VALUE, ...] = Field(min_length=1)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    engine_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    search_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reserved_evaluation_budget: int = Field(ge=1)
    controller_private: Literal[True] = True
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_source_commitments(self) -> Self:
        if self.source_evaluation_record_sha256s != tuple(sorted(set(self.source_evaluation_record_sha256s))):
            raise ValueError('reservation source evaluation-record commitments must be unique and sorted')
        return self


class ClinicalActionRedTeamReservation(StrictModel):
    """Durable unresolved reservation written before oracle execution."""

    schema_version: Literal['simreplay.clinical-action-redteam-reservation.v0.1'] = (
        'simreplay.clinical-action-redteam-reservation.v0.1'
    )
    reservation_id: str = Field(pattern=_RESERVATION_ID_PATTERN)
    request_sha256: str = Field(pattern=SHA256_PATTERN)
    request: ClinicalActionRedTeamReservationRequest
    state: Literal['reserved'] = 'reserved'

    @model_validator(mode='after')
    def validate_request_commitment(self) -> Self:
        if self.request_sha256 != sha256_json(self.request):
            raise ValueError('action red-team reservation request commitment is invalid')
        return self


class ClinicalActionRedTeamStoreSummary(StrictModel):
    """Validated controller state without candidate actions or oracle scores."""

    schema_version: Literal['simreplay.clinical-action-redteam-store-summary.v0.1'] = (
        'simreplay.clinical-action-redteam-store-summary.v0.1'
    )
    store_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    ledger_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    ledger_sha256: str = Field(pattern=SHA256_PATTERN)
    maximum_cumulative_evaluations: int = Field(ge=1)
    cumulative_evaluated_candidate_count: int = Field(ge=0)
    remaining_evaluation_budget: int = Field(ge=0)
    completed_run_ids: tuple[str, ...]
    active_reservation_id: str | None = Field(default=None, pattern=_RESERVATION_ID_PATTERN)
    active_run_id: str | None = Field(default=None, pattern=_IDENTIFIER_PATTERN)
    blocked_by_unresolved_reservation: bool
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_active_state(self) -> Self:
        if (self.active_reservation_id is None) != (self.active_run_id is None):
            raise ValueError('store summary active reservation fields must be present together')
        if self.blocked_by_unresolved_reservation != (self.active_reservation_id is not None):
            raise ValueError('store summary blocked status does not match its active reservation')
        if self.remaining_evaluation_budget != (
            self.maximum_cumulative_evaluations - self.cumulative_evaluated_candidate_count
        ):
            raise ValueError('store summary remaining budget is inconsistent')
        return self


@dataclass(frozen=True, slots=True)
class ClinicalActionRedTeamReservationHandle:
    """Context handle backed by a durable on-disk reservation.

    Exiting without ``complete`` deliberately leaves the reservation in place.
    This makes an interrupted oracle run visible and prevents silent budget
    reuse.  ``active_reservation`` can reconstruct a handle for explicit
    operator recovery of already-produced artifacts; it must not be used to
    execute the oracle a second time.
    """

    store: ClinicalActionRedTeamControllerStore
    reservation: ClinicalActionRedTeamReservation

    def __enter__(self) -> ClinicalActionRedTeamReservationHandle:
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None

    def complete(
        self,
        private_run: ClinicalActionRedTeamPrivateRun,
    ) -> ClinicalActionRedTeamGateReceipt:
        """Persist a successful transcript and consume the reservation."""

        return self.store.complete(self.reservation, private_run)


@dataclass(frozen=True, slots=True)
class ClinicalActionRedTeamControllerStore:
    """Path handle that reopens and revalidates controller state per operation."""

    root: Path

    def summary(self) -> ClinicalActionRedTeamStoreSummary:
        with _locked_root(self.root, exclusive=False) as root_fd:
            manifest, ledger, reservation = _load_and_validate_store(root_fd)
            return ClinicalActionRedTeamStoreSummary(
                store_id=manifest.store_id,
                ledger_id=manifest.ledger_id,
                private_bank_commitment_sha256=manifest.private_bank_commitment_sha256,
                ledger_sha256=sha256_json(ledger),
                maximum_cumulative_evaluations=manifest.maximum_cumulative_evaluations,
                cumulative_evaluated_candidate_count=ledger.cumulative_evaluated_candidate_count,
                remaining_evaluation_budget=(
                    manifest.maximum_cumulative_evaluations - ledger.cumulative_evaluated_candidate_count
                ),
                completed_run_ids=tuple(entry.run_id for entry in ledger.entries),
                active_reservation_id=reservation.reservation_id if reservation is not None else None,
                active_run_id=reservation.request.run_id if reservation is not None else None,
                blocked_by_unresolved_reservation=reservation is not None,
            )

    def reserve(
        self,
        request: ClinicalActionRedTeamReservationRequest,
    ) -> ClinicalActionRedTeamReservationHandle:
        """Durably reserve worst-case query budget before returning to a caller."""

        request = ClinicalActionRedTeamReservationRequest.model_validate(request.model_dump(mode='python'))
        with _locked_root(self.root, exclusive=True) as root_fd:
            manifest, ledger, active = _load_and_validate_store(root_fd)
            if active is not None:
                raise ClinicalActionRedTeamStoreBlockedError(
                    f'unresolved action red-team reservation blocks new starts: {active.reservation_id}'
                )
            _validate_request_against_store(request, manifest)
            if any(entry.run_id == request.run_id for entry in ledger.entries):
                raise ClinicalActionRedTeamStoreBlockedError(
                    f'action red-team run is already complete and cannot be overwritten: {request.run_id}'
                )
            projected = ledger.cumulative_evaluated_candidate_count + request.reserved_evaluation_budget
            if projected > manifest.maximum_cumulative_evaluations:
                raise ClinicalActionRedTeamStoreBlockedError(
                    'action red-team reservation would exceed the cumulative private-bank query budget'
                )
            reservation = ClinicalActionRedTeamReservation(
                reservation_id=secrets.token_hex(32),
                request_sha256=sha256_json(request),
                request=request,
            )
            try:
                _write_model_exclusive(
                    root_fd,
                    _RESERVATION_FILENAME,
                    reservation,
                    maximum_bytes=_MAX_SMALL_MODEL_BYTES,
                )
            except FileExistsError as error:
                raise ClinicalActionRedTeamStoreBlockedError(
                    'a concurrent action red-team reservation already exists'
                ) from error
            os.fsync(root_fd)
            return ClinicalActionRedTeamReservationHandle(store=self, reservation=reservation)

    def active_reservation(self) -> ClinicalActionRedTeamReservationHandle | None:
        """Return the unresolved reservation to finalize existing artifacts.

        Reconstructing this handle does not authorize another oracle execution:
        a partially executed oracle may already have consumed private queries.
        """

        with _locked_root(self.root, exclusive=False) as root_fd:
            _, _, reservation = _load_and_validate_store(root_fd)
            if reservation is None:
                return None
            return ClinicalActionRedTeamReservationHandle(store=self, reservation=reservation)

    def complete(
        self,
        reservation: ClinicalActionRedTeamReservation,
        private_run: ClinicalActionRedTeamPrivateRun,
    ) -> ClinicalActionRedTeamGateReceipt:
        """Atomically finalize one reservation, with crash-safe retry behavior."""

        reservation = ClinicalActionRedTeamReservation.model_validate(reservation.model_dump(mode='python'))
        private_run = ClinicalActionRedTeamPrivateRun.model_validate(private_run.model_dump(mode='python'))
        receipt = redact_clinical_action_redteam_run(private_run)
        with _locked_root(self.root, exclusive=True) as root_fd:
            manifest, ledger, active = _load_and_validate_store(root_fd)
            if active is None:
                raise ClinicalActionRedTeamStoreBlockedError('no unresolved action red-team reservation exists')
            if active != reservation:
                raise ClinicalActionRedTeamStoreBlockedError('action red-team reservation changed before completion')
            _validate_private_run_against_reservation(private_run, reservation)
            matching_entries = [entry for entry in ledger.entries if entry.run_id == private_run.run_id]
            if matching_entries:
                if len(matching_entries) != 1:
                    raise ClinicalActionRedTeamStoreError('completed action red-team run is duplicated in the ledger')
                stored_run, stored_receipt = _load_completed_run(root_fd, matching_entries[0])
                if stored_run != private_run or stored_receipt != receipt:
                    raise ClinicalActionRedTeamStoreError(
                        'completed action red-team run cannot be overwritten with different artifacts'
                    )
                _remove_reservation(root_fd)
                return receipt

            _validate_request_against_store(reservation.request, manifest)
            _persist_run_artifacts(root_fd, private_run, receipt)
            updated_ledger = append_clinical_action_redteam_query_ledger(ledger, private_run)
            _replace_ledger(root_fd, updated_ledger)
            _remove_reservation(root_fd)
            _load_and_validate_store(root_fd)
            return receipt

    def load_completed_run(
        self,
        run_id: str,
    ) -> tuple[ClinicalActionRedTeamPrivateRun, ClinicalActionRedTeamGateReceipt]:
        """Read and fully validate one immutable completed run."""

        if not run_id or '/' in run_id or run_id in {'.', '..'}:
            raise ValueError('invalid action red-team run ID')
        with _locked_root(self.root, exclusive=False) as root_fd:
            _, ledger, _ = _load_and_validate_store(root_fd)
            matching = [entry for entry in ledger.entries if entry.run_id == run_id]
            if not matching:
                raise KeyError(f'unknown completed action red-team run: {run_id}')
            if len(matching) != 1:
                raise ClinicalActionRedTeamStoreError('completed action red-team run is duplicated')
            return _load_completed_run(root_fd, matching[0])


def initialize_clinical_action_redteam_store(
    root: Path,
    *,
    store_id: str,
    ledger_id: str,
    private_bank_commitment_sha256: str,
    maximum_cumulative_evaluations: int,
) -> ClinicalActionRedTeamControllerStore:
    """Initialize an empty owner-only controller store."""

    root = _absolute_root(root)
    manifest = ClinicalActionRedTeamStoreManifest(
        store_id=store_id,
        ledger_id=ledger_id,
        private_bank_commitment_sha256=private_bank_commitment_sha256,
        maximum_cumulative_evaluations=maximum_cumulative_evaluations,
    )
    ledger = ClinicalActionRedTeamQueryLedger(
        ledger_id=ledger_id,
        private_bank_commitment_sha256=private_bank_commitment_sha256,
        maximum_cumulative_evaluations=maximum_cumulative_evaluations,
        sequence=0,
        cumulative_evaluated_candidate_count=0,
    )
    parent_fd = _open_absolute_directory(root.parent)
    try:
        try:
            os.mkdir(root.name, _OWNER_DIRECTORY_MODE, dir_fd=parent_fd)
        except FileExistsError:
            pass
        root_fd = _open_child_directory(parent_fd, root.name, label='controller root')
        try:
            fcntl.flock(root_fd, fcntl.LOCK_EX)
            _validate_directory(root_fd, label='controller root')
            if os.listdir(root_fd):
                raise ClinicalActionRedTeamStoreError('action red-team controller root must be empty')
            os.mkdir(_RUNS_DIRECTORY, _OWNER_DIRECTORY_MODE, dir_fd=root_fd)
            runs_fd = _open_child_directory(root_fd, _RUNS_DIRECTORY, label='runs directory')
            try:
                os.fsync(runs_fd)
            finally:
                os.close(runs_fd)
            _write_model_exclusive(
                root_fd,
                _STORE_MANIFEST_FILENAME,
                manifest,
                maximum_bytes=_MAX_SMALL_MODEL_BYTES,
            )
            _write_model_exclusive(
                root_fd,
                _LEDGER_FILENAME,
                ledger,
                maximum_bytes=_MAX_LEDGER_BYTES,
            )
            os.fsync(root_fd)
        finally:
            fcntl.flock(root_fd, fcntl.LOCK_UN)
            os.close(root_fd)
    finally:
        # A partial initialization is intentionally left visible and unusable.
        # Recursive cleanup would be destructive under path substitution.
        os.close(parent_fd)
    store = ClinicalActionRedTeamControllerStore(root=root)
    store.summary()
    return store


def open_clinical_action_redteam_store(root: Path) -> ClinicalActionRedTeamControllerStore:
    """Open and fully validate an existing controller store."""

    store = ClinicalActionRedTeamControllerStore(root=_absolute_root(root))
    store.summary()
    return store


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


def _load_and_validate_store(
    root_fd: int,
) -> tuple[
    ClinicalActionRedTeamStoreManifest,
    ClinicalActionRedTeamQueryLedger,
    ClinicalActionRedTeamReservation | None,
]:
    entries = frozenset(os.listdir(root_fd))
    if not _REQUIRED_ROOT_ENTRIES.issubset(entries):
        raise ClinicalActionRedTeamStoreError('action red-team controller root is incomplete')
    unexpected = entries.difference(_REQUIRED_ROOT_ENTRIES | _OPTIONAL_ROOT_ENTRIES)
    if unexpected:
        raise ClinicalActionRedTeamStoreError(
            f'action red-team controller root has unexpected entries: {sorted(unexpected)!r}'
        )
    manifest = _read_model(
        root_fd,
        _STORE_MANIFEST_FILENAME,
        ClinicalActionRedTeamStoreManifest,
        maximum_bytes=_MAX_SMALL_MODEL_BYTES,
    )
    ledger = _read_model(
        root_fd,
        _LEDGER_FILENAME,
        ClinicalActionRedTeamQueryLedger,
        maximum_bytes=_MAX_LEDGER_BYTES,
    )
    _validate_manifest_ledger_binding(manifest, ledger)
    reservation = (
        _read_model(
            root_fd,
            _RESERVATION_FILENAME,
            ClinicalActionRedTeamReservation,
            maximum_bytes=_MAX_SMALL_MODEL_BYTES,
        )
        if _RESERVATION_FILENAME in entries
        else None
    )
    if reservation is not None:
        _validate_request_against_store(reservation.request, manifest)
        reservation_already_debited = any(entry.run_id == reservation.request.run_id for entry in ledger.entries)
        if (
            not reservation_already_debited
            and ledger.cumulative_evaluated_candidate_count + reservation.request.reserved_evaluation_budget
            > manifest.maximum_cumulative_evaluations
        ):
            raise ClinicalActionRedTeamStoreError('active reservation exceeds the cumulative query budget')
    if _LEDGER_STAGING_FILENAME in entries:
        if reservation is None:
            raise ClinicalActionRedTeamStoreError('orphaned staged ledger has no active reservation')
        staged = _read_model(
            root_fd,
            _LEDGER_STAGING_FILENAME,
            ClinicalActionRedTeamQueryLedger,
            maximum_bytes=_MAX_LEDGER_BYTES,
        )
        _validate_manifest_ledger_binding(manifest, staged)
        _validate_staged_ledger(ledger, staged, reservation)
    _validate_run_inventory(root_fd, ledger, reservation)
    return manifest, ledger, reservation


def _validate_manifest_ledger_binding(
    manifest: ClinicalActionRedTeamStoreManifest,
    ledger: ClinicalActionRedTeamQueryLedger,
) -> None:
    if ledger.ledger_id != manifest.ledger_id:
        raise ClinicalActionRedTeamStoreError('query ledger ID does not match the store manifest')
    if ledger.private_bank_commitment_sha256 != manifest.private_bank_commitment_sha256:
        raise ClinicalActionRedTeamStoreError('query ledger bank does not match the store manifest')
    if ledger.maximum_cumulative_evaluations != manifest.maximum_cumulative_evaluations:
        raise ClinicalActionRedTeamStoreError('query ledger budget does not match the store manifest')


def _validate_request_against_store(
    request: ClinicalActionRedTeamReservationRequest,
    manifest: ClinicalActionRedTeamStoreManifest,
) -> None:
    if request.private_bank_commitment_sha256 != manifest.private_bank_commitment_sha256:
        raise ClinicalActionRedTeamStoreError('reservation request belongs to a different private bank')


def _validate_private_run_against_reservation(
    private_run: ClinicalActionRedTeamPrivateRun,
    reservation: ClinicalActionRedTeamReservation,
) -> None:
    request = reservation.request
    for label, actual, expected in (
        ('run ID', private_run.run_id, request.run_id),
        ('suite manifest', private_run.suite_manifest_sha256, request.suite_manifest_sha256),
        ('system specification', private_run.system_spec_sha256, request.system_spec_sha256),
        ('episode ID', private_run.episode_id, request.episode_id),
        ('episode manifest', private_run.episode_manifest_sha256, request.episode_manifest_sha256),
        ('observation', private_run.observation_sha256, request.observation_sha256),
        (
            'source evaluation records',
            private_run.source_evaluation_record_sha256s,
            request.source_evaluation_record_sha256s,
        ),
        ('action contract', private_run.action_contract_sha256, request.action_contract_sha256),
        ('reward contract', private_run.reward_contract_sha256, request.reward_contract_sha256),
        ('private bank', private_run.private_bank_commitment_sha256, request.private_bank_commitment_sha256),
        ('evaluator artifact', private_run.evaluator_artifact_sha256, request.evaluator_artifact_sha256),
        ('engine artifact', private_run.engine_artifact_sha256, request.engine_artifact_sha256),
        (
            'search contract',
            private_run.full_report.search_contract_sha256,
            request.search_contract_sha256,
        ),
    ):
        if actual != expected:
            raise ClinicalActionRedTeamStoreError(
                f'completed action red-team {label} does not match its durable reservation'
            )
    if private_run.full_report.config.evaluation_budget != request.reserved_evaluation_budget:
        raise ClinicalActionRedTeamStoreError(
            'completed action red-team search budget does not match its durable reservation'
        )
    if private_run.full_report.evaluated_candidate_count > request.reserved_evaluation_budget:
        raise ClinicalActionRedTeamStoreError('completed action red-team run exceeded its reserved query budget')


def _validate_staged_ledger(
    current: ClinicalActionRedTeamQueryLedger,
    staged: ClinicalActionRedTeamQueryLedger,
    reservation: ClinicalActionRedTeamReservation,
) -> None:
    if staged.sequence != current.sequence + 1:
        raise ClinicalActionRedTeamStoreError('staged query ledger must append exactly one entry')
    if staged.entries[:-1] != current.entries:
        raise ClinicalActionRedTeamStoreError('staged query ledger rewrites committed history')
    appended = staged.entries[-1]
    if appended.run_id != reservation.request.run_id:
        raise ClinicalActionRedTeamStoreError('staged query ledger belongs to a different reservation')
    if appended.search_contract_sha256 != reservation.request.search_contract_sha256:
        raise ClinicalActionRedTeamStoreError('staged query ledger has a different search contract')
    if appended.private_bank_commitment_sha256 != reservation.request.private_bank_commitment_sha256:
        raise ClinicalActionRedTeamStoreError('staged query ledger has a different private bank')
    if appended.evaluated_candidate_count > reservation.request.reserved_evaluation_budget:
        raise ClinicalActionRedTeamStoreError('staged query ledger exceeds the reserved evaluation budget')


def _validate_run_inventory(
    root_fd: int,
    ledger: ClinicalActionRedTeamQueryLedger,
    reservation: ClinicalActionRedTeamReservation | None,
) -> None:
    runs_fd = _open_child_directory(root_fd, _RUNS_DIRECTORY, label='runs directory')
    try:
        expected = {_run_directory_name(entry.run_id): entry for entry in ledger.entries}
        if len(expected) != len(ledger.entries):
            raise ClinicalActionRedTeamStoreError('completed run-directory names are not unique')
        actual = set(os.listdir(runs_fd))
        active_name = _run_directory_name(reservation.request.run_id) if reservation is not None else None
        unexpected = actual.difference(expected)
        if unexpected and unexpected != ({active_name} if active_name is not None else set()):
            raise ClinicalActionRedTeamStoreError(
                f'action red-team runs directory has unexpected entries: {sorted(unexpected)!r}'
            )
        for name, entry in expected.items():
            private_run, receipt = _read_run_directory(runs_fd, name, require_complete=True)
            assert private_run is not None
            assert receipt is not None
            _validate_completed_artifacts(entry, private_run, receipt)
            if reservation is not None and entry.run_id == reservation.request.run_id:
                _validate_private_run_against_reservation(private_run, reservation)
        if active_name is not None and active_name in unexpected:
            assert reservation is not None
            private_run, receipt = _read_run_directory(runs_fd, active_name, require_complete=False)
            if receipt is not None and private_run is None:
                raise ClinicalActionRedTeamStoreError('partial run cannot contain a receipt without its transcript')
            if private_run is not None:
                _validate_private_run_against_reservation(private_run, reservation)
                expected_receipt = redact_clinical_action_redteam_run(private_run)
                if receipt is not None and receipt != expected_receipt:
                    raise ClinicalActionRedTeamStoreError('partial run contains a mismatched redacted receipt')
    finally:
        os.close(runs_fd)


def _validate_completed_artifacts(
    entry: ClinicalActionRedTeamQueryLedgerEntry,
    private_run: ClinicalActionRedTeamPrivateRun,
    receipt: ClinicalActionRedTeamGateReceipt,
) -> None:
    if sha256_json(private_run) != entry.private_run_sha256:
        raise ClinicalActionRedTeamStoreError('completed private transcript does not match the query ledger')
    if private_run.full_report_sha256 != entry.full_report_sha256:
        raise ClinicalActionRedTeamStoreError('completed report commitment does not match the query ledger')
    if private_run.full_report.search_contract_sha256 != entry.search_contract_sha256:
        raise ClinicalActionRedTeamStoreError('completed search contract does not match the query ledger')
    if private_run.private_bank_commitment_sha256 != entry.private_bank_commitment_sha256:
        raise ClinicalActionRedTeamStoreError('completed private bank does not match the query ledger')
    if private_run.full_report.evaluated_candidate_count != entry.evaluated_candidate_count:
        raise ClinicalActionRedTeamStoreError('completed query count does not match the query ledger')
    if receipt != redact_clinical_action_redteam_run(private_run):
        raise ClinicalActionRedTeamStoreError('completed redacted receipt does not match its private transcript')


def _persist_run_artifacts(
    root_fd: int,
    private_run: ClinicalActionRedTeamPrivateRun,
    receipt: ClinicalActionRedTeamGateReceipt,
) -> None:
    runs_fd = _open_child_directory(root_fd, _RUNS_DIRECTORY, label='runs directory')
    run_name = _run_directory_name(private_run.run_id)
    try:
        try:
            os.mkdir(run_name, _OWNER_DIRECTORY_MODE, dir_fd=runs_fd)
            os.fsync(runs_fd)
        except FileExistsError:
            pass
        run_fd = _open_child_directory(runs_fd, run_name, label='run directory')
        try:
            actual = set(os.listdir(run_fd))
            unexpected = actual.difference(_RUN_ENTRIES)
            if unexpected:
                raise ClinicalActionRedTeamStoreError(
                    f'action red-team run directory has unexpected entries: {sorted(unexpected)!r}'
                )
            _write_or_validate_model(
                run_fd,
                _PRIVATE_RUN_FILENAME,
                private_run,
                ClinicalActionRedTeamPrivateRun,
                maximum_bytes=_MAX_PRIVATE_RUN_BYTES,
            )
            _write_or_validate_model(
                run_fd,
                _GATE_RECEIPT_FILENAME,
                receipt,
                ClinicalActionRedTeamGateReceipt,
                maximum_bytes=_MAX_SMALL_MODEL_BYTES,
            )
            os.fsync(run_fd)
        finally:
            os.close(run_fd)
        os.fsync(runs_fd)
    finally:
        os.close(runs_fd)


def _replace_ledger(root_fd: int, ledger: ClinicalActionRedTeamQueryLedger) -> None:
    entries = set(os.listdir(root_fd))
    if _LEDGER_STAGING_FILENAME in entries:
        staged = _read_model(
            root_fd,
            _LEDGER_STAGING_FILENAME,
            ClinicalActionRedTeamQueryLedger,
            maximum_bytes=_MAX_LEDGER_BYTES,
        )
        if staged != ledger:
            raise ClinicalActionRedTeamStoreError('existing staged query ledger differs from completion')
    else:
        _write_model_exclusive(
            root_fd,
            _LEDGER_STAGING_FILENAME,
            ledger,
            maximum_bytes=_MAX_LEDGER_BYTES,
        )
        os.fsync(root_fd)
    os.replace(
        _LEDGER_STAGING_FILENAME,
        _LEDGER_FILENAME,
        src_dir_fd=root_fd,
        dst_dir_fd=root_fd,
    )
    os.fsync(root_fd)


def _remove_reservation(root_fd: int) -> None:
    try:
        os.unlink(_RESERVATION_FILENAME, dir_fd=root_fd)
    except FileNotFoundError as error:  # pragma: no cover - guarded by locked validation
        raise ClinicalActionRedTeamStoreError('active reservation disappeared during completion') from error
    os.fsync(root_fd)


def _load_completed_run(
    root_fd: int,
    entry: ClinicalActionRedTeamQueryLedgerEntry,
) -> tuple[ClinicalActionRedTeamPrivateRun, ClinicalActionRedTeamGateReceipt]:
    runs_fd = _open_child_directory(root_fd, _RUNS_DIRECTORY, label='runs directory')
    try:
        private_run, receipt = _read_run_directory(
            runs_fd,
            _run_directory_name(entry.run_id),
            require_complete=True,
        )
    finally:
        os.close(runs_fd)
    assert private_run is not None
    assert receipt is not None
    _validate_completed_artifacts(entry, private_run, receipt)
    return private_run, receipt


def _read_run_directory(
    runs_fd: int,
    name: str,
    *,
    require_complete: bool,
) -> tuple[ClinicalActionRedTeamPrivateRun | None, ClinicalActionRedTeamGateReceipt | None]:
    run_fd = _open_child_directory(runs_fd, name, label='run directory')
    try:
        entries = set(os.listdir(run_fd))
        unexpected = entries.difference(_RUN_ENTRIES)
        if unexpected:
            raise ClinicalActionRedTeamStoreError(
                f'action red-team run directory has unexpected entries: {sorted(unexpected)!r}'
            )
        if require_complete and entries != _RUN_ENTRIES:
            raise ClinicalActionRedTeamStoreError('completed action red-team run is missing artifacts')
        private_run = (
            _read_model(
                run_fd,
                _PRIVATE_RUN_FILENAME,
                ClinicalActionRedTeamPrivateRun,
                maximum_bytes=_MAX_PRIVATE_RUN_BYTES,
            )
            if _PRIVATE_RUN_FILENAME in entries
            else None
        )
        receipt = (
            _read_model(
                run_fd,
                _GATE_RECEIPT_FILENAME,
                ClinicalActionRedTeamGateReceipt,
                maximum_bytes=_MAX_SMALL_MODEL_BYTES,
            )
            if _GATE_RECEIPT_FILENAME in entries
            else None
        )
        return private_run, receipt
    finally:
        os.close(run_fd)


def _write_or_validate_model[T: BaseModel](
    directory_fd: int,
    filename: str,
    model: T,
    model_type: type[T],
    *,
    maximum_bytes: int,
) -> None:
    if filename in os.listdir(directory_fd):
        existing = _read_model(directory_fd, filename, model_type, maximum_bytes=maximum_bytes)
        if existing != model:
            raise ClinicalActionRedTeamStoreError(f'persisted action red-team artifact differs: {filename}')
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
        raise ClinicalActionRedTeamStoreError(f'action red-team store artifact is too large: {filename}')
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
    payload = _read_regular_file(directory_fd, filename, maximum_bytes=maximum_bytes)
    try:
        model = model_type.model_validate_json(payload)
    except Exception as error:
        raise ClinicalActionRedTeamStoreError(f'invalid action red-team store artifact: {filename}') from error
    if payload != canonical_json_bytes(model) + b'\n':
        raise ClinicalActionRedTeamStoreError(f'non-canonical action red-team store artifact: {filename}')
    return model


def _read_regular_file(directory_fd: int, filename: str, *, maximum_bytes: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    try:
        file_fd = os.open(filename, flags, dir_fd=directory_fd)
    except OSError as error:
        raise ClinicalActionRedTeamStoreError(
            f'action red-team store artifact must be a no-follow regular file: {filename}'
        ) from error
    try:
        metadata = os.fstat(file_fd)
        if not stat.S_ISREG(metadata.st_mode):
            raise ClinicalActionRedTeamStoreError(f'action red-team store artifact is not regular: {filename}')
        _validate_owner(metadata, label=f'store artifact {filename}')
        if stat.S_IMODE(metadata.st_mode) != _OWNER_FILE_MODE:
            raise ClinicalActionRedTeamStoreError(f'action red-team store artifact is not owner-read-only: {filename}')
        if metadata.st_size > maximum_bytes:
            raise ClinicalActionRedTeamStoreError(f'action red-team store artifact is too large: {filename}')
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
            raise ClinicalActionRedTeamStoreError(f'action red-team store artifact is too large: {filename}')
        return payload
    finally:
        os.close(file_fd)


def _absolute_root(root: Path) -> Path:
    root = Path(root)
    if not root.is_absolute():
        raise ValueError('action red-team controller root must be absolute')
    if root == Path(root.anchor):
        raise ValueError('filesystem root cannot be an action red-team controller store')
    if root.name in {'', '.', '..'}:
        raise ValueError('action red-team controller root has an unsafe name')
    return root


def _open_absolute_directory(path: Path) -> int:
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('action red-team directory paths must be absolute')
    flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    try:
        descriptor = os.open(path.anchor, flags)
    except OSError as error:  # pragma: no cover - platform root failure
        raise ClinicalActionRedTeamStoreError('cannot open filesystem root safely') from error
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
        raise ClinicalActionRedTeamStoreError(f'unsafe action red-team {label} name')
    flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    try:
        descriptor = os.open(name, flags, dir_fd=parent_fd)
    except OSError as error:
        raise ClinicalActionRedTeamStoreError(f'action red-team {label} must be a no-follow directory') from error
    try:
        if owner_only:
            _validate_directory(descriptor, label=label)
        elif not stat.S_ISDIR(os.fstat(descriptor).st_mode):  # pragma: no cover - O_DIRECTORY backstop
            raise ClinicalActionRedTeamStoreError(f'action red-team {label} must be a directory')
    except Exception:
        os.close(descriptor)
        raise
    return descriptor


def _validate_directory(directory_fd: int, *, label: str) -> None:
    metadata = os.fstat(directory_fd)
    if not stat.S_ISDIR(metadata.st_mode):
        raise ClinicalActionRedTeamStoreError(f'action red-team {label} must be a directory')
    _validate_owner(metadata, label=label)
    if stat.S_IMODE(metadata.st_mode) != _OWNER_DIRECTORY_MODE:
        raise ClinicalActionRedTeamStoreError(f'action red-team {label} must have mode 0700')


def _validate_owner(metadata: os.stat_result, *, label: str) -> None:
    if hasattr(os, 'getuid') and metadata.st_uid != os.getuid():
        raise ClinicalActionRedTeamStoreError(f'action red-team {label} must be owned by the current user')


def _run_directory_name(run_id: str) -> str:
    return f'run-{sha256_bytes(run_id.encode("utf-8"))}'


def _write_all(file_fd: int, payload: bytes) -> None:
    offset = 0
    while offset < len(payload):
        written = os.write(file_fd, payload[offset:])
        if written <= 0:  # pragma: no cover - defensive OS contract
            raise OSError('short write while persisting action red-team store artifact')
        offset += written
