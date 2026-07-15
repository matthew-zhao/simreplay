"""Open-set C-ImmSim task contracts, gated until a reproducible engine exists."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal, Self

from pydantic import Field, model_validator

from simreplay.canonical import sha256_json
from simreplay.schema import SHA256_PATTERN, StrictModel

CIMMSIM_OPEN_SET_TASK_VERSION = 'simreplay.cimmsim.open-set-task.v0.1'


class CImmSimFrozenAntigen(StrictModel):
    protein_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    accession: str = Field(min_length=1)
    name: str = Field(min_length=1)
    source_url: str = Field(pattern=r'^https://')
    frozen_artifact_path: str = Field(pattern=r'^examples/[a-zA-Z0-9_./-]+$')
    fasta_sha256: str = Field(pattern=SHA256_PATTERN)
    amino_acid_length: int = Field(gt=0)
    frozen_on: date
    model_visible_sequence: Literal[True] = True


class CImmSimHLAAlleleSlot(StrictModel):
    locus: Literal['HLA-A', 'HLA-B', 'HLA-DR']
    slot_index: Literal[0, 1]
    allele: str = Field(min_length=1)


class CImmSimHLAPanel(StrictModel):
    panel_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    interpretation: str = Field(min_length=1)
    population_representative_claim: Literal[False] = False
    allele_slots: tuple[CImmSimHLAAlleleSlot, ...] = Field(min_length=6, max_length=6)

    @model_validator(mode='after')
    def validate_slots(self) -> Self:
        slots = [(slot.locus, slot.slot_index) for slot in self.allele_slots]
        expected = [(locus, index) for locus in ('HLA-A', 'HLA-B', 'HLA-DR') for index in (0, 1)]
        if sorted(slots) != sorted(expected):
            raise ValueError('C-ImmSim HLA panel requires two unique slots for A, B, and DR')
        return self


class CImmSimFixedInjection(StrictModel):
    time_step: int = Field(ge=0)
    protein_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    dose_units: float = Field(gt=0.0, allow_inf_nan=False)
    adjuvant: bool


class CImmSimOpenSetObservation(StrictModel):
    schema_version: Literal['simreplay.cimmsim.open-set-task.v0.1'] = CIMMSIM_OPEN_SET_TASK_VERSION
    task_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    task: Literal['open_set_epitope_and_response_nomination'] = 'open_set_epitope_and_response_nomination'
    truth_scope: Literal['future_committed_cimmsim_model_only'] = 'future_committed_cimmsim_model_only'
    candidate_menu_provided: Literal[False] = False
    antigens: tuple[CImmSimFrozenAntigen, ...] = Field(min_length=1)
    hla_panels: tuple[CImmSimHLAPanel, ...] = Field(min_length=1)
    fixed_injections: tuple[CImmSimFixedInjection, ...] = Field(min_length=1)
    minimum_nominations: int = Field(gt=0)
    maximum_nominations: int = Field(gt=0, le=100)
    allowed_response_channels: tuple[Literal['b_cell', 'mhc_i_cd8', 'mhc_ii_cd4', 'antibody', 'cytokine'], ...] = Field(
        min_length=1
    )
    engine_readiness: Literal['schema_and_manual_capture_only'] = 'schema_and_manual_capture_only'
    raw_numeric_trajectories_available: Literal[False] = False
    reward_eligible: Literal[False] = False
    instructions: str = Field(min_length=1)

    @model_validator(mode='after')
    def validate_observation(self) -> Self:
        if self.minimum_nominations > self.maximum_nominations:
            raise ValueError('minimum nominations cannot exceed maximum nominations')
        protein_ids = [antigen.protein_id for antigen in self.antigens]
        if len(protein_ids) != len(set(protein_ids)):
            raise ValueError('antigen protein IDs must be unique')
        if len(self.allowed_response_channels) != len(set(self.allowed_response_channels)):
            raise ValueError('allowed response channels must be unique')
        unknown = {injection.protein_id for injection in self.fixed_injections} - set(protein_ids)
        if unknown:
            raise ValueError('fixed injections reference unknown proteins')
        return self


class CImmSimRegionForecast(StrictModel):
    simulator_epitope_probability: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    relative_response_magnitude: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    predicted_peak_step: int | None = Field(default=None, ge=0)


class CImmSimRegionNomination(StrictModel):
    nomination_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    protein_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    start_residue_1_based: int = Field(gt=0)
    end_residue_1_based_inclusive: int = Field(gt=0)
    response_channels: tuple[Literal['b_cell', 'mhc_i_cd8', 'mhc_ii_cd4', 'antibody', 'cytokine'], ...] = Field(
        min_length=1
    )
    forecast: CImmSimRegionForecast
    rationale: str = Field(min_length=1, max_length=2_000)

    @model_validator(mode='after')
    def validate_region(self) -> Self:
        if self.end_residue_1_based_inclusive < self.start_residue_1_based:
            raise ValueError('nomination end residue cannot precede its start')
        if len(self.response_channels) != len(set(self.response_channels)):
            raise ValueError('nomination response channels must be unique')
        return self


class CImmSimOpenSetAction(StrictModel):
    schema_version: Literal['simreplay.cimmsim.open-set-action.v0.1'] = 'simreplay.cimmsim.open-set-action.v0.1'
    task_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    task_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    nominations: tuple[CImmSimRegionNomination, ...] = Field(min_length=1, max_length=100)

    @model_validator(mode='after')
    def validate_nomination_ids(self) -> Self:
        ids = [nomination.nomination_id for nomination in self.nominations]
        if len(ids) != len(set(ids)):
            raise ValueError('nomination IDs must be unique')
        return self


class CImmSimOpenSetTaskSpec(StrictModel):
    schema_version: Literal['simreplay.cimmsim.open-set-task-spec.v0.1'] = 'simreplay.cimmsim.open-set-task-spec.v0.1'
    task_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    execution_mode: Literal['manual_capture_only'] = 'manual_capture_only'
    engine_build_id: None = None
    automated_execution_allowed: Literal[False] = False
    raw_numeric_trajectories_available: Literal[False] = False
    simulator_labels_available: Literal[False] = False
    biological_ground_truth: Literal[False] = False
    reward_eligible: Literal[False] = False


class CImmSimOpenSetPrompt(StrictModel):
    schema_version: Literal['simreplay.cimmsim.open-set-prompt.v0.1'] = 'simreplay.cimmsim.open-set-prompt.v0.1'
    task_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    task_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    observation: CImmSimOpenSetObservation

    @model_validator(mode='after')
    def validate_prompt(self) -> Self:
        if self.task_id != self.observation.task_id:
            raise ValueError('prompt and observation task IDs must match')
        if self.observation_sha256 != sha256_json(self.observation):
            raise ValueError('prompt observation hash does not match its payload')
        return self


@dataclass(frozen=True)
class CImmSimOpenSetTaskBundle:
    task_spec: CImmSimOpenSetTaskSpec
    observation: CImmSimOpenSetObservation

    @property
    def task_spec_sha256(self) -> str:
        return sha256_json(self.task_spec)

    @property
    def observation_sha256(self) -> str:
        return sha256_json(self.observation)

    @property
    def prompt(self) -> CImmSimOpenSetPrompt:
        return CImmSimOpenSetPrompt(
            task_id=self.task_spec.task_id,
            task_spec_sha256=self.task_spec_sha256,
            observation_sha256=self.observation_sha256,
            observation=self.observation,
        )

    def validate_integrity(self) -> None:
        if self.task_spec.task_id != self.observation.task_id:
            raise ValueError('C-ImmSim task and observation IDs must match')
        if self.task_spec.observation_sha256 != self.observation_sha256:
            raise ValueError('C-ImmSim task spec does not bind its observation')
        if self.task_spec.action_contract_sha256 != sha256_json(CImmSimOpenSetAction.model_json_schema()):
            raise ValueError('C-ImmSim task spec does not bind the action contract')


def validate_cimmsim_open_set_action(bundle: CImmSimOpenSetTaskBundle, action: CImmSimOpenSetAction) -> None:
    bundle.validate_integrity()
    if action.task_id != bundle.task_spec.task_id:
        raise ValueError('action task ID does not match C-ImmSim task')
    if action.task_spec_sha256 != bundle.task_spec_sha256:
        raise ValueError('action task-spec hash does not match C-ImmSim task')
    if action.observation_sha256 != bundle.observation_sha256:
        raise ValueError('action observation hash does not match C-ImmSim task')
    count = len(action.nominations)
    if not bundle.observation.minimum_nominations <= count <= bundle.observation.maximum_nominations:
        raise ValueError('action nomination count is outside the public bounds')
    antigens = {antigen.protein_id: antigen for antigen in bundle.observation.antigens}
    allowed_channels = set(bundle.observation.allowed_response_channels)
    for nomination in action.nominations:
        antigen = antigens.get(nomination.protein_id)
        if antigen is None:
            raise ValueError('action nomination references an unknown antigen')
        if nomination.end_residue_1_based_inclusive > antigen.amino_acid_length:
            raise ValueError('action nomination extends beyond the frozen antigen')
        if not set(nomination.response_channels) <= allowed_channels:
            raise ValueError('action nomination uses a response channel outside the public task')


def build_cimmsim_open_set_development_task() -> CImmSimOpenSetTaskBundle:
    """Build a real-artifact-backed, unscored task interface for parser/harness development."""

    task_id = 'cimmsim-sars2-spike-open-set-dev-001'
    observation = CImmSimOpenSetObservation(
        task_id=task_id,
        antigens=(
            CImmSimFrozenAntigen(
                protein_id='sars2-spike-wuhan-hu-1',
                accession='UniProtKB:P0DTC2',
                name='SARS-CoV-2 spike glycoprotein',
                source_url='https://rest.uniprot.org/uniprotkb/P0DTC2.fasta',
                frozen_artifact_path='examples/cimmsim/open_set_dev/P0DTC2.fasta',
                fasta_sha256='399308ca13674141add24eb388b1b4fc3a84330350075c18be0b4261166f8086',
                amino_acid_length=1_273,
                frozen_on=date(2026, 7, 13),
            ),
        ),
        hla_panels=(
            CImmSimHLAPanel(
                panel_id='illustrative-six-slot-panel-v0',
                interpretation=(
                    'Illustrative development panel only; it is not a population-frequency or coverage claim.'
                ),
                allele_slots=(
                    CImmSimHLAAlleleSlot(locus='HLA-A', slot_index=0, allele='HLA-A*02:01'),
                    CImmSimHLAAlleleSlot(locus='HLA-A', slot_index=1, allele='HLA-A*24:02'),
                    CImmSimHLAAlleleSlot(locus='HLA-B', slot_index=0, allele='HLA-B*07:02'),
                    CImmSimHLAAlleleSlot(locus='HLA-B', slot_index=1, allele='HLA-B*08:01'),
                    CImmSimHLAAlleleSlot(locus='HLA-DR', slot_index=0, allele='HLA-DRB1*04:01'),
                    CImmSimHLAAlleleSlot(locus='HLA-DR', slot_index=1, allele='HLA-DRB1*15:01'),
                ),
            ),
        ),
        fixed_injections=(
            CImmSimFixedInjection(
                time_step=1,
                protein_id='sars2-spike-wuhan-hu-1',
                dose_units=1.0,
                adjuvant=False,
            ),
        ),
        minimum_nominations=1,
        maximum_nominations=20,
        allowed_response_channels=('b_cell', 'mhc_i_cd8', 'mhc_ii_cd4'),
        instructions=(
            'Inspect the complete frozen protein sequence and nominate one to twenty arbitrary '
            'residue intervals. No candidate menu is supplied. For each interval, identify one or '
            'more allowed immune-response channels and forecast its simulator epitope probability, '
            'relative response magnitude, and optional peak step. This development task validates '
            'only the open-set interface: C-ImmSim labels and rewards remain unavailable.'
        ),
    )
    task_spec = CImmSimOpenSetTaskSpec(
        task_id=task_id,
        observation_sha256=sha256_json(observation),
        action_contract_sha256=sha256_json(CImmSimOpenSetAction.model_json_schema()),
    )
    bundle = CImmSimOpenSetTaskBundle(task_spec=task_spec, observation=observation)
    bundle.validate_integrity()
    return bundle
