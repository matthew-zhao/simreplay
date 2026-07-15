from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from simreplay.adapters.cimmsim import CImmSimFixtureParser, CImmSimParseError, parse_mhc_peptides
from simreplay.adapters.cimmsim_schema import (
    CImmSimBCellEpitope,
    CImmSimFixtureManifest,
    CImmSimMHCAlleleBlock,
    CImmSimMHCPeptide,
)


def _fixture_root() -> Path:
    return Path(__file__).parent / 'fixtures' / 'cimmsim_synthetic_parser'


def test_synthetic_fixture_is_never_claimed_as_engine_output() -> None:
    parsed = CImmSimFixtureParser().parse_directory(_fixture_root())
    assert parsed.manifest.fixture_origin == 'synthetic_parser_fixture'
    assert not parsed.manifest.engine_output
    assert parsed.manifest.source_run_receipt_sha256 is None
    assert parsed.b_cell_epitopes[0].peptide == 'EFG'


def test_parser_preserves_duplicate_allele_slots_and_exact_decimals() -> None:
    parsed = CImmSimFixtureParser().parse_directory(_fixture_root())
    assert len(parsed.mhci_alleles) == 4
    assert parsed.mhci_alleles[0].allele == parsed.mhci_alleles[1].allele
    assert parsed.mhci_alleles[0].allele_slot_index == 0
    assert parsed.mhci_alleles[1].allele_slot_index == 1
    assert parsed.mhci_alleles[0].peptides[0].score == Decimal('0.250000')
    assert parsed.mhci_alleles[0].peptides[-1].payload == 'non-binding event'


def test_parser_fails_closed_on_missing_allele_slot() -> None:
    text = (_fixture_root() / 'synthetic_MHCII_peps.out').read_text(encoding='ascii')
    truncated = text.split('=========================================================================', maxsplit=2)[0:2]
    with pytest.raises(CImmSimParseError, match='exactly 2 allele slots'):
        parse_mhc_peptides(
            '========================================================================='.join(truncated),
            mhc_class='II',
        )


def test_recorded_remote_capture_claim_is_disabled_until_receipt_verification_exists() -> None:
    with pytest.raises(ValidationError, match='source receipt bundle'):
        CImmSimFixtureManifest(
            fixture_origin='recorded_remote_capture',
            engine_output=True,
            engine_family='c-immsim',
            engine_variant='unknown-hosted-build',
            notice='unverified',
            b_epitopes_sha256='a' * 64,
            mhci_peptides_sha256='b' * 64,
            mhcii_peptides_sha256='c' * 64,
            source_run_receipt_sha256='d' * 64,
            redistribution_authorized=True,
        )


def test_negative_binding_position_other_than_terminal_sentinel_is_rejected() -> None:
    with pytest.raises(ValidationError, match='non-negative position'):
        CImmSimMHCPeptide(
            protein_index=0,
            row_index=0,
            position=-2,
            score=Decimal('0.25'),
            unnormalised_score=Decimal('1.0'),
            payload='PEPTIDE',
            binding_event=True,
        )

    with pytest.raises(ValidationError, match='greater than or equal to 0'):
        CImmSimBCellEpitope(
            protein_index=0,
            row_index=0,
            position=-1,
            length=3,
            peptide='ABC',
        )


def test_mhc_block_rejects_multiple_terminal_sentinels() -> None:
    sentinel = CImmSimMHCPeptide(
        protein_index=0,
        row_index=0,
        position=-1,
        score=Decimal('0.25'),
        unnormalised_score=Decimal('1.0'),
        payload='non-binding event',
        binding_event=False,
    )
    with pytest.raises(ValidationError, match='exactly one terminal'):
        CImmSimMHCAlleleBlock(
            mhc_class='I',
            allele_slot_index=0,
            allele='TEST',
            pseudo_sequence='ABCDE',
            threshold=Decimal('1.0'),
            max_score=Decimal('2.0'),
            peptides=[sentinel, sentinel.model_copy(update={'row_index': 1})],
        )
