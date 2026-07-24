from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest


def _script_module() -> ModuleType:
    path = Path(__file__).parents[1] / 'scripts' / 'refresh_modelbench_v1_registry_anchors.py'
    spec = importlib.util.spec_from_file_location('refresh_modelbench_v1_registry_anchors', path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_raw_cache_replacement_requires_owned_narrow_layout(tmp_path: Path) -> None:
    module = _script_module()
    repository = (tmp_path / 'repository').resolve()
    repository.mkdir()
    unrelated = (tmp_path / 'unrelated').resolve()
    unrelated.mkdir()
    (unrelated / 'valuable.txt').write_text('do not delete', encoding='utf-8')

    with pytest.raises(ValueError, match='ownership marker'):
        module._validate_replaceable_raw_cache(unrelated, repository_root=repository)

    owned = (tmp_path / 'owned-cache').resolve()
    (owned / 'ctgov').mkdir(parents=True)
    (owned / module._RAW_CACHE_MARKER_NAME).write_bytes(module._RAW_CACHE_MARKER_PAYLOAD)
    (owned / 'catalog.json').write_text('{}\n', encoding='utf-8')
    (owned / 'ctgov' / 'NCT00000000.json').write_text('{}\n', encoding='utf-8')
    module._validate_replaceable_raw_cache(owned, repository_root=repository)

    (owned / 'unrelated.txt').write_text('do not delete', encoding='utf-8')
    with pytest.raises(ValueError, match='unrelated files'):
        module._validate_replaceable_raw_cache(owned, repository_root=repository)


def test_raw_cache_replacement_rejects_repository_and_ancestors(tmp_path: Path) -> None:
    module = _script_module()
    repository = (tmp_path / 'repository').resolve()
    repository.mkdir()

    with pytest.raises(ValueError, match='repository'):
        module._validate_replaceable_raw_cache(repository, repository_root=repository)
    with pytest.raises(ValueError, match='repository'):
        module._validate_replaceable_raw_cache(tmp_path.resolve(), repository_root=repository)


def test_raw_cache_replacement_rejects_top_level_symlink_without_following_it(tmp_path: Path) -> None:
    module = _script_module()
    repository = (tmp_path / 'repository').resolve()
    repository.mkdir()
    victim = tmp_path / 'victim'
    victim.mkdir()
    valuable = victim / 'valuable.txt'
    valuable.write_text('preserve me', encoding='utf-8')
    raw_cache = tmp_path / 'raw-cache'
    raw_cache.symlink_to(victim, target_is_directory=True)

    with pytest.raises(ValueError, match='symlink'):
        module._validate_replaceable_raw_cache(raw_cache, repository_root=repository)

    assert valuable.read_text(encoding='utf-8') == 'preserve me'


def test_atomic_cache_commit_moves_a_swapped_symlink_without_touching_target(tmp_path: Path) -> None:
    module = _script_module()
    victim = tmp_path / 'victim'
    victim.mkdir()
    valuable = victim / 'valuable.txt'
    valuable.write_text('preserve me', encoding='utf-8')
    destination = tmp_path / 'raw-cache'
    destination.symlink_to(victim, target_is_directory=True)
    staged = tmp_path / '.raw-cache.staging'
    staged.mkdir()
    (staged / module._RAW_CACHE_MARKER_NAME).write_bytes(module._RAW_CACHE_MARKER_PAYLOAD)
    backup = tmp_path / '.raw-cache.replaced'

    replaced = module._commit_staged_raw_cache(staged, destination, backup)

    assert replaced == backup
    assert backup.is_symlink()
    assert destination.is_dir() and not destination.is_symlink()
    assert valuable.read_text(encoding='utf-8') == 'preserve me'


def test_staging_writes_use_stable_descriptors_after_lexical_path_swap(tmp_path: Path) -> None:
    module = _script_module()
    staged = tmp_path / '.raw-cache.staging'
    parent_fd, staging_fd, ctgov_fd = module._open_staging_directories(staged)
    moved = tmp_path / '.raw-cache.moved'
    victim = tmp_path / 'public-repository'
    victim.mkdir()
    try:
        module._atomic_write_at(ctgov_fd, 'NCT00000001.json', b'first')
        staged.rename(moved)
        staged.symlink_to(victim, target_is_directory=True)
        module._atomic_write_at(ctgov_fd, 'NCT00000002.json', b'second')

        assert (moved / 'ctgov' / 'NCT00000002.json').read_bytes() == b'second'
        assert list(victim.iterdir()) == []
        with pytest.raises(ValueError, match='staging path must remain a real directory'):
            module._commit_staged_raw_cache_at(
                parent_fd,
                staged_name=staged.name,
                destination_name='raw-cache',
                backup_name='.raw-cache.replaced',
            )
    finally:
        module.os.close(ctgov_fd)
        module.os.close(staging_fd)
        module.os.close(parent_fd)
