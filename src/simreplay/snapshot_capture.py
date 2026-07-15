"""Capture-to-release bridge for content-addressing controller-retained source bytes."""

from __future__ import annotations

import os
import stat
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from simreplay.canonical import sha256_bytes, sha256_json
from simreplay.snapshot_capture_schema import SnapshotCapturedSource, SnapshotCaptureManifest
from simreplay.snapshot_witness import build_snapshot_checkpoint
from simreplay.snapshot_witness_schema import SnapshotCheckpoint, SnapshotResponseHeader, SnapshotSourceCommitment

DEFAULT_MAXIMUM_CAPTURE_BYTES = 64 * 1024 * 1024


class SnapshotCaptureError(ValueError):
    """Raised when retained capture bytes or their filesystem boundary are unsafe."""


def build_checkpoint_from_capture(
    manifest: SnapshotCaptureManifest,
    *,
    snapshot_root: Path,
    created_at: datetime | None = None,
    maximum_source_bytes: int = DEFAULT_MAXIMUM_CAPTURE_BYTES,
) -> SnapshotCheckpoint:
    """Hash retained regular files and bind them to a witnessable checkpoint.

    The bridge never trusts a digest or byte count supplied by a caller. Files are
    opened relative to a non-symlink directory with ``O_NOFOLLOW`` at every path
    component, read with a hard size limit, and checked for mutation while open.
    HTTP metadata is still a controller assertion; external witnesses independently
    reproduce it before the checkpoint can enter a release.
    """

    manifest = SnapshotCaptureManifest.model_validate_json(manifest.model_dump_json())
    if maximum_source_bytes <= 0:
        raise SnapshotCaptureError('maximum source bytes must be positive')
    root_fd = _open_root(snapshot_root)
    try:
        commitments = tuple(
            _build_source_commitment(root_fd, source, maximum_source_bytes=maximum_source_bytes)
            for source in manifest.sources
        )
    finally:
        os.close(root_fd)
    observed_created_at = created_at or datetime.now(UTC)
    if observed_created_at.tzinfo is None or observed_created_at.utcoffset() is None:
        raise SnapshotCaptureError('checkpoint creation time must be timezone-aware')
    if observed_created_at < manifest.capture_finished_at:
        raise SnapshotCaptureError('checkpoint cannot be created before the capture finished')
    return build_snapshot_checkpoint(
        checkpoint_id=manifest.checkpoint_id,
        capture_started_at=manifest.capture_started_at,
        capture_finished_at=manifest.capture_finished_at,
        created_at=observed_created_at,
        planning_cutoff_at=manifest.planning_cutoff_at,
        sources=commitments,
    )


def _open_root(snapshot_root: Path) -> int:
    root = Path(snapshot_root)
    if not root.is_absolute():
        raise SnapshotCaptureError('snapshot capture root must be absolute')
    flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    try:
        descriptor = os.open(root, flags)
    except OSError as error:
        raise SnapshotCaptureError('snapshot capture root must be a real directory, not a symlink') from error
    metadata = os.fstat(descriptor)
    if not stat.S_ISDIR(metadata.st_mode):
        os.close(descriptor)
        raise SnapshotCaptureError('snapshot capture root must be a directory')
    return descriptor


def _build_source_commitment(
    root_fd: int,
    source: SnapshotCapturedSource,
    *,
    maximum_source_bytes: int,
) -> SnapshotSourceCommitment:
    payload = _read_regular_file_below(
        root_fd,
        PurePosixPath(source.artifact_relative_path),
        maximum_bytes=maximum_source_bytes,
    )
    normalized_headers = tuple((header.name, header.value) for header in source.response_headers)
    required_names = set(source.required_response_header_names)
    required_headers = tuple(
        SnapshotResponseHeader(name=header.name, value=header.value)
        for header in source.response_headers
        if header.name in required_names
    )
    return SnapshotSourceCommitment(
        source_id=source.source_id,
        requested_url=source.requested_url,
        final_url=source.final_url,
        redirect_chain=source.redirect_chain,
        http_status=source.http_status,
        content_sha256=sha256_bytes(payload),
        byte_length=len(payload),
        captured_at=source.captured_at,
        response_headers_sha256=sha256_json(normalized_headers),
        required_response_headers=required_headers,
    )


def _read_regular_file_below(root_fd: int, relative: PurePosixPath, *, maximum_bytes: int) -> bytes:
    directory_fd = os.dup(root_fd)
    try:
        for component in relative.parts[:-1]:
            next_fd = os.open(
                component,
                os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0),
                dir_fd=directory_fd,
            )
            os.close(directory_fd)
            directory_fd = next_fd
        file_fd = os.open(relative.parts[-1], os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0), dir_fd=directory_fd)
        try:
            before = os.fstat(file_fd)
            if not stat.S_ISREG(before.st_mode):
                raise SnapshotCaptureError('snapshot capture artifacts must be regular files')
            if before.st_size <= 0:
                raise SnapshotCaptureError('snapshot capture artifacts cannot be empty')
            if before.st_size > maximum_bytes:
                raise SnapshotCaptureError(f'snapshot capture artifact exceeds {maximum_bytes} bytes')
            chunks: list[bytes] = []
            remaining = maximum_bytes + 1
            while remaining > 0:
                chunk = os.read(file_fd, min(1024 * 1024, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            payload = b''.join(chunks)
            after = os.fstat(file_fd)
            identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            identity_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
            if identity_before != identity_after or len(payload) != before.st_size:
                raise SnapshotCaptureError('snapshot capture artifact changed while it was being hashed')
            if len(payload) > maximum_bytes:
                raise SnapshotCaptureError(f'snapshot capture artifact exceeds {maximum_bytes} bytes')
            return payload
        finally:
            os.close(file_fd)
    except SnapshotCaptureError:
        raise
    except OSError as error:
        raise SnapshotCaptureError('snapshot capture artifact path is missing or crosses a symlink') from error
    finally:
        os.close(directory_fd)
