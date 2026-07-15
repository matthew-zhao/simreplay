"""Strict contracts for externally witnessed source snapshots.

The witness protocol is intentionally separate from simulator-run receipts.  A
witness independently retrieves the public HTTPS resources named by a checkpoint
and signs what it observed.  A release controller accepts a checkpoint only after
verifying a precommitted quorum of distinct witness operators and keys.
"""

from __future__ import annotations

import base64
import binascii
from datetime import datetime
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import AwareDatetime, Field, field_validator, model_validator

from simreplay.canonical import sha256_json
from simreplay.schema import SHA256_PATTERN, StrictModel

SNAPSHOT_CHECKPOINT_SCHEMA = 'simreplay.snapshot-checkpoint.v0.1'
SNAPSHOT_WITNESS_REQUEST_SCHEMA = 'simreplay.snapshot-witness-request.v0.1'
SNAPSHOT_WITNESS_RECEIPT_SCHEMA = 'simreplay.snapshot-witness-receipt.v0.1'
SNAPSHOT_WITNESS_POLICY_SCHEMA = 'simreplay.snapshot-witness-policy.v0.1'
SNAPSHOT_WITNESS_VERIFICATION_SCHEMA = 'simreplay.snapshot-witness-verification.v0.1'

_IDENTIFIER_PATTERN = r'^[a-zA-Z0-9][a-zA-Z0-9._-]{1,127}$'
_HEADER_NAME_PATTERN = r'^[a-z0-9][a-z0-9-]{0,126}$'


def _validate_https_url(value: str) -> str:
    if any(ord(character) <= 32 or ord(character) == 127 for character in value):
        raise ValueError('snapshot URLs cannot contain whitespace or control characters')
    try:
        value.encode('ascii')
    except UnicodeEncodeError as error:
        raise ValueError('snapshot URLs must be ASCII') from error
    parsed = urlsplit(value)
    if (
        parsed.scheme != 'https'
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or parsed.port not in {None, 443}
    ):
        raise ValueError('snapshot URLs must be credential-free HTTPS URLs on port 443 with no fragment')
    try:
        parsed.hostname.encode('ascii')
    except UnicodeEncodeError as error:
        raise ValueError('snapshot URL hostnames must be ASCII') from error
    return value


class SnapshotResponseHeader(StrictModel):
    """One response header whose exact value is required during re-fetch."""

    name: str = Field(pattern=_HEADER_NAME_PATTERN)
    value: str = Field(min_length=1, max_length=4096)

    @field_validator('name')
    @classmethod
    def require_lower_case_name(cls, value: str) -> str:
        if value != value.lower():
            raise ValueError('snapshot response-header names must be lower-case')
        return value

    @field_validator('value')
    @classmethod
    def require_canonical_value(cls, value: str) -> str:
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError('snapshot response-header values cannot contain control characters')
        canonical = ' '.join(value.strip().split())
        if value != canonical:
            raise ValueError('snapshot response-header values must use canonical whitespace')
        return value


class SnapshotSourceCommitment(StrictModel):
    """Content and HTTP metadata retained by the release controller."""

    source_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    requested_url: str
    final_url: str
    redirect_chain: tuple[str, ...] = Field(min_length=1, max_length=8)
    http_status: Literal[200] = 200
    content_sha256: str = Field(pattern=SHA256_PATTERN)
    byte_length: int = Field(gt=0)
    captured_at: AwareDatetime
    response_headers_sha256: str = Field(pattern=SHA256_PATTERN)
    required_response_headers: tuple[SnapshotResponseHeader, ...] = Field(default_factory=tuple, max_length=16)
    fetch_profile: Literal['https-get-identity-v0.1'] = 'https-get-identity-v0.1'

    @field_validator('requested_url', 'final_url')
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        return _validate_https_url(value)

    @field_validator('redirect_chain')
    @classmethod
    def validate_redirect_urls(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for url in value:
            _validate_https_url(url)
        return value

    @model_validator(mode='after')
    def validate_http_identity(self) -> Self:
        if self.redirect_chain[0] != self.requested_url or self.redirect_chain[-1] != self.final_url:
            raise ValueError('redirect chain must start at requested_url and end at final_url')
        header_names = [header.name for header in self.required_response_headers]
        if len(header_names) != len(set(header_names)):
            raise ValueError('required response-header names must be unique')
        return self


class SnapshotCheckpoint(StrictModel):
    """Controller-created commitment to exact captured source bytes."""

    schema_version: Literal['simreplay.snapshot-checkpoint.v0.1'] = SNAPSHOT_CHECKPOINT_SCHEMA
    checkpoint_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    capture_started_at: AwareDatetime
    capture_finished_at: AwareDatetime
    created_at: AwareDatetime
    planning_cutoff_at: AwareDatetime | None = None
    sources: tuple[SnapshotSourceCommitment, ...] = Field(min_length=1)
    source_manifest_sha256: str = Field(pattern=SHA256_PATTERN)

    @model_validator(mode='after')
    def validate_checkpoint(self) -> Self:
        if _as_datetime(self.capture_finished_at) < _as_datetime(self.capture_started_at):
            raise ValueError('snapshot capture cannot finish before it starts')
        if _as_datetime(self.created_at) < _as_datetime(self.capture_finished_at):
            raise ValueError('snapshot checkpoint cannot be created before capture finishes')
        if self.planning_cutoff_at is not None and _as_datetime(self.created_at) > _as_datetime(
            self.planning_cutoff_at
        ):
            raise ValueError('prospective snapshot checkpoint must be created before its planning cutoff')
        source_ids = [source.source_id for source in self.sources]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError('snapshot source IDs must be unique')
        requested_urls = [source.requested_url for source in self.sources]
        if len(requested_urls) != len(set(requested_urls)):
            raise ValueError('snapshot requested URLs must be unique')
        for source in self.sources:
            captured_at = _as_datetime(source.captured_at)
            if not _as_datetime(self.capture_started_at) <= captured_at <= _as_datetime(self.capture_finished_at):
                raise ValueError('source capture timestamp is outside the checkpoint capture window')
        if sha256_json(self.sources) != self.source_manifest_sha256:
            raise ValueError('snapshot source-manifest hash does not match sources')
        return self


class SnapshotWitnessRequest(StrictModel):
    """Nonce-bound request sent to each independent witness broker."""

    schema_version: Literal['simreplay.snapshot-witness-request.v0.1'] = SNAPSHOT_WITNESS_REQUEST_SCHEMA
    request_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    checkpoint: SnapshotCheckpoint
    checkpoint_sha256: str = Field(pattern=SHA256_PATTERN)
    nonce: str = Field(pattern=SHA256_PATTERN)
    issued_at: AwareDatetime
    expires_at: AwareDatetime
    required_witness_mode: Literal['independent_https_refetch'] = 'independent_https_refetch'

    @model_validator(mode='after')
    def validate_request(self) -> Self:
        if sha256_json(self.checkpoint) != self.checkpoint_sha256:
            raise ValueError('witness request checkpoint hash does not match embedded checkpoint')
        if _as_datetime(self.issued_at) < _as_datetime(self.checkpoint.created_at):
            raise ValueError('witness request cannot precede checkpoint creation')
        if _as_datetime(self.expires_at) <= _as_datetime(self.issued_at):
            raise ValueError('witness request expiration must follow issuance')
        if self.checkpoint.planning_cutoff_at is not None and _as_datetime(self.expires_at) > _as_datetime(
            self.checkpoint.planning_cutoff_at
        ):
            raise ValueError('prospective witness request must expire by its planning cutoff')
        return self


class SnapshotWitnessObservation(StrictModel):
    """HTTP identity and bytes independently observed by one witness."""

    source_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    requested_url: str
    final_url: str
    redirect_chain: tuple[str, ...] = Field(min_length=1, max_length=8)
    http_status: int = Field(ge=100, le=599)
    content_sha256: str = Field(pattern=SHA256_PATTERN)
    byte_length: int = Field(ge=0)
    fetched_at: AwareDatetime
    response_headers_sha256: str = Field(pattern=SHA256_PATTERN)
    required_response_headers: tuple[SnapshotResponseHeader, ...] = Field(default_factory=tuple, max_length=16)

    @field_validator('requested_url', 'final_url')
    @classmethod
    def validate_observation_url(cls, value: str) -> str:
        return _validate_https_url(value)

    @field_validator('redirect_chain')
    @classmethod
    def validate_observation_redirects(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for url in value:
            _validate_https_url(url)
        return value

    @model_validator(mode='after')
    def validate_observation(self) -> Self:
        if self.redirect_chain[0] != self.requested_url or self.redirect_chain[-1] != self.final_url:
            raise ValueError('observation redirect chain must bind requested and final URLs')
        names = [header.name for header in self.required_response_headers]
        if len(names) != len(set(names)):
            raise ValueError('observed required response-header names must be unique')
        return self


class SnapshotWitnessStatement(StrictModel):
    """Canonical payload covered by an external witness signature."""

    schema_version: Literal['simreplay.snapshot-witness-receipt.v0.1'] = SNAPSHOT_WITNESS_RECEIPT_SCHEMA
    witness_mode: Literal['independent_https_refetch'] = 'independent_https_refetch'
    witness_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    operator_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    public_key_sha256: str = Field(pattern=SHA256_PATTERN)
    fetcher_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    transport_policy: Literal['https_only_exact_host_allowlist_no_proxy'] = 'https_only_exact_host_allowlist_no_proxy'
    request_sha256: str = Field(pattern=SHA256_PATTERN)
    checkpoint_sha256: str = Field(pattern=SHA256_PATTERN)
    request_nonce: str = Field(pattern=SHA256_PATTERN)
    observed_at: AwareDatetime
    observations: tuple[SnapshotWitnessObservation, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_statement(self) -> Self:
        source_ids = [observation.source_id for observation in self.observations]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError('witness observation source IDs must be unique')
        if any(
            _as_datetime(observation.fetched_at) > _as_datetime(self.observed_at) for observation in self.observations
        ):
            raise ValueError('witness observation cannot be fetched after statement observation time')
        return self


class SnapshotWitnessReceipt(StrictModel):
    """Detached Ed25519 signature over a canonical witness statement."""

    schema_version: Literal['simreplay.snapshot-witness-receipt.v0.1'] = SNAPSHOT_WITNESS_RECEIPT_SCHEMA
    signature_algorithm: Literal['ed25519'] = 'ed25519'
    statement: SnapshotWitnessStatement
    signature_base64: str = Field(min_length=88, max_length=88)

    @field_validator('signature_base64')
    @classmethod
    def validate_signature_encoding(cls, value: str) -> str:
        try:
            decoded = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError('witness signature is not canonical base64') from error
        if len(decoded) != 64 or base64.b64encode(decoded).decode('ascii') != value:
            raise ValueError('witness signature must be a canonical 64-byte Ed25519 signature')
        return value


class TrustedSnapshotWitness(StrictModel):
    """One precommitted witness identity, operator, key, and fetcher build."""

    witness_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    operator_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    public_key_sha256: str = Field(pattern=SHA256_PATTERN)
    accepted_fetcher_artifact_sha256s: tuple[str, ...] = Field(min_length=1)

    @field_validator('accepted_fetcher_artifact_sha256s')
    @classmethod
    def validate_fetcher_hashes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) != len(set(value)):
            raise ValueError('accepted witness fetcher artifact hashes must be unique')
        if any(len(item) != 64 or any(character not in '0123456789abcdef' for character in item) for item in value):
            raise ValueError('accepted witness fetcher artifacts must be SHA-256 hex digests')
        return value


class SnapshotWitnessQuorumPolicy(StrictModel):
    """Precommitted trust roots and independence requirements for a release."""

    schema_version: Literal['simreplay.snapshot-witness-policy.v0.1'] = SNAPSHOT_WITNESS_POLICY_SCHEMA
    policy_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    trusted_witnesses: tuple[TrustedSnapshotWitness, ...] = Field(min_length=2)
    minimum_valid_witnesses: int = Field(default=2, ge=2)
    minimum_distinct_operators: int = Field(default=2, ge=2)
    maximum_clock_skew_seconds: int = Field(default=60, ge=0, le=600)
    require_pre_planning_cutoff: bool = True
    require_all_supplied_receipts_valid: Literal[True] = True

    @model_validator(mode='after')
    def validate_policy(self) -> Self:
        witness_ids = [witness.witness_id for witness in self.trusted_witnesses]
        operator_ids = [witness.operator_id for witness in self.trusted_witnesses]
        key_hashes = [witness.public_key_sha256 for witness in self.trusted_witnesses]
        if len(witness_ids) != len(set(witness_ids)):
            raise ValueError('trusted witness IDs must be unique')
        if len(key_hashes) != len(set(key_hashes)):
            raise ValueError('trusted witnesses must use distinct public keys')
        if self.minimum_valid_witnesses > len(self.trusted_witnesses):
            raise ValueError('witness quorum exceeds trusted witness count')
        if self.minimum_distinct_operators > len(set(operator_ids)):
            raise ValueError('operator quorum exceeds distinct trusted operator count')
        return self


class SnapshotWitnessVerification(StrictModel):
    """Content-bound proof that a checkpoint satisfied its witness policy."""

    schema_version: Literal['simreplay.snapshot-witness-verification.v0.1'] = SNAPSHOT_WITNESS_VERIFICATION_SCHEMA
    verified: Literal[True] = True
    checkpoint_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    checkpoint_sha256: str = Field(pattern=SHA256_PATTERN)
    request_sha256: str = Field(pattern=SHA256_PATTERN)
    policy_sha256: str = Field(pattern=SHA256_PATTERN)
    verified_at: AwareDatetime
    valid_witness_ids: tuple[str, ...] = Field(min_length=2)
    distinct_operator_ids: tuple[str, ...] = Field(min_length=2)
    receipt_sha256s: tuple[str, ...] = Field(min_length=2)
    latest_witnessed_at: AwareDatetime
    planning_cutoff_at: AwareDatetime | None = None

    @model_validator(mode='after')
    def validate_verification(self) -> Self:
        if len(self.valid_witness_ids) != len(set(self.valid_witness_ids)):
            raise ValueError('verified witness IDs must be unique')
        if len(self.distinct_operator_ids) != len(set(self.distinct_operator_ids)):
            raise ValueError('verified operator IDs must be unique')
        if len(self.receipt_sha256s) != len(set(self.receipt_sha256s)):
            raise ValueError('verified receipt hashes must be unique')
        if len(self.receipt_sha256s) != len(self.valid_witness_ids):
            raise ValueError('verification requires one receipt hash per witness')
        if _as_datetime(self.verified_at) < _as_datetime(self.latest_witnessed_at):
            raise ValueError('verification timestamp cannot precede witness observations')
        if self.planning_cutoff_at is not None and _as_datetime(self.latest_witnessed_at) > _as_datetime(
            self.planning_cutoff_at
        ):
            raise ValueError('prospective verification contains a post-cutoff witness')
        return self


def _as_datetime(value: datetime) -> datetime:
    """Expose Pydantic's AwareDatetime alias to static checkers."""

    return value
