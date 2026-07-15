from __future__ import annotations

import json
from functools import cache
from pathlib import Path

import pytest

from simreplay import cli
from simreplay.canonical import sha256_json
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.modelbench_official_schema import ModelBenchOfficialReleaseHistory
from simreplay.modelbench_suite import build_modelbench_development_suite


@cache
def _development_manifest_json() -> str:
    descriptor = development_simtrial_design_descriptor('0' * 64)
    manifest = build_modelbench_development_suite(engine_descriptor=descriptor).manifest
    return manifest.model_dump_json()


def _write_development_manifest(path: Path) -> None:
    path.write_text(_development_manifest_json(), encoding='utf-8')


def test_official_audit_reports_fail_closed_blockers(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    manifest_path = tmp_path / 'development-suite.json'
    _write_development_manifest(manifest_path)

    exit_code = cli.main(
        [
            'modelbench-official-audit',
            '--leaderboard-manifest',
            str(manifest_path),
            '--evaluated-at',
            '2030-01-01T12:00:00Z',
        ]
    )

    payload = json.loads(capsys.readouterr().out)
    assert exit_code == 3
    assert payload['status'] == 'ineligible'
    assert payload['report']['official_score_eligible'] is False
    assert {
        'admitted_anchor_evidence_missing',
        'attestation_missing',
        'leaderboard_not_sealed',
        'prior_release_history_missing',
        'reserve_missing',
    }.issubset(payload['report']['blocker_codes'])
    assert payload['input_commitments']['prior_release_history_sha256'] is None
    assert payload['out_of_band_pins']['expected_prior_release_history_sha256'] is None
    assert payload['out_of_band_pins']['expected_eligibility_policy_sha256'] is None


def test_official_audit_surfaces_genesis_history_and_all_out_of_band_pins(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / 'development-suite.json'
    _write_development_manifest(manifest_path)
    history = ModelBenchOfficialReleaseHistory(
        registry_id='simreplay-official-releases',
        sequence=0,
    )
    history_path = tmp_path / 'genesis-history.json'
    history_path.write_text(history.model_dump_json(), encoding='utf-8')
    history_sha256 = sha256_json(history)
    trust_policy_sha256 = '1' * 64
    openssl_sha256 = '2' * 64
    eligibility_policy_sha256 = '3' * 64

    exit_code = cli.main(
        [
            'modelbench-official-audit',
            '--leaderboard-manifest',
            str(manifest_path),
            '--prior-release-history',
            str(history_path),
            '--expected-prior-release-history-sha256',
            history_sha256,
            '--expected-trust-policy-sha256',
            trust_policy_sha256,
            '--expected-openssl-sha256',
            openssl_sha256,
            '--expected-eligibility-policy-sha256',
            eligibility_policy_sha256,
            '--evaluated-at',
            '2030-01-01T12:00:00+00:00',
        ]
    )

    payload = json.loads(capsys.readouterr().out)
    assert exit_code == 3
    assert payload['input_commitments']['prior_release_history_sha256'] == history_sha256
    assert payload['out_of_band_pins'] == {
        'expected_eligibility_policy_sha256': eligibility_policy_sha256,
        'expected_openssl_sha256': openssl_sha256,
        'expected_prior_release_history_sha256': history_sha256,
        'expected_trust_policy_sha256': trust_policy_sha256,
    }
    assert 'prior_release_history_missing' not in payload['report']['blocker_codes']
    assert 'prior_release_history_root_unpinned' not in payload['report']['blocker_codes']


def test_official_audit_rejects_symlinked_release_input(tmp_path: Path) -> None:
    manifest_path = tmp_path / 'development-suite.json'
    _write_development_manifest(manifest_path)
    symlink_path = tmp_path / 'suite-link.json'
    symlink_path.symlink_to(manifest_path)

    with pytest.raises(ValueError, match='cannot be a symlink'):
        cli.main(
            [
                'modelbench-official-audit',
                '--leaderboard-manifest',
                str(symlink_path),
            ]
        )
