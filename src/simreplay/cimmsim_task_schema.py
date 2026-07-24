"""Open-set C-ImmSim task contracts, gated until a reproducible engine exists."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date
from importlib.resources import files
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from simreplay.canonical import sha256_bytes, sha256_json
from simreplay.schema import SHA256_PATTERN, StrictModel

CIMMSIM_OPEN_SET_TASK_VERSION = 'simreplay.cimmsim.open-set-task.v0.2'
CIMMSIM_OPEN_SET_BANK_VERSION = 'simreplay.cimmsim.open-set-bank.v1'
CIMMSIM_OPEN_SET_BANK_ID = 'cimmsim-sars2-spike-open-set-dev-v1'
CIMMSIM_OPEN_SET_DEVELOPMENT_TASK_COUNT = 50

_SAFE_ID_PATTERN = r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$'
_SafeId = Annotated[str, Field(pattern=_SAFE_ID_PATTERN)]
_Sha256 = Annotated[str, Field(pattern=SHA256_PATTERN)]


class CImmSimFrozenAntigen(StrictModel):
    protein_id: str = Field(pattern=_SAFE_ID_PATTERN)
    accession: str = Field(min_length=1)
    name: str = Field(min_length=1)
    source_url: str = Field(pattern=r'^https://')
    frozen_artifact_path: str = Field(pattern=r'^data/[a-zA-Z0-9_./-]+$')
    fasta_sha256: str = Field(pattern=SHA256_PATTERN)
    amino_acid_length: int = Field(gt=0)
    amino_acid_sequence: str = Field(pattern=r'^[A-Z]+$', min_length=1)
    frozen_on: date
    model_visible_sequence: Literal[True] = True

    @model_validator(mode='after')
    def validate_sequence_length(self) -> Self:
        if len(self.amino_acid_sequence) != self.amino_acid_length:
            raise ValueError('C-ImmSim model-visible sequence length does not match its metadata')
        return self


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
    schema_version: Literal['simreplay.cimmsim.open-set-task.v0.2'] = CIMMSIM_OPEN_SET_TASK_VERSION
    task_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    bank_id: Literal['cimmsim-sars2-spike-open-set-dev-v1'] = CIMMSIM_OPEN_SET_BANK_ID
    response_profile_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    protocol_profile_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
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
    interface_stress_scenario: Literal[True] = True
    scientific_calibration_claim: Literal[False] = False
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
        injection_slots = [(injection.time_step, injection.protein_id) for injection in self.fixed_injections]
        if len(injection_slots) != len(set(injection_slots)):
            raise ValueError('fixed injection time/protein slots must be unique')
        if injection_slots != sorted(injection_slots):
            raise ValueError('fixed injections must be ordered by time step and protein ID')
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


class CImmSimOpenSetTaskBankManifest(StrictModel):
    schema_version: Literal['simreplay.cimmsim.open-set-bank.v1'] = CIMMSIM_OPEN_SET_BANK_VERSION
    bank_id: Literal['cimmsim-sars2-spike-open-set-dev-v1'] = CIMMSIM_OPEN_SET_BANK_ID
    task_count: Literal[50] = CIMMSIM_OPEN_SET_DEVELOPMENT_TASK_COUNT
    task_ids: tuple[_SafeId, ...] = Field(min_length=50, max_length=50)
    task_spec_sha256s: tuple[_Sha256, ...] = Field(min_length=50, max_length=50)
    response_profile_ids: tuple[_SafeId, ...] = Field(min_length=5, max_length=5)
    protocol_profile_ids: tuple[_SafeId, ...] = Field(min_length=10, max_length=10)
    task_response_profile_ids: tuple[_SafeId, ...] = Field(min_length=50, max_length=50)
    task_protocol_profile_ids: tuple[_SafeId, ...] = Field(min_length=50, max_length=50)
    frozen_antigen_sha256: str = Field(pattern=SHA256_PATTERN)
    simulator_labels_available: Literal[False] = False
    reward_eligible: Literal[False] = False
    scientific_calibration_claim: Literal[False] = False

    @model_validator(mode='after')
    def validate_manifest(self) -> Self:
        if len(set(self.task_ids)) != self.task_count:
            raise ValueError('C-ImmSim task-bank IDs must be unique')
        expected_task_ids = tuple(
            f'cimmsim-sars2-spike-open-set-dev-{index:03d}'
            for index in range(1, CIMMSIM_OPEN_SET_DEVELOPMENT_TASK_COUNT + 1)
        )
        if self.task_ids != expected_task_ids:
            raise ValueError('C-ImmSim task-bank IDs must retain the frozen development order')
        if len(set(self.task_spec_sha256s)) != self.task_count:
            raise ValueError('C-ImmSim task-bank specs must be unique')
        if len(set(self.response_profile_ids)) != 5:
            raise ValueError('C-ImmSim task bank requires five unique response profiles')
        if len(set(self.protocol_profile_ids)) != 10:
            raise ValueError('C-ImmSim task bank requires ten unique protocol profiles')
        if set(self.task_response_profile_ids) != set(self.response_profile_ids):
            raise ValueError('C-ImmSim task response profiles must match the declared inventory')
        if set(self.task_protocol_profile_ids) != set(self.protocol_profile_ids):
            raise ValueError('C-ImmSim task protocol profiles must match the declared inventory')
        if set(Counter(self.task_response_profile_ids).values()) != {10}:
            raise ValueError('C-ImmSim task bank requires ten tasks per response profile')
        if set(Counter(self.task_protocol_profile_ids).values()) != {5}:
            raise ValueError('C-ImmSim task bank requires five tasks per protocol profile')
        assignments = tuple(zip(self.task_response_profile_ids, self.task_protocol_profile_ids, strict=True))
        if len(set(assignments)) != self.task_count:
            raise ValueError('C-ImmSim task bank requires every response/protocol profile pair exactly once')
        return self


@dataclass(frozen=True)
class _ResponseProfile:
    profile_id: str
    channels: tuple[Literal['b_cell', 'mhc_i_cd8', 'mhc_ii_cd4'], ...]
    minimum_nominations: int
    maximum_nominations: int
    brief: str


@dataclass(frozen=True)
class _InjectionTemplate:
    time_step: int
    dose_units: float
    adjuvant: bool


@dataclass(frozen=True)
class _ProtocolProfile:
    profile_id: str
    injections: tuple[_InjectionTemplate, ...]
    brief: str


_RESPONSE_PROFILES = (
    _ResponseProfile(
        profile_id='combined-open-set',
        channels=('b_cell', 'mhc_i_cd8', 'mhc_ii_cd4'),
        minimum_nominations=1,
        maximum_nominations=20,
        brief='Nominate across any of the three currently parseable response-channel families.',
    ),
    _ResponseProfile(
        profile_id='b-cell-open-set',
        channels=('b_cell',),
        minimum_nominations=1,
        maximum_nominations=12,
        brief='Exercise the B-cell nomination and forecast contract without a candidate menu.',
    ),
    _ResponseProfile(
        profile_id='mhc-i-open-set',
        channels=('mhc_i_cd8',),
        minimum_nominations=1,
        maximum_nominations=12,
        brief='Exercise the MHC-I/CD8 nomination and forecast contract without a candidate menu.',
    ),
    _ResponseProfile(
        profile_id='mhc-ii-open-set',
        channels=('mhc_ii_cd4',),
        minimum_nominations=1,
        maximum_nominations=12,
        brief='Exercise the MHC-II/CD4 nomination and forecast contract without a candidate menu.',
    ),
    _ResponseProfile(
        profile_id='cellular-paired-open-set',
        channels=('mhc_i_cd8', 'mhc_ii_cd4'),
        minimum_nominations=2,
        maximum_nominations=20,
        brief='Exercise paired MHC-I/CD8 and MHC-II/CD4 nominations without a candidate menu.',
    ),
)


_PROTOCOL_PROFILES = (
    _ProtocolProfile(
        profile_id='single-step-001-unadjuvanted',
        injections=(_InjectionTemplate(time_step=1, dose_units=1.0, adjuvant=False),),
        brief='One unitless injection at simulator step 1.',
    ),
    _ProtocolProfile(
        profile_id='single-step-001-adjuvanted',
        injections=(_InjectionTemplate(time_step=1, dose_units=1.0, adjuvant=True),),
        brief='One unitless adjuvanted injection at simulator step 1.',
    ),
    _ProtocolProfile(
        profile_id='two-step-001-084-unadjuvanted',
        injections=(
            _InjectionTemplate(time_step=1, dose_units=1.0, adjuvant=False),
            _InjectionTemplate(time_step=84, dose_units=1.0, adjuvant=False),
        ),
        brief='Two unitless injections at simulator steps 1 and 84.',
    ),
    _ProtocolProfile(
        profile_id='two-step-001-084-adjuvanted',
        injections=(
            _InjectionTemplate(time_step=1, dose_units=1.0, adjuvant=True),
            _InjectionTemplate(time_step=84, dose_units=1.0, adjuvant=True),
        ),
        brief='Two unitless adjuvanted injections at simulator steps 1 and 84.',
    ),
    _ProtocolProfile(
        profile_id='two-step-001-168-unadjuvanted',
        injections=(
            _InjectionTemplate(time_step=1, dose_units=1.0, adjuvant=False),
            _InjectionTemplate(time_step=168, dose_units=1.0, adjuvant=False),
        ),
        brief='Two unitless injections at simulator steps 1 and 168.',
    ),
    _ProtocolProfile(
        profile_id='two-step-001-168-adjuvanted',
        injections=(
            _InjectionTemplate(time_step=1, dose_units=1.0, adjuvant=True),
            _InjectionTemplate(time_step=168, dose_units=1.0, adjuvant=True),
        ),
        brief='Two unitless adjuvanted injections at simulator steps 1 and 168.',
    ),
    _ProtocolProfile(
        profile_id='three-step-001-084-168-unadjuvanted',
        injections=(
            _InjectionTemplate(time_step=1, dose_units=1.0, adjuvant=False),
            _InjectionTemplate(time_step=84, dose_units=1.0, adjuvant=False),
            _InjectionTemplate(time_step=168, dose_units=1.0, adjuvant=False),
        ),
        brief='Three unitless injections at simulator steps 1, 84, and 168.',
    ),
    _ProtocolProfile(
        profile_id='three-step-001-084-168-adjuvanted',
        injections=(
            _InjectionTemplate(time_step=1, dose_units=1.0, adjuvant=True),
            _InjectionTemplate(time_step=84, dose_units=1.0, adjuvant=True),
            _InjectionTemplate(time_step=168, dose_units=1.0, adjuvant=True),
        ),
        brief='Three unitless adjuvanted injections at simulator steps 1, 84, and 168.',
    ),
    _ProtocolProfile(
        profile_id='single-step-001-half-unit-unadjuvanted',
        injections=(_InjectionTemplate(time_step=1, dose_units=0.5, adjuvant=False),),
        brief='One half-unit injection at simulator step 1 for numeric-boundary coverage.',
    ),
    _ProtocolProfile(
        profile_id='single-step-001-double-unit-unadjuvanted',
        injections=(_InjectionTemplate(time_step=1, dose_units=2.0, adjuvant=False),),
        brief='One double-unit injection at simulator step 1 for numeric-boundary coverage.',
    ),
)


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


def _frozen_development_antigen() -> CImmSimFrozenAntigen:
    _fasta, sequence = _load_packaged_fasta_artifact()
    return CImmSimFrozenAntigen(
        protein_id='sars2-spike-wuhan-hu-1',
        accession='UniProtKB:P0DTC2',
        name='SARS-CoV-2 spike glycoprotein',
        source_url='https://rest.uniprot.org/uniprotkb/P0DTC2.fasta',
        frozen_artifact_path='data/cimmsim/P0DTC2.fasta',
        fasta_sha256='399308ca13674141add24eb388b1b4fc3a84330350075c18be0b4261166f8086',
        amino_acid_length=1_273,
        amino_acid_sequence=sequence,
        frozen_on=date(2026, 7, 13),
    )


def _illustrative_development_hla_panel() -> CImmSimHLAPanel:
    return CImmSimHLAPanel(
        panel_id='illustrative-six-slot-panel-v0',
        interpretation='Illustrative development panel only; it is not a population-frequency or coverage claim.',
        allele_slots=(
            CImmSimHLAAlleleSlot(locus='HLA-A', slot_index=0, allele='HLA-A*02:01'),
            CImmSimHLAAlleleSlot(locus='HLA-A', slot_index=1, allele='HLA-A*24:02'),
            CImmSimHLAAlleleSlot(locus='HLA-B', slot_index=0, allele='HLA-B*07:02'),
            CImmSimHLAAlleleSlot(locus='HLA-B', slot_index=1, allele='HLA-B*08:01'),
            CImmSimHLAAlleleSlot(locus='HLA-DR', slot_index=0, allele='HLA-DRB1*04:01'),
            CImmSimHLAAlleleSlot(locus='HLA-DR', slot_index=1, allele='HLA-DRB1*15:01'),
        ),
    )


def _build_cimmsim_open_set_task(
    task_number: int,
    *,
    response_profile: _ResponseProfile,
    protocol_profile: _ProtocolProfile,
) -> CImmSimOpenSetTaskBundle:
    task_id = f'cimmsim-sars2-spike-open-set-dev-{task_number:03d}'
    antigen = _frozen_development_antigen()
    injections = tuple(
        CImmSimFixedInjection(
            time_step=template.time_step,
            protein_id=antigen.protein_id,
            dose_units=template.dose_units,
            adjuvant=template.adjuvant,
        )
        for template in protocol_profile.injections
    )
    observation = CImmSimOpenSetObservation(
        task_id=task_id,
        response_profile_id=response_profile.profile_id,
        protocol_profile_id=protocol_profile.profile_id,
        antigens=(antigen,),
        hla_panels=(_illustrative_development_hla_panel(),),
        fixed_injections=injections,
        minimum_nominations=response_profile.minimum_nominations,
        maximum_nominations=response_profile.maximum_nominations,
        allowed_response_channels=response_profile.channels,
        instructions=(
            'Inspect the complete frozen protein sequence and nominate arbitrary residue intervals; '
            'no candidate menu is supplied. '
            f'{response_profile.brief} {protocol_profile.brief} '
            'The schedule uses unitless simulator inputs selected only for interface-stress coverage; '
            'it is not a dose, timing, efficacy, or population recommendation. For each interval, '
            'forecast simulator epitope probability, relative response magnitude, and an optional peak '
            'step. C-ImmSim execution, labels, biological ground truth, and rewards remain unavailable.'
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


def build_cimmsim_open_set_development_tasks() -> tuple[CImmSimOpenSetTaskBundle, ...]:
    """Build 50 unscored interface tasks from 5 response briefs x 10 synthetic schedules."""

    tasks = tuple(
        _build_cimmsim_open_set_task(
            task_number,
            response_profile=response_profile,
            protocol_profile=protocol_profile,
        )
        for task_number, (protocol_profile, response_profile) in enumerate(
            (
                (protocol_profile, response_profile)
                for protocol_profile in _PROTOCOL_PROFILES
                for response_profile in _RESPONSE_PROFILES
            ),
            start=1,
        )
    )
    if len(tasks) != CIMMSIM_OPEN_SET_DEVELOPMENT_TASK_COUNT:
        raise AssertionError('C-ImmSim development task count drifted from its public contract')
    return tasks


def build_cimmsim_open_set_task_bank_manifest(
    tasks: tuple[CImmSimOpenSetTaskBundle, ...] | None = None,
) -> CImmSimOpenSetTaskBankManifest:
    expected_tasks = build_cimmsim_open_set_development_tasks()
    if tasks is None:
        tasks = expected_tasks
    if len(tasks) != CIMMSIM_OPEN_SET_DEVELOPMENT_TASK_COUNT:
        raise ValueError('C-ImmSim task-bank manifest requires exactly 50 tasks')
    for task in tasks:
        task.validate_integrity()
    if tasks != expected_tasks:
        raise ValueError('C-ImmSim task-bank manifest requires the frozen balanced 5 x 10 development grid')
    return CImmSimOpenSetTaskBankManifest(
        task_ids=tuple(task.task_spec.task_id for task in tasks),
        task_spec_sha256s=tuple(task.task_spec_sha256 for task in tasks),
        response_profile_ids=tuple(profile.profile_id for profile in _RESPONSE_PROFILES),
        protocol_profile_ids=tuple(profile.profile_id for profile in _PROTOCOL_PROFILES),
        task_response_profile_ids=tuple(task.observation.response_profile_id for task in tasks),
        task_protocol_profile_ids=tuple(task.observation.protocol_profile_id for task in tasks),
        frozen_antigen_sha256=_frozen_development_antigen().fasta_sha256,
    )


def load_verified_cimmsim_fasta_artifacts(
    bundle: CImmSimOpenSetTaskBundle,
) -> dict[str, str]:
    """Load packaged model-visible FASTA bytes after digest and sequence checks."""

    fasta, sequence = _load_packaged_fasta_artifact()
    loaded: dict[str, str] = {}
    for antigen in bundle.observation.antigens:
        if antigen.fasta_sha256 != sha256_bytes(fasta.encode('ascii')):
            raise ValueError(f'C-ImmSim frozen artifact hash mismatch: {antigen.protein_id}')
        if len(sequence) != antigen.amino_acid_length:
            raise ValueError(f'C-ImmSim frozen artifact length mismatch: {antigen.protein_id}')
        if sequence != antigen.amino_acid_sequence:
            raise ValueError(
                f'C-ImmSim model-visible sequence differs from its packaged artifact: {antigen.protein_id}'
            )
        loaded[antigen.protein_id] = fasta
    return loaded


def _load_packaged_fasta_artifact() -> tuple[str, str]:
    resource = files('simreplay').joinpath('data', 'cimmsim', 'P0DTC2.fasta')
    payload = resource.read_bytes()
    if sha256_bytes(payload) != '399308ca13674141add24eb388b1b4fc3a84330350075c18be0b4261166f8086':
        raise ValueError('packaged C-ImmSim development FASTA hash mismatch')
    fasta = payload.decode('ascii')
    lines = fasta.splitlines()
    if not lines or not lines[0].startswith('>'):
        raise ValueError('packaged C-ImmSim development artifact is not FASTA')
    sequence = ''.join(line.strip() for line in lines[1:] if line.strip())
    if not sequence.isalpha() or not sequence.isupper():
        raise ValueError('packaged C-ImmSim development artifact has invalid sequence symbols')
    return fasta, sequence


def build_cimmsim_open_set_development_task() -> CImmSimOpenSetTaskBundle:
    """Return task 001 for compatibility; use the plural builder for the complete bank."""

    return build_cimmsim_open_set_development_tasks()[0]
