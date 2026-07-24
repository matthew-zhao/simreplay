"""Verified loader for ModelBench V1 retrospective ClinicalTrials.gov anchors."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal, Self, cast
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator

from simreplay.canonical import sha256_bytes
from simreplay.schema import SHA256_PATTERN, StrictModel

REGISTRY_SCALE_ANCHOR_COUNT = 42
REGISTRY_ANCHOR_BANK_SCHEMA_VERSION = 'simreplay.modelbench-registry-anchor-bank.v1.0'
_DATA_ROOT = ('data', 'modelbench_v1_registry')


def parse_registry_partial_date(value: str) -> date:
    """Map CT.gov YYYY, YYYY-MM, or YYYY-MM-DD dates to a conservative first day."""

    parts = value.split('-')
    if len(parts) == 1:
        normalized = f'{value}-01-01'
    elif len(parts) == 2:
        normalized = f'{value}-01'
    elif len(parts) == 3:
        normalized = value
    else:
        raise ValueError(f'invalid ClinicalTrials.gov partial date: {value}')
    try:
        return date.fromisoformat(normalized)
    except ValueError as error:
        raise ValueError(f'invalid ClinicalTrials.gov partial date: {value}') from error


class RegistryScaleAnchorEntry(StrictModel):
    """One normalized registry record plus a commitment to a non-distributed source snapshot."""

    anchor_id: str = Field(pattern=r'^[a-z0-9][a-z0-9-]+$')
    registry_id: str = Field(pattern=r'^NCT[0-9]{8}$')
    pathogen_or_condition: str = Field(min_length=1)
    vaccine_platform: str = Field(min_length=1)
    title: str = Field(min_length=1)
    source_url: str = Field(min_length=1)
    artifact_relative_path: str = Field(pattern=r'^ctgov/NCT[0-9]{8}\.json$')
    artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    byte_count: int = Field(ge=2, le=5_000_000)
    retrieved_at: datetime
    record_last_update_post_date: str = Field(pattern=r'^[0-9]{4}(?:-[0-9]{2})?(?:-[0-9]{2})?$')
    overall_status: Literal['ACTIVE_NOT_RECRUITING', 'COMPLETED']
    study_start_date: str = Field(pattern=r'^[0-9]{4}(?:-[0-9]{2})?(?:-[0-9]{2})?$')
    primary_completion_date: str = Field(pattern=r'^[0-9]{4}(?:-[0-9]{2})?(?:-[0-9]{2})?$')
    enrollment_count: int = Field(ge=500, le=100_000)
    clinical_endpoint_locator: str = Field(
        pattern=r'^protocolSection\.outcomesModule\.primaryOutcomes\[[0-9]+\]\.measure$'
    )
    clinical_endpoint_measure: str = Field(min_length=1)
    curation_status: Literal['provisional_transparent_development']
    prospective_source_witnessed: Literal[False]

    @field_validator('retrieved_at')
    @classmethod
    def require_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('registry retrieval timestamp must include a UTC offset')
        if value.utcoffset() != timedelta(0):
            raise ValueError('registry retrieval timestamp must be UTC')
        return value

    @model_validator(mode='after')
    def validate_dates_and_url(self) -> Self:
        start = parse_registry_partial_date(self.study_start_date)
        completion = parse_registry_partial_date(self.primary_completion_date)
        update = parse_registry_partial_date(self.record_last_update_post_date)
        if completion < start:
            raise ValueError('primary completion cannot predate study start')
        if completion > self.retrieved_at.date():
            raise ValueError('registry-scale anchor primary completion cannot postdate snapshot retrieval')
        if update > self.retrieved_at.date():
            raise ValueError('registry update cannot postdate its snapshot retrieval')
        parsed = urlsplit(self.source_url)
        if (
            parsed.scheme != 'https'
            or parsed.hostname != 'clinicaltrials.gov'
            or parsed.port is not None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or parsed.path != f'/api/v2/studies/{self.registry_id}'
            or parsed.query != 'format=json'
        ):
            raise ValueError('registry anchor source URL must be its exact CT.gov API-v2 JSON endpoint')
        if self.artifact_relative_path != f'ctgov/{self.registry_id}.json':
            raise ValueError('registry artifact path must be derived from its NCT ID')
        return self


class RegistryScaleAnchorBank(StrictModel):
    schema_version: Literal['simreplay.modelbench-registry-anchor-bank.v1.0']
    retrieved_at: datetime
    source_authority: Literal['ClinicalTrials.gov API v2']
    selection_policy: str = Field(min_length=1)
    prospective_tier_a_anchor_count: Literal[0]
    entries: tuple[RegistryScaleAnchorEntry, ...] = Field(min_length=REGISTRY_SCALE_ANCHOR_COUNT)

    @field_validator('retrieved_at')
    @classmethod
    def require_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('registry bank retrieval timestamp must include a UTC offset')
        if value.utcoffset() != timedelta(0):
            raise ValueError('registry bank retrieval timestamp must be UTC')
        return value

    @model_validator(mode='after')
    def validate_bank(self) -> Self:
        if len(self.entries) != REGISTRY_SCALE_ANCHOR_COUNT:
            raise ValueError(f'registry anchor bank must contain exactly {REGISTRY_SCALE_ANCHOR_COUNT} entries')
        anchors = tuple(entry.anchor_id for entry in self.entries)
        registries = tuple(entry.registry_id for entry in self.entries)
        artifacts = tuple(entry.artifact_sha256 for entry in self.entries)
        if anchors != tuple(sorted(set(anchors))):
            raise ValueError('registry anchor IDs must be unique and sorted')
        if len(set(registries)) != len(registries):
            raise ValueError('registry anchor bank cannot reuse an NCT record')
        if len(set(artifacts)) != len(artifacts):
            raise ValueError('registry anchor bank cannot reuse source bytes')
        if any(entry.retrieved_at != self.retrieved_at for entry in self.entries):
            raise ValueError('registry entries must share the bank retrieval timestamp')
        return self


def _mapping(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f'frozen registry source is missing {label}')
    return cast(dict[str, Any], value)


def _list(value: object, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f'frozen registry source is missing {label}')
    return value


def _verify_frozen_source(entry: RegistryScaleAnchorEntry, payload: bytes) -> None:
    if len(payload) != entry.byte_count:
        raise ValueError(f'{entry.registry_id}: frozen registry byte count changed')
    if sha256_bytes(payload) != entry.artifact_sha256:
        raise ValueError(f'{entry.registry_id}: frozen registry SHA-256 changed')
    try:
        raw = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f'{entry.registry_id}: frozen registry source is not JSON') from error
    protocol = _mapping(_mapping(raw, 'study object').get('protocolSection'), 'protocolSection')
    identification = _mapping(protocol.get('identificationModule'), 'identificationModule')
    design = _mapping(protocol.get('designModule'), 'designModule')
    design_info = _mapping(design.get('designInfo'), 'designInfo')
    enrollment = _mapping(design.get('enrollmentInfo'), 'enrollmentInfo')
    status = _mapping(protocol.get('statusModule'), 'statusModule')
    arms = _mapping(protocol.get('armsInterventionsModule'), 'armsInterventionsModule')
    outcomes = _mapping(protocol.get('outcomesModule'), 'outcomesModule')
    expected_facts = {
        'registry ID': (identification.get('nctId'), entry.registry_id),
        'title': (identification.get('briefTitle') or identification.get('officialTitle'), entry.title),
        'study type': (design.get('studyType'), 'INTERVENTIONAL'),
        'allocation': (design_info.get('allocation'), 'RANDOMIZED'),
        'intervention model': (design_info.get('interventionModel'), 'PARALLEL'),
        'primary purpose': (design_info.get('primaryPurpose'), 'PREVENTION'),
        'overall status': (status.get('overallStatus'), entry.overall_status),
        'enrollment': (enrollment.get('count'), entry.enrollment_count),
        'study start': (_mapping(status.get('startDateStruct'), 'startDateStruct').get('date'), entry.study_start_date),
        'primary completion': (
            _mapping(status.get('primaryCompletionDateStruct'), 'primaryCompletionDateStruct').get('date'),
            entry.primary_completion_date,
        ),
        'last update': (
            _mapping(status.get('lastUpdatePostDateStruct'), 'lastUpdatePostDateStruct').get('date'),
            entry.record_last_update_post_date,
        ),
    }
    mismatched = [label for label, (actual, expected) in expected_facts.items() if actual != expected]
    if mismatched:
        raise ValueError(f'{entry.registry_id}: frozen registry facts changed: {mismatched}')
    arm_groups = _list(arms.get('armGroups'), 'armGroups')
    interventions = _list(arms.get('interventions'), 'interventions')
    if len(arm_groups) < 2 or not any(
        isinstance(intervention, dict) and intervention.get('type') == 'BIOLOGICAL' for intervention in interventions
    ):
        raise ValueError(f'{entry.registry_id}: frozen registry eligibility facts changed')
    primary_outcomes = _list(outcomes.get('primaryOutcomes'), 'primaryOutcomes')
    index = int(entry.clinical_endpoint_locator.split('[')[1].split(']')[0])
    try:
        endpoint = primary_outcomes[index]
    except IndexError as error:
        raise ValueError(f'{entry.registry_id}: curated endpoint locator is out of range') from error
    if not isinstance(endpoint, dict) or endpoint.get('measure') != entry.clinical_endpoint_measure:
        raise ValueError(f'{entry.registry_id}: curated endpoint no longer matches frozen bytes')
    if not isinstance(raw.get('hasResults'), bool):
        raise ValueError(f'{entry.registry_id}: frozen source has no boolean results marker')


@cache
def load_registry_scale_anchor_bank() -> RegistryScaleAnchorBank:
    """Load the contact-free normalized catalog without contacting CT.gov.

    Raw API responses are deliberately not distributed. Their byte counts and
    hashes remain in the catalog so an operator with a terms-compliant local
    cache can verify the original captures separately.
    """

    root = files('simreplay')
    for part in _DATA_ROOT:
        root = root.joinpath(part)
    catalog_payload = root.joinpath('catalog.json').read_bytes()
    try:
        bank = RegistryScaleAnchorBank.model_validate_json(catalog_payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError('ModelBench registry anchor catalog is not valid JSON') from error
    return bank


def verify_registry_scale_anchor_snapshot_directory(
    snapshot_root: Path,
    *,
    bank: RegistryScaleAnchorBank | None = None,
) -> RegistryScaleAnchorBank:
    """Verify a local raw-response cache without adding it to the package."""

    resolved_root = snapshot_root.expanduser().resolve()
    if not resolved_root.is_dir():
        raise ValueError('registry snapshot root must be an existing directory')
    selected_bank = load_registry_scale_anchor_bank() if bank is None else bank
    for entry in selected_bank.entries:
        path = resolved_root.joinpath(*entry.artifact_relative_path.split('/'))
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'{entry.registry_id}: local registry source is unavailable')
        _verify_frozen_source(entry, path.read_bytes())
    return selected_bank


@cache
def registry_anchor_bank_sha256() -> str:
    root = files('simreplay')
    for part in _DATA_ROOT:
        root = root.joinpath(part)
    return sha256_bytes(root.joinpath('catalog.json').read_bytes())
