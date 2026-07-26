#!/usr/bin/env python3
"""Verify privacy, licensing, and frozen-data invariants of a SimReplay wheel."""

from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

_FASTA_PATH = 'simreplay/data/cimmsim/P0DTC2.fasta'
_FASTA_SHA256 = '399308ca13674141add24eb388b1b4fc3a84330350075c18be0b4261166f8086'
_CATALOG_PATH = 'simreplay/data/modelbench_v1_registry/catalog.json'
_CATALOG_SHA256 = '5bb162cedda69003f7020fa10cbaf2a9c200c4549ac03efe01cd3250a7533988'
_LICENSE_FILENAMES = ('LICENSE', 'LICENSING.md', 'THIRD_PARTY_NOTICES.md')
_LICENSE_SHA256S = {
    'LICENSE': '6df6809500293992917dc4f2444e2be2cd35dfa7d928800008de56e56f8dd258',
    'LICENSING.md': 'ab39f9c0b17f64b1e5c51bf16b110ed3391f532135c2fb5839f70472174c4c9c',
    'THIRD_PARTY_NOTICES.md': '66222134c4b3c809392b77858d37aea76f86a3e7c33479258fea42b20d66c9aa',
}
_PACKAGED_DATA_ALLOWLIST = frozenset({_FASTA_PATH, _CATALOG_PATH})
_FORBIDDEN_CATALOG_KEYS = frozenset(
    {
        'centralcontact',
        'centralcontacts',
        'city',
        'contact',
        'contactname',
        'contacts',
        'country',
        'email',
        'facilities',
        'facility',
        'firstname',
        'geopoint',
        'lastname',
        'latitude',
        'location',
        'locations',
        'longitude',
        'officials',
        'overallofficials',
        'phone',
        'phoneext',
        'phonenumber',
        'postalcode',
        'state',
        'zip',
    }
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wheel', type=Path)
    return parser.parse_args()


def _metadata_path(names: set[str]) -> str:
    matches = sorted(name for name in names if name.endswith('.dist-info/METADATA'))
    if len(matches) != 1:
        raise ValueError(f'wheel must contain exactly one METADATA file; found {len(matches)}')
    return matches[0]


def _license_paths(names: set[str], metadata_path: str) -> tuple[str, ...]:
    dist_info = PurePosixPath(metadata_path).parent.as_posix()
    return tuple(f'{dist_info}/licenses/{filename}' for filename in _LICENSE_FILENAMES)


def _unexpected_wheel_payloads(names: set[str], metadata_path: str) -> list[str]:
    dist_info = PurePosixPath(metadata_path).parent.as_posix()
    allowed_dist_info_paths = {
        f'{dist_info}/METADATA',
        f'{dist_info}/RECORD',
        f'{dist_info}/WHEEL',
        f'{dist_info}/entry_points.txt',
        f'{dist_info}/top_level.txt',
        *_license_paths(names, metadata_path),
    }
    unexpected: list[str] = []
    for name in names:
        if name in _PACKAGED_DATA_ALLOWLIST or name in allowed_dist_info_paths:
            continue
        path = PurePosixPath(name)
        if len(path.parts) >= 2 and path.parts[0] == 'simreplay' and path.suffix in {'.py', '.R'}:
            continue
        unexpected.append(name)
    return sorted(unexpected)


def _walk_json(value: Any, *, path: str = '$') -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized_key = ''.join(character for character in key.lower() if character.isalnum())
            if normalized_key in _FORBIDDEN_CATALOG_KEYS:
                raise ValueError(f'catalog contains forbidden contact/location field at {path}.{key}')
            _walk_json(child, path=f'{path}.{key}')
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _walk_json(child, path=f'{path}[{index}]')
    elif isinstance(value, str) and '@' in value:
        raise ValueError(f'catalog contains a possible email address at {path}')


def verify_release_wheel(wheel_path: Path) -> dict[str, object]:
    wheel_path = wheel_path.resolve(strict=True)
    if not wheel_path.is_file() or wheel_path.suffix != '.whl':
        raise ValueError(f'not a wheel file: {wheel_path}')

    wheel_bytes = wheel_path.read_bytes()
    with zipfile.ZipFile(wheel_path) as archive:
        member_names = archive.namelist()
        names = set(member_names)
        if len(member_names) != len(names):
            raise ValueError('wheel contains duplicate ZIP member names')
        metadata_path = _metadata_path(names)
        required_paths = {
            _FASTA_PATH,
            _CATALOG_PATH,
            metadata_path,
            *_license_paths(names, metadata_path),
        }
        missing = sorted(required_paths - names)
        if missing:
            raise ValueError(f'wheel is missing required files: {missing}')
        unexpected_payloads = _unexpected_wheel_payloads(names, metadata_path)
        if unexpected_payloads:
            raise ValueError(f'wheel contains unexpected package payloads: {unexpected_payloads}')

        metadata = archive.read(metadata_path).decode('utf-8')
        if 'License-Expression: Apache-2.0\n' not in metadata:
            raise ValueError('wheel METADATA does not declare License-Expression: Apache-2.0')
        dist_info = PurePosixPath(metadata_path).parent.as_posix()
        for filename, expected_sha256 in _LICENSE_SHA256S.items():
            if f'License-File: {filename}\n' not in metadata:
                raise ValueError(f'wheel METADATA does not declare License-File: {filename}')
            actual_sha256 = hashlib.sha256(archive.read(f'{dist_info}/licenses/{filename}')).hexdigest()
            if actual_sha256 != expected_sha256:
                raise ValueError(f'packaged {filename} digest mismatch: {actual_sha256}')

        fasta = archive.read(_FASTA_PATH)
        fasta_sha256 = hashlib.sha256(fasta).hexdigest()
        if fasta_sha256 != _FASTA_SHA256:
            raise ValueError(f'packaged FASTA digest mismatch: {fasta_sha256}')

        catalog_bytes = archive.read(_CATALOG_PATH)
        catalog_sha256 = hashlib.sha256(catalog_bytes).hexdigest()
        if catalog_sha256 != _CATALOG_SHA256:
            raise ValueError(f'packaged registry catalog digest mismatch: {catalog_sha256}')
        catalog = json.loads(catalog_bytes)
        _walk_json(catalog)
        entries = catalog.get('entries') if isinstance(catalog, dict) else None
        if not isinstance(entries, list) or len(entries) != 42:
            raise ValueError('packaged registry catalog must contain exactly 42 normalized entries')

    return {
        'status': 'pass',
        'wheel': str(wheel_path),
        'wheel_sha256': hashlib.sha256(wheel_bytes).hexdigest(),
        'registry_catalog_entries': len(entries),
        'registry_catalog_sha256': catalog_sha256,
        'cimmsim_fasta_sha256': fasta_sha256,
        'raw_clinicaltrials_gov_records_included': False,
        'license_expression': 'Apache-2.0',
    }


def main() -> int:
    print(json.dumps(verify_release_wheel(_arguments().wheel), indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
