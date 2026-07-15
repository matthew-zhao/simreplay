from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from simreplay.canonical import sha256_bytes, sha256_json
from simreplay.snapshot_capture import SnapshotCaptureError, build_checkpoint_from_capture
from simreplay.snapshot_capture_schema import (
    SnapshotCapturedHeader,
    SnapshotCapturedSource,
    SnapshotCaptureManifest,
)

NOW = datetime(2026, 7, 14, 12, tzinfo=timezone.utc)


def _manifest(relative_path: str = 'ctgov/NCT00000001.json') -> SnapshotCaptureManifest:
    source = SnapshotCapturedSource(
        source_id='ctgov-NCT00000001',
        artifact_relative_path=relative_path,
        requested_url='https://clinicaltrials.gov/api/v2/studies/NCT00000001',
        final_url='https://clinicaltrials.gov/api/v2/studies/NCT00000001',
        redirect_chain=('https://clinicaltrials.gov/api/v2/studies/NCT00000001',),
        captured_at=NOW,
        response_headers=(
            SnapshotCapturedHeader(name='content-type', value='application/json'),
            SnapshotCapturedHeader(name='date', value='Tue, 14 Jul 2026 12:00:00 GMT'),
        ),
        required_response_header_names=('content-type',),
    )
    return SnapshotCaptureManifest(
        checkpoint_id='prospective-release-001',
        capture_started_at=NOW - timedelta(seconds=1),
        capture_finished_at=NOW + timedelta(seconds=1),
        planning_cutoff_at=NOW + timedelta(days=1),
        sources=(source,),
    )


def test_capture_bridge_hashes_retained_bytes_and_headers(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    artifact = root / 'ctgov' / 'NCT00000001.json'
    artifact.parent.mkdir()
    payload = b'{"protocolSection":{"identificationModule":{"nctId":"NCT00000001"}}}'
    artifact.write_bytes(payload)

    checkpoint = build_checkpoint_from_capture(
        _manifest(),
        snapshot_root=root,
        created_at=NOW + timedelta(seconds=2),
    )

    assert checkpoint.source_manifest_sha256 == sha256_json(checkpoint.sources)
    assert checkpoint.sources[0].content_sha256 == sha256_bytes(payload)
    assert checkpoint.sources[0].byte_length == len(payload)
    assert checkpoint.sources[0].response_headers_sha256 == sha256_json(
        (
            ('content-type', 'application/json'),
            ('date', 'Tue, 14 Jul 2026 12:00:00 GMT'),
        )
    )
    assert checkpoint.sources[0].required_response_headers[0].name == 'content-type'


def test_capture_bridge_rejects_symlinks_and_relative_roots(tmp_path: Path) -> None:
    outside = tmp_path / 'outside.json'
    outside.write_bytes(b'outside')
    root = tmp_path / 'capture'
    (root / 'ctgov').mkdir(parents=True)
    (root / 'ctgov' / 'NCT00000001.json').symlink_to(outside)

    with pytest.raises(SnapshotCaptureError, match='symlink'):
        build_checkpoint_from_capture(
            _manifest(),
            snapshot_root=root.resolve(),
            created_at=NOW + timedelta(seconds=2),
        )
    with pytest.raises(SnapshotCaptureError, match='absolute'):
        build_checkpoint_from_capture(
            _manifest(),
            snapshot_root=Path('relative'),
            created_at=NOW + timedelta(seconds=2),
        )


def test_capture_manifest_rejects_traversal_and_ambiguous_required_headers() -> None:
    with pytest.raises(ValidationError, match='below the capture root'):
        _manifest('../secret')

    source = _manifest().sources[0]
    invalid = source.model_dump()
    invalid['response_headers'] = (
        SnapshotCapturedHeader(name='etag', value='one'),
        SnapshotCapturedHeader(name='etag', value='two'),
    )
    invalid['required_response_header_names'] = ('etag',)
    with pytest.raises(ValidationError, match='exactly once'):
        SnapshotCapturedSource.model_validate(invalid)


def test_capture_bridge_rejects_empty_or_oversized_artifact(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    artifact = root / 'ctgov' / 'NCT00000001.json'
    artifact.parent.mkdir()
    artifact.write_bytes(b'')
    with pytest.raises(SnapshotCaptureError, match='cannot be empty'):
        build_checkpoint_from_capture(
            _manifest(),
            snapshot_root=root,
            created_at=NOW + timedelta(seconds=2),
        )
    artifact.write_bytes(b'12345')
    with pytest.raises(SnapshotCaptureError, match='exceeds 4 bytes'):
        build_checkpoint_from_capture(
            _manifest(),
            snapshot_root=root,
            created_at=NOW + timedelta(seconds=2),
            maximum_source_bytes=4,
        )


def test_snapshot_witness_cli_builds_checkpoint_exclusively(tmp_path: Path) -> None:
    now = datetime.now(timezone.utc) - timedelta(seconds=5)
    root = (tmp_path / 'capture').resolve()
    artifact = root / 'ctgov' / 'NCT00000001.json'
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(b'{"study":"prospective"}')
    source = _manifest().sources[0].model_copy(update={'captured_at': now})
    manifest = _manifest().model_copy(
        update={
            'capture_started_at': now - timedelta(seconds=1),
            'capture_finished_at': now + timedelta(seconds=1),
            'planning_cutoff_at': now + timedelta(days=1),
            'sources': (source,),
        }
    )
    manifest_path = tmp_path / 'capture-manifest.json'
    manifest_path.write_text(manifest.model_dump_json(indent=2), encoding='utf-8')
    output = tmp_path / 'checkpoint.json'
    repository = Path(__file__).resolve().parents[1]
    command = (
        sys.executable,
        str(repository / 'scripts' / 'snapshot_witness.py'),
        'build-checkpoint',
        '--capture-manifest',
        str(manifest_path),
        '--snapshot-root',
        str(root),
        '--output',
        str(output),
    )

    completed = subprocess.run(command, cwd=repository, check=False, capture_output=True, text=True, timeout=15)
    assert completed.returncode == 0, completed.stderr
    assert sha256_bytes(artifact.read_bytes()) in output.read_text(encoding='utf-8')
    repeated = subprocess.run(command, cwd=repository, check=False, capture_output=True, text=True, timeout=15)
    assert repeated.returncode == 2
    assert 'File exists' in repeated.stderr
