#!/usr/bin/env python3
"""Standalone external snapshot-witness broker and quorum verifier."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import ValidationError

from simreplay.snapshot_capture import SnapshotCaptureError, build_checkpoint_from_capture
from simreplay.snapshot_capture_schema import SnapshotCaptureManifest
from simreplay.snapshot_witness import (
    SnapshotWitnessError,
    build_snapshot_witness_request,
    ed25519_public_key_sha256,
    verify_snapshot_witness_quorum,
    witness_snapshot_request,
)
from simreplay.snapshot_witness_schema import (
    SnapshotCheckpoint,
    SnapshotWitnessQuorumPolicy,
    SnapshotWitnessReceipt,
    SnapshotWitnessRequest,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            'Issue nonce-bound snapshot requests, independently HTTPS-refetch and sign them on '
            'external hosts, or verify a precommitted receipt quorum.'
        )
    )
    commands = parser.add_subparsers(dest='command', required=True)

    checkpoint = commands.add_parser('build-checkpoint')
    checkpoint.add_argument('--capture-manifest', type=Path, required=True)
    checkpoint.add_argument('--snapshot-root', type=Path, required=True)
    checkpoint.add_argument('--maximum-source-bytes', type=int, default=64 * 1024 * 1024)
    checkpoint.add_argument('--output', type=Path, required=True)

    key_id = commands.add_parser('key-id')
    key_id.add_argument('--public-key', type=Path, required=True)
    key_id.add_argument('--openssl', type=Path)

    issue = commands.add_parser('issue-request')
    issue.add_argument('--checkpoint', type=Path, required=True)
    issue.add_argument('--request-id', required=True)
    issue.add_argument('--valid-for-seconds', type=int, default=600)
    issue.add_argument('--nonce', help='Optional 64-character lowercase hex nonce; random by default')
    issue.add_argument('--output', type=Path, required=True)

    witness = commands.add_parser('witness')
    witness.add_argument('--request', type=Path, required=True)
    witness.add_argument('--witness-id', required=True)
    witness.add_argument('--operator-id', required=True)
    witness.add_argument('--private-key', type=Path, required=True)
    witness.add_argument('--public-key', type=Path, required=True)
    witness.add_argument('--fetcher-artifact-sha256', required=True)
    witness.add_argument('--allow-host', action='append', required=True)
    witness.add_argument('--maximum-source-bytes', type=int, default=64 * 1024 * 1024)
    witness.add_argument('--timeout-seconds', type=float, default=30.0)
    witness.add_argument('--openssl', type=Path)
    witness.add_argument('--output', type=Path, required=True)

    verify = commands.add_parser('verify')
    verify.add_argument('--request', type=Path, required=True)
    verify.add_argument('--policy', type=Path, required=True)
    verify.add_argument('--receipt', type=Path, action='append', required=True)
    verify.add_argument(
        '--public-key',
        action='append',
        required=True,
        metavar='WITNESS_ID=PATH',
    )
    verify.add_argument('--openssl', type=Path)
    verify.add_argument('--output', type=Path, required=True)
    return parser


def _read_model(path: Path, model: type[SnapshotCheckpoint]) -> SnapshotCheckpoint:
    return model.model_validate_json(path.read_text(encoding='utf-8'))


def _write_new(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as output:
        output.write(payload)
        output.write('\n')


def _parse_public_keys(values: list[str]) -> dict[str, Path]:
    result: dict[str, Path] = {}
    for value in values:
        witness_id, separator, path = value.partition('=')
        if not separator or not witness_id or not path or witness_id in result:
            raise ValueError('--public-key values must be unique WITNESS_ID=PATH pairs')
        result[witness_id] = Path(path)
    return result


def _issue(arguments: argparse.Namespace) -> None:
    if arguments.valid_for_seconds <= 0:
        raise ValueError('--valid-for-seconds must be positive')
    checkpoint = _read_model(arguments.checkpoint, SnapshotCheckpoint)
    issued_at = datetime.now(timezone.utc)
    request = build_snapshot_witness_request(
        request_id=arguments.request_id,
        checkpoint=checkpoint,
        issued_at=issued_at,
        expires_at=issued_at + timedelta(seconds=arguments.valid_for_seconds),
        nonce=arguments.nonce,
    )
    _write_new(arguments.output, request.model_dump_json(indent=2))


def _build_checkpoint(arguments: argparse.Namespace) -> None:
    manifest = SnapshotCaptureManifest.model_validate_json(arguments.capture_manifest.read_text(encoding='utf-8'))
    checkpoint = build_checkpoint_from_capture(
        manifest,
        snapshot_root=arguments.snapshot_root,
        maximum_source_bytes=arguments.maximum_source_bytes,
    )
    _write_new(arguments.output, checkpoint.model_dump_json(indent=2))


def _key_id(arguments: argparse.Namespace) -> None:
    print(ed25519_public_key_sha256(arguments.public_key, openssl_executable=arguments.openssl))


def _witness(arguments: argparse.Namespace) -> None:
    request = SnapshotWitnessRequest.model_validate_json(arguments.request.read_text(encoding='utf-8'))
    receipt = witness_snapshot_request(
        request,
        witness_id=arguments.witness_id,
        operator_id=arguments.operator_id,
        private_key_path=arguments.private_key,
        public_key_path=arguments.public_key,
        fetcher_artifact_sha256=arguments.fetcher_artifact_sha256,
        allowed_https_hosts=arguments.allow_host,
        maximum_source_bytes=arguments.maximum_source_bytes,
        timeout_seconds=arguments.timeout_seconds,
        openssl_executable=arguments.openssl,
    )
    _write_new(arguments.output, receipt.model_dump_json(indent=2))


def _verify(arguments: argparse.Namespace) -> None:
    request = SnapshotWitnessRequest.model_validate_json(arguments.request.read_text(encoding='utf-8'))
    policy = SnapshotWitnessQuorumPolicy.model_validate_json(arguments.policy.read_text(encoding='utf-8'))
    receipts = tuple(
        SnapshotWitnessReceipt.model_validate_json(path.read_text(encoding='utf-8')) for path in arguments.receipt
    )
    verification = verify_snapshot_witness_quorum(
        request,
        receipts,
        policy,
        public_key_paths=_parse_public_keys(arguments.public_key),
        verified_at=datetime.now(timezone.utc),
        openssl_executable=arguments.openssl,
    )
    _write_new(arguments.output, verification.model_dump_json(indent=2))


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        if arguments.command == 'build-checkpoint':
            _build_checkpoint(arguments)
        elif arguments.command == 'key-id':
            _key_id(arguments)
        elif arguments.command == 'issue-request':
            _issue(arguments)
        elif arguments.command == 'witness':
            _witness(arguments)
        else:
            _verify(arguments)
    except (OSError, ValidationError, SnapshotCaptureError, SnapshotWitnessError, ValueError) as error:
        print(f'snapshot witness failed: {error}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
