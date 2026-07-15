"""Append-only local storage for ModelBench evaluation records."""

from __future__ import annotations

import fcntl
import os
import stat
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from simreplay.canonical import canonical_json_bytes, sha256_json
from simreplay.modelbench_schema import (
    ModelBenchEvaluationRecord,
    ModelBenchRunStatus,
    ModelBenchSuiteManifest,
    ModelBenchSystemSpec,
    ModelBenchTier,
)
from simreplay.modelbench_scoring import ModelBenchSuiteScore, aggregate_modelbench_suite
from simreplay.schema import SHA256_PATTERN, StrictModel

MODELBENCH_RESULT_STORE_VERSION = 'simreplay.modelbench-result-store.v0.1'
_SUITE_FILENAME = 'suite-manifest.json'
_SYSTEM_FILENAME = 'system-spec.json'
_RECORDS_DIRECTORY = 'records'
_ROOT_ENTRIES = frozenset({_SUITE_FILENAME, _SYSTEM_FILENAME, _RECORDS_DIRECTORY})
_MAX_RECORD_BYTES = 16 * 1024 * 1024


class ModelBenchResultStoreSummary(StrictModel):
    """Strict resume summary derived from validated typed records."""

    schema_version: Literal['simreplay.modelbench-result-store.v0.1'] = MODELBENCH_RESULT_STORE_VERSION
    suite_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_count: int = Field(gt=0)
    record_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    missing_episode_ids: tuple[str, ...]
    status_counts: dict[ModelBenchRunStatus, int]
    complete: bool
    official_score_eligible: Literal[False] = False


@dataclass(frozen=True)
class ModelBenchResultStore:
    """A suite/system-bound local result store.

    The two frozen specifications and every record are re-read through no-follow
    directory descriptors on each operation. Records are created once and are
    never updated in place.
    """

    root: Path
    suite: ModelBenchSuiteManifest
    system: ModelBenchSystemSpec

    def append(self, record: ModelBenchEvaluationRecord) -> None:
        """Append exactly one typed record without trusting its receipt reward."""

        if not isinstance(record, ModelBenchEvaluationRecord):
            raise TypeError('ModelBench result stores accept only typed evaluation records')
        record.validate_against(self.suite, self.system)
        with self._open(exclusive=True) as (_, records_fd):
            records = _load_records(records_fd, self.suite, self.system)
            if any(existing.receipt.episode_id == record.receipt.episode_id for existing in records):
                raise ValueError(f'duplicate ModelBench evaluation for episode: {record.receipt.episode_id}')
            if any(existing.receipt.run_id == record.receipt.run_id for existing in records):
                raise ValueError(f'duplicate ModelBench run ID: {record.receipt.run_id}')

            filename = _record_filename(record.receipt.episode_id)
            payload = canonical_json_bytes(record) + b'\n'
            file_flags = (
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
            )
            file_fd: int | None = None
            try:
                file_fd = os.open(filename, file_flags, 0o600, dir_fd=records_fd)
                _write_all(file_fd, payload)
                os.fsync(file_fd)
                os.fchmod(file_fd, 0o400)
                os.close(file_fd)
                file_fd = None
                os.fsync(records_fd)
            except Exception:
                if file_fd is not None:
                    os.close(file_fd)
                try:
                    os.unlink(filename, dir_fd=records_fd)
                except FileNotFoundError:
                    pass
                raise

    def load_records(self, *, require_complete: bool = False) -> tuple[ModelBenchEvaluationRecord, ...]:
        """Load records deterministically in frozen suite-manifest order."""

        with self._open(exclusive=False) as (_, records_fd):
            records = _load_records(records_fd, self.suite, self.system)
        if require_complete and len(records) != self.suite.episode_count:
            missing = ', '.join(self.missing_episode_ids())
            raise ValueError(f'ModelBench result store is incomplete; missing episodes: {missing}')
        return records

    def missing_episode_ids(self) -> tuple[str, ...]:
        """Return suite-ordered episode IDs that remain to be scheduled."""

        received = {record.receipt.episode_id for record in self.load_records()}
        return tuple(entry.episode_id for entry in self.suite.episodes if entry.episode_id not in received)

    def summary(self) -> ModelBenchResultStoreSummary:
        records = self.load_records()
        missing = tuple(
            entry.episode_id
            for entry in self.suite.episodes
            if entry.episode_id not in {record.receipt.episode_id for record in records}
        )
        counts = Counter(record.receipt.status for record in records)
        return ModelBenchResultStoreSummary(
            suite_id=self.suite.suite_id,
            suite_manifest_sha256=sha256_json(self.suite),
            system_id=self.system.system_id,
            system_spec_sha256=sha256_json(self.system),
            episode_count=self.suite.episode_count,
            record_count=len(records),
            missing_count=len(missing),
            missing_episode_ids=missing,
            status_counts={status: counts[status] for status in ModelBenchRunStatus},
            complete=not missing,
        )

    def aggregate(self, *, require_complete: bool = False) -> ModelBenchSuiteScore:
        """Aggregate validated typed score payloads under the frozen contract."""

        records = self.load_records(require_complete=require_complete)
        return aggregate_modelbench_suite(self.suite, self.system, records)

    @contextmanager
    def _open(self, *, exclusive: bool) -> Iterator[tuple[int, int]]:
        root_fd = _open_directory(self.root)
        records_fd: int | None = None
        try:
            fcntl.flock(root_fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
            _validate_directory(root_fd, label='result root')
            if frozenset(os.listdir(root_fd)) != _ROOT_ENTRIES:
                raise ValueError('ModelBench result root has a non-canonical entry set')
            disk_suite = _read_model(root_fd, _SUITE_FILENAME, ModelBenchSuiteManifest)
            disk_system = _read_model(root_fd, _SYSTEM_FILENAME, ModelBenchSystemSpec)
            _validate_local_suite(disk_suite)
            if sha256_json(disk_suite) != sha256_json(self.suite):
                raise ValueError('ModelBench result root suite manifest was substituted')
            if sha256_json(disk_system) != sha256_json(self.system):
                raise ValueError('ModelBench result root system spec was substituted')
            records_fd = os.open(
                _RECORDS_DIRECTORY,
                os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0),
                dir_fd=root_fd,
            )
            _validate_directory(records_fd, label='records directory')
            yield root_fd, records_fd
        finally:
            if records_fd is not None:
                os.close(records_fd)
            fcntl.flock(root_fd, fcntl.LOCK_UN)
            os.close(root_fd)


def initialize_modelbench_result_store(
    root: Path,
    suite: ModelBenchSuiteManifest,
    system: ModelBenchSystemSpec,
) -> ModelBenchResultStore:
    """Initialize an empty owner-controlled local result root."""

    _validate_local_suite(suite)
    root = _absolute_path(root)
    if root.is_symlink():
        raise ValueError('ModelBench result root cannot be a symlink')
    created_root = False
    if not root.exists():
        try:
            root.mkdir(mode=0o700)
        except FileExistsError as error:
            raise ValueError('ModelBench result root changed during creation') from error
        created_root = True

    root_fd = _open_directory(root)
    created_entries: list[str] = []
    try:
        fcntl.flock(root_fd, fcntl.LOCK_EX)
        _validate_directory(root_fd, label='result root')
        if os.listdir(root_fd):
            raise ValueError('ModelBench result root must be empty')
        os.mkdir(_RECORDS_DIRECTORY, mode=0o700, dir_fd=root_fd)
        created_entries.append(_RECORDS_DIRECTORY)
        for filename, model in ((_SUITE_FILENAME, suite), (_SYSTEM_FILENAME, system)):
            _write_exclusive(root_fd, filename, canonical_json_bytes(model) + b'\n', mode=0o400)
            created_entries.append(filename)
        os.fsync(root_fd)
    except Exception:
        for name in reversed(created_entries):
            try:
                if name == _RECORDS_DIRECTORY:
                    os.rmdir(name, dir_fd=root_fd)
                else:
                    os.unlink(name, dir_fd=root_fd)
            except FileNotFoundError:
                pass
        raise
    finally:
        fcntl.flock(root_fd, fcntl.LOCK_UN)
        os.close(root_fd)
    if created_root and not root.exists():  # pragma: no cover - defensive race check
        raise ValueError('ModelBench result root disappeared during initialization')
    return ModelBenchResultStore(root=root, suite=suite, system=system)


def open_modelbench_result_store(
    root: Path,
    *,
    expected_suite: ModelBenchSuiteManifest | None = None,
    expected_system: ModelBenchSystemSpec | None = None,
) -> ModelBenchResultStore:
    """Open and fully validate an initialized result root."""

    root = _absolute_path(root)
    root_fd = _open_directory(root)
    try:
        fcntl.flock(root_fd, fcntl.LOCK_SH)
        _validate_directory(root_fd, label='result root')
        if frozenset(os.listdir(root_fd)) != _ROOT_ENTRIES:
            raise ValueError('ModelBench result root has a non-canonical entry set')
        suite = _read_model(root_fd, _SUITE_FILENAME, ModelBenchSuiteManifest)
        system = _read_model(root_fd, _SYSTEM_FILENAME, ModelBenchSystemSpec)
        _validate_local_suite(suite)
        if expected_suite is not None and sha256_json(suite) != sha256_json(expected_suite):
            raise ValueError('ModelBench result root does not contain the expected suite manifest')
        if expected_system is not None and sha256_json(system) != sha256_json(expected_system):
            raise ValueError('ModelBench result root does not contain the expected system spec')
    finally:
        fcntl.flock(root_fd, fcntl.LOCK_UN)
        os.close(root_fd)
    store = ModelBenchResultStore(root=root, suite=suite, system=system)
    store.load_records()
    return store


def _validate_local_suite(suite: ModelBenchSuiteManifest) -> None:
    if suite.tier not in {ModelBenchTier.CONFORMANCE, ModelBenchTier.DEVELOPMENT}:
        raise ValueError('ModelBench local result stores cannot contain sealed suites')
    if suite.official_score_eligible or suite.release_commitment is not None:
        raise ValueError('ModelBench local result stores cannot claim official eligibility')


def _absolute_path(path: Path) -> Path:
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('ModelBench result root must be absolute')
    return path


def _open_directory(path: Path) -> int:
    try:
        return os.open(path, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0))
    except OSError as error:
        raise ValueError('ModelBench result root must be a real directory') from error


def _validate_directory(directory_fd: int, *, label: str) -> None:
    metadata = os.fstat(directory_fd)
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError(f'ModelBench {label} must be a directory')
    if hasattr(os, 'getuid') and metadata.st_uid != os.getuid():
        raise ValueError(f'ModelBench {label} must be owned by the current user')
    if metadata.st_mode & 0o022:
        raise ValueError(f'ModelBench {label} cannot be group/world-writable')


def _read_model[T: BaseModel](directory_fd: int, filename: str, model_type: type[T]) -> T:
    payload = _read_regular_file(directory_fd, filename)
    try:
        model = model_type.model_validate_json(payload)
    except Exception as error:
        raise ValueError(f'ModelBench result metadata is invalid: {filename}') from error
    if payload != canonical_json_bytes(model) + b'\n':
        raise ValueError(f'ModelBench result metadata is not canonical: {filename}')
    return model


def _load_records(
    records_fd: int,
    suite: ModelBenchSuiteManifest,
    system: ModelBenchSystemSpec,
) -> tuple[ModelBenchEvaluationRecord, ...]:
    expected_names = {_record_filename(entry.episode_id): entry.episode_id for entry in suite.episodes}
    actual_names = set(os.listdir(records_fd))
    unexpected = actual_names.difference(expected_names)
    if unexpected:
        raise ValueError(f'ModelBench records directory has unexpected entries: {sorted(unexpected)!r}')
    records: list[ModelBenchEvaluationRecord] = []
    run_ids: set[str] = set()
    for entry in suite.episodes:
        filename = _record_filename(entry.episode_id)
        if filename not in actual_names:
            continue
        payload = _read_regular_file(records_fd, filename, maximum_bytes=_MAX_RECORD_BYTES)
        try:
            record = ModelBenchEvaluationRecord.model_validate_json(payload)
        except Exception as error:
            raise ValueError(f'invalid ModelBench evaluation record: {entry.episode_id}') from error
        if payload != canonical_json_bytes(record) + b'\n':
            raise ValueError(f'non-canonical ModelBench evaluation record: {entry.episode_id}')
        record.validate_against(suite, system)
        if record.receipt.episode_id != entry.episode_id:
            raise ValueError('ModelBench record filename does not match its episode ID')
        if record.receipt.run_id in run_ids:
            raise ValueError(f'duplicate ModelBench run ID: {record.receipt.run_id}')
        run_ids.add(record.receipt.run_id)
        records.append(record)
    return tuple(records)


def _record_filename(episode_id: str) -> str:
    if '/' in episode_id or episode_id in {'.', '..'}:
        raise ValueError('unsafe ModelBench episode ID')
    return f'{episode_id}.json'


def _read_regular_file(directory_fd: int, filename: str, *, maximum_bytes: int = _MAX_RECORD_BYTES) -> bytes:
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    try:
        file_fd = os.open(filename, flags, dir_fd=directory_fd)
    except OSError as error:
        raise ValueError(f'ModelBench result file must be a real file: {filename}') from error
    try:
        metadata = os.fstat(file_fd)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f'ModelBench result file must be regular: {filename}')
        if hasattr(os, 'getuid') and metadata.st_uid != os.getuid():
            raise ValueError(f'ModelBench result file must be owned by the current user: {filename}')
        if metadata.st_mode & 0o222:
            raise ValueError(f'ModelBench result file must be read-only: {filename}')
        if metadata.st_size > maximum_bytes:
            raise ValueError(f'ModelBench result file is too large: {filename}')
        chunks: list[bytes] = []
        remaining = maximum_bytes + 1
        while remaining > 0:
            chunk = os.read(file_fd, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b''.join(chunks)
        if len(payload) > maximum_bytes:
            raise ValueError(f'ModelBench result file is too large: {filename}')
        return payload
    finally:
        os.close(file_fd)


def _write_exclusive(directory_fd: int, filename: str, payload: bytes, *, mode: int) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    file_fd = os.open(filename, flags, 0o600, dir_fd=directory_fd)
    try:
        _write_all(file_fd, payload)
        os.fsync(file_fd)
        os.fchmod(file_fd, mode)
    finally:
        os.close(file_fd)


def _write_all(file_fd: int, payload: bytes) -> None:
    offset = 0
    while offset < len(payload):
        written = os.write(file_fd, payload[offset:])
        if written <= 0:  # pragma: no cover - defensive OS contract check
            raise OSError('short write while persisting ModelBench result')
        offset += written
