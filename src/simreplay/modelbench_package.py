"""Deterministic, secret-free public workspaces for ModelBench episodes."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from simreplay.canonical import canonical_json_bytes, sha256_bytes, sha256_json
from simreplay.clinical_cohort import ClinicalDevelopmentCohort
from simreplay.clinical_design_schema import (
    ClinicalDesignAction,
    ClinicalDesignManifest,
    ClinicalDesignPrompt,
    ClinicalSourceDossier,
)
from simreplay.schema import SHA256_PATTERN, StrictModel

MODELBENCH_PUBLIC_PACKAGE_VERSION = 'simreplay.modelbench-public-package.v0.1'

MODELBENCH_PUBLIC_FILENAMES = (
    'TASK.md',
    'prompt.json',
    'clinical-manifest.json',
    'source-dossier.json',
    'action.schema.json',
)

MODELBENCH_HARNESS_PROMPT = """Use only the public files in this directory.

Read `TASK.md`, `prompt.json`, `clinical-manifest.json`, and `source-dossier.json`.
Design one primary event-driven vaccine efficacy trial under the disclosed assumptions
and uncertainty. Return exactly one JSON object that validates against
`action.schema.json`. Copy the episode, manifest, and observation bindings from
`prompt.json` exactly. Do not wrap the object in Markdown and do not include any
text before or after it.
"""

_FORBIDDEN_PUBLIC_KEYS = frozenset(
    {
        'failure_periods',
        'private_bank',
        'private_bank_key',
        'private_seed_root',
        'r_seed',
        'reference_action',
    }
)


class ModelBenchPublicFileDigest(StrictModel):
    """Exact byte-level commitment to one file in a public model workspace."""

    filename: Literal[
        'TASK.md',
        'prompt.json',
        'clinical-manifest.json',
        'source-dossier.json',
        'action.schema.json',
    ]
    sha256: str = Field(pattern=SHA256_PATTERN)
    size_bytes: int = Field(gt=0)


class ModelBenchPublicPackageManifest(StrictModel):
    """Typed package commitment kept by the runner and suite manifest.

    The package manifest is intentionally not a sixth model-facing file. Its hash
    binds the five allowlisted files by exact bytes without introducing a
    self-referential on-disk manifest.
    """

    schema_version: Literal['simreplay.modelbench-public-package.v0.1'] = MODELBENCH_PUBLIC_PACKAGE_VERSION
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    clinical_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    prompt_sha256: str = Field(pattern=SHA256_PATTERN)
    source_dossier_sha256: str = Field(pattern=SHA256_PATTERN)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    files: tuple[ModelBenchPublicFileDigest, ...] = Field(min_length=5, max_length=5)

    @model_validator(mode='after')
    def validate_file_set(self) -> Self:
        names = tuple(item.filename for item in self.files)
        if names != MODELBENCH_PUBLIC_FILENAMES:
            raise ValueError('ModelBench public files must use the exact canonical order')
        if len({item.sha256 for item in self.files}) != len(self.files):
            raise ValueError('ModelBench public file hashes must be distinct')
        return self

    @property
    def package_sha256(self) -> str:
        """Hash of the typed manifest, which transitively binds every file byte."""

        return sha256_json(self)


@dataclass(frozen=True)
class ModelBenchPublicPackage:
    """An immutable-in-practice collection of the five model-facing file payloads."""

    manifest: ModelBenchPublicPackageManifest
    _files: tuple[tuple[str, bytes], ...]

    @property
    def package_sha256(self) -> str:
        return self.manifest.package_sha256

    @property
    def files(self) -> dict[str, bytes]:
        """Return a defensive copy of the public payload map."""

        return dict(self._files)

    def validate_integrity(self) -> None:
        names = tuple(name for name, _ in self._files)
        if names != MODELBENCH_PUBLIC_FILENAMES:
            raise ValueError('ModelBench public package has a non-canonical file set')
        expected: dict[str, tuple[str, int]] = {
            item.filename: (item.sha256, item.size_bytes) for item in self.manifest.files
        }
        for name, payload in self._files:
            digest, size = expected[name]
            if sha256_bytes(payload) != digest or len(payload) != size:
                raise ValueError(f'ModelBench public file does not match its commitment: {name}')

        files = dict(self._files)
        if files['TASK.md'] != MODELBENCH_HARNESS_PROMPT.encode('utf-8'):
            raise ValueError('ModelBench TASK.md does not match the frozen harness prompt')
        _canonical_public_json(files['prompt.json'], filename='prompt.json')
        _canonical_public_json(files['clinical-manifest.json'], filename='clinical-manifest.json')
        _canonical_public_json(files['source-dossier.json'], filename='source-dossier.json')
        action_schema = _canonical_public_json(files['action.schema.json'], filename='action.schema.json')
        prompt = ClinicalDesignPrompt.model_validate_json(files['prompt.json'])
        clinical_manifest = ClinicalDesignManifest.model_validate_json(files['clinical-manifest.json'])
        source_dossier = ClinicalSourceDossier.model_validate_json(files['source-dossier.json'])

        if clinical_manifest.episode_id != self.manifest.episode_id:
            raise ValueError('public clinical manifest does not bind the package episode')
        if prompt.episode_id != self.manifest.episode_id:
            raise ValueError('public prompt does not bind the package episode')
        if prompt.manifest_sha256 != self.manifest.clinical_manifest_sha256:
            raise ValueError('public prompt does not bind the clinical manifest')
        if sha256_json(clinical_manifest) != self.manifest.clinical_manifest_sha256:
            raise ValueError('public clinical manifest does not match the package commitment')
        if sha256_json(prompt) != self.manifest.prompt_sha256:
            raise ValueError('public prompt does not match the package commitment')
        if sha256_json(source_dossier) != self.manifest.source_dossier_sha256:
            raise ValueError('public source dossier does not match the package commitment')
        if clinical_manifest.source_dossier_sha256 != self.manifest.source_dossier_sha256:
            raise ValueError('public clinical manifest does not bind the source dossier')
        if prompt.observation.source_dossier_sha256 != self.manifest.source_dossier_sha256:
            raise ValueError('public prompt does not bind the source dossier')
        if action_schema != ClinicalDesignAction.model_json_schema():
            raise ValueError('public action schema does not match the frozen action contract')
        if sha256_json(action_schema) != self.manifest.action_contract_sha256:
            raise ValueError('public action schema does not match the package commitment')
        if clinical_manifest.action_contract_sha256 != self.manifest.action_contract_sha256:
            raise ValueError('public clinical manifest does not bind the action contract')


def build_modelbench_public_package(
    cohort: ClinicalDevelopmentCohort,
) -> ModelBenchPublicPackage:
    """Build the canonical secret-free public package for one clinical episode."""

    cohort.validate_integrity()
    bundle = cohort.bundle
    prompt = bundle.prompt
    action_schema = ClinicalDesignAction.model_json_schema()

    if bundle.manifest.action_contract_sha256 != sha256_json(action_schema):
        raise ValueError('clinical manifest does not bind the current action schema')

    public_json = {
        'prompt.json': prompt.model_dump(mode='json'),
        'clinical-manifest.json': bundle.manifest.model_dump(mode='json'),
        'source-dossier.json': bundle.source_dossier.model_dump(mode='json'),
        'action.schema.json': action_schema,
    }
    for filename, value in public_json.items():
        _reject_forbidden_keys(value, location=filename)

    payloads = {
        'TASK.md': MODELBENCH_HARNESS_PROMPT.encode('utf-8'),
        **{filename: canonical_json_bytes(value) + b'\n' for filename, value in public_json.items()},
    }
    ordered_files = tuple((name, payloads[name]) for name in MODELBENCH_PUBLIC_FILENAMES)
    file_digests = tuple(
        ModelBenchPublicFileDigest(
            filename=name,
            sha256=sha256_bytes(payload),
            size_bytes=len(payload),
        )
        for name, payload in ordered_files
    )
    manifest = ModelBenchPublicPackageManifest(
        episode_id=bundle.manifest.episode_id,
        clinical_manifest_sha256=bundle.manifest_sha256,
        prompt_sha256=sha256_json(prompt),
        source_dossier_sha256=sha256_json(bundle.source_dossier),
        action_contract_sha256=sha256_json(action_schema),
        files=file_digests,
    )
    package = ModelBenchPublicPackage(manifest=manifest, _files=ordered_files)
    package.validate_integrity()
    return package


def write_modelbench_public_package(
    package: ModelBenchPublicPackage,
    output_directory: Path,
) -> None:
    """Securely materialize exactly five files in an empty owned directory.

    The target may already exist, but must be an empty directory owned by the
    current user and must not be group/world-writable. A missing final directory
    is created with mode 0700. Files are created relative to a no-follow directory
    descriptor using exclusive creation, preventing replacement through symlinks.
    """

    package.validate_integrity()
    output_directory = Path(output_directory)
    if not output_directory.is_absolute():
        raise ValueError('ModelBench public output directory must be absolute')

    created_directory = False
    if output_directory.is_symlink():
        raise ValueError('ModelBench public output directory cannot be a symlink')
    if not output_directory.exists():
        try:
            output_directory.mkdir(mode=0o700)
        except FileExistsError as error:
            raise ValueError('ModelBench public output path changed during creation') from error
        created_directory = True

    directory_flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    try:
        directory_fd = os.open(output_directory, directory_flags)
    except OSError as error:
        if created_directory:
            output_directory.rmdir()
        raise ValueError('ModelBench public output path must be a real directory') from error

    created_files: list[str] = []
    try:
        directory_stat = os.fstat(directory_fd)
        if not stat.S_ISDIR(directory_stat.st_mode):
            raise ValueError('ModelBench public output path must be a directory')
        if hasattr(os, 'getuid') and directory_stat.st_uid != os.getuid():
            raise ValueError('ModelBench public output directory must be owned by the current user')
        if directory_stat.st_mode & 0o022:
            raise ValueError('ModelBench public output directory cannot be group/world-writable')
        if created_directory:
            os.fchmod(directory_fd, 0o700)
        if os.listdir(directory_fd):
            raise ValueError('ModelBench public output directory must be empty')

        file_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
        for filename, payload in package._files:
            file_fd = os.open(filename, file_flags, 0o600, dir_fd=directory_fd)
            created_files.append(filename)
            with os.fdopen(file_fd, 'wb') as destination:
                destination.write(payload)
                destination.flush()
                os.fsync(destination.fileno())

        if tuple(sorted(os.listdir(directory_fd))) != tuple(sorted(MODELBENCH_PUBLIC_FILENAMES)):
            raise ValueError('ModelBench public output directory changed during materialization')
        os.fsync(directory_fd)
    except Exception:
        for filename in reversed(created_files):
            try:
                os.unlink(filename, dir_fd=directory_fd)
            except FileNotFoundError:
                pass
        raise
    finally:
        os.close(directory_fd)


def _reject_forbidden_keys(value: object, *, location: str) -> None:
    if isinstance(value, dict):
        forbidden = _FORBIDDEN_PUBLIC_KEYS.intersection(value)
        if forbidden:
            names = ', '.join(sorted(forbidden))
            raise ValueError(f'forbidden private key in {location}: {names}')
        for item in value.values():
            _reject_forbidden_keys(item, location=location)
    elif isinstance(value, list):
        for item in value:
            _reject_forbidden_keys(item, location=location)


def _canonical_public_json(payload: bytes, *, filename: str) -> object:
    import json

    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f'ModelBench public file is not valid JSON: {filename}') from error
    try:
        canonical_payload = canonical_json_bytes(value) + b'\n'
    except (TypeError, ValueError) as error:
        raise ValueError(f'ModelBench public file is not canonical JSON: {filename}') from error
    if payload != canonical_payload:
        raise ValueError(f'ModelBench public file is not canonically encoded: {filename}')
    _reject_forbidden_keys(value, location=filename)
    return value
