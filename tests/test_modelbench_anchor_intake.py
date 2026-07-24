from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

import pytest
from pydantic import ValidationError

from simreplay import cli
from simreplay.canonical import sha256_bytes, sha256_json
from simreplay.modelbench_anchor_intake import (
    AnchorCurationDecision,
    AnchorDiscoveryCandidate,
    AnchorIntakeError,
    AnchorIntakeInventory,
    AnchorIntakeState,
    AnchorNormalizationDossier,
    AnchorScreenReason,
    AnchorSourceLocator,
    FrozenCtgovSnapshotReceipt,
    VerifiedSourceWitnessBinding,
    build_anchor_intake_catalog,
    build_anchor_intake_catalog_from_inventory,
    load_frozen_ctgov_candidate,
    machine_screen_candidate,
)

UTC = timezone.utc
PARAMETER_PROVENANCE: dict[str, Literal['direct_anchor', 'retrospective_moment_match', 'simulator_surrogate']] = {
    'enrollment': 'direct_anchor',
    'accrual': 'direct_anchor',
    'administrative_duration': 'direct_anchor',
    'maximum_followup': 'direct_anchor',
    'control_hazard': 'retrospective_moment_match',
    'dropout': 'simulator_surrogate',
    'null_effect': 'direct_anchor',
    'target_effect': 'direct_anchor',
    'event_target': 'direct_anchor',
    'target_power': 'direct_anchor',
    'robust_power': 'simulator_surrogate',
}


def _ctgov_payload(registry_id: str = 'NCT99990001') -> bytes:
    record = {
        'hasResults': False,
        'protocolSection': {
            'identificationModule': {
                'nctId': registry_id,
                'briefTitle': f'Frozen vaccine study {registry_id}',
            },
            'statusModule': {'studyFirstPostDateStruct': {'date': '2019-12-01'}},
            'conditionsModule': {'conditions': ['Example infection']},
            'designModule': {
                'studyType': 'INTERVENTIONAL',
                'phases': ['PHASE3'],
                'enrollmentInfo': {'count': 4_000, 'type': 'ACTUAL'},
                'designInfo': {
                    'allocation': 'RANDOMIZED',
                    'interventionModel': 'PARALLEL',
                    'primaryPurpose': 'PREVENTION',
                    'maskingInfo': {'masking': 'QUADRUPLE'},
                },
            },
            'armsInterventionsModule': {
                'armGroups': [{'label': 'Vaccine'}, {'label': 'Control'}],
                'interventions': [
                    {'type': 'BIOLOGICAL', 'name': 'Example vaccine'},
                    {'type': 'OTHER', 'name': 'Saline placebo'},
                ],
            },
            'outcomesModule': {
                'primaryOutcomes': [{'measure': 'Time to first confirmed infection'}],
            },
        },
    }
    return json.dumps(record, separators=(',', ':'), sort_keys=True).encode()


def _receipt(payload: bytes, registry_id: str = 'NCT99990001') -> FrozenCtgovSnapshotReceipt:
    return FrozenCtgovSnapshotReceipt(
        snapshot_id=f'ctgov-{registry_id.lower()}-20191215',
        registry_id=registry_id,
        source_url=f'https://clinicaltrials.gov/api/v2/studies/{registry_id}?format=json',
        retrieved_at=datetime(2019, 12, 15, tzinfo=UTC),
        artifact_relative_path=f'{registry_id}.json',
        artifact_sha256=sha256_bytes(payload),
        byte_count=len(payload),
    )


def _candidate(registry_id: str = 'NCT99990001') -> AnchorDiscoveryCandidate:
    return AnchorDiscoveryCandidate(
        registry_id=registry_id,
        title=f'Candidate {registry_id}',
        source_url=f'https://clinicaltrials.gov/api/v2/studies/{registry_id}?format=json',
        snapshot_id=f'snapshot-{registry_id.lower()}',
        snapshot_retrieved_at=datetime(2019, 12, 15, tzinfo=UTC),
        source_artifact_sha256=sha256_bytes(registry_id.encode()),
        study_type='INTERVENTIONAL',
        phases=('PHASE3',),
        allocation='RANDOMIZED',
        intervention_model='PARALLEL',
        primary_purpose='PREVENTION',
        masking='DOUBLE',
        enrollment_count=4_000,
        arm_count=2,
        biological_intervention_count=1,
        conditions=('Example infection',),
        biological_interventions=('Example vaccine',),
        primary_outcomes=('Time to first confirmed infection',),
        has_results=False,
        study_first_post_date=date(2019, 12, 1),
    )


def _curation(candidate: AnchorDiscoveryCandidate) -> AnchorCurationDecision:
    return AnchorCurationDecision(
        registry_id=candidate.registry_id,
        candidate_sha256=sha256_json(candidate),
        vaccine_prevention_trial=True,
        clinically_relevant_efficacy_endpoint=True,
        time_to_first_event_surrogate_reviewed=True,
        reviewer_id='curator-a',
        reviewed_at=datetime(2026, 7, 14, tzinfo=UTC),
        review_artifact_sha256='1' * 64,
        notes='Vaccine prevention endpoint and V0 transform reviewed.',
    )


def _witness(candidate: AnchorDiscoveryCandidate) -> VerifiedSourceWitnessBinding:
    return VerifiedSourceWitnessBinding(
        registry_id=candidate.registry_id,
        candidate_sha256=sha256_json(candidate),
        witnessed_source_artifact_sha256s=(candidate.source_artifact_sha256,),
        source_checkpoint_sha256='2' * 64,
        witness_set_sha256='3' * 64,
        witness_policy_sha256='4' * 64,
        verifier_receipt_sha256='5' * 64,
        verifier_id='external-witness-verifier-v1',
        verified_at=datetime(2026, 7, 14, tzinfo=UTC),
        checkpoint_created_at=datetime(2019, 12, 16, tzinfo=UTC),
        latest_witnessed_at=datetime(2019, 12, 17, tzinfo=UTC),
        planning_cutoff=datetime(2019, 12, 20, tzinfo=UTC),
        required_witness_count=2,
        verified_witness_count=2,
    )


def _normalization(
    candidate: AnchorDiscoveryCandidate,
    curation: AnchorCurationDecision,
    witness: VerifiedSourceWitnessBinding,
) -> AnchorNormalizationDossier:
    return AnchorNormalizationDossier(
        registry_id=candidate.registry_id,
        candidate_sha256=sha256_json(candidate),
        curation_sha256=sha256_json(curation),
        source_witness_binding_sha256=sha256_json(witness),
        normalized_anchor_sha256='6' * 64,
        planning_cutoff=witness.planning_cutoff.date(),
        parameter_provenance=PARAMETER_PROVENANCE,
        source_locators=(
            AnchorSourceLocator(
                artifact_sha256=candidate.source_artifact_sha256,
                locator='protocolSection.designModule',
            ),
            AnchorSourceLocator(
                artifact_sha256=candidate.source_artifact_sha256,
                locator='protocolSection.outcomesModule',
            ),
        ),
        surrogate_limitations=('V0 uses a balanced Cox time-to-first-event surrogate.',),
        clinical_statistical_reviewer_id='trial-statistician-a',
        clinical_statistical_review_sha256='7' * 64,
        source_provenance_reviewer_id='provenance-reviewer-b',
        source_provenance_review_sha256='8' * 64,
        reviewed_at=datetime(2026, 7, 14, tzinfo=UTC),
    )


def test_loader_verifies_frozen_bytes_and_extracts_ctgov_v2_fields(tmp_path: Path) -> None:
    payload = _ctgov_payload()
    (tmp_path / 'NCT99990001.json').write_bytes(payload)

    candidate = load_frozen_ctgov_candidate(tmp_path, _receipt(payload))

    assert candidate.conditions == ('Example infection',)
    assert candidate.biological_interventions == ('Example vaccine',)
    assert candidate.primary_outcomes == ('Time to first confirmed infection',)
    assert candidate.has_results is False
    assert machine_screen_candidate(candidate) == ()


def test_loader_rejects_changed_bytes_and_non_boolean_results_marker(tmp_path: Path) -> None:
    payload = _ctgov_payload()
    (tmp_path / 'NCT99990001.json').write_bytes(payload + b' ')
    with pytest.raises(AnchorIntakeError, match='byte count'):
        load_frozen_ctgov_candidate(tmp_path, _receipt(payload))

    invalid = json.loads(payload)
    invalid['hasResults'] = 'false'
    changed = json.dumps(invalid).encode()
    (tmp_path / 'NCT99990001.json').write_bytes(changed)
    with pytest.raises(AnchorIntakeError, match='boolean hasResults'):
        load_frozen_ctgov_candidate(tmp_path, _receipt(changed))


def test_machine_screen_reports_all_structural_failures_deterministically() -> None:
    candidate = _candidate().model_copy(
        update={
            'study_type': 'OBSERVATIONAL',
            'allocation': None,
            'intervention_model': 'SINGLE_GROUP',
            'enrollment_count': 100,
            'arm_count': 1,
            'biological_intervention_count': 0,
            'primary_outcomes': (),
        }
    )
    assert machine_screen_candidate(candidate) == tuple(sorted(AnchorScreenReason, key=lambda item: item.value))


def test_catalog_requires_pre_cutoff_source_witness_before_normalization() -> None:
    candidate = _candidate()
    curation = _curation(candidate)
    witness = _witness(candidate)
    normalization = _normalization(candidate, curation, witness)

    assert build_anchor_intake_catalog((candidate,)).entries[0].state == AnchorIntakeState.CURATOR_REVIEW_REQUIRED
    assert (
        build_anchor_intake_catalog((candidate,), curations=(curation,)).entries[0].state
        == AnchorIntakeState.ELIGIBLE_SOURCE_UNWITNESSED
    )
    assert (
        build_anchor_intake_catalog((candidate,), curations=(curation,), source_witness_bindings=(witness,))
        .entries[0]
        .state
        == AnchorIntakeState.WITNESSED_NORMALIZATION_QUEUE
    )
    final = build_anchor_intake_catalog(
        (candidate,),
        curations=(curation,),
        source_witness_bindings=(witness,),
        normalizations=(normalization,),
    )
    assert final.entries[0].state == AnchorIntakeState.NORMALIZED_ADMISSION_CANDIDATE
    assert final.entries[0].eligible_for_release_admission_review is True
    assert final.admitted_release_anchor_count == 0
    assert final.official_minting_enabled is False

    with pytest.raises(AnchorIntakeError, match='pre-cutoff source witness'):
        build_anchor_intake_catalog(
            (candidate,),
            curations=(curation,),
            normalizations=(normalization,),
        )


def test_source_witness_must_reach_two_witness_quorum_before_cutoff() -> None:
    with pytest.raises(ValidationError, match='greater than or equal to 2'):
        VerifiedSourceWitnessBinding.model_validate(
            _witness(_candidate()).model_dump(mode='python') | {'required_witness_count': 1}
        )
    with pytest.raises(ValidationError, match='no later than the planning cutoff'):
        VerifiedSourceWitnessBinding.model_validate(
            _witness(_candidate()).model_dump(mode='python')
            | {'latest_witnessed_at': datetime(2019, 12, 21, tzinfo=UTC)}
        )
    with pytest.raises(ValidationError, match='verification cannot predate'):
        VerifiedSourceWitnessBinding.model_validate(
            _witness(_candidate()).model_dump(mode='python') | {'verified_at': datetime(2019, 12, 16, tzinfo=UTC)}
        )


def test_thirty_unnormalized_candidates_do_not_become_release_anchors() -> None:
    candidates = tuple(_candidate(f'NCT9999{index:04d}') for index in range(30))
    catalog = build_anchor_intake_catalog(candidates)

    assert catalog.candidate_count == 30
    assert catalog.curator_review_required_count == 30
    assert catalog.transparent_development_anchor_count == 50
    assert catalog.transparent_development_shortfall == 0
    assert catalog.normalized_admission_candidate_count == 0
    assert catalog.release_admission_ready_shortfall == 30
    assert catalog.admitted_release_anchor_count == 0


def test_inventory_report_rechecks_every_snapshot(tmp_path: Path) -> None:
    payload = _ctgov_payload()
    (tmp_path / 'NCT99990001.json').write_bytes(payload)
    inventory = AnchorIntakeInventory(
        inventory_id='frozen-ctgov-anchor-intake-test',
        snapshot_receipts=(_receipt(payload),),
    )

    catalog = build_anchor_intake_catalog_from_inventory(tmp_path, inventory)

    assert catalog.candidate_count == 1
    assert catalog.entries[0].state == AnchorIntakeState.CURATOR_REVIEW_REQUIRED


def test_anchor_inventory_cli_reports_counts_without_exposing_entries_by_default(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = _ctgov_payload()
    (tmp_path / 'NCT99990001.json').write_bytes(payload)
    inventory = AnchorIntakeInventory(
        inventory_id='frozen-ctgov-anchor-intake-cli',
        snapshot_receipts=(_receipt(payload),),
    )
    inventory_path = tmp_path / 'inventory.json'
    inventory_path.write_text(inventory.model_dump_json(indent=2), encoding='utf-8')

    assert (
        cli.main(
            [
                'modelbench-anchor-inventory',
                '--inventory',
                str(inventory_path),
                '--snapshot-root',
                str(tmp_path),
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report['status'] == 'inventory_only'
    assert report['catalog']['candidate_count'] == 1
    assert report['catalog']['transparent_development_anchor_count'] == 50
    assert report['catalog']['release_admission_ready_shortfall'] == 30
    assert 'entries' not in report['catalog']
    assert report['catalog']['official_minting_enabled'] is False
