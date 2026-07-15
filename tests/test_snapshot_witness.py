from __future__ import annotations

import inspect
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

import simreplay.snapshot_witness as witness_module
from simreplay.canonical import sha256_bytes, sha256_json
from simreplay.modelbench_anchor_intake import (
    AnchorDiscoveryCandidate,
    verify_and_build_source_witness_binding,
)
from simreplay.snapshot_witness import (
    SnapshotWitnessFetchError,
    SnapshotWitnessQuorumError,
    build_snapshot_checkpoint,
    build_snapshot_witness_request,
    ed25519_public_key_sha256,
    resolve_openssl_executable,
    verify_snapshot_witness_quorum,
    witness_snapshot_request,
)
from simreplay.snapshot_witness_schema import (
    SnapshotResponseHeader,
    SnapshotSourceCommitment,
    SnapshotWitnessObservation,
    SnapshotWitnessQuorumPolicy,
    SnapshotWitnessReceipt,
    SnapshotWitnessRequest,
    TrustedSnapshotWitness,
)

NOW = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
BODY = b'{"study":"NCT00000000","status":"frozen"}\n'
CAPTURE_HEADERS_SHA256 = sha256_json((('content-type', 'application/json'), ('date', 'old-date')))
FETCH_HEADERS_SHA256 = sha256_json((('content-type', 'application/json'), ('date', 'new-date')))
FETCHER_A = sha256_bytes(b'witness-fetcher-a')
FETCHER_B = sha256_bytes(b'witness-fetcher-b')


def _source() -> SnapshotSourceCommitment:
    return SnapshotSourceCommitment(
        source_id='ctgov-nct00000000',
        requested_url='https://clinicaltrials.gov/api/v2/studies/NCT00000000',
        final_url='https://clinicaltrials.gov/api/v2/studies/NCT00000000',
        redirect_chain=('https://clinicaltrials.gov/api/v2/studies/NCT00000000',),
        content_sha256=sha256_bytes(BODY),
        byte_length=len(BODY),
        captured_at=NOW + timedelta(seconds=1),
        response_headers_sha256=CAPTURE_HEADERS_SHA256,
        required_response_headers=(SnapshotResponseHeader(name='content-type', value='application/json'),),
    )


def _request(*, nonce: str = '11' * 32) -> SnapshotWitnessRequest:
    checkpoint = build_snapshot_checkpoint(
        checkpoint_id='checkpoint-001',
        capture_started_at=NOW,
        capture_finished_at=NOW + timedelta(seconds=2),
        created_at=NOW + timedelta(seconds=3),
        planning_cutoff_at=NOW + timedelta(minutes=30),
        sources=(_source(),),
    )
    return build_snapshot_witness_request(
        request_id='witness-request-001',
        checkpoint=checkpoint,
        issued_at=NOW + timedelta(seconds=4),
        expires_at=NOW + timedelta(minutes=20),
        nonce=nonce,
    )


def _observation() -> SnapshotWitnessObservation:
    source = _source()
    return SnapshotWitnessObservation(
        source_id=source.source_id,
        requested_url=source.requested_url,
        final_url=source.final_url,
        redirect_chain=source.redirect_chain,
        http_status=200,
        content_sha256=source.content_sha256,
        byte_length=source.byte_length,
        fetched_at=NOW + timedelta(seconds=5),
        # Full headers are signed for audit but may vary (for example Date/Age).
        response_headers_sha256=FETCH_HEADERS_SHA256,
        required_response_headers=source.required_response_headers,
    )


def _generate_keypair(root: Path, name: str) -> tuple[Path, Path, Path]:
    openssl = resolve_openssl_executable()
    private_key = root / f'{name}-private.pem'
    public_key = root / f'{name}-public.pem'
    subprocess.run(
        [str(openssl), 'genpkey', '-algorithm', 'ED25519', '-out', str(private_key)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [str(openssl), 'pkey', '-in', str(private_key), '-pubout', '-out', str(public_key)],
        check=True,
        capture_output=True,
    )
    return private_key, public_key, openssl


def _issue_receipts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[SnapshotWitnessRequest, SnapshotWitnessReceipt, SnapshotWitnessReceipt, Path, Path, Path]:
    request = _request()
    monkeypatch.setattr(
        witness_module,
        '_refetch_snapshot_sources',
        lambda *_args, **_kwargs: (_observation(),),
    )
    monkeypatch.setattr(witness_module, '_utc_now', lambda: NOW + timedelta(seconds=6))
    private_a, public_a, openssl = _generate_keypair(tmp_path, 'a')
    private_b, public_b, _ = _generate_keypair(tmp_path, 'b')
    receipt_a = witness_snapshot_request(
        request,
        witness_id='witness-a',
        operator_id='operator-a',
        private_key_path=private_a,
        public_key_path=public_a,
        fetcher_artifact_sha256=FETCHER_A,
        allowed_https_hosts=('clinicaltrials.gov',),
        openssl_executable=openssl,
    )
    receipt_b = witness_snapshot_request(
        request,
        witness_id='witness-b',
        operator_id='operator-b',
        private_key_path=private_b,
        public_key_path=public_b,
        fetcher_artifact_sha256=FETCHER_B,
        allowed_https_hosts=('clinicaltrials.gov',),
        openssl_executable=openssl,
    )
    return request, receipt_a, receipt_b, public_a, public_b, openssl


def test_signed_independent_refetch_receipts_verify_as_two_operator_quorum(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request, receipt_a, receipt_b, public_a, public_b, openssl = _issue_receipts(tmp_path, monkeypatch)
    policy = SnapshotWitnessQuorumPolicy(
        policy_id='release-witness-policy-001',
        trusted_witnesses=(
            TrustedSnapshotWitness(
                witness_id='witness-a',
                operator_id='operator-a',
                public_key_sha256=ed25519_public_key_sha256(public_a, openssl_executable=openssl),
                accepted_fetcher_artifact_sha256s=(FETCHER_A,),
            ),
            TrustedSnapshotWitness(
                witness_id='witness-b',
                operator_id='operator-b',
                public_key_sha256=ed25519_public_key_sha256(public_b, openssl_executable=openssl),
                accepted_fetcher_artifact_sha256s=(FETCHER_B,),
            ),
        ),
    )
    verification = verify_snapshot_witness_quorum(
        request,
        (receipt_b, receipt_a),
        policy,
        public_key_paths={'witness-a': public_a, 'witness-b': public_b},
        verified_at=NOW + timedelta(seconds=7),
        openssl_executable=openssl,
    )

    assert verification.verified is True
    assert verification.valid_witness_ids == ('witness-a', 'witness-b')
    assert verification.distinct_operator_ids == ('operator-a', 'operator-b')
    assert verification.checkpoint_sha256 == request.checkpoint_sha256
    assert receipt_a.statement.observations[0].response_headers_sha256 != (
        request.checkpoint.sources[0].response_headers_sha256
    )


def test_verified_quorum_bridges_to_exact_anchor_source_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request, receipt_a, receipt_b, public_a, public_b, openssl = _issue_receipts(tmp_path, monkeypatch)
    policy = SnapshotWitnessQuorumPolicy(
        policy_id='release-witness-policy-001',
        trusted_witnesses=(
            TrustedSnapshotWitness(
                witness_id='witness-a',
                operator_id='operator-a',
                public_key_sha256=ed25519_public_key_sha256(public_a, openssl_executable=openssl),
                accepted_fetcher_artifact_sha256s=(FETCHER_A,),
            ),
            TrustedSnapshotWitness(
                witness_id='witness-b',
                operator_id='operator-b',
                public_key_sha256=ed25519_public_key_sha256(public_b, openssl_executable=openssl),
                accepted_fetcher_artifact_sha256s=(FETCHER_B,),
            ),
        ),
    )
    source = request.checkpoint.sources[0]
    candidate = AnchorDiscoveryCandidate(
        registry_id='NCT00000000',
        title='Frozen witnessed vaccine trial',
        source_url=source.requested_url,
        snapshot_id='checkpoint-001',
        snapshot_retrieved_at=source.captured_at,
        source_artifact_sha256=source.content_sha256,
        arm_count=2,
        biological_intervention_count=1,
        has_results=False,
    )

    binding = verify_and_build_source_witness_binding(
        candidate=candidate,
        request=request,
        receipts=(receipt_b, receipt_a),
        policy=policy,
        public_key_paths={'witness-a': public_a, 'witness-b': public_b},
        verifier_id='release-controller-001',
        verified_at=NOW + timedelta(seconds=7),
        openssl_executable=openssl,
    )

    assert binding.witnessed_source_artifact_sha256s == (source.content_sha256,)
    assert binding.source_checkpoint_sha256 == request.checkpoint_sha256
    assert binding.verified_witness_count == 2
    assert binding.planning_cutoff == request.checkpoint.planning_cutoff_at


def test_receipts_cannot_be_replayed_or_duplicated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request, receipt_a, receipt_b, public_a, public_b, openssl = _issue_receipts(tmp_path, monkeypatch)
    policy = SnapshotWitnessQuorumPolicy(
        policy_id='release-witness-policy-001',
        trusted_witnesses=(
            TrustedSnapshotWitness(
                witness_id='witness-a',
                operator_id='operator-a',
                public_key_sha256=ed25519_public_key_sha256(public_a, openssl_executable=openssl),
                accepted_fetcher_artifact_sha256s=(FETCHER_A,),
            ),
            TrustedSnapshotWitness(
                witness_id='witness-b',
                operator_id='operator-b',
                public_key_sha256=ed25519_public_key_sha256(public_b, openssl_executable=openssl),
                accepted_fetcher_artifact_sha256s=(FETCHER_B,),
            ),
        ),
    )
    with pytest.raises(SnapshotWitnessQuorumError, match='duplicate witness IDs'):
        verify_snapshot_witness_quorum(
            request,
            (receipt_a, receipt_a),
            policy,
            public_key_paths={'witness-a': public_a},
            verified_at=NOW + timedelta(seconds=7),
            openssl_executable=openssl,
        )

    replay_request = request.model_copy(update={'nonce': '22' * 32})
    with pytest.raises(SnapshotWitnessQuorumError, match='not bound'):
        verify_snapshot_witness_quorum(
            replay_request,
            (receipt_a, receipt_b),
            policy,
            public_key_paths={'witness-a': public_a, 'witness-b': public_b},
            verified_at=NOW + timedelta(seconds=7),
            openssl_executable=openssl,
        )


def test_witness_issuance_has_no_caller_supplied_observation_parameter() -> None:
    parameters = inspect.signature(witness_snapshot_request).parameters
    assert 'observations' not in parameters
    assert 'content_sha256' not in parameters


def test_refetch_uses_validated_ip_for_socket_and_original_hostname_for_tls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _request()
    connections: list[tuple[str, str]] = []

    class Response:
        status = 200

        def getheaders(self) -> list[tuple[str, str]]:
            return [('Content-Type', 'application/json'), ('Date', 'new-date')]

        def read1(self, _limit: int) -> bytes:
            if getattr(self, '_read', False):
                return b''
            self._read = True
            return BODY

    class Connection:
        def __init__(
            self,
            hostname: str,
            resolved_ip: str,
            **_kwargs: object,
        ) -> None:
            connections.append((hostname, resolved_ip))
            self.sock = None

        def request(self, *_args: object, **_kwargs: object) -> None:
            return None

        def getresponse(self) -> Response:
            return Response()

        def close(self) -> None:
            return None

    monkeypatch.setattr(witness_module, '_resolve_global_ips', lambda _host: ('93.184.216.34',))
    monkeypatch.setattr(witness_module, '_PinnedHTTPSConnection', Connection)
    monkeypatch.setattr(witness_module, '_utc_now', lambda: NOW + timedelta(seconds=5))
    observations = witness_module._refetch_snapshot_sources(
        request,
        allowed_https_hosts=('clinicaltrials.gov',),
        maximum_source_bytes=1024,
        timeout_seconds=1,
    )

    assert connections == [('clinicaltrials.gov', '93.184.216.34')]
    assert observations[0].content_sha256 == sha256_bytes(BODY)


def test_dns_private_destination_and_unsafe_header_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        witness_module.socket,
        'getaddrinfo',
        lambda *_args, **_kwargs: [(2, 1, 6, '', ('127.0.0.1', 443))],
    )
    with pytest.raises(SnapshotWitnessFetchError, match='non-global'):
        witness_module._resolve_global_ips('clinicaltrials.gov')

    with pytest.raises(ValidationError, match='control characters'):
        SnapshotResponseHeader(name='etag', value='safe\r\nInjected: yes')


def test_policy_rejects_same_operator_or_key_as_independent_quorum() -> None:
    with pytest.raises(ValidationError, match='operator quorum exceeds'):
        SnapshotWitnessQuorumPolicy(
            policy_id='bad-policy',
            trusted_witnesses=(
                TrustedSnapshotWitness(
                    witness_id='witness-a',
                    operator_id='same-operator',
                    public_key_sha256='11' * 32,
                    accepted_fetcher_artifact_sha256s=(FETCHER_A,),
                ),
                TrustedSnapshotWitness(
                    witness_id='witness-b',
                    operator_id='same-operator',
                    public_key_sha256='22' * 32,
                    accepted_fetcher_artifact_sha256s=(FETCHER_B,),
                ),
            ),
        )

    with pytest.raises(ValidationError, match='distinct public keys'):
        SnapshotWitnessQuorumPolicy(
            policy_id='bad-policy',
            trusted_witnesses=(
                TrustedSnapshotWitness(
                    witness_id='witness-a',
                    operator_id='operator-a',
                    public_key_sha256='11' * 32,
                    accepted_fetcher_artifact_sha256s=(FETCHER_A,),
                ),
                TrustedSnapshotWitness(
                    witness_id='witness-b',
                    operator_id='operator-b',
                    public_key_sha256='11' * 32,
                    accepted_fetcher_artifact_sha256s=(FETCHER_B,),
                ),
            ),
        )
