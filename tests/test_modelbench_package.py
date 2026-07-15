from __future__ import annotations

import json
import stat
from dataclasses import replace
from pathlib import Path

import pytest

from simreplay.canonical import canonical_json_bytes, sha256_bytes, sha256_json
from simreplay.clinical_cohort import (
    build_cove_development_cohort,
    development_simtrial_design_descriptor,
)
from simreplay.clinical_design_schema import ClinicalDesignAction
from simreplay.modelbench_package import (
    MODELBENCH_HARNESS_PROMPT,
    MODELBENCH_PUBLIC_FILENAMES,
    ModelBenchPublicFileDigest,
    build_modelbench_public_package,
    write_modelbench_public_package,
)


def _cohort():
    return build_cove_development_cohort(
        engine_descriptor=development_simtrial_design_descriptor('0' * 64),
        replications_per_scenario=1,
    )


def test_public_package_is_deterministic_and_hash_bound() -> None:
    first = build_modelbench_public_package(_cohort())
    second = build_modelbench_public_package(_cohort())

    assert first.package_sha256 == second.package_sha256
    assert first.manifest == second.manifest
    assert tuple(first.files) == MODELBENCH_PUBLIC_FILENAMES
    assert first.files['TASK.md'].decode() == MODELBENCH_HARNESS_PROMPT
    first.validate_integrity()

    cohort = _cohort()
    assert first.manifest.episode_id == cohort.bundle.manifest.episode_id
    assert first.manifest.clinical_manifest_sha256 == cohort.bundle.manifest_sha256
    assert first.manifest.prompt_sha256 == sha256_json(cohort.bundle.prompt)
    assert first.manifest.source_dossier_sha256 == sha256_json(cohort.bundle.source_dossier)
    assert first.manifest.action_contract_sha256 == sha256_json(ClinicalDesignAction.model_json_schema())


def test_public_package_contains_no_private_payload_keys_or_reference_answer() -> None:
    cohort = _cohort()
    package = build_modelbench_public_package(cohort)

    json_files = {name: json.loads(payload) for name, payload in package.files.items() if name.endswith('.json')}
    keys = _recursive_keys(json_files)
    assert keys.isdisjoint(
        {
            'failure_periods',
            'private_bank',
            'private_bank_key',
            'private_seed_root',
            'r_seed',
            'reference_action',
        }
    )
    combined = b'\n'.join(package.files.values())
    assert b'"failure_periods":' not in combined
    assert b'"r_seed":' not in combined
    assert b'"reference_action":' not in combined
    assert cohort.bundle.private_seed_root not in combined
    assert cohort.bundle.private_bank_key not in combined

    # Opaque commitments remain public, but the bank and its seed streams do not.
    clinical_manifest = json_files['clinical-manifest.json']
    assert clinical_manifest['private_bank_commitment_sha256']
    assert clinical_manifest['seed_root_commitment_sha256']


def test_writer_materializes_exact_allowlist_with_restrictive_permissions(tmp_path: Path) -> None:
    package = build_modelbench_public_package(_cohort())
    output = tmp_path / 'public-episode'

    write_modelbench_public_package(package, output)

    assert tuple(sorted(path.name for path in output.iterdir())) == tuple(sorted(MODELBENCH_PUBLIC_FILENAMES))
    for name, expected in package.files.items():
        path = output / name
        assert path.read_bytes() == expected
        assert sha256_bytes(path.read_bytes()) == next(
            item.sha256 for item in package.manifest.files if item.filename == name
        )
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(output.stat().st_mode) == 0o700


def test_writer_accepts_empty_owned_non_writable_directory(tmp_path: Path) -> None:
    package = build_modelbench_public_package(_cohort())
    output = tmp_path / 'existing'
    output.mkdir(mode=0o700)

    write_modelbench_public_package(package, output)

    assert {path.name for path in output.iterdir()} == set(MODELBENCH_PUBLIC_FILENAMES)


def test_writer_rejects_nonempty_or_symlink_directory(tmp_path: Path) -> None:
    package = build_modelbench_public_package(_cohort())
    nonempty = tmp_path / 'nonempty'
    nonempty.mkdir(mode=0o700)
    sentinel = nonempty / 'keep.txt'
    sentinel.write_text('do not replace', encoding='utf-8')

    with pytest.raises(ValueError, match='must be empty'):
        write_modelbench_public_package(package, nonempty)
    assert sentinel.read_text(encoding='utf-8') == 'do not replace'

    real = tmp_path / 'real'
    real.mkdir(mode=0o700)
    symlink = tmp_path / 'linked'
    symlink.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match='cannot be a symlink'):
        write_modelbench_public_package(package, symlink)
    assert not list(real.iterdir())


def test_writer_rejects_relative_or_insecure_directory(tmp_path: Path) -> None:
    package = build_modelbench_public_package(_cohort())
    with pytest.raises(ValueError, match='must be absolute'):
        write_modelbench_public_package(package, Path('relative-public-episode'))

    insecure = tmp_path / 'insecure'
    insecure.mkdir(mode=0o777)
    insecure.chmod(0o777)
    with pytest.raises(ValueError, match='group/world-writable'):
        write_modelbench_public_package(package, insecure)


def test_package_integrity_detects_mutated_public_bytes() -> None:
    package = build_modelbench_public_package(_cohort())
    files = list(package._files)
    files[0] = (files[0][0], files[0][1] + b'changed')
    corrupted = replace(package, _files=tuple(files))

    with pytest.raises(ValueError, match='does not match its commitment'):
        corrupted.validate_integrity()


def test_package_integrity_rejects_hash_consistent_cross_binding_attack() -> None:
    package = build_modelbench_public_package(_cohort())
    files = package.files
    prompt = json.loads(files['prompt.json'])
    prompt['manifest_sha256'] = 'f' * 64
    tampered_prompt = canonical_json_bytes(prompt) + b'\n'
    files['prompt.json'] = tampered_prompt
    digests = tuple(
        ModelBenchPublicFileDigest(
            filename=item.filename,
            sha256=(sha256_bytes(tampered_prompt) if item.filename == 'prompt.json' else item.sha256),
            size_bytes=(len(tampered_prompt) if item.filename == 'prompt.json' else item.size_bytes),
        )
        for item in package.manifest.files
    )
    manifest = package.manifest.model_copy(
        update={
            'prompt_sha256': sha256_json(prompt),
            'files': digests,
        }
    )
    tampered = replace(
        package,
        manifest=manifest,
        _files=tuple((name, files[name]) for name in MODELBENCH_PUBLIC_FILENAMES),
    )

    with pytest.raises(ValueError, match='prompt does not bind the clinical manifest'):
        tampered.validate_integrity()


def _recursive_keys(value: object) -> set[str]:
    if isinstance(value, dict):
        own_keys = {str(key) for key in value}
        return own_keys.union(*(_recursive_keys(item) for item in value.values()), set())
    if isinstance(value, list):
        return set().union(*(_recursive_keys(item) for item in value), set())
    return set()
