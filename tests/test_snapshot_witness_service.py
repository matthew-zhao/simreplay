from __future__ import annotations

import base64
import http.client
import json
import logging
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import simreplay.snapshot_witness_service as service_module
from simreplay.canonical import sha256_bytes, sha256_json
from simreplay.snapshot_witness import (
    SnapshotWitnessCryptoError,
    build_snapshot_checkpoint,
    build_snapshot_witness_request,
    resolve_openssl_executable,
)
from simreplay.snapshot_witness_schema import (
    SnapshotSourceCommitment,
    SnapshotWitnessObservation,
    SnapshotWitnessReceipt,
    SnapshotWitnessRequest,
    SnapshotWitnessStatement,
)
from simreplay.snapshot_witness_service import (
    SnapshotWitnessReplayError,
    SnapshotWitnessReplayStore,
    SnapshotWitnessService,
    SnapshotWitnessServiceConfig,
    create_snapshot_witness_server,
)

TOKEN = 'test-bearer-token-that-is-longer-than-thirty-two-characters'
FETCHER_SHA256 = sha256_bytes(b'immutably-pinned-snapshot-witness-image')
PUBLIC_KEY_SHA256 = sha256_bytes(b'test-public-key')
BODY = b'{"study":"NCT00000000","status":"frozen"}\n'


def _request(
    *,
    request_id: str = 'witness-request-001',
    nonce: str = '11' * 32,
    hostname: str = 'clinicaltrials.gov',
) -> SnapshotWitnessRequest:
    now = datetime.now(timezone.utc)
    source_url = f'https://{hostname}/api/v2/studies/NCT00000000'
    source = SnapshotSourceCommitment(
        source_id='ctgov-nct00000000',
        requested_url=source_url,
        final_url=source_url,
        redirect_chain=(source_url,),
        content_sha256=sha256_bytes(BODY),
        byte_length=len(BODY),
        captured_at=now - timedelta(seconds=8),
        response_headers_sha256=sha256_json((('content-type', 'application/json'),)),
    )
    checkpoint = build_snapshot_checkpoint(
        checkpoint_id='checkpoint-001',
        capture_started_at=now - timedelta(seconds=10),
        capture_finished_at=now - timedelta(seconds=7),
        created_at=now - timedelta(seconds=6),
        planning_cutoff_at=now + timedelta(minutes=10),
        sources=(source,),
    )
    return build_snapshot_witness_request(
        request_id=request_id,
        checkpoint=checkpoint,
        issued_at=now - timedelta(seconds=5),
        expires_at=now + timedelta(minutes=5),
        nonce=nonce,
    )


def _receipt(request: SnapshotWitnessRequest, **arguments: Any) -> SnapshotWitnessReceipt:
    source = request.checkpoint.sources[0]
    observed_at = datetime.now(timezone.utc)
    observation = SnapshotWitnessObservation(
        source_id=source.source_id,
        requested_url=source.requested_url,
        final_url=source.final_url,
        redirect_chain=source.redirect_chain,
        http_status=source.http_status,
        content_sha256=source.content_sha256,
        byte_length=source.byte_length,
        fetched_at=observed_at,
        response_headers_sha256=source.response_headers_sha256,
        required_response_headers=source.required_response_headers,
    )
    statement = SnapshotWitnessStatement(
        witness_id=arguments['witness_id'],
        operator_id=arguments['operator_id'],
        public_key_sha256=PUBLIC_KEY_SHA256,
        fetcher_artifact_sha256=arguments['fetcher_artifact_sha256'],
        request_sha256=sha256_json(request),
        checkpoint_sha256=request.checkpoint_sha256,
        request_nonce=request.nonce,
        observed_at=observed_at,
        observations=(observation,),
    )
    return SnapshotWitnessReceipt(
        statement=statement,
        signature_base64=base64.b64encode(b'x' * 64).decode('ascii'),
    )


def _config(
    tmp_path: Path,
    *,
    maximum_concurrency: int = 4,
    maximum_source_bytes: int = 64 * 1024 * 1024,
    maximum_total_source_bytes: int = 256 * 1024 * 1024,
    maximum_sources_per_request: int = 16,
) -> SnapshotWitnessServiceConfig:
    private_key = tmp_path / 'private.pem'
    public_key = tmp_path / 'public.pem'
    private_key.write_text('private-test-fixture', encoding='utf-8')
    public_key.write_text('public-test-fixture', encoding='utf-8')
    return SnapshotWitnessServiceConfig(
        witness_id='witness-east',
        operator_id='operator-east',
        private_key_path=private_key,
        public_key_path=public_key,
        bearer_token=TOKEN,
        fetcher_artifact_sha256=FETCHER_SHA256,
        permitted_https_hosts=frozenset({'clinicaltrials.gov', 'iedb.org'}),
        replay_database_path=tmp_path / 'state' / 'replay.sqlite3',
        listen_host='127.0.0.1',
        listen_port=0,
        maximum_request_body_bytes=8192,
        maximum_source_bytes=maximum_source_bytes,
        maximum_total_source_bytes=maximum_total_source_bytes,
        maximum_sources_per_request=maximum_sources_per_request,
        maximum_concurrency=maximum_concurrency,
    )


@contextmanager
def _running_server(
    config: SnapshotWitnessServiceConfig,
    monkeypatch: pytest.MonkeyPatch,
    calls: list[dict[str, Any]],
) -> Iterator[tuple[str, int]]:
    monkeypatch.setattr(service_module, 'ed25519_public_key_sha256', lambda *_args, **_kwargs: PUBLIC_KEY_SHA256)
    monkeypatch.setattr(service_module, '_private_key_public_sha256', lambda *_args, **_kwargs: PUBLIC_KEY_SHA256)

    def fake_witness(request: SnapshotWitnessRequest, **arguments: Any) -> SnapshotWitnessReceipt:
        calls.append({'request': request, **arguments})
        return _receipt(request, **arguments)

    monkeypatch.setattr(service_module, 'witness_snapshot_request', fake_witness)
    server = create_snapshot_witness_server(config)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
    thread.start()
    try:
        yield cast_server_address(server.server_address)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def cast_server_address(
    address: tuple[str | bytes | bytearray, int] | tuple[str | bytes | bytearray, int, int, int],
) -> tuple[str, int]:
    host = address[0]
    if not isinstance(host, str):
        raise TypeError('test HTTP server did not bind a hostname string')
    return host, address[1]


def _http_json(
    address: tuple[str, int],
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    token: str | None = None,
    content_type: str = 'application/json',
) -> tuple[int, dict[str, Any]]:
    connection = http.client.HTTPConnection(*address, timeout=5)
    headers = {'Content-Type': content_type}
    if token is not None:
        headers['Authorization'] = f'Bearer {token}'
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    parsed = json.loads(response.read())
    status = response.status
    connection.close()
    return status, parsed


def test_environment_config_reads_tokens_from_secret_file_without_repr_leak(tmp_path: Path) -> None:
    private_key = tmp_path / 'private.pem'
    public_key = tmp_path / 'public.pem'
    token_file = tmp_path / 'bearer-token'
    private_key.write_text('private', encoding='utf-8')
    public_key.write_text('public', encoding='utf-8')
    token_file.write_text(f'{TOKEN}\n', encoding='ascii')
    config = SnapshotWitnessServiceConfig.from_environment(
        {
            'SIMREPLAY_WITNESS_ID': 'witness-east',
            'SIMREPLAY_WITNESS_OPERATOR_ID': 'operator-east',
            'SIMREPLAY_WITNESS_PRIVATE_KEY_FILE': str(private_key),
            'SIMREPLAY_WITNESS_PUBLIC_KEY_FILE': str(public_key),
            'SIMREPLAY_WITNESS_BEARER_TOKEN_FILE': str(token_file),
            'SIMREPLAY_WITNESS_FETCHER_ARTIFACT_SHA256': FETCHER_SHA256,
            'SIMREPLAY_WITNESS_PERMITTED_HOSTS': 'clinicaltrials.gov,iedb.org',
            'SIMREPLAY_WITNESS_REPLAY_DATABASE': str(tmp_path / 'replay.sqlite3'),
        }
    )

    assert config.bearer_token == TOKEN
    assert config.permitted_https_hosts == frozenset({'clinicaltrials.gov', 'iedb.org'})
    assert TOKEN not in repr(config)
    assert str(private_key) not in repr(config)


def test_service_rejects_mismatched_private_and_public_keys(tmp_path: Path) -> None:
    openssl = resolve_openssl_executable()
    first_private = tmp_path / 'first-private.pem'
    first_public = tmp_path / 'first-public.pem'
    second_private = tmp_path / 'second-private.pem'
    second_public = tmp_path / 'second-public.pem'
    for private_key, public_key in ((first_private, first_public), (second_private, second_public)):
        subprocess.run(
            (str(openssl), 'genpkey', '-algorithm', 'ED25519', '-out', str(private_key)),
            check=True,
            capture_output=True,
        )
        subprocess.run(
            (str(openssl), 'pkey', '-in', str(private_key), '-pubout', '-out', str(public_key)),
            check=True,
            capture_output=True,
        )
    config = SnapshotWitnessServiceConfig(
        witness_id='witness-east',
        operator_id='operator-east',
        private_key_path=first_private,
        public_key_path=second_public,
        bearer_token=TOKEN,
        fetcher_artifact_sha256=FETCHER_SHA256,
        permitted_https_hosts=frozenset({'clinicaltrials.gov'}),
        replay_database_path=(tmp_path / 'replay.sqlite3').resolve(),
        listen_host='127.0.0.1',
        listen_port=0,
        openssl_executable=openssl,
    )

    with pytest.raises(SnapshotWitnessCryptoError, match='do not match'):
        SnapshotWitnessService(config)


def test_health_and_authenticated_identity_disclose_no_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    config = _config(tmp_path)
    with _running_server(config, monkeypatch, calls) as address:
        health_status, health = _http_json(address, 'GET', '/healthz')
        unauthorized_status, _ = _http_json(address, 'GET', '/v1/identity')
        identity_status, identity = _http_json(address, 'GET', '/v1/identity', token=TOKEN)

    assert health_status == 200
    assert health == {'service': 'simreplay-snapshot-witness', 'status': 'ok'}
    assert unauthorized_status == 401
    assert identity_status == 200
    assert identity['witness_id'] == 'witness-east'
    assert identity['public_key_sha256'] == PUBLIC_KEY_SHA256
    assert identity['fetcher_artifact_sha256'] == FETCHER_SHA256
    serialized = json.dumps(identity)
    assert TOKEN not in serialized
    assert str(config.private_key_path) not in serialized
    assert 'private_key' not in serialized


def test_post_accepts_only_request_and_binds_operator_configuration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    config = _config(tmp_path)
    request = _request()
    with _running_server(config, monkeypatch, calls) as address:
        status, payload = _http_json(
            address,
            'POST',
            '/v1/witness',
            body=request.model_dump_json().encode(),
            token=TOKEN,
        )

    assert status == 200
    assert payload['statement']['witness_id'] == 'witness-east'
    assert payload['statement']['fetcher_artifact_sha256'] == FETCHER_SHA256
    assert len(calls) == 1
    assert calls[0]['request'] == request
    assert calls[0]['allowed_https_hosts'] == ('clinicaltrials.gov',)
    assert calls[0]['maximum_total_fetch_seconds'] == config.maximum_total_fetch_seconds
    assert config.permitted_https_hosts == frozenset({'clinicaltrials.gov', 'iedb.org'})
    assert calls[0]['fetcher_artifact_sha256'] == FETCHER_SHA256
    assert calls[0]['private_key_path'] == config.private_key_path


def test_caller_cannot_supply_observations_or_fetcher_digest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    body = _request().model_dump(mode='json')
    body['observations'] = []
    body['fetcher_artifact_sha256'] = 'f' * 64
    with _running_server(_config(tmp_path), monkeypatch, calls) as address:
        status, payload = _http_json(
            address,
            'POST',
            '/v1/witness',
            body=json.dumps(body).encode(),
            token=TOKEN,
        )

    assert status == 400
    assert payload['error']['code'] == 'invalid_snapshot_witness_request'
    assert calls == []


def test_operator_permitted_hosts_are_enforced_before_refetch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    request = _request(hostname='unapproved.example')
    with _running_server(_config(tmp_path), monkeypatch, calls) as address:
        status, payload = _http_json(
            address,
            'POST',
            '/v1/witness',
            body=request.model_dump_json().encode(),
            token=TOKEN,
        )

    assert status == 403
    assert payload['error']['code'] == 'source_host_not_permitted'
    assert calls == []


def test_source_count_and_total_bytes_are_rejected_before_refetch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _request()
    first_source = request.checkpoint.sources[0]
    second_url = 'https://clinicaltrials.gov/api/v2/studies/NCT00000001'
    second_source = first_source.model_copy(
        update={
            'source_id': 'ctgov-nct00000001',
            'requested_url': second_url,
            'final_url': second_url,
            'redirect_chain': (second_url,),
        }
    )
    two_source_checkpoint = build_snapshot_checkpoint(
        checkpoint_id='checkpoint-two-sources',
        capture_started_at=request.checkpoint.capture_started_at,
        capture_finished_at=request.checkpoint.capture_finished_at,
        created_at=request.checkpoint.created_at,
        planning_cutoff_at=request.checkpoint.planning_cutoff_at,
        sources=(first_source, second_source),
    )
    two_source_request = build_snapshot_witness_request(
        request_id='witness-request-two-sources',
        checkpoint=two_source_checkpoint,
        issued_at=request.issued_at,
        expires_at=request.expires_at,
        nonce='33' * 32,
    )
    calls: list[dict[str, Any]] = []
    with _running_server(
        _config(tmp_path, maximum_sources_per_request=1),
        monkeypatch,
        calls,
    ) as address:
        status, payload = _http_json(
            address,
            'POST',
            '/v1/witness',
            body=two_source_request.model_dump_json().encode(),
            token=TOKEN,
        )
    assert status == 413
    assert payload['error']['code'] == 'too_many_sources'
    assert calls == []

    byte_calls: list[dict[str, Any]] = []
    with _running_server(
        _config(tmp_path, maximum_source_bytes=1, maximum_total_source_bytes=1),
        monkeypatch,
        byte_calls,
    ) as address:
        status, payload = _http_json(
            address,
            'POST',
            '/v1/witness',
            body=request.model_dump_json().encode(),
            token=TOKEN,
        )
    assert status == 413
    assert payload['error']['code'] == 'total_source_bytes_too_large'
    assert byte_calls == []


def test_non_ascii_bearer_token_is_rejected_without_crashing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    with _running_server(_config(tmp_path), monkeypatch, calls) as address:
        status, payload = _http_json(address, 'GET', '/v1/identity', token='\u00e9' * 40)

    assert status == 401
    assert payload['error']['code'] == 'unauthorized'
    assert calls == []


def test_replay_store_rejects_request_hash_request_id_and_nonce_reuse(tmp_path: Path) -> None:
    store = SnapshotWitnessReplayStore(tmp_path / 'replay.sqlite3')
    initial = _request()
    store.reserve(initial, sha256_json(initial))

    with pytest.raises(SnapshotWitnessReplayError):
        store.reserve(initial, sha256_json(initial))
    same_nonce = _request(request_id='witness-request-002')
    with pytest.raises(SnapshotWitnessReplayError):
        store.reserve(same_nonce, sha256_json(same_nonce))
    same_id = _request(nonce='22' * 32)
    with pytest.raises(SnapshotWitnessReplayError):
        store.reserve(same_id, sha256_json(same_id))


def test_completed_request_is_rejected_on_second_post(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    body = _request().model_dump_json().encode()
    with _running_server(_config(tmp_path), monkeypatch, calls) as address:
        first_status, _ = _http_json(address, 'POST', '/v1/witness', body=body, token=TOKEN)
        second_status, second = _http_json(address, 'POST', '/v1/witness', body=body, token=TOKEN)

    assert first_status == 200
    assert second_status == 409
    assert second['error']['code'] == 'replay_rejected'
    assert len(calls) == 1


def test_request_body_limit_is_enforced_before_reading_body(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    config = _config(tmp_path)
    with _running_server(config, monkeypatch, calls) as address:
        connection = http.client.HTTPConnection(*address, timeout=5)
        connection.putrequest('POST', '/v1/witness')
        connection.putheader('Authorization', f'Bearer {TOKEN}')
        connection.putheader('Content-Type', 'application/json')
        connection.putheader('Content-Length', str(config.maximum_request_body_bytes + 1))
        connection.endheaders()
        response = connection.getresponse()
        payload = json.loads(response.read())
        connection.close()

    assert response.status == 413
    assert payload['error']['code'] == 'request_body_too_large'
    assert calls == []


def test_signing_failure_never_logs_or_returns_private_key_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr(service_module, 'ed25519_public_key_sha256', lambda *_args, **_kwargs: PUBLIC_KEY_SHA256)
    monkeypatch.setattr(service_module, '_private_key_public_sha256', lambda *_args, **_kwargs: PUBLIC_KEY_SHA256)

    def fail_witness(*_args: Any, **_kwargs: Any) -> SnapshotWitnessReceipt:
        raise OSError(f'cannot read {config.private_key_path}')

    monkeypatch.setattr(service_module, 'witness_snapshot_request', fail_witness)
    server = create_snapshot_witness_server(config)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
    thread.start()
    caplog.set_level(logging.INFO, logger='simreplay.snapshot_witness_service')
    try:
        status, payload = _http_json(
            cast_server_address(server.server_address),
            'POST',
            '/v1/witness',
            body=_request().model_dump_json().encode(),
            token=TOKEN,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert status == 503
    combined = json.dumps(payload) + caplog.text
    assert str(config.private_key_path) not in combined
    assert TOKEN not in combined


def test_server_hard_bounds_active_request_threads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config(tmp_path, maximum_concurrency=1)
    monkeypatch.setattr(service_module, 'ed25519_public_key_sha256', lambda *_args, **_kwargs: PUBLIC_KEY_SHA256)
    monkeypatch.setattr(service_module, '_private_key_public_sha256', lambda *_args, **_kwargs: PUBLIC_KEY_SHA256)
    release = threading.Event()
    first_started = threading.Event()
    lock = threading.Lock()
    active = 0
    maximum_active = 0

    def slow_witness(request: SnapshotWitnessRequest, **arguments: Any) -> SnapshotWitnessReceipt:
        nonlocal active, maximum_active
        with lock:
            active += 1
            maximum_active = max(maximum_active, active)
        first_started.set()
        release.wait(timeout=5)
        with lock:
            active -= 1
        return _receipt(request, **arguments)

    monkeypatch.setattr(service_module, 'witness_snapshot_request', slow_witness)
    server = create_snapshot_witness_server(config)
    server_thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
    server_thread.start()
    address = cast_server_address(server.server_address)
    statuses: list[int] = []

    def post(request: SnapshotWitnessRequest) -> None:
        status, _ = _http_json(
            address,
            'POST',
            '/v1/witness',
            body=request.model_dump_json().encode(),
            token=TOKEN,
        )
        statuses.append(status)

    first = threading.Thread(target=post, args=(_request(),), daemon=True)
    second = threading.Thread(
        target=post,
        args=(_request(request_id='witness-request-002', nonce='22' * 32),),
        daemon=True,
    )
    try:
        first.start()
        assert first_started.wait(timeout=5)
        second.start()
        release.set()
        first.join(timeout=5)
        second.join(timeout=5)
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)

    assert sorted(statuses) == [200, 200]
    assert maximum_active == 1
