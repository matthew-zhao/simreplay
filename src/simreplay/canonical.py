"""Canonical serialization and content hashing."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel


def canonical_json_bytes(value: BaseModel | Any) -> bytes:
    """Serialize a JSON-compatible value in SimReplay's canonical representation."""

    value = _jsonable(value)
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        separators=(',', ':'),
        sort_keys=True,
    ).encode('utf-8')


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode='json')
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_json(value: BaseModel | Any) -> str:
    return sha256_bytes(canonical_json_bytes(value))


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as source:
        while chunk := source.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def hmac_sha256_json(value: BaseModel | Any, *, key: bytes) -> str:
    if len(key) < 32:
        raise ValueError('HMAC-SHA256 keys must contain at least 32 bytes')
    return hmac.new(key, canonical_json_bytes(value), hashlib.sha256).hexdigest()


def hmac_key_id(key: bytes) -> str:
    if len(key) < 32:
        raise ValueError('HMAC-SHA256 keys must contain at least 32 bytes')
    return hashlib.sha256(b'simreplay.hmac-key-id.v1\0' + key).hexdigest()
