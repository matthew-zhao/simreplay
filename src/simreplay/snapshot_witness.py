"""Independent HTTPS snapshot witnessing and quorum verification.

Witness issuance always performs the network re-fetch itself.  There is no public
API that accepts caller-authored observations and signs them.  The signature uses
Ed25519 through an OpenSSL 3 executable so the Python runtime needs no additional
cryptography dependency.
"""

from __future__ import annotations

import base64
import http.client
import ipaddress
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

from simreplay.canonical import canonical_json_bytes, sha256_bytes, sha256_json
from simreplay.snapshot_witness_schema import (
    SnapshotCheckpoint,
    SnapshotResponseHeader,
    SnapshotSourceCommitment,
    SnapshotWitnessObservation,
    SnapshotWitnessQuorumPolicy,
    SnapshotWitnessReceipt,
    SnapshotWitnessRequest,
    SnapshotWitnessStatement,
    SnapshotWitnessVerification,
    TrustedSnapshotWitness,
)

_SIGNATURE_DOMAIN = b'simreplay.snapshot-witness-statement.v0.1\0'
_ED25519_SPKI_PREFIX = bytes.fromhex('302a300506032b6570032100')
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_DEFAULT_MAX_SOURCE_BYTES = 64 * 1024 * 1024
_DEFAULT_TIMEOUT_SECONDS = 30.0
_DEFAULT_MAX_TOTAL_FETCH_SECONDS = 120.0
_USER_AGENT = 'SimReplay-Snapshot-Witness/0.1'


class SnapshotWitnessError(ValueError):
    """Base class for witness protocol failures."""


class SnapshotWitnessFetchError(SnapshotWitnessError):
    """Raised when an independent HTTPS re-fetch is unsafe or does not match."""


class SnapshotWitnessCryptoError(SnapshotWitnessError):
    """Raised when a witness key or signature operation is unavailable."""


class SnapshotWitnessQuorumError(SnapshotWitnessError):
    """Raised when signed receipts do not satisfy the precommitted quorum."""


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection to a pre-resolved IP while retaining hostname SNI."""

    def __init__(
        self,
        hostname: str,
        resolved_ip: str,
        *,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(hostname, port=443, timeout=timeout, context=context)
        self._resolved_ip = resolved_ip
        self._tls_context = context

    def connect(self) -> None:
        raw_socket = socket.create_connection((self._resolved_ip, self.port), self.timeout)
        self.sock = raw_socket
        try:
            self.sock = self._tls_context.wrap_socket(raw_socket, server_hostname=self.host)
        except BaseException:
            raw_socket.close()
            raise


def build_snapshot_checkpoint(
    *,
    checkpoint_id: str,
    capture_started_at: datetime,
    capture_finished_at: datetime,
    created_at: datetime,
    sources: Sequence[SnapshotSourceCommitment],
    planning_cutoff_at: datetime | None = None,
) -> SnapshotCheckpoint:
    """Construct a self-hashing checkpoint from controller-retained source captures."""

    source_tuple = tuple(sources)
    return SnapshotCheckpoint(
        checkpoint_id=checkpoint_id,
        capture_started_at=capture_started_at,
        capture_finished_at=capture_finished_at,
        created_at=created_at,
        planning_cutoff_at=planning_cutoff_at,
        sources=source_tuple,
        source_manifest_sha256=sha256_json(source_tuple),
    )


def build_snapshot_witness_request(
    *,
    request_id: str,
    checkpoint: SnapshotCheckpoint,
    issued_at: datetime,
    expires_at: datetime,
    nonce: str | None = None,
) -> SnapshotWitnessRequest:
    """Construct a replay-resistant request for independent witness brokers."""

    return SnapshotWitnessRequest(
        request_id=request_id,
        checkpoint=checkpoint,
        checkpoint_sha256=sha256_json(checkpoint),
        nonce=nonce or secrets.token_hex(32),
        issued_at=issued_at,
        expires_at=expires_at,
    )


def witness_snapshot_request(
    request: SnapshotWitnessRequest,
    *,
    witness_id: str,
    operator_id: str,
    private_key_path: Path,
    public_key_path: Path,
    fetcher_artifact_sha256: str,
    allowed_https_hosts: Sequence[str],
    maximum_source_bytes: int = _DEFAULT_MAX_SOURCE_BYTES,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    maximum_total_fetch_seconds: float = _DEFAULT_MAX_TOTAL_FETCH_SECONDS,
    openssl_executable: Path | None = None,
) -> SnapshotWitnessReceipt:
    """Independently re-fetch every source, require an exact match, then sign.

    This is the sole issuance entry point.  It performs direct HTTPS requests with
    proxies disabled by construction, connects to a validated public DNS result,
    retains the original hostname for TLS SNI/certificate validation, follows only
    the checkpoint's exact redirect chain, and signs only after all committed bytes
    and stable metadata match.
    """

    request = SnapshotWitnessRequest.model_validate_json(request.model_dump_json())
    observations = _refetch_snapshot_sources(
        request,
        allowed_https_hosts=allowed_https_hosts,
        maximum_source_bytes=maximum_source_bytes,
        timeout_seconds=timeout_seconds,
        maximum_total_fetch_seconds=maximum_total_fetch_seconds,
    )
    observed_at = _utc_now()
    statement = _build_statement_after_refetch(
        request,
        witness_id=witness_id,
        operator_id=operator_id,
        public_key_sha256=ed25519_public_key_sha256(
            public_key_path,
            openssl_executable=openssl_executable,
        ),
        fetcher_artifact_sha256=fetcher_artifact_sha256,
        observed_at=observed_at,
        observations=observations,
    )
    return _sign_statement(
        statement,
        private_key_path=private_key_path,
        public_key_path=public_key_path,
        openssl_executable=openssl_executable,
    )


def verify_snapshot_witness_quorum(
    request: SnapshotWitnessRequest,
    receipts: Sequence[SnapshotWitnessReceipt],
    policy: SnapshotWitnessQuorumPolicy,
    *,
    public_key_paths: Mapping[str, Path],
    verified_at: datetime,
    openssl_executable: Path | None = None,
) -> SnapshotWitnessVerification:
    """Fail closed unless every supplied receipt is valid and quorum is independent."""

    request = SnapshotWitnessRequest.model_validate_json(request.model_dump_json())
    policy = SnapshotWitnessQuorumPolicy.model_validate_json(policy.model_dump_json())
    receipt_tuple = tuple(SnapshotWitnessReceipt.model_validate_json(receipt.model_dump_json()) for receipt in receipts)
    if verified_at.tzinfo is None or verified_at.utcoffset() is None:
        raise SnapshotWitnessQuorumError('quorum verification timestamp must be timezone-aware')
    if not receipt_tuple:
        raise SnapshotWitnessQuorumError('no snapshot witness receipts were supplied')
    supplied_ids = [receipt.statement.witness_id for receipt in receipt_tuple]
    if len(supplied_ids) != len(set(supplied_ids)):
        raise SnapshotWitnessQuorumError('duplicate witness IDs cannot contribute to quorum')

    trusted_by_id = {witness.witness_id: witness for witness in policy.trusted_witnesses}
    failures: list[str] = []
    valid: list[tuple[SnapshotWitnessReceipt, TrustedSnapshotWitness]] = []
    for receipt in receipt_tuple:
        witness_id = receipt.statement.witness_id
        trusted = trusted_by_id.get(witness_id)
        if trusted is None:
            failures.append(f'{witness_id}: witness is not trusted by the policy')
            continue
        public_key_path = public_key_paths.get(witness_id)
        if public_key_path is None:
            failures.append(f'{witness_id}: trusted public key was not supplied')
            continue
        try:
            _verify_one_receipt(
                request,
                receipt,
                trusted,
                policy,
                public_key_path=public_key_path,
                openssl_executable=openssl_executable,
            )
        except SnapshotWitnessError as error:
            failures.append(f'{witness_id}: {error}')
        else:
            valid.append((receipt, trusted))

    if failures:
        raise SnapshotWitnessQuorumError('invalid supplied witness receipt(s): ' + '; '.join(failures))
    if len(valid) < policy.minimum_valid_witnesses:
        raise SnapshotWitnessQuorumError(
            f'witness quorum requires {policy.minimum_valid_witnesses} valid receipts; received {len(valid)}'
        )
    operator_ids = {trusted.operator_id for _, trusted in valid}
    if len(operator_ids) < policy.minimum_distinct_operators:
        raise SnapshotWitnessQuorumError(
            f'witness quorum requires {policy.minimum_distinct_operators} distinct operators; '
            f'received {len(operator_ids)}'
        )
    latest_witnessed_at = max(receipt.statement.observed_at for receipt, _ in valid)
    if verified_at < latest_witnessed_at:
        raise SnapshotWitnessQuorumError('quorum verification cannot precede witness observations')

    ordered = sorted(valid, key=lambda item: item[0].statement.witness_id)
    return SnapshotWitnessVerification(
        checkpoint_id=request.checkpoint.checkpoint_id,
        checkpoint_sha256=request.checkpoint_sha256,
        request_sha256=sha256_json(request),
        policy_sha256=sha256_json(policy),
        verified_at=verified_at,
        valid_witness_ids=tuple(receipt.statement.witness_id for receipt, _ in ordered),
        distinct_operator_ids=tuple(sorted(operator_ids)),
        receipt_sha256s=tuple(sha256_json(receipt) for receipt, _ in ordered),
        latest_witnessed_at=latest_witnessed_at,
        planning_cutoff_at=(request.checkpoint.planning_cutoff_at if policy.require_pre_planning_cutoff else None),
    )


def resolve_openssl_executable(explicit: Path | None = None) -> Path:
    """Resolve an OpenSSL build that advertises Ed25519 support."""

    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(explicit)
    environment_path = os.environ.get('SIMREPLAY_OPENSSL')
    if environment_path:
        candidates.append(Path(environment_path))
    discovered = shutil.which('openssl')
    if discovered:
        candidates.append(Path(discovered))
    candidates.extend(
        [
            Path('/opt/homebrew/opt/openssl@3/bin/openssl'),
            Path('/opt/homebrew/bin/openssl'),
            Path('/usr/local/opt/openssl@3/bin/openssl'),
        ]
    )
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve(strict=True)
        except OSError:
            continue
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        try:
            probe = subprocess.run(
                [str(resolved), 'list', '-public-key-algorithms'],
                check=False,
                capture_output=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if probe.returncode == 0 and b'ED25519' in probe.stdout.upper():
            return resolved
    raise SnapshotWitnessCryptoError(
        'OpenSSL with Ed25519 support is required; set SIMREPLAY_OPENSSL or pass openssl_executable'
    )


def ed25519_public_key_sha256(
    public_key_path: Path,
    *,
    openssl_executable: Path | None = None,
) -> str:
    """Hash canonical DER SubjectPublicKeyInfo, not PEM text or whitespace."""

    executable = resolve_openssl_executable(openssl_executable)
    result = _run_openssl(
        executable,
        ['pkey', '-pubin', '-in', str(public_key_path), '-outform', 'DER'],
        operation='read Ed25519 public key',
    )
    der = result.stdout
    if len(der) != len(_ED25519_SPKI_PREFIX) + 32 or not der.startswith(_ED25519_SPKI_PREFIX):
        raise SnapshotWitnessCryptoError('witness public key is not an Ed25519 SubjectPublicKeyInfo key')
    return sha256_bytes(der)


def _refetch_snapshot_sources(
    request: SnapshotWitnessRequest,
    *,
    allowed_https_hosts: Sequence[str],
    maximum_source_bytes: int,
    timeout_seconds: float,
    maximum_total_fetch_seconds: float = _DEFAULT_MAX_TOTAL_FETCH_SECONDS,
) -> tuple[SnapshotWitnessObservation, ...]:
    if maximum_source_bytes <= 0:
        raise SnapshotWitnessFetchError('maximum source bytes must be positive')
    if not 0 < timeout_seconds <= 300:
        raise SnapshotWitnessFetchError('witness timeout must be in (0, 300] seconds')
    if not 0 < maximum_total_fetch_seconds <= 600:
        raise SnapshotWitnessFetchError('witness total fetch deadline must be in (0, 600] seconds')
    expected_hosts = {_url_hostname(url) for source in request.checkpoint.sources for url in source.redirect_chain}
    supplied_hosts = {_validate_allowed_hostname(host) for host in allowed_https_hosts}
    if supplied_hosts != expected_hosts:
        raise SnapshotWitnessFetchError(
            'broker HTTPS host allowlist must exactly equal the hosts in the committed redirect chains'
        )
    context = ssl.create_default_context()
    deadline = time.monotonic() + maximum_total_fetch_seconds
    return tuple(
        _refetch_one_source(
            source,
            allowed_hosts=supplied_hosts,
            context=context,
            maximum_source_bytes=maximum_source_bytes,
            timeout_seconds=timeout_seconds,
            deadline=deadline,
        )
        for source in request.checkpoint.sources
    )


def _refetch_one_source(
    source: SnapshotSourceCommitment,
    *,
    allowed_hosts: set[str],
    context: ssl.SSLContext,
    maximum_source_bytes: int,
    timeout_seconds: float,
    deadline: float,
) -> SnapshotWitnessObservation:
    current_url = source.requested_url
    observed_chain = [current_url]
    final_status: int | None = None
    final_headers: tuple[tuple[str, str], ...] = ()
    final_body = b''

    for redirect_index in range(len(source.redirect_chain)):
        _remaining_fetch_seconds(deadline)
        parsed = urlsplit(current_url)
        hostname = _url_hostname(current_url)
        if hostname not in allowed_hosts:
            raise SnapshotWitnessFetchError(f'snapshot source host is not allowlisted: {hostname}')
        resolved_ips = _resolve_global_ips(hostname)
        target = urlunsplit(('', '', parsed.path or '/', parsed.query, ''))
        response_status: int | None = None
        response_headers: tuple[tuple[str, str], ...] = ()
        response_body: bytes | None = None
        last_error: BaseException | None = None
        for resolved_ip in resolved_ips:
            remaining = _remaining_fetch_seconds(deadline)
            connection = _PinnedHTTPSConnection(
                hostname,
                resolved_ip,
                timeout=min(timeout_seconds, remaining),
                context=context,
            )
            deadline_timer = threading.Timer(remaining, connection.close)
            deadline_timer.daemon = True
            deadline_timer.start()
            try:
                connection.request(
                    'GET',
                    target,
                    headers={
                        'Accept-Encoding': 'identity',
                        'Connection': 'close',
                        'Host': hostname,
                        'User-Agent': _USER_AGENT,
                    },
                )
                response = connection.getresponse()
                _remaining_fetch_seconds(deadline)
                response_status = response.status
                response_headers = _normalize_response_headers(response.getheaders())
                if response_status not in _REDIRECT_STATUSES:
                    _reject_oversized_content_length(response_headers, maximum_source_bytes)
                    response_body = _read_response_body_with_deadline(
                        response,
                        connection,
                        maximum_source_bytes=maximum_source_bytes,
                        timeout_seconds=timeout_seconds,
                        deadline=deadline,
                    )
                    if len(response_body) > maximum_source_bytes:
                        raise SnapshotWitnessFetchError(
                            f'snapshot source exceeds {maximum_source_bytes} bytes: {source.source_id}'
                        )
                break
            except SnapshotWitnessFetchError:
                raise
            except (OSError, ssl.SSLError, http.client.HTTPException) as error:
                last_error = error
            finally:
                deadline_timer.cancel()
                connection.close()
        if response_status is None:
            raise SnapshotWitnessFetchError(f'HTTPS fetch failed for {source.source_id}: {type(last_error).__name__}')

        if response_status in _REDIRECT_STATUSES:
            locations = [value for name, value in response_headers if name == 'location']
            if len(locations) != 1:
                raise SnapshotWitnessFetchError('HTTPS redirect must contain exactly one Location header')
            if redirect_index + 1 >= len(source.redirect_chain):
                raise SnapshotWitnessFetchError('HTTPS response added an uncommitted redirect')
            next_url = urljoin(current_url, locations[0])
            _validate_fetch_url(next_url)
            if next_url != source.redirect_chain[redirect_index + 1]:
                raise SnapshotWitnessFetchError('HTTPS redirect differs from the committed redirect chain')
            if next_url in observed_chain:
                raise SnapshotWitnessFetchError('HTTPS redirect loop detected')
            current_url = next_url
            observed_chain.append(current_url)
            continue

        if redirect_index + 1 != len(source.redirect_chain):
            raise SnapshotWitnessFetchError('HTTPS response omitted a committed redirect')
        final_status = response_status
        final_headers = response_headers
        final_body = response_body or b''
        break

    if final_status is None:
        raise SnapshotWitnessFetchError('snapshot source did not produce a final HTTPS response')
    observed_required_headers = _extract_required_headers(final_headers, source.required_response_headers)
    observation = SnapshotWitnessObservation(
        source_id=source.source_id,
        requested_url=source.requested_url,
        final_url=current_url,
        redirect_chain=tuple(observed_chain),
        http_status=final_status,
        content_sha256=sha256_bytes(final_body),
        byte_length=len(final_body),
        fetched_at=_utc_now(),
        response_headers_sha256=sha256_json(final_headers),
        required_response_headers=observed_required_headers,
    )
    _require_observation_match(source, observation)
    return observation


def _remaining_fetch_seconds(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SnapshotWitnessFetchError('snapshot witness total fetch deadline exceeded')
    return remaining


def _read_response_body_with_deadline(
    response: http.client.HTTPResponse,
    connection: _PinnedHTTPSConnection,
    *,
    maximum_source_bytes: int,
    timeout_seconds: float,
    deadline: float,
) -> bytes:
    """Read in bounded chunks while tightening the socket to the absolute deadline."""

    body = bytearray()
    while True:
        remaining = _remaining_fetch_seconds(deadline)
        if connection.sock is not None:
            connection.sock.settimeout(min(timeout_seconds, remaining))
        chunk = response.read1(min(64 * 1024, maximum_source_bytes + 1 - len(body)))
        if not chunk:
            return bytes(body)
        body.extend(chunk)
        if len(body) > maximum_source_bytes:
            return bytes(body)


def _build_statement_after_refetch(
    request: SnapshotWitnessRequest,
    *,
    witness_id: str,
    operator_id: str,
    public_key_sha256: str,
    fetcher_artifact_sha256: str,
    observed_at: datetime,
    observations: tuple[SnapshotWitnessObservation, ...],
) -> SnapshotWitnessStatement:
    if observed_at < request.issued_at or observed_at > request.expires_at:
        raise SnapshotWitnessFetchError('witness observation falls outside the request validity window')
    if request.checkpoint.planning_cutoff_at is not None and observed_at > request.checkpoint.planning_cutoff_at:
        raise SnapshotWitnessFetchError('witness observation occurred after the planning cutoff')
    expected_ids = tuple(source.source_id for source in request.checkpoint.sources)
    if tuple(observation.source_id for observation in observations) != expected_ids:
        raise SnapshotWitnessFetchError('witness observations do not cover checkpoint sources in order')
    for source, observation in zip(request.checkpoint.sources, observations, strict=True):
        _require_observation_match(source, observation)
    return SnapshotWitnessStatement(
        witness_id=witness_id,
        operator_id=operator_id,
        public_key_sha256=public_key_sha256,
        fetcher_artifact_sha256=fetcher_artifact_sha256,
        request_sha256=sha256_json(request),
        checkpoint_sha256=request.checkpoint_sha256,
        request_nonce=request.nonce,
        observed_at=observed_at,
        observations=observations,
    )


def _sign_statement(
    statement: SnapshotWitnessStatement,
    *,
    private_key_path: Path,
    public_key_path: Path,
    openssl_executable: Path | None,
) -> SnapshotWitnessReceipt:
    executable = resolve_openssl_executable(openssl_executable)
    observed_key_sha256 = ed25519_public_key_sha256(public_key_path, openssl_executable=executable)
    if observed_key_sha256 != statement.public_key_sha256:
        raise SnapshotWitnessCryptoError('statement public-key hash differs from supplied Ed25519 public key')
    signed_bytes = _SIGNATURE_DOMAIN + canonical_json_bytes(statement)
    with tempfile.TemporaryDirectory(prefix='simreplay-witness-sign-') as directory:
        root = Path(directory)
        message_path = root / 'statement.bin'
        signature_path = root / 'signature.bin'
        message_path.write_bytes(signed_bytes)
        _run_openssl(
            executable,
            [
                'pkeyutl',
                '-sign',
                '-inkey',
                str(private_key_path),
                '-rawin',
                '-in',
                str(message_path),
                '-out',
                str(signature_path),
            ],
            operation='sign snapshot witness statement',
        )
        signature = signature_path.read_bytes()
    if len(signature) != 64:
        raise SnapshotWitnessCryptoError('OpenSSL did not produce a 64-byte Ed25519 signature')
    receipt = SnapshotWitnessReceipt(
        statement=statement,
        signature_base64=base64.b64encode(signature).decode('ascii'),
    )
    if not _verify_signature(receipt, public_key_path=public_key_path, openssl_executable=executable):
        raise SnapshotWitnessCryptoError('new witness signature does not verify against the supplied public key')
    return receipt


def _verify_one_receipt(
    request: SnapshotWitnessRequest,
    receipt: SnapshotWitnessReceipt,
    trusted: TrustedSnapshotWitness,
    policy: SnapshotWitnessQuorumPolicy,
    *,
    public_key_path: Path,
    openssl_executable: Path | None,
) -> None:
    statement = receipt.statement
    if statement.operator_id != trusted.operator_id:
        raise SnapshotWitnessQuorumError('receipt operator does not match trusted witness registration')
    observed_key_sha256 = ed25519_public_key_sha256(
        public_key_path,
        openssl_executable=openssl_executable,
    )
    if observed_key_sha256 != trusted.public_key_sha256 or statement.public_key_sha256 != trusted.public_key_sha256:
        raise SnapshotWitnessQuorumError('receipt key does not match trusted DER SubjectPublicKeyInfo hash')
    if statement.fetcher_artifact_sha256 not in trusted.accepted_fetcher_artifact_sha256s:
        raise SnapshotWitnessQuorumError('receipt fetcher artifact was not precommitted')
    if not _verify_signature(
        receipt,
        public_key_path=public_key_path,
        openssl_executable=openssl_executable,
    ):
        raise SnapshotWitnessQuorumError('Ed25519 signature verification failed')
    if (
        statement.request_sha256 != sha256_json(request)
        or statement.checkpoint_sha256 != request.checkpoint_sha256
        or statement.request_nonce != request.nonce
    ):
        raise SnapshotWitnessQuorumError('receipt is not bound to this request, checkpoint, and nonce')
    skew = timedelta(seconds=policy.maximum_clock_skew_seconds)
    if statement.observed_at < request.issued_at - skew or statement.observed_at > request.expires_at:
        raise SnapshotWitnessQuorumError('receipt observation time is outside the request validity window')
    cutoff = request.checkpoint.planning_cutoff_at
    if policy.require_pre_planning_cutoff:
        if cutoff is None:
            raise SnapshotWitnessQuorumError('pre-cutoff witness policy requires a prospective planning cutoff')
        if statement.observed_at > cutoff:
            raise SnapshotWitnessQuorumError('receipt was observed after the planning cutoff')
    expected = {source.source_id: source for source in request.checkpoint.sources}
    observed = {observation.source_id: observation for observation in statement.observations}
    if observed.keys() != expected.keys():
        raise SnapshotWitnessQuorumError('receipt does not cover every checkpoint source exactly once')
    for source_id, source in expected.items():
        observation = observed[source_id]
        _require_observation_match(source, observation, error_type=SnapshotWitnessQuorumError)
        if observation.fetched_at < request.issued_at - skew or observation.fetched_at > statement.observed_at:
            raise SnapshotWitnessQuorumError('source fetch timestamp is outside the signed witness window')


def _verify_signature(
    receipt: SnapshotWitnessReceipt,
    *,
    public_key_path: Path,
    openssl_executable: Path | None,
) -> bool:
    executable = resolve_openssl_executable(openssl_executable)
    signed_bytes = _SIGNATURE_DOMAIN + canonical_json_bytes(receipt.statement)
    signature = base64.b64decode(receipt.signature_base64, validate=True)
    with tempfile.TemporaryDirectory(prefix='simreplay-witness-verify-') as directory:
        root = Path(directory)
        message_path = root / 'statement.bin'
        signature_path = root / 'signature.bin'
        message_path.write_bytes(signed_bytes)
        signature_path.write_bytes(signature)
        try:
            result = subprocess.run(
                [
                    str(executable),
                    'pkeyutl',
                    '-verify',
                    '-pubin',
                    '-inkey',
                    str(public_key_path),
                    '-rawin',
                    '-in',
                    str(message_path),
                    '-sigfile',
                    str(signature_path),
                ],
                check=False,
                capture_output=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise SnapshotWitnessCryptoError('OpenSSL signature verification could not run') from error
    return result.returncode == 0


def _require_observation_match(
    source: SnapshotSourceCommitment,
    observation: SnapshotWitnessObservation,
    *,
    error_type: type[SnapshotWitnessError] = SnapshotWitnessFetchError,
) -> None:
    if (
        observation.source_id != source.source_id
        or observation.requested_url != source.requested_url
        or observation.final_url != source.final_url
        or observation.redirect_chain != source.redirect_chain
        or observation.http_status != source.http_status
        or observation.content_sha256 != source.content_sha256
        or observation.byte_length != source.byte_length
        or observation.required_response_headers != source.required_response_headers
    ):
        raise error_type(f'independent re-fetch does not match checkpoint source: {source.source_id}')


def _extract_required_headers(
    normalized_headers: tuple[tuple[str, str], ...],
    required: tuple[SnapshotResponseHeader, ...],
) -> tuple[SnapshotResponseHeader, ...]:
    values_by_name: dict[str, list[str]] = {}
    for name, value in normalized_headers:
        values_by_name.setdefault(name, []).append(value)
    observed: list[SnapshotResponseHeader] = []
    for expected in required:
        values = values_by_name.get(expected.name, [])
        if len(values) != 1:
            raise SnapshotWitnessFetchError(f'required response header must appear exactly once: {expected.name}')
        observed.append(SnapshotResponseHeader(name=expected.name, value=values[0]))
    return tuple(observed)


def _normalize_response_headers(headers: Sequence[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    normalized: list[tuple[str, str]] = []
    for name, value in headers:
        if any(ord(character) < 32 or ord(character) == 127 for character in name + value):
            raise SnapshotWitnessFetchError('HTTPS response contains a control character in a header')
        lower_name = name.strip().lower()
        canonical_value = ' '.join(value.strip().split())
        if (
            not lower_name
            or not lower_name[0].isalnum()
            or any(not (character.isalnum() or character == '-') for character in lower_name)
        ):
            raise SnapshotWitnessFetchError('HTTPS response contains an invalid header')
        normalized.append((lower_name, canonical_value))
    return tuple(sorted(normalized))


def _reject_oversized_content_length(headers: tuple[tuple[str, str], ...], maximum_source_bytes: int) -> None:
    lengths = [value for name, value in headers if name == 'content-length']
    if not lengths:
        return
    if len(set(lengths)) != 1:
        raise SnapshotWitnessFetchError('HTTPS response contains conflicting Content-Length headers')
    try:
        value = int(lengths[0])
    except ValueError as error:
        raise SnapshotWitnessFetchError('HTTPS response contains an invalid Content-Length') from error
    if value < 0 or value > maximum_source_bytes:
        raise SnapshotWitnessFetchError('HTTPS response Content-Length exceeds the witness byte limit')


def _validate_fetch_url(url: str) -> None:
    if any(ord(character) <= 32 or ord(character) == 127 for character in url):
        raise SnapshotWitnessFetchError('witness fetch URLs cannot contain whitespace or control characters')
    parsed = urlsplit(url)
    if (
        parsed.scheme != 'https'
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or parsed.port not in {None, 443}
    ):
        raise SnapshotWitnessFetchError('witness fetch URLs must be credential-free HTTPS URLs on port 443')
    try:
        url.encode('ascii')
        parsed.hostname.encode('ascii')
    except UnicodeEncodeError as error:
        raise SnapshotWitnessFetchError('witness fetch URLs must be ASCII') from error
    try:
        ipaddress.ip_address(parsed.hostname)
    except ValueError:
        pass
    else:
        raise SnapshotWitnessFetchError('IP-literal witness destinations are forbidden')


def _url_hostname(url: str) -> str:
    _validate_fetch_url(url)
    hostname = urlsplit(url).hostname
    assert hostname is not None
    return _validate_allowed_hostname(hostname)


def _validate_allowed_hostname(hostname: str) -> str:
    canonical = hostname.rstrip('.').lower()
    if hostname != canonical or not canonical or canonical in {'localhost', 'localhost.localdomain'}:
        raise SnapshotWitnessFetchError('witness host allowlist entries must be canonical public hostnames')
    try:
        canonical.encode('ascii')
    except UnicodeEncodeError as error:
        raise SnapshotWitnessFetchError('witness host allowlist entries must be ASCII') from error
    try:
        ipaddress.ip_address(canonical)
    except ValueError:
        return canonical
    raise SnapshotWitnessFetchError('IP-literal witness host allowlist entries are forbidden')


def _resolve_global_ips(hostname: str) -> tuple[str, ...]:
    try:
        answers = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        raise SnapshotWitnessFetchError(f'cannot resolve witness source hostname: {hostname}') from error
    addresses = tuple(sorted({str(answer[4][0]) for answer in answers}))
    if not addresses:
        raise SnapshotWitnessFetchError(f'witness source hostname has no addresses: {hostname}')
    for address in addresses:
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError as error:
            raise SnapshotWitnessFetchError('DNS returned an invalid IP address') from error
        if not parsed.is_global:
            raise SnapshotWitnessFetchError(f'witness source hostname resolved to a non-global address: {hostname}')
    return addresses


def _run_openssl(
    executable: Path,
    arguments: Sequence[str],
    *,
    operation: str,
) -> subprocess.CompletedProcess[bytes]:
    try:
        result = subprocess.run(
            [str(executable), *arguments],
            check=False,
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise SnapshotWitnessCryptoError(f'OpenSSL could not {operation}') from error
    if result.returncode != 0:
        raise SnapshotWitnessCryptoError(f'OpenSSL could not {operation}')
    return result


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)
