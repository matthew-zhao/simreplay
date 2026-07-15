"""Contracts for human-operated captures from the external C-ImmSim service.

These models deliberately do not implement a remote engine adapter.  They record an
operator-mediated web-service interaction as an unverified report whose bytes may be
used to develop parsers and provenance plumbing, but never as biological ground truth
or as a benchmark reward source.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from simreplay.canonical import sha256_json
from simreplay.schema import SHA256_PATTERN, StrictModel

CIMMSIM_MANUAL_CAPTURE_SCHEMA = 'simreplay.cimmsim.manual-external-capture.v0.1'
CIMMSIM_MANUAL_CAPTURE_STATUS = 'unverified_remote_report'

_IDENTIFIER_PATTERN = r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$'
_HTTPS_URL_PATTERN = r'^https://[^\s]+$'
_SAFE_FILE_NAME_PATTERN = r'^[a-zA-Z0-9][a-zA-Z0-9._-]{0,254}$'


class CImmSimOpaqueInput(StrictModel):
    """Hash-only record for material manually entered into the remote UI."""

    input_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    input_kind: Literal[
        'antigen_sequence',
        'hla_configuration',
        'injection_schedule',
        'simulation_parameters',
        'other',
    ]
    content_sha256: str = Field(pattern=SHA256_PATTERN)
    byte_length: int = Field(gt=0)
    payload_disclosed: Literal[False] = False


class CImmSimManualCapturePolicy(StrictModel):
    """Fail-closed policy for the current permission-constrained web service."""

    capture_method: Literal['manual_external_capture'] = 'manual_external_capture'
    interactive_human_operator_required: Literal[True] = True
    remote_automation_allowed: Literal[False] = False
    ci_execution_allowed: Literal[False] = False
    reward_eligible: Literal[False] = False
    image_reward_extraction: Literal['forbidden'] = 'forbidden'


class CImmSimManualCaptureRequest(StrictModel):
    """Pre-submission record for a human-operated C-ImmSim web job."""

    schema_version: Literal['simreplay.cimmsim.manual-external-capture.v0.1'] = CIMMSIM_MANUAL_CAPTURE_SCHEMA
    capture_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    submitted_at: AwareDatetime
    origin_service: Literal['cnr-c-immsim-web'] = 'cnr-c-immsim-web'
    origin_url: str = Field(pattern=_HTTPS_URL_PATTERN)
    seed: int = Field(ge=0, le=2**31 - 1)
    opaque_inputs: tuple[CImmSimOpaqueInput, ...] = Field(min_length=1)
    submission_ui_snapshot_sha256: str = Field(pattern=SHA256_PATTERN)
    terms_snapshot_sha256: str = Field(pattern=SHA256_PATTERN)
    policy: CImmSimManualCapturePolicy = Field(default_factory=CImmSimManualCapturePolicy)

    @model_validator(mode='after')
    def validate_opaque_inputs(self) -> Self:
        input_ids = [item.input_id for item in self.opaque_inputs]
        if len(input_ids) != len(set(input_ids)):
            raise ValueError('opaque input IDs must be unique')
        return self


class CImmSimCaptureArtifact(StrictModel):
    """Content-addressed file retained from a manual remote capture."""

    artifact_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    artifact_role: Literal[
        'submission_ui_snapshot',
        'result_ui_snapshot',
        'terms_snapshot',
        'b_cell_epitope_table',
        'mhci_epitope_table',
        'mhcii_epitope_table',
        'simulator_report_pdf',
        'simulator_plot_image',
        'other_remote_artifact',
    ]
    capture_origin: Literal['remote_download', 'operator_screenshot', 'operator_saved_page']
    file_name: str = Field(pattern=_SAFE_FILE_NAME_PATTERN)
    media_type: Literal[
        'text/plain',
        'text/html',
        'application/pdf',
        'image/png',
        'image/jpeg',
    ]
    content_sha256: str = Field(pattern=SHA256_PATTERN)
    byte_length: int = Field(gt=0)
    reward_source: Literal[False] = False

    @model_validator(mode='after')
    def validate_role_media_type(self) -> Self:
        if self.artifact_role in {'submission_ui_snapshot', 'result_ui_snapshot', 'simulator_plot_image'}:
            if self.media_type not in {'image/png', 'image/jpeg'}:
                raise ValueError('UI snapshots and simulator plot images require an image media type')
        if self.artifact_role == 'simulator_report_pdf' and self.media_type != 'application/pdf':
            raise ValueError('simulator report PDF requires application/pdf')
        if self.artifact_role in {'b_cell_epitope_table', 'mhci_epitope_table', 'mhcii_epitope_table'}:
            if self.media_type != 'text/plain':
                raise ValueError('epitope tables require text/plain')
        return self


class CImmSimManualCaptureReceipt(StrictModel):
    """Operator attestation and byte manifest for a completed external web job."""

    schema_version: Literal['simreplay.cimmsim.manual-external-capture.v0.1'] = CIMMSIM_MANUAL_CAPTURE_SCHEMA
    status: Literal['unverified_remote_report'] = CIMMSIM_MANUAL_CAPTURE_STATUS
    capture_method: Literal['manual_external_capture'] = 'manual_external_capture'
    capture_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    request_sha256: str = Field(pattern=SHA256_PATTERN)
    captured_at: AwareDatetime
    origin_service: Literal['cnr-c-immsim-web'] = 'cnr-c-immsim-web'
    origin_url: str = Field(pattern=_HTTPS_URL_PATTERN)
    external_job_id: str = Field(min_length=1, max_length=256)
    submitted_seed: int = Field(ge=0, le=2**31 - 1)
    engine_build_id: str | None = Field(default=None, min_length=1, max_length=256)
    submission_ui_snapshot_sha256: str = Field(pattern=SHA256_PATTERN)
    result_ui_snapshot_sha256: str = Field(pattern=SHA256_PATTERN)
    terms_snapshot_sha256: str = Field(pattern=SHA256_PATTERN)
    artifacts: tuple[CImmSimCaptureArtifact, ...] = Field(min_length=4)
    artifact_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    interactive_human_operator_confirmed: Literal[True] = True
    remote_automation_used: Literal[False] = False
    ci_execution_used: Literal[False] = False
    content_class: Literal['simulator_output'] = 'simulator_output'
    biological_ground_truth: Literal[False] = False
    reward_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_receipt(self) -> Self:
        artifact_ids = [artifact.artifact_id for artifact in self.artifacts]
        file_names = [artifact.file_name for artifact in self.artifacts]
        if len(artifact_ids) != len(set(artifact_ids)):
            raise ValueError('capture artifact IDs must be unique')
        if len(file_names) != len(set(file_names)):
            raise ValueError('capture artifact file names must be unique')
        if sha256_json(self.artifacts) != self.artifact_manifest_sha256:
            raise ValueError('artifact manifest hash does not match captured artifacts')
        self._require_bound_artifact('submission_ui_snapshot', self.submission_ui_snapshot_sha256)
        self._require_bound_artifact('result_ui_snapshot', self.result_ui_snapshot_sha256)
        self._require_bound_artifact('terms_snapshot', self.terms_snapshot_sha256)
        report_roles = {
            'b_cell_epitope_table',
            'mhci_epitope_table',
            'mhcii_epitope_table',
            'simulator_report_pdf',
            'simulator_plot_image',
            'other_remote_artifact',
        }
        if not any(artifact.artifact_role in report_roles for artifact in self.artifacts):
            raise ValueError('capture receipt requires at least one remote simulator report artifact')
        return self

    def _require_bound_artifact(self, role: str, expected_sha256: str) -> None:
        matches = [
            artifact
            for artifact in self.artifacts
            if artifact.artifact_role == role and artifact.content_sha256 == expected_sha256
        ]
        if len(matches) != 1:
            raise ValueError(f'capture receipt requires exactly one hash-bound {role} artifact')

    def validate_integrity(self) -> None:
        """Recheck the artifact manifest after any untrusted deserialization boundary."""

        if sha256_json(self.artifacts) != self.artifact_manifest_sha256:
            raise ValueError('artifact manifest hash does not match captured artifacts')


class CImmSimManualCaptureImport(StrictModel):
    """Locally verified import of an unverified external simulator report."""

    schema_version: Literal['simreplay.cimmsim.manual-external-capture.v0.1'] = CIMMSIM_MANUAL_CAPTURE_SCHEMA
    import_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    imported_at: AwareDatetime
    request: CImmSimManualCaptureRequest
    request_sha256: str = Field(pattern=SHA256_PATTERN)
    receipt: CImmSimManualCaptureReceipt
    receipt_sha256: str = Field(pattern=SHA256_PATTERN)
    artifact_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    artifact_bytes_verified: Literal[True] = True
    status: Literal['unverified_remote_report'] = CIMMSIM_MANUAL_CAPTURE_STATUS
    accepted_use: Literal['parser_and_provenance_development_only'] = 'parser_and_provenance_development_only'
    content_class: Literal['simulator_output'] = 'simulator_output'
    biological_ground_truth: Literal[False] = False
    reward_eligible: Literal[False] = False
    reward_source_artifact_ids: tuple[str, ...] = Field(default_factory=tuple, max_length=0)
    image_derived_measurements: tuple[str, ...] = Field(default_factory=tuple, max_length=0)

    @model_validator(mode='after')
    def validate_import(self) -> Self:
        self.validate_integrity()
        return self

    def validate_integrity(self) -> None:
        self.receipt.validate_integrity()
        if sha256_json(self.request) != self.request_sha256:
            raise ValueError('request hash does not match the imported request')
        if self.receipt.request_sha256 != self.request_sha256:
            raise ValueError('capture receipt is not bound to the imported request')
        if sha256_json(self.receipt) != self.receipt_sha256:
            raise ValueError('receipt hash does not match the imported receipt')
        if self.receipt.artifact_manifest_sha256 != self.artifact_manifest_sha256:
            raise ValueError('import artifact manifest does not match the capture receipt')
        if self.receipt.capture_id != self.request.capture_id:
            raise ValueError('capture ID differs between request and receipt')
        if (
            self.receipt.origin_service != self.request.origin_service
            or self.receipt.origin_url != self.request.origin_url
        ):
            raise ValueError('remote origin differs between request and receipt')
        if self.receipt.submitted_seed != self.request.seed:
            raise ValueError('submitted seed differs between request and receipt')
        if self.receipt.submission_ui_snapshot_sha256 != self.request.submission_ui_snapshot_sha256:
            raise ValueError('submission UI snapshot differs between request and receipt')
        if self.receipt.terms_snapshot_sha256 != self.request.terms_snapshot_sha256:
            raise ValueError('terms snapshot differs between request and receipt')
        if _as_datetime(self.receipt.captured_at) < _as_datetime(self.request.submitted_at):
            raise ValueError('capture timestamp cannot precede request submission')
        if _as_datetime(self.imported_at) < _as_datetime(self.receipt.captured_at):
            raise ValueError('import timestamp cannot precede remote capture')


def _as_datetime(value: datetime) -> datetime:
    """Give static checkers the concrete type behind Pydantic's AwareDatetime alias."""

    return value
