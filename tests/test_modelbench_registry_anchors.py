from __future__ import annotations

import json
from collections import Counter
from importlib.resources import files

import pytest

from simreplay.canonical import sha256_bytes
from simreplay.modelbench_clinical import historical_anchor_catalog
from simreplay.modelbench_registry_anchors import (
    REGISTRY_SCALE_ANCHOR_COUNT,
    RegistryScaleAnchorBank,
    RegistryScaleAnchorEntry,
    _verify_frozen_source,
    load_registry_scale_anchor_bank,
    parse_registry_partial_date,
    registry_anchor_bank_sha256,
)


def test_registry_bank_has_42_unique_normalized_development_sources() -> None:
    bank = load_registry_scale_anchor_bank()

    assert len(bank.entries) == REGISTRY_SCALE_ANCHOR_COUNT == 42
    assert bank.prospective_tier_a_anchor_count == 0
    assert len({entry.registry_id for entry in bank.entries}) == 42
    assert len({entry.artifact_sha256 for entry in bank.entries}) == 42
    assert len({entry.pathogen_or_condition for entry in bank.entries}) >= 25
    assert len({entry.vaccine_platform for entry in bank.entries}) >= 20
    assert Counter(entry.overall_status for entry in bank.entries) == {
        'COMPLETED': 40,
        'ACTIVE_NOT_RECRUITING': 2,
    }
    assert {entry.curation_status for entry in bank.entries} == {'provisional_transparent_development'}
    assert {entry.prospective_source_witnessed for entry in bank.entries} == {False}
    assert len(registry_anchor_bank_sha256()) == 64


def test_registry_scale_anchors_remain_distinct_from_eight_manual_normalizations() -> None:
    anchors = historical_anchor_catalog()

    assert Counter(anchor.normalization_level for anchor in anchors.values()) == {
        'manually_normalized': 8,
        'registry_scale_surrogate': 42,
    }
    for anchor in anchors.values():
        assert anchor.source.role == 'retrospective_validation'
        assert anchor.source.known_by_planning_cutoff is False
        if anchor.normalization_level == 'registry_scale_surrogate':
            assert anchor.registry_anchor_bank_sha256 == registry_anchor_bank_sha256()
            assert anchor.clinical_endpoint_description
            assert set(anchor.parameter_provenance.values()) <= {
                'direct_anchor',
                'retrospective_moment_match',
                'simulator_surrogate',
            }


def test_registry_entry_rejects_non_utc_retrieval_timestamp() -> None:
    entry = load_registry_scale_anchor_bank().entries[0]
    payload = entry.model_dump(mode='json')
    payload['retrieved_at'] = '2026-07-15T06:54:26+01:00'

    with pytest.raises(ValueError, match='registry retrieval timestamp must be UTC'):
        RegistryScaleAnchorEntry.model_validate_json(json.dumps(payload))


def test_registry_bank_rejects_non_utc_retrieval_timestamp() -> None:
    bank = load_registry_scale_anchor_bank()
    payload = bank.model_dump(mode='json')
    payload['retrieved_at'] = '2026-07-14T22:54:26-07:00'

    with pytest.raises(ValueError, match='registry bank retrieval timestamp must be UTC'):
        RegistryScaleAnchorBank.model_validate_json(json.dumps(payload))


@pytest.mark.parametrize(
    'query',
    (
        'format=json&ignored=',
        'ignored=&format=json',
        'format=json&',
        'format=json&format=',
    ),
)
def test_registry_entry_rejects_noncanonical_source_query(query: str) -> None:
    entry = load_registry_scale_anchor_bank().entries[0]
    payload = entry.model_dump(mode='json')
    payload['source_url'] = f'https://clinicaltrials.gov/api/v2/studies/{entry.registry_id}?{query}'

    with pytest.raises(ValueError, match='exact CT.gov API-v2 JSON endpoint'):
        RegistryScaleAnchorEntry.model_validate_json(json.dumps(payload))


def test_registry_loader_rejects_even_one_changed_source_byte() -> None:
    entry = load_registry_scale_anchor_bank().entries[0]
    endpoint_index = int(entry.clinical_endpoint_locator.split('[')[1].split(']')[0])
    primary_outcomes = [{'measure': f'non-selected outcome {index}'} for index in range(endpoint_index)]
    primary_outcomes.append({'measure': entry.clinical_endpoint_measure})
    payload = json.dumps(
        {
            'protocolSection': {
                'identificationModule': {'nctId': entry.registry_id, 'briefTitle': entry.title},
                'designModule': {
                    'studyType': 'INTERVENTIONAL',
                    'designInfo': {
                        'allocation': 'RANDOMIZED',
                        'interventionModel': 'PARALLEL',
                        'primaryPurpose': 'PREVENTION',
                    },
                    'enrollmentInfo': {'count': entry.enrollment_count},
                },
                'statusModule': {
                    'overallStatus': entry.overall_status,
                    'startDateStruct': {'date': entry.study_start_date},
                    'primaryCompletionDateStruct': {'date': entry.primary_completion_date},
                    'lastUpdatePostDateStruct': {'date': entry.record_last_update_post_date},
                },
                'armsInterventionsModule': {
                    'armGroups': [{}, {}],
                    'interventions': [{'type': 'BIOLOGICAL'}],
                },
                'outcomesModule': {'primaryOutcomes': primary_outcomes},
            },
            'hasResults': False,
        },
        sort_keys=True,
    ).encode()
    synthetic_entry = entry.model_copy(
        update={
            'artifact_sha256': sha256_bytes(payload),
            'byte_count': len(payload),
        }
    )

    _verify_frozen_source(synthetic_entry, payload)

    with pytest.raises(ValueError, match='byte count changed'):
        _verify_frozen_source(synthetic_entry, payload + b' ')
    changed = bytes([payload[0] ^ 1]) + payload[1:]
    with pytest.raises(ValueError, match='SHA-256 changed'):
        _verify_frozen_source(synthetic_entry, changed)


def test_distributed_registry_catalog_excludes_raw_records_and_contact_fields() -> None:
    root = files('simreplay').joinpath('data', 'modelbench_v1_registry')
    catalog_payload = root.joinpath('catalog.json').read_text(encoding='utf-8')

    assert not root.joinpath('ctgov').is_dir()
    assert '@' not in catalog_payload
    lowered = catalog_payload.lower()
    assert '"email"' not in lowered
    assert '"phone"' not in lowered
    assert '"contact"' not in lowered
    assert '"geopoint"' not in lowered


def test_registry_partial_dates_use_first_day_without_inventing_precision() -> None:
    assert parse_registry_partial_date('2001').isoformat() == '2001-01-01'
    assert parse_registry_partial_date('2001-12').isoformat() == '2001-12-01'
    assert parse_registry_partial_date('2001-12-31').isoformat() == '2001-12-31'
    with pytest.raises(ValueError, match='invalid ClinicalTrials.gov partial date'):
        parse_registry_partial_date('2001-99')
