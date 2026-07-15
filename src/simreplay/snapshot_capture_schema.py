"""Strict controller-side inputs for building snapshot checkpoints from retained bytes."""

from __future__ import annotations

from datetime import datetime
from pathlib import PurePosixPath
from typing import Literal, Self

from pydantic import AwareDatetime, Field, field_validator, model_validator

from simreplay.schema import StrictModel
from simreplay.snapshot_witness_schema import SnapshotResponseHeader

SNAPSHOT_CAPTURE_MANIFEST_SCHEMA = 'simreplay.snapshot-capture-manifest.v0.1'
_IDENTIFIER_PATTERN = r'^[a-zA-Z0-9][a-zA-Z0-9._-]{1,127}$'


class SnapshotCapturedHeader(SnapshotResponseHeader):
    """One normalized response header retained by the capture controller."""


class SnapshotCapturedSource(StrictModel):
    """HTTP metadata plus a safe relative path to exact retained response bytes."""

    source_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    artifact_relative_path: str = Field(min_length=1, max_length=1024)
    requested_url: str
    final_url: str
    redirect_chain: tuple[str, ...] = Field(min_length=1, max_length=8)
    http_status: Literal[200] = 200
    captured_at: AwareDatetime
    response_headers: tuple[SnapshotCapturedHeader, ...] = Field(default_factory=tuple, max_length=256)
    required_response_header_names: tuple[str, ...] = Field(default_factory=tuple, max_length=16)

    @field_validator('artifact_relative_path')
    @classmethod
    def require_safe_relative_path(cls, value: str) -> str:
        relative = PurePosixPath(value)
        if relative.is_absolute() or value in {'', '.'} or '..' in relative.parts or '\\' in value:
            raise ValueError('snapshot artifact path must remain below the capture root')
        if any(part in {'', '.'} for part in relative.parts):
            raise ValueError('snapshot artifact path must be canonical')
        if relative.as_posix() != value:
            raise ValueError('snapshot artifact path must use canonical POSIX separators')
        return value

    @field_validator('required_response_header_names')
    @classmethod
    def require_canonical_header_names(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if value != tuple(sorted(set(value))):
            raise ValueError('required response-header names must be unique and sorted')
        for name in value:
            SnapshotResponseHeader(name=name, value='placeholder')
        return value

    @model_validator(mode='after')
    def validate_http_trace(self) -> Self:
        if self.redirect_chain[0] != self.requested_url or self.redirect_chain[-1] != self.final_url:
            raise ValueError('capture redirect chain must bind requested and final URLs')
        header_pairs = tuple((header.name, header.value) for header in self.response_headers)
        if header_pairs != tuple(sorted(header_pairs)):
            raise ValueError('captured response headers must be normalized and sorted')
        by_name: dict[str, int] = {}
        for header in self.response_headers:
            by_name[header.name] = by_name.get(header.name, 0) + 1
        ambiguous = [name for name in self.required_response_header_names if by_name.get(name) != 1]
        if ambiguous:
            raise ValueError(f'required response headers must occur exactly once in the capture: {ambiguous}')
        return self


class SnapshotCaptureManifest(StrictModel):
    """Controller-retained capture inventory converted into a witnessable checkpoint."""

    schema_version: Literal['simreplay.snapshot-capture-manifest.v0.1'] = SNAPSHOT_CAPTURE_MANIFEST_SCHEMA
    checkpoint_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    capture_started_at: AwareDatetime
    capture_finished_at: AwareDatetime
    planning_cutoff_at: AwareDatetime | None = None
    sources: tuple[SnapshotCapturedSource, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_capture(self) -> Self:
        if _as_datetime(self.capture_finished_at) < _as_datetime(self.capture_started_at):
            raise ValueError('snapshot capture cannot finish before it starts')
        if self.planning_cutoff_at is not None and _as_datetime(self.capture_finished_at) > _as_datetime(
            self.planning_cutoff_at
        ):
            raise ValueError('prospective capture cannot finish after its planning cutoff')
        source_ids = [source.source_id for source in self.sources]
        paths = [source.artifact_relative_path for source in self.sources]
        urls = [source.requested_url for source in self.sources]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError('captured source IDs must be unique')
        if len(paths) != len(set(paths)):
            raise ValueError('captured artifact paths must be unique')
        if len(urls) != len(set(urls)):
            raise ValueError('captured requested URLs must be unique')
        for source in self.sources:
            if (
                not _as_datetime(self.capture_started_at)
                <= _as_datetime(source.captured_at)
                <= _as_datetime(self.capture_finished_at)
            ):
                raise ValueError('source capture timestamp is outside the manifest capture window')
        return self


def _as_datetime(value: datetime) -> datetime:
    return value
