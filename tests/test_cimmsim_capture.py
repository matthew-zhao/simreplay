from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import pytest
from pydantic import ValidationError

from simreplay.adapters.cimmsim_capture import (
    CImmSimCaptureImportError,
    import_manual_external_capture,
    require_reward_eligible,
)
from simreplay.adapters.cimmsim_capture_schema import (
    CImmSimCaptureArtifact,
    CImmSimManualCaptureImport,
    CImmSimManualCaptureReceipt,
    CImmSimManualCaptureRequest,
    CImmSimOpaqueInput,
)
from simreplay.canonical import sha256_bytes, sha256_json

NOW = datetime(2026, 7, 13, 12, 0, tzinfo=timezone.utc)
ORIGIN = 'https://kraken.iac.rm.cnr.it/C-IMMSIM/'

_FixtureArtifactRole = Literal[
    'submission_ui_snapshot',
    'result_ui_snapshot',
    'terms_snapshot',
    'simulator_report_pdf',
]
_FixtureCaptureOrigin = Literal['remote_download', 'operator_screenshot', 'operator_saved_page']
_FixtureMediaType = Literal['text/html', 'application/pdf', 'image/png']


def _write_artifacts(root: Path) -> tuple[CImmSimCaptureArtifact, ...]:
    files: tuple[
        tuple[str, _FixtureArtifactRole, _FixtureCaptureOrigin, _FixtureMediaType, bytes],
        ...,
    ] = (
        ('submission.png', 'submission_ui_snapshot', 'operator_screenshot', 'image/png', b'submission-ui'),
        ('result.png', 'result_ui_snapshot', 'operator_screenshot', 'image/png', b'result-ui'),
        ('terms.html', 'terms_snapshot', 'operator_saved_page', 'text/html', b'captured-terms'),
        ('report.pdf', 'simulator_report_pdf', 'remote_download', 'application/pdf', b'%PDF-synthetic-report'),
    )
    artifacts = []
    for index, (file_name, role, origin, media_type, payload) in enumerate(files):
        (root / file_name).write_bytes(payload)
        artifacts.append(
            CImmSimCaptureArtifact(
                artifact_id=f'artifact-{index}',
                artifact_role=role,
                capture_origin=origin,
                file_name=file_name,
                media_type=media_type,
                content_sha256=sha256_bytes(payload),
                byte_length=len(payload),
            )
        )
    return tuple(artifacts)


def _request(artifacts: tuple[CImmSimCaptureArtifact, ...]) -> CImmSimManualCaptureRequest:
    by_role = {artifact.artifact_role: artifact for artifact in artifacts}
    return CImmSimManualCaptureRequest(
        capture_id='capture-001',
        submitted_at=NOW,
        origin_url=ORIGIN,
        seed=2147483647,
        opaque_inputs=(
            CImmSimOpaqueInput(
                input_id='antigen-commitment',
                input_kind='antigen_sequence',
                content_sha256='a' * 64,
                byte_length=714,
            ),
            CImmSimOpaqueInput(
                input_id='settings-commitment',
                input_kind='simulation_parameters',
                content_sha256='b' * 64,
                byte_length=328,
            ),
        ),
        submission_ui_snapshot_sha256=by_role['submission_ui_snapshot'].content_sha256,
        terms_snapshot_sha256=by_role['terms_snapshot'].content_sha256,
    )


def _receipt(
    request: CImmSimManualCaptureRequest,
    artifacts: tuple[CImmSimCaptureArtifact, ...],
) -> CImmSimManualCaptureReceipt:
    by_role = {artifact.artifact_role: artifact for artifact in artifacts}
    return CImmSimManualCaptureReceipt(
        capture_id=request.capture_id,
        request_sha256=sha256_json(request),
        captured_at=NOW + timedelta(minutes=9),
        origin_url=request.origin_url,
        external_job_id='CIMMSIM-WEB-314159',
        submitted_seed=request.seed,
        engine_build_id=None,
        submission_ui_snapshot_sha256=request.submission_ui_snapshot_sha256,
        result_ui_snapshot_sha256=by_role['result_ui_snapshot'].content_sha256,
        terms_snapshot_sha256=request.terms_snapshot_sha256,
        artifacts=artifacts,
        artifact_manifest_sha256=sha256_json(artifacts),
    )


def test_manual_capture_import_verifies_local_bytes_and_preserves_semantics(tmp_path: Path) -> None:
    artifacts = _write_artifacts(tmp_path)
    request = _request(artifacts)
    receipt = _receipt(request, artifacts)

    imported = import_manual_external_capture(
        request=request,
        receipt=receipt,
        artifact_root=tmp_path,
        import_id='import-001',
        imported_at=NOW + timedelta(minutes=10),
    )

    assert receipt.engine_build_id is None
    assert imported.status == 'unverified_remote_report'
    assert imported.content_class == 'simulator_output'
    assert not imported.biological_ground_truth
    assert not imported.reward_eligible
    assert imported.reward_source_artifact_ids == ()
    assert imported.image_derived_measurements == ()


def test_opaque_input_rejects_inline_sequence_payload() -> None:
    with pytest.raises(ValidationError, match='Extra inputs are not permitted'):
        CImmSimOpaqueInput.model_validate(
            {
                'input_id': 'antigen-commitment',
                'input_kind': 'antigen_sequence',
                'content_sha256': 'a' * 64,
                'byte_length': 714,
                'payload_disclosed': False,
                'sequence': 'THISMUSTNOTCROSSTHEBOUNDARY',
            }
        )


@pytest.mark.parametrize(
    ('field', 'value'),
    (
        ('remote_automation_allowed', True),
        ('ci_execution_allowed', True),
        ('image_reward_extraction', 'allowed'),
        ('reward_eligible', True),
    ),
)
def test_request_policy_forbids_automation_ci_and_reward_extraction(field: str, value: object) -> None:
    policy = {
        'capture_method': 'manual_external_capture',
        'interactive_human_operator_required': True,
        'remote_automation_allowed': False,
        'ci_execution_allowed': False,
        'reward_eligible': False,
        'image_reward_extraction': 'forbidden',
    }
    policy[field] = value
    with pytest.raises(ValidationError):
        CImmSimManualCaptureRequest.model_validate(
            {
                'capture_id': 'capture-001',
                'submitted_at': NOW,
                'origin_url': ORIGIN,
                'seed': 7,
                'opaque_inputs': [
                    {
                        'input_id': 'input-1',
                        'input_kind': 'other',
                        'content_sha256': 'a' * 64,
                        'byte_length': 1,
                    }
                ],
                'submission_ui_snapshot_sha256': 'b' * 64,
                'terms_snapshot_sha256': 'c' * 64,
                'policy': policy,
            }
        )


def test_receipt_rejects_artifact_manifest_tampering(tmp_path: Path) -> None:
    artifacts = _write_artifacts(tmp_path)
    request = _request(artifacts)
    with pytest.raises(ValidationError, match='artifact manifest hash'):
        CImmSimManualCaptureReceipt.model_validate(
            {
                **_receipt(request, artifacts).model_dump(),
                'artifact_manifest_sha256': 'f' * 64,
            }
        )


def test_import_rejects_changed_capture_bytes(tmp_path: Path) -> None:
    artifacts = _write_artifacts(tmp_path)
    request = _request(artifacts)
    receipt = _receipt(request, artifacts)
    (tmp_path / 'report.pdf').write_bytes(b'%PDF-changed-after-receipt')

    with pytest.raises(CImmSimCaptureImportError, match='byte length mismatch|hash mismatch'):
        import_manual_external_capture(
            request=request,
            receipt=receipt,
            artifact_root=tmp_path,
            import_id='import-001',
            imported_at=NOW + timedelta(minutes=10),
        )


def test_import_rejects_mismatched_seed_even_with_consistent_receipt_hashes(tmp_path: Path) -> None:
    artifacts = _write_artifacts(tmp_path)
    request = _request(artifacts)
    receipt = _receipt(request, artifacts).model_copy(update={'submitted_seed': 42})

    with pytest.raises(CImmSimCaptureImportError, match='submitted seed differs'):
        import_manual_external_capture(
            request=request,
            receipt=receipt,
            artifact_root=tmp_path,
            import_id='import-001',
            imported_at=NOW + timedelta(minutes=10),
        )


def test_reward_paths_fail_closed_for_manual_remote_reports(tmp_path: Path) -> None:
    artifacts = _write_artifacts(tmp_path)
    request = _request(artifacts)
    receipt = _receipt(request, artifacts)
    imported = import_manual_external_capture(
        request=request,
        receipt=receipt,
        artifact_root=tmp_path,
        import_id='import-001',
        imported_at=NOW + timedelta(minutes=10),
    )

    with pytest.raises(CImmSimCaptureImportError, match='reward extraction.*images.*forbidden'):
        require_reward_eligible(imported)

    with pytest.raises(ValidationError):
        CImmSimManualCaptureImport.model_validate(
            {
                **imported.model_dump(),
                'reward_eligible': True,
                'reward_source_artifact_ids': ['artifact-3'],
                'image_derived_measurements': ['digitized-antibody-curve'],
            }
        )
