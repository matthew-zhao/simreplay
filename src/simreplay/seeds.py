"""Call-order-independent private seed derivation."""

from __future__ import annotations

import hashlib
import hmac
import unicodedata
from collections.abc import Sequence


class SeedDeriver:
    """Derive independent deterministic seeds from a private cohort root."""

    _DOMAIN = b'simreplay.seed-derivation.v1\0'
    _COMMITMENT_DOMAIN = b'simreplay.seed-root-commitment.v1\0'

    def __init__(self, root: bytes):
        if len(root) < 32:
            raise ValueError('seed root must contain at least 32 bytes')
        self._root = bytes(root)

    @property
    def root_commitment(self) -> str:
        return hashlib.sha256(self._COMMITMENT_DOMAIN + self._root).hexdigest()

    def derive(self, scope: Sequence[str]) -> int:
        """Return the full 256-bit HMAC output as an integer.

        Engine-specific adapters may map this into a smaller RNG state, but that
        mapping must not silently weaken the generic semantic stream identity.
        """

        if not scope:
            raise ValueError('seed scope cannot be empty')
        components = []
        for component in scope:
            normalized = unicodedata.normalize('NFC', component)
            if not normalized or '\x00' in normalized:
                raise ValueError('seed scope components must be non-empty and cannot contain NUL')
            components.append(normalized.encode('utf-8'))
        message = self._DOMAIN + b'\x00'.join(components)
        digest = hmac.new(self._root, message, hashlib.sha256).digest()
        return int.from_bytes(digest, 'big')
