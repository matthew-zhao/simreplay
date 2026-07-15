#!/usr/bin/env python3
"""Exact-host, TLS-SNI-bound CONNECT broker for isolated ModelBench workers.

The broker is intentionally small and supports only ``CONNECT host:443``.  It
checks the CONNECT authority, the TLS ClientHello SNI, and the resolved address.
Plain HTTP, IP literals, wildcard/suffix rules, private destinations, alternate
ports, and CONNECT/SNI mismatches fail closed.
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import select
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_MAX_TLS_BYTES = 128 * 1024
_MAX_TLS_RECORD_BYTES = 18 * 1024
_BUFFER_SIZE = 64 * 1024
_CONNECT_TIMEOUT_SECONDS = 15.0
_IDLE_TIMEOUT_SECONDS = 300.0
_LOG_LOCK = threading.Lock()


def normalize_exact_host(host: str) -> str:
    """Return one canonical allowlist host or raise for broad/ambiguous input."""

    if not host or host != host.strip() or host.endswith('.') or '*' in host:
        raise ValueError('allowlist accepts exact DNS names only')
    try:
        ascii_host = host.encode('ascii').decode('ascii')
    except UnicodeError as error:
        raise ValueError('allowlist hosts must be ASCII') from error
    if ascii_host.lower() != ascii_host:
        raise ValueError('allowlist hosts must be lowercase')
    labels = ascii_host.split('.')
    if len(labels) < 2 or any(
        not label
        or len(label) > 63
        or label.startswith('-')
        or label.endswith('-')
        or any(not (character.isalnum() or character == '-') for character in label)
        for label in labels
    ):
        raise ValueError('allowlist hosts must be canonical DNS names')
    try:
        ipaddress.ip_address(ascii_host)
    except ValueError:
        return ascii_host
    raise ValueError('allowlist cannot contain IP literals')


def parse_connect_authority(authority: str) -> tuple[str, int]:
    """Parse the deliberately narrow ``host:443`` CONNECT authority."""

    if authority.count(':') != 1 or any(character.isspace() for character in authority):
        raise ValueError('CONNECT authority must be one DNS host and port')
    host, raw_port = authority.rsplit(':', 1)
    canonical_host = normalize_exact_host(host)
    if raw_port != '443':
        raise ValueError('CONNECT broker permits port 443 only')
    return canonical_host, 443


def parse_client_hello_sni(client_hello: bytes) -> str:
    """Extract one canonical host_name from a complete TLS ClientHello body."""

    offset = 0
    if len(client_hello) < 35:
        raise ValueError('truncated TLS ClientHello')
    offset += 2 + 32  # legacy version and random
    session_id_length = client_hello[offset]
    offset += 1 + session_id_length
    cipher_length, offset = _read_u16(client_hello, offset)
    offset += cipher_length
    if offset >= len(client_hello):
        raise ValueError('truncated TLS ClientHello compression methods')
    compression_length = client_hello[offset]
    offset += 1 + compression_length
    extensions_length, offset = _read_u16(client_hello, offset)
    extensions_end = offset + extensions_length
    if extensions_end != len(client_hello):
        raise ValueError('invalid TLS ClientHello extension length')

    server_names: list[str] = []
    while offset < extensions_end:
        extension_type, offset = _read_u16(client_hello, offset)
        extension_length, offset = _read_u16(client_hello, offset)
        extension_end = offset + extension_length
        if extension_end > extensions_end:
            raise ValueError('truncated TLS ClientHello extension')
        if extension_type == 0:
            names_length, names_offset = _read_u16(client_hello, offset)
            names_end = names_offset + names_length
            if names_end != extension_end:
                raise ValueError('invalid TLS SNI list length')
            while names_offset < names_end:
                if names_offset >= len(client_hello):
                    raise ValueError('truncated TLS SNI entry')
                name_type = client_hello[names_offset]
                names_offset += 1
                name_length, names_offset = _read_u16(client_hello, names_offset)
                name_end = names_offset + name_length
                if name_end > names_end:
                    raise ValueError('truncated TLS SNI host')
                if name_type == 0:
                    try:
                        server_names.append(client_hello[names_offset:name_end].decode('ascii'))
                    except UnicodeDecodeError as error:
                        raise ValueError('TLS SNI host must be ASCII') from error
                names_offset = name_end
        offset = extension_end
    if len(server_names) != 1:
        raise ValueError('TLS ClientHello must contain exactly one host_name SNI')
    return normalize_exact_host(server_names[0])


def resolve_global_addresses(host: str) -> tuple[tuple[int, int, int, tuple[object, ...]], ...]:
    """Resolve once and reject mixed, local, private, or otherwise special answers."""

    answers: list[tuple[int, int, int, tuple[object, ...]]] = []
    seen: set[tuple[int, str]] = set()
    for family, socktype, protocol, _canonical, sockaddr in socket.getaddrinfo(
        host,
        443,
        type=socket.SOCK_STREAM,
    ):
        address = str(sockaddr[0])
        parsed = ipaddress.ip_address(address)
        if not parsed.is_global:
            raise ValueError('allowlisted host resolved to a non-global address')
        key = (family, address)
        if key not in seen:
            seen.add(key)
            answers.append((family, socktype, protocol, tuple(sockaddr)))
    if not answers:
        raise ValueError('allowlisted host had no global address')
    return tuple(answers)


class ExactConnectBroker(BaseHTTPRequestHandler):
    """HTTP handler whose only successful operation is an exact TLS tunnel."""

    protocol_version = 'HTTP/1.1'
    allowed_hosts: frozenset[str] = frozenset()

    def log_message(self, format: str, *args: object) -> None:
        del format, args

    def do_CONNECT(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler protocol name
        try:
            host, _port = parse_connect_authority(self.path)
        except ValueError as error:
            self._deny_before_tunnel(self.path, str(error))
            return
        if host not in self.allowed_hosts:
            self._deny_before_tunnel(self.path, 'host is not exactly allowlisted')
            return

        self.send_response(200, 'Connection Established')
        self.send_header('Connection', 'close')
        self.end_headers()
        try:
            client_wire, sni = _read_tls_client_hello(self.connection)
            if sni != host:
                raise ValueError('TLS SNI does not match CONNECT host')
            addresses = resolve_global_addresses(host)
            upstream = _connect_resolved(addresses)
            upstream.sendall(client_wire)
        except (OSError, ValueError) as error:
            _decision('DENY', self.path, str(error))
            self.close_connection = True
            return

        _decision('ALLOW', self.path, 'CONNECT host and TLS SNI matched')
        try:
            _splice(self.connection, upstream)
        finally:
            upstream.close()
            self.close_connection = True

    def _deny_before_tunnel(self, target: str, reason: str) -> None:
        _decision('DENY', target, reason)
        body = b'modelbench egress denied\n'
        self.send_response(403)
        self.send_header('Content-Type', 'text/plain')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _deny_plain_http(self) -> None:
        self._deny_before_tunnel(self.path, 'plain HTTP is disabled')

    do_GET = _deny_plain_http
    do_POST = _deny_plain_http
    do_PUT = _deny_plain_http
    do_PATCH = _deny_plain_http
    do_DELETE = _deny_plain_http
    do_HEAD = _deny_plain_http
    do_OPTIONS = _deny_plain_http


def _read_tls_client_hello(connection: socket.socket) -> tuple[bytes, str]:
    wire = bytearray()
    handshake = bytearray()
    connection.settimeout(_CONNECT_TIMEOUT_SECONDS)
    while len(wire) < _MAX_TLS_BYTES:
        header = _recv_exact(connection, 5)
        record_type = header[0]
        record_length = int.from_bytes(header[3:5], 'big')
        if record_type != 22 or not 0 < record_length <= _MAX_TLS_RECORD_BYTES:
            raise ValueError('first tunnel payload must be bounded TLS handshake records')
        body = _recv_exact(connection, record_length)
        wire.extend(header)
        wire.extend(body)
        handshake.extend(body)
        if len(handshake) < 4:
            continue
        if handshake[0] != 1:
            raise ValueError('first TLS handshake message must be ClientHello')
        hello_length = int.from_bytes(handshake[1:4], 'big')
        if hello_length > _MAX_TLS_BYTES:
            raise ValueError('TLS ClientHello exceeded broker limit')
        if len(handshake) >= 4 + hello_length:
            hello = bytes(handshake[4 : 4 + hello_length])
            return bytes(wire), parse_client_hello_sni(hello)
    raise ValueError('TLS ClientHello exceeded broker limit')


def _connect_resolved(
    addresses: tuple[tuple[int, int, int, tuple[object, ...]], ...],
) -> socket.socket:
    last_error: OSError | None = None
    for family, socktype, protocol, sockaddr in addresses:
        candidate = socket.socket(family, socktype, protocol)
        candidate.settimeout(_CONNECT_TIMEOUT_SECONDS)
        try:
            candidate.connect(sockaddr)  # type: ignore[arg-type]
            return candidate
        except OSError as error:
            last_error = error
            candidate.close()
    raise OSError('all resolved upstream addresses failed') from last_error


def _splice(client: socket.socket, upstream: socket.socket) -> None:
    sockets = (client, upstream)
    client.settimeout(None)
    upstream.settimeout(None)
    while True:
        readable, _, exceptional = select.select(sockets, (), sockets, _IDLE_TIMEOUT_SECONDS)
        if exceptional or not readable:
            return
        for source in readable:
            payload = source.recv(_BUFFER_SIZE)
            if not payload:
                return
            destination = upstream if source is client else client
            destination.sendall(payload)


def _recv_exact(connection: socket.socket, length: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < length:
        chunk = connection.recv(length - len(chunks))
        if not chunk:
            raise ValueError('connection closed during TLS ClientHello')
        chunks.extend(chunk)
    return bytes(chunks)


def _read_u16(payload: bytes, offset: int) -> tuple[int, int]:
    end = offset + 2
    if end > len(payload):
        raise ValueError('truncated TLS ClientHello field')
    return int.from_bytes(payload[offset:end], 'big'), end


def _decision(verdict: str, target: str, reason: str) -> None:
    clean_reason = ' '.join(reason.split())[:300]
    with _LOG_LOCK:
        sys.stderr.write(f'{verdict} CONNECT {target} {clean_reason}\n')
        sys.stderr.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='ModelBench exact-host TLS CONNECT broker')
    parser.add_argument('--port', type=int, default=int(os.environ.get('MODELBENCH_PROXY_PORT', '8080')))
    parser.add_argument(
        '--allow',
        default=os.environ.get('MODELBENCH_ALLOWED_CONNECT_HOSTS', ''),
        help='comma-separated exact lowercase DNS names',
    )
    arguments = parser.parse_args(argv)
    if not 1 <= arguments.port <= 65535:
        parser.error('port must be between 1 and 65535')
    try:
        allowed = frozenset(normalize_exact_host(host) for host in arguments.allow.split(',') if host)
    except ValueError as error:
        parser.error(str(error))
    if not allowed:
        parser.error('at least one exact CONNECT host is required')

    handler = type('ConfiguredExactConnectBroker', (ExactConnectBroker,), {'allowed_hosts': allowed})
    server = ThreadingHTTPServer(('0.0.0.0', arguments.port), handler)
    server.daemon_threads = True
    _decision('START', f'0.0.0.0:{arguments.port}', f'exact hosts={",".join(sorted(allowed))}')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
