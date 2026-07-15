"""Frozen ClinicalTrials.gov intake for expanding ModelBench anchor coverage.

This module deliberately separates discovery, structural eligibility, scientific
normalization, and external snapshot witnessing.  Passing an earlier gate never
turns a registry record into a leaderboard anchor.
"""

from __future__ import annotations

import enum
import json
import os
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal, Self, cast
from urllib.parse import parse_qs, urlsplit

from pydantic import Field, field_validator, model_validator

from simreplay.canonical import sha256_bytes, sha256_json
from simreplay.modelbench_clinical import historical_anchor_catalog
from simreplay.schema import SHA256_PATTERN, StrictModel
from simreplay.snapshot_witness import verify_snapshot_witness_quorum
from simreplay.snapshot_witness_schema import (
    SnapshotWitnessQuorumPolicy,
    SnapshotWitnessReceipt,
    SnapshotWitnessRequest,
)

MINIMUM_RELEASE_ANCHORS = 30
_NCT_PATTERN = r'^NCT[0-9]{8}$'
_REQUIRED_PARAMETER_KEYS = frozenset(
    {
        'enrollment',
        'accrual',
        'administrative_duration',
        'maximum_followup',
        'control_hazard',
        'dropout',
        'null_effect',
        'target_effect',
        'event_target',
        'target_power',
        'robust_power',
    }
)


class AnchorIntakeError(ValueError):
    """Raised when frozen input or catalog lineage is invalid."""


class AnchorScreenReason(str, enum.Enum):
    NOT_INTERVENTIONAL = 'NOT_INTERVENTIONAL'
    NOT_RANDOMIZED = 'NOT_RANDOMIZED'
    NOT_PARALLEL = 'NOT_PARALLEL'
    ARM_COUNT_LT_2 = 'ARM_COUNT_LT_2'
    NO_BIOLOGICAL_INTERVENTION = 'NO_BIOLOGICAL_INTERVENTION'
    ENROLLMENT_LT_500 = 'ENROLLMENT_LT_500'
    NO_PRIMARY_OUTCOME = 'NO_PRIMARY_OUTCOME'


class AnchorIntakeState(str, enum.Enum):
    SCREENED_OUT = 'screened_out'
    CURATOR_REVIEW_REQUIRED = 'curator_review_required'
    ELIGIBLE_SOURCE_UNWITNESSED = 'eligible_source_unwitnessed'
    WITNESSED_NORMALIZATION_QUEUE = 'witnessed_normalization_queue'
    NORMALIZED_ADMISSION_CANDIDATE = 'normalized_admission_candidate'
    ACTIVE_TRANSPARENT_DEVELOPMENT = 'active_transparent_development'


class FrozenCtgovSnapshotReceipt(StrictModel):
    """Operator-supplied receipt for one raw API-v2 study response on disk."""

    schema_version: Literal['simreplay.ctgov-anchor-snapshot-receipt.v0.1'] = (
        'simreplay.ctgov-anchor-snapshot-receipt.v0.1'
    )
    snapshot_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    registry_id: str = Field(pattern=_NCT_PATTERN)
    source_url: str = Field(min_length=1)
    retrieved_at: datetime
    artifact_relative_path: str = Field(min_length=1)
    artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    byte_count: int = Field(ge=2)

    @field_validator('retrieved_at')
    @classmethod
    def require_offset(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('snapshot retrieval time must include a UTC offset')
        return value

    @model_validator(mode='after')
    def validate_location(self) -> Self:
        relative = PurePosixPath(self.artifact_relative_path)
        if relative.is_absolute() or '..' in relative.parts or str(relative) in {'', '.'}:
            raise ValueError('snapshot artifact path must remain below its snapshot root')
        parsed = urlsplit(self.source_url)
        expected_path = f'/api/v2/studies/{self.registry_id}'
        if (
            parsed.scheme != 'https'
            or parsed.hostname != 'clinicaltrials.gov'
            or parsed.port is not None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or parsed.path.rstrip('/') != expected_path
        ):
            raise ValueError('snapshot URL must be the exact ClinicalTrials.gov API-v2 study endpoint')
        query = parse_qs(parsed.query, keep_blank_values=True)
        if query not in ({}, {'format': ['json']}):
            raise ValueError('snapshot URL may only include format=json')
        return self


class AnchorDiscoveryCandidate(StrictModel):
    """Mechanical facts extracted from frozen bytes; never an admission record."""

    schema_version: Literal['simreplay.modelbench-anchor-candidate.v0.1'] = 'simreplay.modelbench-anchor-candidate.v0.1'
    registry_id: str = Field(pattern=_NCT_PATTERN)
    title: str = Field(min_length=1)
    source_url: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    snapshot_retrieved_at: datetime
    source_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    study_type: str | None = None
    phases: tuple[str, ...] = ()
    allocation: str | None = None
    intervention_model: str | None = None
    primary_purpose: str | None = None
    masking: str | None = None
    enrollment_count: int | None = Field(default=None, ge=0)
    arm_count: int = Field(ge=0)
    biological_intervention_count: int = Field(ge=0)
    conditions: tuple[str, ...] = ()
    biological_interventions: tuple[str, ...] = ()
    primary_outcomes: tuple[str, ...] = ()
    has_results: bool
    study_first_post_date: date | None = None
    results_first_post_date: date | None = None

    @field_validator('phases', 'conditions', 'biological_interventions', 'primary_outcomes')
    @classmethod
    def require_canonical_sets(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if value != tuple(sorted(set(value))):
            raise ValueError('candidate tuple fields must be unique and sorted')
        return value


class AnchorCurationDecision(StrictModel):
    """Human review of facts that registry structure alone cannot establish."""

    schema_version: Literal['simreplay.modelbench-anchor-curation.v0.1'] = 'simreplay.modelbench-anchor-curation.v0.1'
    registry_id: str = Field(pattern=_NCT_PATTERN)
    candidate_sha256: str = Field(pattern=SHA256_PATTERN)
    vaccine_prevention_trial: bool
    clinically_relevant_efficacy_endpoint: bool
    time_to_first_event_surrogate_reviewed: bool
    reviewer_id: str = Field(min_length=1)
    reviewed_at: datetime
    review_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    notes: str = Field(min_length=1)

    @field_validator('reviewed_at')
    @classmethod
    def require_offset(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('curation review time must include a UTC offset')
        return value

    @property
    def accepted(self) -> bool:
        return (
            self.vaccine_prevention_trial
            and self.clinically_relevant_efficacy_endpoint
            and self.time_to_first_event_surrogate_reviewed
        )


class AnchorSourceLocator(StrictModel):
    """One normalized field locator bound to exact witnessed source bytes."""

    artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    locator: str = Field(min_length=1)


class AnchorNormalizationDossier(StrictModel):
    """Binding of a complete normalized draft to independent review artifacts."""

    schema_version: Literal['simreplay.modelbench-anchor-normalization.v0.1'] = (
        'simreplay.modelbench-anchor-normalization.v0.1'
    )
    registry_id: str = Field(pattern=_NCT_PATTERN)
    candidate_sha256: str = Field(pattern=SHA256_PATTERN)
    curation_sha256: str = Field(pattern=SHA256_PATTERN)
    source_witness_binding_sha256: str = Field(pattern=SHA256_PATTERN)
    normalized_anchor_sha256: str = Field(pattern=SHA256_PATTERN)
    planning_cutoff: date
    parameter_provenance: dict[str, Literal['direct_anchor', 'retrospective_moment_match', 'simulator_surrogate']]
    source_locators: tuple[AnchorSourceLocator, ...] = Field(min_length=1)
    surrogate_limitations: tuple[str, ...] = Field(min_length=1)
    clinical_statistical_reviewer_id: str = Field(min_length=1)
    clinical_statistical_review_sha256: str = Field(pattern=SHA256_PATTERN)
    source_provenance_reviewer_id: str = Field(min_length=1)
    source_provenance_review_sha256: str = Field(pattern=SHA256_PATTERN)
    reviewed_at: datetime

    @field_validator('reviewed_at')
    @classmethod
    def require_offset(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('normalization review time must include a UTC offset')
        return value

    @model_validator(mode='after')
    def require_complete_independent_review(self) -> Self:
        if set(self.parameter_provenance) != _REQUIRED_PARAMETER_KEYS:
            missing = sorted(_REQUIRED_PARAMETER_KEYS - set(self.parameter_provenance))
            extra = sorted(set(self.parameter_provenance) - _REQUIRED_PARAMETER_KEYS)
            raise ValueError(f'normalization provenance inventory mismatch; missing={missing}, extra={extra}')
        if self.clinical_statistical_reviewer_id == self.source_provenance_reviewer_id:
            raise ValueError('clinical/statistical and provenance reviewers must be distinct')
        locator_keys = tuple((item.artifact_sha256, item.locator) for item in self.source_locators)
        if locator_keys != tuple(sorted(set(locator_keys))):
            raise ValueError('source locators must be unique and sorted')
        return self


class VerifiedSourceWitnessBinding(StrictModel):
    """External verification that exact source bytes were witnessed before cutoff.

    Cryptographic verification occurs outside this module. This record binds its
    result; it cannot turn a local self-assertion into an external witness.
    """

    schema_version: Literal['simreplay.modelbench-anchor-witness-binding.v0.1'] = (
        'simreplay.modelbench-anchor-witness-binding.v0.1'
    )
    registry_id: str = Field(pattern=_NCT_PATTERN)
    candidate_sha256: str = Field(pattern=SHA256_PATTERN)
    witnessed_source_artifact_sha256s: tuple[str, ...] = Field(min_length=1)
    source_checkpoint_sha256: str = Field(pattern=SHA256_PATTERN)
    witness_set_sha256: str = Field(pattern=SHA256_PATTERN)
    witness_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    verifier_receipt_sha256: str = Field(pattern=SHA256_PATTERN)
    verifier_id: str = Field(min_length=1)
    verified_at: datetime
    checkpoint_created_at: datetime
    latest_witnessed_at: datetime
    planning_cutoff: datetime
    required_witness_count: int = Field(ge=2)
    verified_witness_count: int = Field(ge=2)
    verification_passed: Literal[True] = True

    @field_validator('witnessed_source_artifact_sha256s')
    @classmethod
    def require_canonical_artifact_inventory(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if value != tuple(sorted(set(value))):
            raise ValueError('witnessed source artifacts must be unique and sorted')
        return value

    @field_validator('verified_at', 'checkpoint_created_at', 'latest_witnessed_at', 'planning_cutoff')
    @classmethod
    def require_offset(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('witness verification time must include a UTC offset')
        return value

    @model_validator(mode='after')
    def require_quorum(self) -> Self:
        if self.verified_witness_count < self.required_witness_count:
            raise ValueError('verified external witnesses do not satisfy the declared quorum')
        if self.checkpoint_created_at > self.latest_witnessed_at:
            raise ValueError('latest source witness cannot precede checkpoint creation')
        if self.latest_witnessed_at > self.planning_cutoff:
            raise ValueError('Tier A source witnesses must exist no later than the planning cutoff')
        if self.verified_at < self.latest_witnessed_at:
            raise ValueError('source witness verification cannot predate the witnessed checkpoint')
        return self


def verify_and_build_source_witness_binding(
    *,
    candidate: AnchorDiscoveryCandidate,
    request: SnapshotWitnessRequest,
    receipts: Sequence[SnapshotWitnessReceipt],
    policy: SnapshotWitnessQuorumPolicy,
    public_key_paths: Mapping[str, Path],
    verifier_id: str,
    verified_at: datetime,
    openssl_executable: Path | None = None,
) -> VerifiedSourceWitnessBinding:
    """Re-verify a signed quorum and derive an anchor binding from its checkpoint.

    This is the supported bridge from the external witness protocol into anchor
    intake.  It intentionally accepts signed receipts and trust roots rather than
    a caller-authored verification summary.
    """

    verification = verify_snapshot_witness_quorum(
        request,
        receipts,
        policy,
        public_key_paths=public_key_paths,
        verified_at=verified_at,
        openssl_executable=openssl_executable,
    )
    if verification.planning_cutoff_at is None:
        raise AnchorIntakeError('anchor source witnessing requires a prospective planning cutoff')
    matching_sources = tuple(
        source
        for source in request.checkpoint.sources
        if source.content_sha256 == candidate.source_artifact_sha256 and source.requested_url == candidate.source_url
    )
    if len(matching_sources) != 1:
        raise AnchorIntakeError(
            'witness checkpoint must contain exactly one source matching the frozen candidate URL and bytes'
        )
    witnessed_artifacts = tuple(sorted({source.content_sha256 for source in request.checkpoint.sources}))
    witness_set_sha256 = sha256_json(
        {
            'valid_witness_ids': verification.valid_witness_ids,
            'distinct_operator_ids': verification.distinct_operator_ids,
            'receipt_sha256s': verification.receipt_sha256s,
        }
    )
    return VerifiedSourceWitnessBinding(
        registry_id=candidate.registry_id,
        candidate_sha256=sha256_json(candidate),
        witnessed_source_artifact_sha256s=witnessed_artifacts,
        source_checkpoint_sha256=verification.checkpoint_sha256,
        witness_set_sha256=witness_set_sha256,
        witness_policy_sha256=verification.policy_sha256,
        verifier_receipt_sha256=sha256_json(verification),
        verifier_id=verifier_id,
        verified_at=verification.verified_at,
        checkpoint_created_at=request.checkpoint.created_at,
        latest_witnessed_at=verification.latest_witnessed_at,
        planning_cutoff=verification.planning_cutoff_at,
        required_witness_count=policy.minimum_valid_witnesses,
        verified_witness_count=len(verification.valid_witness_ids),
    )


class AnchorIntakeInventory(StrictModel):
    """Frozen operator inventory consumed by the report CLI."""

    schema_version: Literal['simreplay.modelbench-anchor-intake-inventory.v0.1'] = (
        'simreplay.modelbench-anchor-intake-inventory.v0.1'
    )
    inventory_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    minimum_distinct_release_anchors: int = Field(default=MINIMUM_RELEASE_ANCHORS, ge=30)
    snapshot_receipts: tuple[FrozenCtgovSnapshotReceipt, ...]
    curations: tuple[AnchorCurationDecision, ...] = ()
    normalizations: tuple[AnchorNormalizationDossier, ...] = ()
    source_witness_bindings: tuple[VerifiedSourceWitnessBinding, ...] = ()


class ActiveTransparentAnchorReference(StrictModel):
    anchor_id: str = Field(min_length=1)
    registry_id: str = Field(pattern=_NCT_PATTERN)
    anchor_sha256: str = Field(pattern=SHA256_PATTERN)
    witnessed_for_release: Literal[False] = False


class AnchorCatalogEntry(StrictModel):
    registry_id: str = Field(pattern=_NCT_PATTERN)
    candidate_sha256: str = Field(pattern=SHA256_PATTERN)
    state: AnchorIntakeState
    machine_screen_passed: bool
    screen_reasons: tuple[AnchorScreenReason, ...] = ()
    curation_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    normalization_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    source_witness_binding_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    eligible_for_release_admission_review: bool
    admitted_leaderboard_anchor: Literal[False] = False

    @field_validator('screen_reasons')
    @classmethod
    def require_sorted_reasons(cls, value: tuple[AnchorScreenReason, ...]) -> tuple[AnchorScreenReason, ...]:
        if value != tuple(sorted(set(value), key=lambda item: item.value)):
            raise ValueError('screen reasons must be unique and sorted')
        return value

    @model_validator(mode='after')
    def validate_state_lineage(self) -> Self:
        if self.machine_screen_passed == bool(self.screen_reasons):
            raise ValueError('machine screen result and reason inventory disagree')
        if self.state == AnchorIntakeState.CURATOR_REVIEW_REQUIRED and self.curation_sha256 is not None:
            raise ValueError('pending curator review cannot carry a curation commitment')
        if (
            self.state
            in {
                AnchorIntakeState.ELIGIBLE_SOURCE_UNWITNESSED,
                AnchorIntakeState.WITNESSED_NORMALIZATION_QUEUE,
                AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE,
            }
            and self.curation_sha256 is None
        ):
            raise ValueError('post-curation states require a curation commitment')
        if (
            self.state
            in {
                AnchorIntakeState.WITNESSED_NORMALIZATION_QUEUE,
                AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE,
            }
            and self.source_witness_binding_sha256 is None
        ):
            raise ValueError('Tier A normalization requires a pre-cutoff source-witness binding')
        if self.state == AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE:
            if self.normalization_sha256 is None or not self.eligible_for_release_admission_review:
                raise ValueError('normalized admission candidates require a dossier and admission flag')
        elif self.normalization_sha256 is not None or self.eligible_for_release_admission_review:
            raise ValueError('only normalized, source-witnessed candidates may enter release admission review')
        return self


class AnchorIntakeCatalog(StrictModel):
    schema_version: Literal['simreplay.modelbench-anchor-intake-catalog.v0.1'] = (
        'simreplay.modelbench-anchor-intake-catalog.v0.1'
    )
    minimum_distinct_release_anchors: int = Field(default=MINIMUM_RELEASE_ANCHORS, ge=30)
    active_transparent_anchors: tuple[ActiveTransparentAnchorReference, ...]
    entries: tuple[AnchorCatalogEntry, ...]
    candidate_count: int = Field(ge=0)
    screened_out_count: int = Field(ge=0)
    machine_screen_pass_count: int = Field(ge=0)
    curator_review_required_count: int = Field(ge=0)
    curator_eligible_count: int = Field(ge=0)
    source_witness_required_count: int = Field(ge=0)
    source_witnessed_count: int = Field(ge=0)
    witnessed_normalization_queue_count: int = Field(ge=0)
    normalized_admission_candidate_count: int = Field(ge=0)
    admitted_release_anchor_count: Literal[0] = 0
    transparent_development_anchor_count: int = Field(ge=0)
    transparent_development_shortfall: int = Field(ge=0)
    release_admission_ready_shortfall: int = Field(ge=0)
    official_minting_enabled: Literal[False] = False

    @model_validator(mode='after')
    def validate_counts(self) -> Self:
        if tuple(entry.registry_id for entry in self.entries) != tuple(
            sorted({entry.registry_id for entry in self.entries})
        ):
            raise ValueError('catalog entries must have unique sorted NCT IDs')
        if tuple(item.registry_id for item in self.active_transparent_anchors) != tuple(
            sorted({item.registry_id for item in self.active_transparent_anchors})
        ):
            raise ValueError('active anchors must have unique sorted NCT IDs')
        states = [entry.state for entry in self.entries]
        expected = {
            'candidate_count': len(self.entries),
            'screened_out_count': states.count(AnchorIntakeState.SCREENED_OUT),
            'machine_screen_pass_count': sum(entry.machine_screen_passed for entry in self.entries),
            'curator_review_required_count': states.count(AnchorIntakeState.CURATOR_REVIEW_REQUIRED),
            'curator_eligible_count': sum(
                state
                in {
                    AnchorIntakeState.ELIGIBLE_SOURCE_UNWITNESSED,
                    AnchorIntakeState.WITNESSED_NORMALIZATION_QUEUE,
                    AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE,
                }
                for state in states
            ),
            'source_witness_required_count': states.count(AnchorIntakeState.ELIGIBLE_SOURCE_UNWITNESSED),
            'source_witnessed_count': sum(
                state
                in {
                    AnchorIntakeState.WITNESSED_NORMALIZATION_QUEUE,
                    AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE,
                }
                for state in states
            ),
            'witnessed_normalization_queue_count': states.count(AnchorIntakeState.WITNESSED_NORMALIZATION_QUEUE),
            'normalized_admission_candidate_count': states.count(AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE),
            'transparent_development_anchor_count': len(self.active_transparent_anchors),
            'transparent_development_shortfall': max(
                0, self.minimum_distinct_release_anchors - len(self.active_transparent_anchors)
            ),
            'release_admission_ready_shortfall': max(
                0,
                self.minimum_distinct_release_anchors - states.count(AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE),
            ),
        }
        for field, value in expected.items():
            if getattr(self, field) != value:
                raise ValueError(f'catalog {field} does not match its entries')
        return self


def load_frozen_ctgov_candidate(
    snapshot_root: Path,
    receipt: FrozenCtgovSnapshotReceipt,
) -> AnchorDiscoveryCandidate:
    """Verify one frozen artifact and extract only mechanical discovery facts."""

    root = snapshot_root.resolve(strict=True)
    relative = PurePosixPath(receipt.artifact_relative_path)
    path = root.joinpath(*relative.parts)
    try:
        stat = path.lstat()
    except OSError as error:
        raise AnchorIntakeError(f'cannot inspect frozen CT.gov artifact: {error}') from error
    if path.is_symlink() or not path.is_file() or not os.path.commonpath((root, path.resolve())) == str(root):
        raise AnchorIntakeError('frozen CT.gov artifact must be a regular non-symlink file below the snapshot root')
    try:
        payload = path.read_bytes()
    except OSError as error:
        raise AnchorIntakeError(f'cannot read frozen CT.gov artifact: {error}') from error
    if stat.st_size != receipt.byte_count or len(payload) != receipt.byte_count:
        raise AnchorIntakeError('frozen CT.gov artifact byte count does not match its receipt')
    if sha256_bytes(payload) != receipt.artifact_sha256:
        raise AnchorIntakeError('frozen CT.gov artifact hash does not match its receipt')
    return extract_ctgov_candidate(payload, receipt)


def extract_ctgov_candidate(
    payload: bytes,
    receipt: FrozenCtgovSnapshotReceipt,
) -> AnchorDiscoveryCandidate:
    """Extract a deterministic candidate from a verified ClinicalTrials.gov API-v2 response."""

    try:
        raw = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AnchorIntakeError('frozen CT.gov artifact is not valid JSON') from error
    if not isinstance(raw, dict):
        raise AnchorIntakeError('frozen CT.gov artifact must contain one study object')
    protocol = _mapping(raw.get('protocolSection'))
    identification = _mapping(protocol.get('identificationModule'))
    registry_id = _text(identification.get('nctId'))
    if registry_id is None or registry_id != receipt.registry_id:
        raise AnchorIntakeError('receipt NCT ID does not match the frozen study object')
    title = _text(identification.get('briefTitle')) or _text(identification.get('officialTitle'))
    if not title:
        raise AnchorIntakeError('frozen CT.gov record has no study title')

    design = _mapping(protocol.get('designModule'))
    design_info = _mapping(design.get('designInfo'))
    status = _mapping(protocol.get('statusModule'))
    conditions_module = _mapping(protocol.get('conditionsModule'))
    arms = _mapping(protocol.get('armsInterventionsModule'))
    outcomes = _mapping(protocol.get('outcomesModule'))
    interventions = tuple(item for item in _list_of_mappings(arms.get('interventions')))
    biologicals = tuple(
        sorted(
            {
                name
                for item in interventions
                if _text(item.get('type')) == 'BIOLOGICAL'
                for name in (_text(item.get('name')),)
                if name
            }
        )
    )
    primary_outcomes = tuple(
        sorted(
            {
                measure
                for item in _list_of_mappings(outcomes.get('primaryOutcomes'))
                for measure in (_text(item.get('measure')),)
                if measure
            }
        )
    )
    phases = _sorted_texts(design.get('phases'))
    conditions = _sorted_texts(conditions_module.get('conditions'))
    enrollment = _mapping(design.get('enrollmentInfo')).get('count')
    enrollment_count = enrollment if isinstance(enrollment, int) and not isinstance(enrollment, bool) else None
    has_results = raw.get('hasResults')
    if not isinstance(has_results, bool):
        raise AnchorIntakeError('frozen CT.gov record must declare boolean hasResults')
    return AnchorDiscoveryCandidate(
        registry_id=registry_id,
        title=title,
        source_url=receipt.source_url,
        snapshot_id=receipt.snapshot_id,
        snapshot_retrieved_at=receipt.retrieved_at,
        source_artifact_sha256=receipt.artifact_sha256,
        study_type=_text(design.get('studyType')),
        phases=phases,
        allocation=_text(design_info.get('allocation')),
        intervention_model=_text(design_info.get('interventionModel')),
        primary_purpose=_text(design_info.get('primaryPurpose')),
        masking=_text(_mapping(design_info.get('maskingInfo')).get('masking')),
        enrollment_count=enrollment_count,
        arm_count=len(_list_of_mappings(arms.get('armGroups'))),
        biological_intervention_count=sum(_text(item.get('type')) == 'BIOLOGICAL' for item in interventions),
        conditions=conditions,
        biological_interventions=biologicals,
        primary_outcomes=primary_outcomes,
        has_results=has_results,
        study_first_post_date=_date_from_struct(status.get('studyFirstPostDateStruct')),
        results_first_post_date=_date_from_struct(status.get('resultsFirstPostDateStruct')),
    )


def machine_screen_candidate(candidate: AnchorDiscoveryCandidate) -> tuple[AnchorScreenReason, ...]:
    reasons: set[AnchorScreenReason] = set()
    if candidate.study_type != 'INTERVENTIONAL':
        reasons.add(AnchorScreenReason.NOT_INTERVENTIONAL)
    if candidate.allocation != 'RANDOMIZED':
        reasons.add(AnchorScreenReason.NOT_RANDOMIZED)
    if candidate.intervention_model != 'PARALLEL':
        reasons.add(AnchorScreenReason.NOT_PARALLEL)
    if candidate.arm_count < 2:
        reasons.add(AnchorScreenReason.ARM_COUNT_LT_2)
    if candidate.biological_intervention_count < 1:
        reasons.add(AnchorScreenReason.NO_BIOLOGICAL_INTERVENTION)
    if candidate.enrollment_count is None or candidate.enrollment_count < 500:
        reasons.add(AnchorScreenReason.ENROLLMENT_LT_500)
    if not candidate.primary_outcomes:
        reasons.add(AnchorScreenReason.NO_PRIMARY_OUTCOME)
    return tuple(sorted(reasons, key=lambda item: item.value))


def build_anchor_intake_catalog(
    candidates: Iterable[AnchorDiscoveryCandidate],
    *,
    curations: Iterable[AnchorCurationDecision] = (),
    normalizations: Iterable[AnchorNormalizationDossier] = (),
    source_witness_bindings: Iterable[VerifiedSourceWitnessBinding] = (),
    minimum_distinct_release_anchors: int = MINIMUM_RELEASE_ANCHORS,
) -> AnchorIntakeCatalog:
    """Build a non-minting catalog with content-bound, monotonic intake states."""

    candidate_by_id = _unique_by_registry(candidates, 'candidate')
    curation_by_id = _unique_by_registry(curations, 'curation')
    normalization_by_id = _unique_by_registry(normalizations, 'normalization')
    witness_by_id = _unique_by_registry(source_witness_bindings, 'source witness binding')
    for label, records in (
        ('curation', curation_by_id),
        ('normalization', normalization_by_id),
        ('source witness binding', witness_by_id),
    ):
        unknown = sorted(set(records) - set(candidate_by_id))
        if unknown:
            raise AnchorIntakeError(f'{label} records refer to unknown candidates: {unknown}')

    active = historical_anchor_catalog()
    active_by_registry = {anchor.registry_id: anchor for anchor in active.values()}
    entries: list[AnchorCatalogEntry] = []
    for registry_id, candidate in sorted(candidate_by_id.items()):
        candidate_hash = sha256_json(candidate)
        reasons = machine_screen_candidate(candidate)
        curation = curation_by_id.get(registry_id)
        normalization = normalization_by_id.get(registry_id)
        witness = witness_by_id.get(registry_id)
        _validate_lineage(candidate, candidate_hash, curation, normalization, witness)

        curation_hash = sha256_json(curation) if curation is not None else None
        normalization_hash = sha256_json(normalization) if normalization is not None else None
        witness_hash = sha256_json(witness) if witness is not None else None
        if registry_id in active_by_registry:
            state = AnchorIntakeState.ACTIVE_TRANSPARENT_DEVELOPMENT
        elif reasons or (curation is not None and not curation.accepted):
            state = AnchorIntakeState.SCREENED_OUT
        elif curation is None:
            state = AnchorIntakeState.CURATOR_REVIEW_REQUIRED
        elif witness is None:
            state = AnchorIntakeState.ELIGIBLE_SOURCE_UNWITNESSED
        elif normalization is None:
            state = AnchorIntakeState.WITNESSED_NORMALIZATION_QUEUE
        else:
            state = AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE
        admission_review = state == AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE
        entries.append(
            AnchorCatalogEntry(
                registry_id=registry_id,
                candidate_sha256=candidate_hash,
                state=state,
                machine_screen_passed=not reasons,
                screen_reasons=reasons,
                curation_sha256=curation_hash,
                normalization_sha256=normalization_hash,
                source_witness_binding_sha256=witness_hash,
                eligible_for_release_admission_review=admission_review,
            )
        )

    states = [entry.state for entry in entries]
    active_references = tuple(
        sorted(
            (
                ActiveTransparentAnchorReference(
                    anchor_id=anchor.anchor_id.value,
                    registry_id=anchor.registry_id,
                    anchor_sha256=sha256_json(anchor),
                )
                for anchor in active.values()
            ),
            key=lambda item: item.registry_id,
        )
    )
    admission_candidate_count = states.count(AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE)
    return AnchorIntakeCatalog(
        minimum_distinct_release_anchors=minimum_distinct_release_anchors,
        active_transparent_anchors=active_references,
        entries=tuple(entries),
        candidate_count=len(entries),
        screened_out_count=states.count(AnchorIntakeState.SCREENED_OUT),
        machine_screen_pass_count=sum(entry.machine_screen_passed for entry in entries),
        curator_review_required_count=states.count(AnchorIntakeState.CURATOR_REVIEW_REQUIRED),
        curator_eligible_count=sum(
            state
            in {
                AnchorIntakeState.ELIGIBLE_SOURCE_UNWITNESSED,
                AnchorIntakeState.WITNESSED_NORMALIZATION_QUEUE,
                AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE,
            }
            for state in states
        ),
        source_witness_required_count=states.count(AnchorIntakeState.ELIGIBLE_SOURCE_UNWITNESSED),
        source_witnessed_count=sum(
            state
            in {
                AnchorIntakeState.WITNESSED_NORMALIZATION_QUEUE,
                AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE,
            }
            for state in states
        ),
        witnessed_normalization_queue_count=states.count(AnchorIntakeState.WITNESSED_NORMALIZATION_QUEUE),
        normalized_admission_candidate_count=admission_candidate_count,
        transparent_development_anchor_count=len(active_references),
        transparent_development_shortfall=max(0, minimum_distinct_release_anchors - len(active_references)),
        release_admission_ready_shortfall=max(0, minimum_distinct_release_anchors - admission_candidate_count),
    )


def build_anchor_intake_catalog_from_inventory(
    snapshot_root: Path,
    inventory: AnchorIntakeInventory,
) -> AnchorIntakeCatalog:
    """Verify every frozen snapshot before building a catalog report."""

    candidates = tuple(load_frozen_ctgov_candidate(snapshot_root, receipt) for receipt in inventory.snapshot_receipts)
    return build_anchor_intake_catalog(
        candidates,
        curations=inventory.curations,
        normalizations=inventory.normalizations,
        source_witness_bindings=inventory.source_witness_bindings,
        minimum_distinct_release_anchors=inventory.minimum_distinct_release_anchors,
    )


def _validate_lineage(
    candidate: AnchorDiscoveryCandidate,
    candidate_hash: str,
    curation: AnchorCurationDecision | None,
    normalization: AnchorNormalizationDossier | None,
    witness: VerifiedSourceWitnessBinding | None,
) -> None:
    if normalization is not None and (curation is None or not curation.accepted or witness is None):
        raise AnchorIntakeError('normalization requires accepted curation and a pre-cutoff source witness')
    for label, record in (('curation', curation), ('normalization', normalization), ('witness', witness)):
        if record is not None and record.candidate_sha256 != candidate_hash:
            raise AnchorIntakeError(f'{label} candidate commitment does not match the frozen candidate')
    if normalization is not None and normalization.curation_sha256 != sha256_json(curation):
        raise AnchorIntakeError('normalization curation commitment does not match the accepted decision')
    if witness is not None:
        if candidate.source_artifact_sha256 not in witness.witnessed_source_artifact_sha256s:
            raise AnchorIntakeError('witness binding omits the frozen candidate source artifact')
        if candidate.snapshot_retrieved_at > witness.checkpoint_created_at:
            raise AnchorIntakeError('source checkpoint predates the frozen snapshot retrieval')
    if normalization is not None:
        assert witness is not None
        if normalization.source_witness_binding_sha256 != sha256_json(witness):
            raise AnchorIntakeError('normalization does not bind the verified source witness')
        if normalization.planning_cutoff != witness.planning_cutoff.date():
            raise AnchorIntakeError('normalization planning cutoff does not match the source witness binding')
        located_artifacts = {locator.artifact_sha256 for locator in normalization.source_locators}
        unwitnessed = sorted(located_artifacts - set(witness.witnessed_source_artifact_sha256s))
        if unwitnessed:
            raise AnchorIntakeError(f'normalization cites unwitnessed source artifacts: {unwitnessed}')


def _unique_by_registry(records: Iterable[Any], label: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for record in records:
        registry_id = record.registry_id
        if registry_id in result:
            raise AnchorIntakeError(f'duplicate {label} NCT ID: {registry_id}')
        result[registry_id] = record
    return result


def _mapping(value: object) -> Mapping[str, Any]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        return {}
    return cast(dict[str, Any], value)


def _list_of_mappings(value: object) -> tuple[Mapping[str, Any], ...]:
    if not isinstance(value, list):
        return ()
    result: list[Mapping[str, Any]] = []
    for item in value:
        if isinstance(item, dict) and all(isinstance(key, str) for key in item):
            result.append(cast(dict[str, Any], item))
    return tuple(result)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _sorted_texts(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(sorted({item for item in value if isinstance(item, str) and item}))


def _date_from_struct(value: object) -> date | None:
    text = _text(_mapping(value).get('date'))
    if text is None:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise AnchorIntakeError(f'invalid ISO date in frozen CT.gov record: {text}') from error
