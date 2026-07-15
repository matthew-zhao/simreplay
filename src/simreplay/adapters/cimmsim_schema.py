"""Normalized contracts for the current C-ImmSim web output grammar."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal, Self

from pydantic import Field, model_validator

from simreplay.schema import SHA256_PATTERN, StrictModel

CIMMSIM_PARSER_SCHEMA = 'simreplay.cimmsim.parser.v0.1'


class CImmSimFixtureManifest(StrictModel):
    schema_version: Literal['simreplay.cimmsim.parser.v0.1'] = CIMMSIM_PARSER_SCHEMA
    fixture_origin: Literal['synthetic_parser_fixture', 'recorded_remote_capture']
    engine_output: bool
    engine_family: str = Field(min_length=1)
    engine_variant: str = Field(min_length=1)
    notice: str = Field(min_length=1)
    b_epitopes_sha256: str = Field(pattern=SHA256_PATTERN)
    mhci_peptides_sha256: str = Field(pattern=SHA256_PATTERN)
    mhcii_peptides_sha256: str = Field(pattern=SHA256_PATTERN)
    source_run_receipt_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    redistribution_authorized: bool

    @model_validator(mode='after')
    def validate_origin_claim(self) -> Self:
        if self.fixture_origin == 'recorded_remote_capture':
            raise ValueError('recorded remote capture is disabled until a source receipt bundle can be verified')
        if self.fixture_origin == 'synthetic_parser_fixture':
            if self.engine_output or self.source_run_receipt_sha256 is not None:
                raise ValueError('synthetic parser fixtures cannot claim engine execution')
        return self


class CImmSimBCellEpitope(StrictModel):
    protein_index: int = Field(ge=0)
    row_index: int = Field(ge=0)
    position: int = Field(ge=0)
    length: int = Field(gt=0)
    peptide: str = Field(pattern=r'^[A-Z]+$')

    @model_validator(mode='after')
    def validate_length(self) -> Self:
        if len(self.peptide) != self.length:
            raise ValueError('B-cell epitope length does not match peptide')
        return self


class CImmSimMHCPeptide(StrictModel):
    protein_index: int = Field(ge=0)
    row_index: int = Field(ge=0)
    position: int
    score: Decimal
    unnormalised_score: Decimal
    payload: str = Field(min_length=1)
    binding_event: bool

    @model_validator(mode='after')
    def validate_binding_event(self) -> Self:
        if self.position == -1:
            if self.binding_event or self.payload != 'non-binding event':
                raise ValueError('position -1 must be the non-binding terminal event')
        elif self.position < 0 or not self.binding_event or not self.payload.isalpha() or not self.payload.isupper():
            raise ValueError('binding rows require a non-negative position and uppercase peptide')
        return self


class CImmSimMHCAlleleBlock(StrictModel):
    mhc_class: Literal['I', 'II']
    allele_slot_index: int = Field(ge=0)
    allele: str = Field(min_length=1)
    pseudo_sequence: str = Field(pattern=r'^[A-Z]+$')
    threshold: Decimal
    max_score: Decimal
    peptides: list[CImmSimMHCPeptide] = Field(min_length=1)

    @model_validator(mode='after')
    def require_terminal_non_binding_event(self) -> Self:
        terminal_positions = [index for index, peptide in enumerate(self.peptides) if peptide.position == -1]
        if terminal_positions != [len(self.peptides) - 1]:
            raise ValueError('MHC allele block requires exactly one terminal non-binding event')
        return self


class CImmSimParsedArtifacts(StrictModel):
    schema_version: Literal['simreplay.cimmsim.parser.v0.1'] = CIMMSIM_PARSER_SCHEMA
    manifest: CImmSimFixtureManifest
    b_cell_epitopes: list[CImmSimBCellEpitope]
    mhci_alleles: list[CImmSimMHCAlleleBlock]
    mhcii_alleles: list[CImmSimMHCAlleleBlock]
