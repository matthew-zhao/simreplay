from pathlib import Path

import pytest

from simreplay.canonical import canonical_json_bytes, sha256_bytes, sha256_file, sha256_json


def test_canonical_json_sorts_keys_and_rejects_nan() -> None:
    assert canonical_json_bytes({'b': 2, 'a': 1}) == b'{"a":1,"b":2}'
    with pytest.raises(ValueError):
        canonical_json_bytes({'value': float('nan')})


def test_hash_helpers_agree(tmp_path: Path) -> None:
    payload = b'payload'
    path = tmp_path / 'payload.bin'
    path.write_bytes(payload)
    assert sha256_file(path) == sha256_bytes(payload)
    assert sha256_json({'value': 1}) == sha256_bytes(b'{"value":1}')
