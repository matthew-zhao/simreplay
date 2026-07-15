"""Deployment surface for an independently operated snapshot witness.

The HTTP API deliberately accepts only a ``SnapshotWitnessRequest``.  Source
observations, content digests, signing identities, and the fetcher artifact
digest are never caller-controlled: the service independently re-fetches the
checkpoint sources and signs through :func:`witness_snapshot_request`.
"""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

from pydantic import ValidationError

from simreplay.canonical import sha256_json
from simreplay.snapshot_witness import (
    SnapshotWitnessCryptoError,
    SnapshotWitnessFetchError,
    ed25519_public_key_sha256,
    resolve_openssl_executable,
    witness_snapshot_request,
)
from simreplay.snapshot_witness_schema import SnapshotWitnessRequest

_LOGGER = logging.getLogger('simreplay.snapshot_witness_service')
_SERVICE_SCHEMA = 'simreplay.snapshot-witness-service.v0.1'
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_IDENTIFIER_RE = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9._-]{1,127}$')
_DEFAULT_MAX_REQUEST_BODY_BYTES = 2 * 1024 * 1024
_DEFAULT_MAX_SOURCE_BYTES = 64 * 1024 * 1024
_DEFAULT_MAX_TOTAL_SOURCE_BYTES = 256 * 1024 * 1024
_DEFAULT_MAX_SOURCES_PER_REQUEST = 16
_DEFAULT_MAX_TOTAL_FETCH_SECONDS = 120.0


class SnapshotWitnessServiceConfigurationError(ValueError):
    """Raised when operator-controlled service configuration is unsafe."""


class SnapshotWitnessReplayError(ValueError):
    """Raised when a request ID, request hash, or nonce was already reserved."""


class SnapshotWitnessServiceRequestError(ValueError):
    """A safe client-facing rejection raised before any network fetch."""

    def __init__(self, status: HTTPStatus, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class SnapshotWitnessServiceConfig:
    """Validated operator configuration.

    The bearer token and signing-key path are excluded from ``repr`` so routine
    diagnostics cannot accidentally disclose either secret or its mount point.
    """

    witness_id: str
    operator_id: str
    private_key_path: Path = field(repr=False)
    public_key_path: Path
    bearer_token: str = field(repr=False)
    fetcher_artifact_sha256: str
    permitted_https_hosts: frozenset[str]
    replay_database_path: Path
    listen_host: str = '0.0.0.0'
    listen_port: int = 8080
    maximum_request_body_bytes: int = _DEFAULT_MAX_REQUEST_BODY_BYTES
    maximum_source_bytes: int = _DEFAULT_MAX_SOURCE_BYTES
    maximum_total_source_bytes: int = _DEFAULT_MAX_TOTAL_SOURCE_BYTES
    maximum_sources_per_request: int = _DEFAULT_MAX_SOURCES_PER_REQUEST
    maximum_total_fetch_seconds: float = _DEFAULT_MAX_TOTAL_FETCH_SECONDS
    timeout_seconds: float = 30.0
    maximum_concurrency: int = 4
    openssl_executable: Path | None = None

    def __post_init__(self) -> None:
        if not _IDENTIFIER_RE.fullmatch(self.witness_id):
            raise SnapshotWitnessServiceConfigurationError('SIMREPLAY_WITNESS_ID is invalid')
        if not _IDENTIFIER_RE.fullmatch(self.operator_id):
            raise SnapshotWitnessServiceConfigurationError('SIMREPLAY_WITNESS_OPERATOR_ID is invalid')
        if not _SHA256_RE.fullmatch(self.fetcher_artifact_sha256):
            raise SnapshotWitnessServiceConfigurationError(
                'SIMREPLAY_WITNESS_FETCHER_ARTIFACT_SHA256 must be 64 lowercase hexadecimal characters'
            )
        if self.fetcher_artifact_sha256 == '0' * 64:
            raise SnapshotWitnessServiceConfigurationError('the fetcher artifact digest cannot be a placeholder')
        if not self.permitted_https_hosts:
            raise SnapshotWitnessServiceConfigurationError('at least one permitted HTTPS host is required')
        canonical_hosts = frozenset(_validate_permitted_host(host) for host in self.permitted_https_hosts)
        if canonical_hosts != self.permitted_https_hosts:
            raise SnapshotWitnessServiceConfigurationError('permitted HTTPS hosts must already be canonical')
        if not self.listen_host:
            raise SnapshotWitnessServiceConfigurationError('the listen host cannot be empty')
        if not 0 <= self.listen_port <= 65535:
            raise SnapshotWitnessServiceConfigurationError('the listen port must be in [0, 65535]')
        if not 1024 <= self.maximum_request_body_bytes <= 16 * 1024 * 1024:
            raise SnapshotWitnessServiceConfigurationError('maximum request bytes must be in [1024, 16777216]')
        if not 1 <= self.maximum_source_bytes <= 1024 * 1024 * 1024:
            raise SnapshotWitnessServiceConfigurationError('maximum source bytes must be in [1, 1073741824]')
        if not self.maximum_source_bytes <= self.maximum_total_source_bytes <= 4 * 1024 * 1024 * 1024:
            raise SnapshotWitnessServiceConfigurationError(
                'maximum total source bytes must be at least the per-source limit and at most 4294967296'
            )
        if not 1 <= self.maximum_sources_per_request <= 128:
            raise SnapshotWitnessServiceConfigurationError('maximum sources per request must be in [1, 128]')
        if not 1 <= self.maximum_total_fetch_seconds <= 600:
            raise SnapshotWitnessServiceConfigurationError('maximum total fetch seconds must be in [1, 600]')
        if not 0 < self.timeout_seconds <= 300:
            raise SnapshotWitnessServiceConfigurationError('fetch timeout must be in (0, 300] seconds')
        if not 1 <= self.maximum_concurrency <= 64:
            raise SnapshotWitnessServiceConfigurationError('maximum concurrency must be in [1, 64]')
        if not 32 <= len(self.bearer_token) <= 4096 or any(
            ord(character) < 33 or ord(character) > 126 for character in self.bearer_token
        ):
            raise SnapshotWitnessServiceConfigurationError(
                'the bearer-token secret must contain 32-4096 visible ASCII characters'
            )
        for path, label in (
            (self.private_key_path, 'private-key secret'),
            (self.public_key_path, 'public key'),
            (self.replay_database_path, 'replay database'),
        ):
            if not path.is_absolute():
                raise SnapshotWitnessServiceConfigurationError(f'the {label} path must be absolute')
        if self.openssl_executable is not None and not self.openssl_executable.is_absolute():
            raise SnapshotWitnessServiceConfigurationError('the OpenSSL executable path must be absolute')
        _require_regular_file(self.private_key_path, 'private-key secret')
        _require_regular_file(self.public_key_path, 'public key')
        if self.openssl_executable is not None:
            _require_regular_file(self.openssl_executable, 'OpenSSL executable')

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> SnapshotWitnessServiceConfig:
        """Load non-secrets from environment and secrets from mounted files."""

        values = os.environ if environ is None else environ
        private_key_path = Path(_required_environment(values, 'SIMREPLAY_WITNESS_PRIVATE_KEY_FILE'))
        public_key_path = Path(_required_environment(values, 'SIMREPLAY_WITNESS_PUBLIC_KEY_FILE'))
        token_file = Path(_required_environment(values, 'SIMREPLAY_WITNESS_BEARER_TOKEN_FILE'))
        permitted_hosts = frozenset(
            host.strip()
            for host in _required_environment(values, 'SIMREPLAY_WITNESS_PERMITTED_HOSTS').split(',')
            if host.strip()
        )
        openssl = values.get('SIMREPLAY_WITNESS_OPENSSL')
        return cls(
            witness_id=_required_environment(values, 'SIMREPLAY_WITNESS_ID'),
            operator_id=_required_environment(values, 'SIMREPLAY_WITNESS_OPERATOR_ID'),
            private_key_path=private_key_path,
            public_key_path=public_key_path,
            bearer_token=_read_secret(token_file, 'bearer-token secret'),
            fetcher_artifact_sha256=_required_environment(
                values,
                'SIMREPLAY_WITNESS_FETCHER_ARTIFACT_SHA256',
            ),
            permitted_https_hosts=permitted_hosts,
            replay_database_path=Path(
                values.get(
                    'SIMREPLAY_WITNESS_REPLAY_DATABASE',
                    '/var/lib/simreplay-witness/replay.sqlite3',
                )
            ),
            listen_host=values.get('SIMREPLAY_WITNESS_LISTEN_HOST', '0.0.0.0'),
            listen_port=_environment_int(values, 'SIMREPLAY_WITNESS_LISTEN_PORT', 8080),
            maximum_request_body_bytes=_environment_int(
                values,
                'SIMREPLAY_WITNESS_MAX_REQUEST_BYTES',
                _DEFAULT_MAX_REQUEST_BODY_BYTES,
            ),
            maximum_source_bytes=_environment_int(
                values,
                'SIMREPLAY_WITNESS_MAX_SOURCE_BYTES',
                _DEFAULT_MAX_SOURCE_BYTES,
            ),
            maximum_total_source_bytes=_environment_int(
                values,
                'SIMREPLAY_WITNESS_MAX_TOTAL_SOURCE_BYTES',
                _DEFAULT_MAX_TOTAL_SOURCE_BYTES,
            ),
            maximum_sources_per_request=_environment_int(
                values,
                'SIMREPLAY_WITNESS_MAX_SOURCES_PER_REQUEST',
                _DEFAULT_MAX_SOURCES_PER_REQUEST,
            ),
            maximum_total_fetch_seconds=_environment_float(
                values,
                'SIMREPLAY_WITNESS_MAX_TOTAL_FETCH_SECONDS',
                _DEFAULT_MAX_TOTAL_FETCH_SECONDS,
            ),
            timeout_seconds=_environment_float(values, 'SIMREPLAY_WITNESS_FETCH_TIMEOUT_SECONDS', 30.0),
            maximum_concurrency=_environment_int(values, 'SIMREPLAY_WITNESS_MAX_CONCURRENCY', 4),
            openssl_executable=Path(openssl) if openssl else None,
        )


class SnapshotWitnessReplayStore:
    """Persistent fail-closed replay reservations backed by SQLite."""

    def __init__(self, path: Path) -> None:
        self._path = path
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with self._connect() as connection:
                connection.execute('PRAGMA journal_mode=WAL')
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS witnessed_requests (
                        request_sha256 TEXT PRIMARY KEY,
                        request_id TEXT NOT NULL UNIQUE,
                        nonce TEXT NOT NULL UNIQUE,
                        reserved_at TEXT NOT NULL,
                        state TEXT NOT NULL CHECK (state IN ('reserved', 'failed', 'completed')),
                        receipt_sha256 TEXT
                    )
                    """
                )
            path.chmod(0o600)
        except (OSError, sqlite3.Error) as error:
            raise SnapshotWitnessServiceConfigurationError('the replay database is unavailable') from error

    def reserve(self, request: SnapshotWitnessRequest, request_sha256: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        try:
            with self._connect() as connection:
                connection.execute('BEGIN IMMEDIATE')
                connection.execute(
                    """
                    INSERT INTO witnessed_requests
                        (request_sha256, request_id, nonce, reserved_at, state)
                    VALUES (?, ?, ?, ?, 'reserved')
                    """,
                    (request_sha256, request.request_id, request.nonce, now),
                )
        except sqlite3.IntegrityError as error:
            raise SnapshotWitnessReplayError('the request ID, request hash, or nonce was already used') from error

    def mark_failed(self, request_sha256: str) -> None:
        self._set_state(request_sha256, state='failed', receipt_sha256=None)

    def mark_completed(self, request_sha256: str, receipt_sha256: str) -> None:
        self._set_state(request_sha256, state='completed', receipt_sha256=receipt_sha256)

    def healthy(self) -> bool:
        try:
            with self._connect() as connection:
                return connection.execute('SELECT 1').fetchone() == (1,)
        except sqlite3.Error:
            return False

    def _set_state(self, request_sha256: str, *, state: str, receipt_sha256: str | None) -> None:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE witnessed_requests
                SET state = ?, receipt_sha256 = ?
                WHERE request_sha256 = ? AND state = 'reserved'
                """,
                (state, receipt_sha256, request_sha256),
            )
            if cursor.rowcount != 1:
                raise RuntimeError('witness replay reservation changed unexpectedly')

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=5.0, isolation_level=None)
        connection.execute('PRAGMA busy_timeout=5000')
        connection.execute('PRAGMA foreign_keys=ON')
        return connection


class SnapshotWitnessService:
    """Authenticated request validation, independent witnessing, and identity."""

    def __init__(self, config: SnapshotWitnessServiceConfig) -> None:
        self.config = config
        self.replay_store = SnapshotWitnessReplayStore(config.replay_database_path)
        self.public_key_sha256 = ed25519_public_key_sha256(
            config.public_key_path,
            openssl_executable=config.openssl_executable,
        )
        private_key_public_sha256 = _private_key_public_sha256(config)
        if private_key_public_sha256 != self.public_key_sha256:
            raise SnapshotWitnessCryptoError('the configured witness private and public keys do not match')

    def identity(self) -> dict[str, Any]:
        """Return only public, operator-controlled identity commitments."""

        return {
            'service_schema': _SERVICE_SCHEMA,
            'status': 'ok',
            'witness_id': self.config.witness_id,
            'operator_id': self.config.operator_id,
            'public_key_sha256': self.public_key_sha256,
            'fetcher_artifact_sha256': self.config.fetcher_artifact_sha256,
            'permitted_https_hosts': sorted(self.config.permitted_https_hosts),
            'maximum_request_body_bytes': self.config.maximum_request_body_bytes,
            'maximum_source_bytes': self.config.maximum_source_bytes,
            'maximum_total_source_bytes': self.config.maximum_total_source_bytes,
            'maximum_sources_per_request': self.config.maximum_sources_per_request,
            'maximum_total_fetch_seconds': self.config.maximum_total_fetch_seconds,
        }

    def witness(self, body: bytes) -> str:
        """Validate one raw request, independently fetch it, and return a receipt JSON string."""

        request = SnapshotWitnessRequest.model_validate_json(body)
        now = datetime.now(timezone.utc)
        if now < request.issued_at:
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                'request_not_current',
                'the witness request is not valid yet',
            )
        if now >= request.expires_at:
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                'request_not_current',
                'the witness request has expired',
            )
        cutoff = request.checkpoint.planning_cutoff_at
        if cutoff is not None and now >= cutoff:
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                'request_not_current',
                'the planning cutoff has passed',
            )
        if len(request.checkpoint.sources) > self.config.maximum_sources_per_request:
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                'too_many_sources',
                'the checkpoint contains more sources than this witness permits',
            )
        if sum(source.byte_length for source in request.checkpoint.sources) > self.config.maximum_total_source_bytes:
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                'total_source_bytes_too_large',
                'the checkpoint commits more source bytes than this witness permits',
            )

        exact_hosts = _exact_request_hosts(request)
        forbidden_hosts = exact_hosts - self.config.permitted_https_hosts
        if forbidden_hosts:
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.FORBIDDEN,
                'source_host_not_permitted',
                'the request contains a source host this operator has not permitted',
            )

        request_sha256 = sha256_json(request)
        self.replay_store.reserve(request, request_sha256)
        try:
            receipt = witness_snapshot_request(
                request,
                witness_id=self.config.witness_id,
                operator_id=self.config.operator_id,
                private_key_path=self.config.private_key_path,
                public_key_path=self.config.public_key_path,
                fetcher_artifact_sha256=self.config.fetcher_artifact_sha256,
                allowed_https_hosts=tuple(sorted(exact_hosts)),
                maximum_source_bytes=self.config.maximum_source_bytes,
                timeout_seconds=self.config.timeout_seconds,
                maximum_total_fetch_seconds=self.config.maximum_total_fetch_seconds,
                openssl_executable=self.config.openssl_executable,
            )
        except BaseException:
            self.replay_store.mark_failed(request_sha256)
            raise
        self.replay_store.mark_completed(request_sha256, sha256_json(receipt))
        return receipt.model_dump_json()


class SnapshotWitnessHTTPServer(ThreadingHTTPServer):
    """Threading server whose live request threads have a hard upper bound."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 16

    def __init__(self, service: SnapshotWitnessService) -> None:
        self.service = service
        self._worker_slots = threading.BoundedSemaphore(service.config.maximum_concurrency)
        super().__init__(
            (service.config.listen_host, service.config.listen_port),
            SnapshotWitnessHTTPRequestHandler,
        )

    def process_request(self, request: Any, client_address: Any) -> None:
        self._worker_slots.acquire()
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._worker_slots.release()
            raise

    def get_request(self) -> tuple[Any, Any]:
        request, client_address = super().get_request()
        # Prevent idle clients from occupying every bounded worker indefinitely.
        request.settimeout(min(self.service.config.timeout_seconds, 30.0))
        return request, client_address

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._worker_slots.release()


class SnapshotWitnessHTTPRequestHandler(BaseHTTPRequestHandler):
    """Small JSON-only API with no caller-controlled logging."""

    server_version = 'SimReplaySnapshotWitness/0.1'
    sys_version = ''
    protocol_version = 'HTTP/1.1'

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path == '/healthz':
            healthy = self._service.replay_store.healthy()
            self._send_json(
                HTTPStatus.OK if healthy else HTTPStatus.SERVICE_UNAVAILABLE,
                {'service': 'simreplay-snapshot-witness', 'status': 'ok' if healthy else 'unavailable'},
            )
            return
        if self.path == '/v1/identity':
            if not self._require_bearer_authentication():
                return
            self._send_json(HTTPStatus.OK, self._service.identity())
            return
        self._send_json(HTTPStatus.NOT_FOUND, {'error': {'code': 'not_found', 'message': 'endpoint not found'}})

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path != '/v1/witness':
            self._send_json(HTTPStatus.NOT_FOUND, {'error': {'code': 'not_found', 'message': 'endpoint not found'}})
            return
        if not self._require_bearer_authentication():
            return
        try:
            body = self._read_bounded_json_body()
            receipt_json = self._service.witness(body)
        except SnapshotWitnessServiceRequestError as error:
            self._send_json(error.status, {'error': {'code': error.code, 'message': error.message}})
            return
        except SnapshotWitnessReplayError:
            self._send_json(
                HTTPStatus.CONFLICT,
                {'error': {'code': 'replay_rejected', 'message': 'this witness request cannot be used again'}},
            )
            return
        except ValidationError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {
                    'error': {
                        'code': 'invalid_snapshot_witness_request',
                        'message': 'the body must be exactly one valid SnapshotWitnessRequest',
                    }
                },
            )
            return
        except SnapshotWitnessFetchError:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {
                    'error': {
                        'code': 'independent_refetch_failed',
                        'message': 'the independent source fetch did not satisfy the checkpoint',
                    }
                },
            )
            return
        except SnapshotWitnessCryptoError:
            _LOGGER.error('witness request failed (SnapshotWitnessCryptoError)')
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {'error': {'code': 'signing_unavailable', 'message': 'the witness signer is unavailable'}},
            )
            return
        except (OSError, sqlite3.Error, RuntimeError) as error:
            _LOGGER.error('witness request failed (%s)', type(error).__name__)
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {'error': {'code': 'service_unavailable', 'message': 'the witness service is unavailable'}},
            )
            return
        self._send_raw_json(HTTPStatus.OK, receipt_json.encode('utf-8'))

    def log_message(self, format: str, *args: Any) -> None:
        # Do not log request headers, bodies, exception strings, or configured paths.
        _LOGGER.info(
            'http request method=%s status=%s',
            self.command,
            args[1] if len(args) > 1 else '-',
        )

    @property
    def _service(self) -> SnapshotWitnessService:
        return cast(SnapshotWitnessHTTPServer, self.server).service

    def _require_bearer_authentication(self) -> bool:
        values = self.headers.get_all('Authorization', failobj=[])
        supplied = ''
        if len(values) == 1 and len(values[0]) <= 8192 and values[0].startswith('Bearer '):
            supplied = values[0][len('Bearer ') :]
        try:
            supplied_bytes = supplied.encode('ascii')
        except UnicodeEncodeError:
            supplied_bytes = b''
        expected_bytes = self._service.config.bearer_token.encode('ascii')
        if supplied_bytes and hmac.compare_digest(supplied_bytes, expected_bytes):
            return True
        self._send_json(
            HTTPStatus.UNAUTHORIZED,
            {'error': {'code': 'unauthorized', 'message': 'valid bearer authentication is required'}},
            extra_headers={'WWW-Authenticate': 'Bearer realm="simreplay-snapshot-witness"'},
        )
        return False

    def _read_bounded_json_body(self) -> bytes:
        if self.headers.get_all('Transfer-Encoding', failobj=[]):
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.BAD_REQUEST,
                'invalid_http_body',
                'transfer-encoded request bodies are not accepted',
            )
        content_lengths = self.headers.get_all('Content-Length', failobj=[])
        if len(content_lengths) != 1:
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.LENGTH_REQUIRED,
                'content_length_required',
                'exactly one Content-Length header is required',
            )
        try:
            content_length = int(content_lengths[0])
        except ValueError as error:
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.BAD_REQUEST,
                'invalid_http_body',
                'Content-Length must be an integer',
            ) from error
        if content_length <= 0:
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.BAD_REQUEST,
                'invalid_http_body',
                'the request body cannot be empty',
            )
        if content_length > self._service.config.maximum_request_body_bytes:
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                'request_body_too_large',
                'the request body exceeds this witness service limit',
            )
        if self.headers.get_content_type() != 'application/json':
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                'unsupported_media_type',
                'Content-Type must be application/json',
            )
        body = self.rfile.read(content_length)
        if len(body) != content_length:
            raise SnapshotWitnessServiceRequestError(
                HTTPStatus.BAD_REQUEST,
                'invalid_http_body',
                'the request body ended before Content-Length bytes were received',
            )
        return body

    def _send_json(
        self,
        status: HTTPStatus,
        value: Mapping[str, Any],
        *,
        extra_headers: Mapping[str, str] | None = None,
    ) -> None:
        body = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
        self._send_raw_json(status, body, extra_headers=extra_headers)

    def _send_raw_json(
        self,
        status: HTTPStatus,
        body: bytes,
        *,
        extra_headers: Mapping[str, str] | None = None,
    ) -> None:
        self.close_connection = True
        self.send_response(status.value)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Connection', 'close')
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


def create_snapshot_witness_server(config: SnapshotWitnessServiceConfig) -> SnapshotWitnessHTTPServer:
    """Create a configured server without starting its accept loop."""

    return SnapshotWitnessHTTPServer(SnapshotWitnessService(config))


def _exact_request_hosts(request: SnapshotWitnessRequest) -> frozenset[str]:
    hosts: set[str] = set()
    for source in request.checkpoint.sources:
        for url in source.redirect_chain:
            hostname = urlsplit(url).hostname
            if hostname is None:
                raise SnapshotWitnessServiceRequestError(
                    HTTPStatus.BAD_REQUEST,
                    'invalid_snapshot_witness_request',
                    'a checkpoint source URL has no hostname',
                )
            try:
                hosts.add(_validate_permitted_host(hostname))
            except SnapshotWitnessServiceConfigurationError as error:
                raise SnapshotWitnessServiceRequestError(
                    HTTPStatus.BAD_REQUEST,
                    'invalid_snapshot_witness_request',
                    'a checkpoint source hostname is not canonical',
                ) from error
    return frozenset(hosts)


def _validate_permitted_host(host: str) -> str:
    canonical = host.rstrip('.').lower()
    if host != canonical or not canonical or canonical in {'localhost', 'localhost.localdomain'}:
        raise SnapshotWitnessServiceConfigurationError('permitted hosts must be canonical public DNS names')
    try:
        canonical.encode('ascii')
    except UnicodeEncodeError as error:
        raise SnapshotWitnessServiceConfigurationError('permitted hosts must be ASCII') from error
    try:
        ipaddress.ip_address(canonical)
    except ValueError:
        return canonical
    raise SnapshotWitnessServiceConfigurationError('IP-literal permitted hosts are forbidden')


def _required_environment(values: Mapping[str, str], name: str) -> str:
    value = values.get(name)
    if value is None or not value.strip():
        raise SnapshotWitnessServiceConfigurationError(f'{name} is required')
    return value


def _environment_int(values: Mapping[str, str], name: str, default: int) -> int:
    raw = values.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as error:
        raise SnapshotWitnessServiceConfigurationError(f'{name} must be an integer') from error


def _environment_float(values: Mapping[str, str], name: str, default: float) -> float:
    raw = values.get(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as error:
        raise SnapshotWitnessServiceConfigurationError(f'{name} must be a number') from error


def _read_secret(path: Path, label: str) -> str:
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise SnapshotWitnessServiceConfigurationError(f'the {label} file is unavailable') from error
    if len(raw) > 4097:
        raise SnapshotWitnessServiceConfigurationError(f'the {label} file is too large')
    try:
        value = raw.decode('ascii')
    except UnicodeDecodeError as error:
        raise SnapshotWitnessServiceConfigurationError(f'the {label} must be ASCII') from error
    if value.endswith('\n'):
        value = value[:-1]
    if value.endswith('\r'):
        value = value[:-1]
    if '\n' in value or '\r' in value:
        raise SnapshotWitnessServiceConfigurationError(f'the {label} must contain one line')
    return value


def _require_regular_file(path: Path, label: str) -> None:
    try:
        if not path.is_file():
            raise SnapshotWitnessServiceConfigurationError(f'the {label} file is unavailable')
    except OSError as error:
        raise SnapshotWitnessServiceConfigurationError(f'the {label} file is unavailable') from error


def _private_key_public_sha256(config: SnapshotWitnessServiceConfig) -> str:
    """Prove at startup that the mounted private key matches the advertised public key."""

    executable = resolve_openssl_executable(config.openssl_executable)
    with tempfile.TemporaryDirectory(prefix='simreplay-witness-keycheck-') as directory:
        derived_public_key = Path(directory) / 'derived-public.pem'
        try:
            result = subprocess.run(
                (
                    str(executable),
                    'pkey',
                    '-in',
                    str(config.private_key_path),
                    '-pubout',
                    '-out',
                    str(derived_public_key),
                ),
                check=False,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=15,
                env={'LC_ALL': 'C', 'LANG': 'C'},
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise SnapshotWitnessCryptoError('the configured witness private key could not be validated') from error
        if result.returncode != 0:
            raise SnapshotWitnessCryptoError('the configured witness private key could not be validated')
        return ed25519_public_key_sha256(
            derived_public_key,
            openssl_executable=executable,
        )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='Run or health-check an independent snapshot witness service')
    parser.add_argument('command', choices=('serve', 'healthcheck'), nargs='?', default='serve')
    return parser


def _healthcheck(environ: Mapping[str, str]) -> int:
    port = _environment_int(environ, 'SIMREPLAY_WITNESS_LISTEN_PORT', 8080)
    request = urllib.request.Request(f'http://127.0.0.1:{port}/healthz', method='GET')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=3) as response:
            body = json.loads(response.read(4096))
            return 0 if response.status == HTTPStatus.OK and body.get('status') == 'ok' else 1
    except (OSError, ValueError, urllib.error.URLError):
        return 1


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    if arguments.command == 'healthcheck':
        try:
            return _healthcheck(os.environ)
        except SnapshotWitnessServiceConfigurationError:
            return 1

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    try:
        config = SnapshotWitnessServiceConfig.from_environment()
        server = create_snapshot_witness_server(config)
    except (SnapshotWitnessServiceConfigurationError, SnapshotWitnessCryptoError):
        _LOGGER.error('snapshot witness startup failed because configuration or public identity is invalid')
        return 2
    _LOGGER.info(
        'snapshot witness ready witness_id=%s operator_id=%s listen_port=%d fetcher_artifact_sha256=%s',
        config.witness_id,
        config.operator_id,
        server.server_port,
        config.fetcher_artifact_sha256,
    )
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
