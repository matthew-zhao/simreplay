from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast

import pytest

from simreplay.canonical import canonical_json_bytes, sha256_json
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.modelbench_results import (
    initialize_modelbench_result_store,
    open_modelbench_result_store,
)
from simreplay.modelbench_schema import (
    ModelBenchEvaluationRecord,
    ModelBenchHarness,
    ModelBenchRunReceipt,
    ModelBenchRunStatus,
    ModelBenchSystemSpec,
    ModelBenchTier,
)
from simreplay.modelbench_suite import build_modelbench_conformance_suite


def _hash(index: int) -> str:
    return f'{index:064x}'


def _suite():
    descriptor = development_simtrial_design_descriptor('0' * 64)
    return build_modelbench_conformance_suite(engine_descriptor=descriptor).manifest


def _system(*, system_id: str = 'codex-gpt-test') -> ModelBenchSystemSpec:
    return ModelBenchSystemSpec(
        system_id=system_id,
        harness=ModelBenchHarness.CODEX,
        harness_version='1.0.0',
        adapter_version='0.1.0',
        executable='codex',
        requested_model='gpt-test',
        maximum_turns=20,
        wall_timeout_seconds=1_800,
        tool_policy_sha256=_hash(1),
        harness_configuration_sha256=_hash(2),
        model_configuration_sha256=_hash(3),
        invocation_contract_sha256=_hash(4),
    )


def _failed_record(suite, system, episode_index: int, *, run_id: str | None = None):
    entry = suite.episodes[episode_index]
    started = datetime(2026, 7, 14, 12, tzinfo=timezone.utc)
    receipt = ModelBenchRunReceipt(
        run_id=run_id or f'run-{episode_index:03d}',
        suite_id=suite.suite_id,
        suite_tier=suite.tier,
        suite_manifest_sha256=sha256_json(suite),
        episode_id=entry.episode_id,
        episode_manifest_sha256=entry.clinical_manifest_sha256,
        public_package_sha256=entry.public_package_sha256,
        system_id=system.system_id,
        system_spec_sha256=sha256_json(system),
        requested_model=system.requested_model,
        status=ModelBenchRunStatus.HARNESS_FAILED,
        started_at=started,
        finished_at=started + timedelta(seconds=1),
        duration_seconds=1.0,
        exit_code=2,
        trace_sha256=_hash(100 + episode_index * 3),
        stdout_sha256=_hash(101 + episode_index * 3),
        stderr_sha256=_hash(102 + episode_index * 3),
        applied_reward=0.0,
        failure_reason='harness exited before producing a submission',
    )
    return ModelBenchEvaluationRecord(receipt=receipt)


def test_store_initializes_canonical_snapshots_and_supports_resume_and_aggregation(tmp_path: Path) -> None:
    suite = _suite()
    system = _system()
    root = tmp_path / 'results'
    store = initialize_modelbench_result_store(root.resolve(), suite, system)

    assert (root / 'suite-manifest.json').read_bytes() == canonical_json_bytes(suite) + b'\n'
    assert (root / 'system-spec.json').read_bytes() == canonical_json_bytes(system) + b'\n'
    assert os.stat(root / 'suite-manifest.json').st_mode & 0o777 == 0o400
    assert set(root.iterdir()) == {root / 'suite-manifest.json', root / 'system-spec.json', root / 'records'}

    store.append(_failed_record(suite, system, 2))
    assert [record.receipt.episode_id for record in store.load_records()] == [suite.episodes[2].episode_id]
    assert store.missing_episode_ids() == tuple(
        entry.episode_id for index, entry in enumerate(suite.episodes) if index != 2
    )
    summary = store.summary()
    assert summary.record_count == 1
    assert summary.missing_count == 4
    assert summary.status_counts[ModelBenchRunStatus.HARNESS_FAILED] == 1
    assert summary.official_score_eligible is False

    # Aggregation ignores the receipt's zero scalar and applies the frozen failed-run penalty.
    score = store.aggregate()
    assert score.score == -1.0
    assert score.received_count == 1
    assert score.missing_count == 4

    reopened = open_modelbench_result_store(
        root.resolve(),
        expected_suite=suite,
        expected_system=system,
    )
    assert reopened.summary() == summary


def test_append_rejects_duplicate_episode_run_id_and_bare_reward(tmp_path: Path) -> None:
    suite = _suite()
    system = _system()
    store = initialize_modelbench_result_store((tmp_path / 'results').resolve(), suite, system)
    first = _failed_record(suite, system, 0, run_id='shared-run')
    store.append(first)

    with pytest.raises(ValueError, match='duplicate.*episode'):
        store.append(first)
    with pytest.raises(ValueError, match='duplicate ModelBench run ID'):
        store.append(_failed_record(suite, system, 1, run_id='shared-run'))
    with pytest.raises(TypeError, match='typed evaluation records'):
        store.append(cast(ModelBenchEvaluationRecord, {'reward': 1.0}))

    assert len(tuple((tmp_path / 'results' / 'records').iterdir())) == 1


def test_complete_load_is_manifest_ordered_even_when_appended_in_reverse(tmp_path: Path) -> None:
    suite = _suite()
    system = _system()
    store = initialize_modelbench_result_store((tmp_path / 'results').resolve(), suite, system)
    for episode_index in reversed(range(suite.episode_count)):
        store.append(_failed_record(suite, system, episode_index))

    records = store.load_records(require_complete=True)
    assert tuple(record.receipt.episode_id for record in records) == tuple(entry.episode_id for entry in suite.episodes)
    assert store.missing_episode_ids() == ()
    assert store.summary().complete is True


def test_store_rejects_substitution_unexpected_files_and_symlinks(tmp_path: Path) -> None:
    suite = _suite()
    system = _system()
    root = (tmp_path / 'results').resolve()
    store = initialize_modelbench_result_store(root, suite, system)

    with pytest.raises(ValueError, match='expected system spec'):
        open_modelbench_result_store(root, expected_system=_system(system_id='different-system'))

    (root / 'bare-reward.json').write_text('{"reward":1}', encoding='utf-8')
    with pytest.raises(ValueError, match='non-canonical entry set'):
        store.load_records()
    (root / 'bare-reward.json').unlink()

    target = tmp_path / 'outside.json'
    target.write_text('{}', encoding='utf-8')
    expected_record = root / 'records' / f'{suite.episodes[0].episode_id}.json'
    expected_record.symlink_to(target)
    with pytest.raises(ValueError, match='real file'):
        store.load_records()


def test_initialization_requires_absolute_empty_real_local_root(tmp_path: Path) -> None:
    suite = _suite()
    system = _system()
    with pytest.raises(ValueError, match='must be absolute'):
        initialize_modelbench_result_store(Path('relative-results'), suite, system)

    target = tmp_path / 'target'
    target.mkdir()
    link = tmp_path / 'link'
    link.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match='cannot be a symlink'):
        initialize_modelbench_result_store(link, suite, system)

    nonempty = tmp_path / 'nonempty'
    nonempty.mkdir()
    (nonempty / 'existing').touch()
    with pytest.raises(ValueError, match='must be empty'):
        initialize_modelbench_result_store(nonempty.resolve(), suite, system)

    sealed_copy = suite.model_copy(update={'tier': ModelBenchTier.SEALED_LEADERBOARD})
    with pytest.raises(ValueError, match='cannot contain sealed'):
        initialize_modelbench_result_store((tmp_path / 'sealed').resolve(), sealed_copy, system)
