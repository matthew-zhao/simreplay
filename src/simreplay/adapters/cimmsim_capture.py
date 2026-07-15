"""Local verifier for manually captured C-ImmSim remote-report artifacts."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from simreplay.adapters.cimmsim_capture_schema import (
    CImmSimManualCaptureImport,
    CImmSimManualCaptureReceipt,
    CImmSimManualCaptureRequest,
)
from simreplay.canonical import sha256_file, sha256_json


class CImmSimCaptureImportError(ValueError):
    """Raised when a manual capture cannot cross the local import boundary."""


def import_manual_external_capture(
    *,
    request: CImmSimManualCaptureRequest,
    receipt: CImmSimManualCaptureReceipt,
    artifact_root: Path,
    import_id: str,
    imported_at: datetime,
) -> CImmSimManualCaptureImport:
    """Verify captured bytes and construct a non-scoring import record.

    This function reads only local files.  It never submits a remote job, opens a
    browser, runs in CI on the caller's behalf, or derives numerical measurements
    from images.
    """

    request_sha256 = sha256_json(request)
    if receipt.request_sha256 != request_sha256:
        raise CImmSimCaptureImportError('capture receipt is not bound to the supplied request')
    try:
        receipt.validate_integrity()
    except ValueError as error:
        raise CImmSimCaptureImportError(str(error)) from error

    try:
        root = artifact_root.resolve(strict=True)
    except OSError as error:
        raise CImmSimCaptureImportError(f'capture artifact root is unavailable: {error}') from error
    if not root.is_dir():
        raise CImmSimCaptureImportError('capture artifact root must be a directory')

    for artifact in receipt.artifacts:
        path = root / artifact.file_name
        try:
            resolved = path.resolve(strict=True)
        except OSError as error:
            raise CImmSimCaptureImportError(f'capture artifact is unavailable: {artifact.file_name}') from error
        if resolved.parent != root or not resolved.is_file():
            raise CImmSimCaptureImportError(f'capture artifact is outside the import root: {artifact.file_name}')
        try:
            byte_length = resolved.stat().st_size
            observed_sha256 = sha256_file(resolved)
        except OSError as error:
            raise CImmSimCaptureImportError(f'cannot verify capture artifact: {artifact.file_name}') from error
        if byte_length != artifact.byte_length:
            raise CImmSimCaptureImportError(f'capture artifact byte length mismatch: {artifact.file_name}')
        if observed_sha256 != artifact.content_sha256:
            raise CImmSimCaptureImportError(f'capture artifact hash mismatch: {artifact.file_name}')

    try:
        return CImmSimManualCaptureImport(
            import_id=import_id,
            imported_at=imported_at,
            request=request,
            request_sha256=request_sha256,
            receipt=receipt,
            receipt_sha256=sha256_json(receipt),
            artifact_manifest_sha256=receipt.artifact_manifest_sha256,
        )
    except ValueError as error:
        raise CImmSimCaptureImportError(f'invalid manual capture import: {error}') from error


def require_reward_eligible(_: CImmSimManualCaptureImport) -> None:
    """Fail closed if an unverified remote report is offered to a reward path."""

    raise CImmSimCaptureImportError(
        'C-ImmSim manual captures are unverified simulator reports; '
        'reward extraction, including from images, is forbidden'
    )
