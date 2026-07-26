from __future__ import annotations

import importlib.util
import json
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

_REPOSITORY_ROOT = Path(__file__).parents[1]


def _script_module() -> ModuleType:
    path = Path(__file__).parents[1] / 'scripts' / 'verify_release_wheel.py'
    spec = importlib.util.spec_from_file_location('verify_release_wheel', path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_test_wheel(
    tmp_path: Path,
    *,
    catalog: dict[str, object] | None = None,
    extra_data: tuple[str, bytes] | None = None,
) -> Path:
    module = _script_module()
    wheel = tmp_path / 'simreplay-0.1.0-py3-none-any.whl'
    packaged_catalog = (
        json.loads((_REPOSITORY_ROOT / 'src/simreplay/data/modelbench_v1_registry/catalog.json').read_text())
        if catalog is None
        else catalog
    )
    metadata = (
        'Metadata-Version: 2.4\n'
        'Name: simreplay\n'
        'Version: 0.1.0\n'
        'License-Expression: Apache-2.0\n'
        'License-File: LICENSE\n'
        'License-File: LICENSING.md\n'
        'License-File: THIRD_PARTY_NOTICES.md\n'
    )
    with zipfile.ZipFile(wheel, mode='w') as archive:
        archive.writestr(module._FASTA_PATH, (_REPOSITORY_ROOT / 'src' / module._FASTA_PATH).read_bytes())
        archive.writestr(
            module._CATALOG_PATH,
            json.dumps(packaged_catalog, indent=2, sort_keys=True, ensure_ascii=False) + '\n',
        )
        archive.writestr('simreplay-0.1.0.dist-info/METADATA', metadata)
        for filename in module._LICENSE_FILENAMES:
            archive.writestr(
                f'simreplay-0.1.0.dist-info/licenses/{filename}',
                (_REPOSITORY_ROOT / filename).read_bytes(),
            )
        if extra_data is not None:
            archive.writestr(*extra_data)
    return wheel


def test_release_wheel_verifier_accepts_minimal_safe_distribution(tmp_path: Path) -> None:
    module = _script_module()
    wheel = _write_test_wheel(tmp_path)

    report = module.verify_release_wheel(wheel)

    assert report['status'] == 'pass'
    assert report['registry_catalog_entries'] == 42
    assert report['raw_clinicaltrials_gov_records_included'] is False


def test_release_wheel_verifier_rejects_catalog_contact_injection(tmp_path: Path) -> None:
    module = _script_module()
    catalog = json.loads((_REPOSITORY_ROOT / 'src/simreplay/data/modelbench_v1_registry/catalog.json').read_text())
    entries = catalog['entries']
    assert isinstance(entries, list) and isinstance(entries[0], dict)
    entries[0]['email'] = 'person@example.org'
    wheel = _write_test_wheel(tmp_path, catalog=catalog)

    with pytest.raises(ValueError, match='registry catalog digest mismatch'):
        module.verify_release_wheel(wheel)


@pytest.mark.parametrize(
    'path',
    [
        'simreplay/data/raw_registry/NCT00000000.json',
        'simreplay/raw_registry/NCT00000000.json',
        'simreplay/sealed/NCT00000000.txt',
        'simreplay/sealed/',
    ],
)
def test_release_wheel_verifier_rejects_data_outside_allowlist(tmp_path: Path, path: str) -> None:
    module = _script_module()
    wheel = _write_test_wheel(
        tmp_path,
        extra_data=(path, b'{"phone":"+1 555 555 5555"}'),
    )

    with pytest.raises(ValueError, match='unexpected package payloads'):
        module.verify_release_wheel(wheel)


def test_release_wheel_verifier_rejects_duplicate_member_names(tmp_path: Path) -> None:
    module = _script_module()
    wheel = _write_test_wheel(tmp_path)
    with pytest.warns(UserWarning, match='Duplicate name'):
        with zipfile.ZipFile(wheel, mode='a') as archive:
            archive.writestr(module._CATALOG_PATH, (_REPOSITORY_ROOT / 'src' / module._CATALOG_PATH).read_bytes())

    with pytest.raises(ValueError, match='duplicate ZIP member names'):
        module.verify_release_wheel(wheel)
