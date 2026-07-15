"""Fail-closed parser for C-ImmSim-compatible ASCII epitope artifacts."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from simreplay.adapters.cimmsim_schema import (
    CImmSimBCellEpitope,
    CImmSimFixtureManifest,
    CImmSimMHCAlleleBlock,
    CImmSimMHCPeptide,
    CImmSimParsedArtifacts,
)
from simreplay.canonical import sha256_file

_PROTEIN_HEADER = re.compile(r'^Epitopes of protein\s+(\d+)\s+-+\s*$')
_B_ROW = re.compile(r'^\s*(\d+)\]\s+pos=\s*(-?\d+)\s+len=\s*(\d+)\s+([A-Z]+)\s*$')
_MHC_ROW = re.compile(
    r'^\s*(\d+)\]\s+pos=\s*(-?\d+)\s+score='
    r'([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s+'
    r'\(unnormalised=([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\)\s+(.+?)\s*$'
)
_ALLELE = re.compile(r'^Allele:\s*(\S.*?)\s*$', re.MULTILINE)
_PSEUDO_SEQUENCE = re.compile(r'^Pseudo sequence:\s*([A-Z]+)\s*$', re.MULTILINE)
_THRESHOLD = re.compile(r'^Threshold:\s*(\S+)\s*$', re.MULTILINE)
_MAX_SCORE = re.compile(r'^Max score:\s*(\S+)\s*$', re.MULTILINE)
_BLOCK_SEPARATOR = re.compile(r'^={20,}\s*$', re.MULTILINE)


class CImmSimParseError(ValueError):
    """Raised when a fixture no longer matches the committed output grammar."""


class CImmSimFixtureParser:
    """Parse fixtures without claiming to execute C-ImmSim."""

    def parse_directory(self, root: Path) -> CImmSimParsedArtifacts:
        manifest_path = root / 'manifest.json'
        try:
            manifest = CImmSimFixtureManifest.model_validate_json(manifest_path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as error:
            raise CImmSimParseError(f'invalid fixture manifest: {error}') from error

        b_path = root / 'synthetic_Bepitopes.out'
        mhci_path = root / 'synthetic_MHCI_peps.out'
        mhcii_path = root / 'synthetic_MHCII_peps.out'
        expected_hashes = {
            b_path: manifest.b_epitopes_sha256,
            mhci_path: manifest.mhci_peptides_sha256,
            mhcii_path: manifest.mhcii_peptides_sha256,
        }
        for path, expected in expected_hashes.items():
            try:
                observed = sha256_file(path)
            except OSError as error:
                raise CImmSimParseError(f'cannot read fixture artifact {path.name}: {error}') from error
            if observed != expected:
                raise CImmSimParseError(f'fixture artifact hash mismatch: {path.name}')

        try:
            b_text = b_path.read_text(encoding='ascii')
            mhci_text = mhci_path.read_text(encoding='ascii')
            mhcii_text = mhcii_path.read_text(encoding='ascii')
        except (OSError, UnicodeDecodeError) as error:
            raise CImmSimParseError(f'fixture artifacts must be ASCII: {error}') from error
        return CImmSimParsedArtifacts(
            manifest=manifest,
            b_cell_epitopes=parse_b_cell_epitopes(b_text),
            mhci_alleles=parse_mhc_peptides(mhci_text, mhc_class='I'),
            mhcii_alleles=parse_mhc_peptides(mhcii_text, mhc_class='II'),
        )


def parse_b_cell_epitopes(text: str) -> list[CImmSimBCellEpitope]:
    if 'Parker_B_scale_epitope_find' not in text:
        raise CImmSimParseError('missing B-cell output signature')
    current_protein: int | None = None
    records: list[CImmSimBCellEpitope] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if header := _PROTEIN_HEADER.fullmatch(line):
            current_protein = int(header.group(1))
            continue
        if 'pos=' not in line or 'len=' not in line:
            continue
        match = _B_ROW.fullmatch(line)
        if match is None or current_protein is None:
            raise CImmSimParseError(f'invalid B-cell epitope row at line {line_number}')
        try:
            records.append(
                CImmSimBCellEpitope(
                    protein_index=current_protein,
                    row_index=int(match.group(1)),
                    position=int(match.group(2)),
                    length=int(match.group(3)),
                    peptide=match.group(4),
                )
            )
        except ValueError as error:
            raise CImmSimParseError(f'invalid B-cell epitope at line {line_number}: {error}') from error
    if not records:
        raise CImmSimParseError('B-cell output contains no epitope rows')
    return records


def parse_mhc_peptides(text: str, *, mhc_class: Literal['I', 'II']) -> list[CImmSimMHCAlleleBlock]:
    if mhc_class not in {'I', 'II'}:
        raise ValueError('MHC class must be I or II')
    signature = 'DoPeptideList_I:' if mhc_class == 'I' else 'DoPeptideList_II:'
    if signature not in text:
        raise CImmSimParseError(f'missing MHC-{mhc_class} output signature')

    blocks: list[CImmSimMHCAlleleBlock] = []
    for raw_block in _BLOCK_SEPARATOR.split(text):
        if not _ALLELE.search(raw_block):
            continue
        blocks.append(_parse_allele_block(raw_block, mhc_class=mhc_class, slot_index=len(blocks)))
    expected_slots = 4 if mhc_class == 'I' else 2
    if len(blocks) != expected_slots:
        raise CImmSimParseError(f'MHC-{mhc_class} output requires exactly {expected_slots} allele slots')
    return blocks


def _parse_allele_block(raw_block: str, *, mhc_class: Literal['I', 'II'], slot_index: int) -> CImmSimMHCAlleleBlock:
    allele = _required_group(_ALLELE, raw_block, 'allele')
    pseudo_sequence = _required_group(_PSEUDO_SEQUENCE, raw_block, 'pseudo sequence')
    threshold = _decimal(_required_group(_THRESHOLD, raw_block, 'threshold'), 'threshold')
    max_score = _decimal(_required_group(_MAX_SCORE, raw_block, 'max score'), 'max score')
    current_protein: int | None = None
    peptides: list[CImmSimMHCPeptide] = []
    for line_number, line in enumerate(raw_block.splitlines(), start=1):
        if header := _PROTEIN_HEADER.fullmatch(line):
            current_protein = int(header.group(1))
            continue
        if 'score=' not in line or 'unnormalised=' not in line:
            continue
        match = _MHC_ROW.fullmatch(line)
        if match is None or current_protein is None:
            raise CImmSimParseError(f'invalid MHC-{mhc_class} peptide row in slot {slot_index}, line {line_number}')
        position = int(match.group(2))
        payload = match.group(5)
        try:
            peptides.append(
                CImmSimMHCPeptide(
                    protein_index=current_protein,
                    row_index=int(match.group(1)),
                    position=position,
                    score=_decimal(match.group(3), 'score'),
                    unnormalised_score=_decimal(match.group(4), 'unnormalised score'),
                    payload=payload,
                    binding_event=position != -1,
                )
            )
        except ValueError as error:
            raise CImmSimParseError(f'invalid MHC-{mhc_class} peptide in slot {slot_index}: {error}') from error
    if not peptides:
        raise CImmSimParseError(f'MHC-{mhc_class} allele slot {slot_index} contains no peptide rows')
    try:
        return CImmSimMHCAlleleBlock(
            mhc_class=mhc_class,
            allele_slot_index=slot_index,
            allele=allele,
            pseudo_sequence=pseudo_sequence,
            threshold=threshold,
            max_score=max_score,
            peptides=peptides,
        )
    except ValueError as error:
        raise CImmSimParseError(f'invalid MHC-{mhc_class} allele slot {slot_index}: {error}') from error


def _required_group(pattern: re.Pattern[str], text: str, label: str) -> str:
    match = pattern.search(text)
    if match is None:
        raise CImmSimParseError(f'allele block is missing {label}')
    return match.group(1).strip()


def _decimal(value: str, label: str) -> Decimal:
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise CImmSimParseError(f'invalid {label}: {value}') from error
    if not parsed.is_finite():
        raise CImmSimParseError(f'{label} must be finite')
    return parsed
