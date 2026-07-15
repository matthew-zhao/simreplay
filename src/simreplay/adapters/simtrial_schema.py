"""Typed input and output contracts for simtrial 1.0.2."""

from __future__ import annotations

import math
from statistics import NormalDist
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from simreplay.canonical import sha256_json
from simreplay.schema import StrictModel

SIMTRIAL_INPUT_SCHEMA = 'simreplay.simtrial.input.v0.1'
SIMTRIAL_OUTPUT_SCHEMA = 'simreplay.simtrial.output.v0.1'


class SimtrialStratum(StrictModel):
    stratum: str = Field(min_length=1)
    probability: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)


class SimtrialEnrollmentPeriod(StrictModel):
    duration: float = Field(gt=0.0, allow_inf_nan=False)
    rate: float = Field(gt=0.0, allow_inf_nan=False)


class SimtrialFailurePeriod(StrictModel):
    stratum: str = Field(min_length=1)
    duration: float = Field(gt=0.0, allow_inf_nan=False)
    control_hazard: float = Field(gt=0.0, allow_inf_nan=False)
    hazard_ratio: float = Field(gt=0.0, allow_inf_nan=False)
    dropout_hazard: float = Field(ge=0.0, allow_inf_nan=False)


class SimtrialScenario(StrictModel):
    schema_version: Literal['simreplay.simtrial.input.v0.1'] = SIMTRIAL_INPUT_SCHEMA
    scenario_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    subject_count: int = Field(ge=20, le=10_000)
    strata: list[SimtrialStratum] = Field(min_length=1)
    randomization_block: list[Literal['control', 'experimental']] = Field(min_length=2)
    enrollment_periods: list[SimtrialEnrollmentPeriod] = Field(min_length=1)
    failure_periods: list[SimtrialFailurePeriod] = Field(min_length=1)
    interim_cut_date: float = Field(gt=0.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_design(self) -> Self:
        names = [stratum.stratum for stratum in self.strata]
        if len(names) != len(set(names)):
            raise ValueError('stratum names must be unique')
        if not math.isclose(sum(stratum.probability for stratum in self.strata), 1.0, abs_tol=1e-12):
            raise ValueError('stratum probabilities must sum to 1')
        failure_strata = {period.stratum for period in self.failure_periods}
        if failure_strata != set(names):
            raise ValueError('failure periods must cover every and only declared stratum')
        if self.randomization_block.count('control') != self.randomization_block.count('experimental'):
            raise ValueError('V0 requires balanced control/experimental fixed-block randomization')
        for name in names:
            periods = [period for period in self.failure_periods if period.stratum == name]
            if not periods:
                raise ValueError(f'stratum {name} requires at least one failure period')
        return self


class SimtrialConfiguration(StrictModel):
    package_version: Literal['1.0.2'] = '1.0.2'
    rng_kind: Literal["L'Ecuyer-CMRG"] = "L'Ecuyer-CMRG"
    normal_kind: Literal['Inversion'] = 'Inversion'
    sample_kind: Literal['Rejection'] = 'Rejection'
    weighted_logrank_rho: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    weighted_logrank_gamma: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    benefit_sign_convention: Literal['positive_favors_experimental'] = 'positive_favors_experimental'


class SimtrialLatentSubject(StrictModel):
    stratum: str
    enroll_time: float = Field(ge=0.0, allow_inf_nan=False)
    treatment: Literal['control', 'experimental']
    fail_time: float = Field(ge=0.0, allow_inf_nan=False)
    dropout_time: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    calendar_terminal_event: float = Field(ge=0.0, allow_inf_nan=False)
    failure_observed_first: Literal[0, 1]

    @model_validator(mode='after')
    def validate_no_dropout_sentinel(self) -> Self:
        if self.dropout_time is None and self.failure_observed_first != 1:
            raise ValueError('no-dropout sentinel requires failure to be observed first')
        return self


class SimtrialVisibleSubject(StrictModel):
    time_to_event: float = Field(ge=0.0, allow_inf_nan=False)
    event: Literal[0, 1]
    stratum: str
    treatment: Literal['control', 'experimental']


class SimtrialAnalysis(StrictModel):
    analysis_status: Literal['estimable', 'insufficient_information']
    enrolled: int = Field(ge=0)
    events: int = Field(ge=0)
    control_subjects: int = Field(ge=0)
    experimental_subjects: int = Field(ge=0)
    insufficient_reason: (
        Literal[
            'no_enrollment',
            'missing_treatment_arm',
            'no_events',
            'analysis_error',
        ]
        | None
    ) = None
    benefit_z: float | None = Field(default=None, allow_inf_nan=False)
    p_one_sided: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    estimate: float | None = Field(default=None, allow_inf_nan=False)
    standard_error: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    information: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_analysis_state(self) -> Self:
        if self.enrolled != self.control_subjects + self.experimental_subjects:
            raise ValueError('analysis arm counts must sum to enrolled subjects')
        if self.events > self.enrolled:
            raise ValueError('analysis event count cannot exceed enrolled subjects')
        metrics = (
            self.benefit_z,
            self.p_one_sided,
            self.estimate,
            self.standard_error,
            self.information,
        )
        if self.analysis_status == 'estimable':
            if self.insufficient_reason is not None or any(metric is None for metric in metrics):
                raise ValueError('estimable analysis requires every metric and no insufficiency reason')
            if self.events == 0 or self.control_subjects == 0 or self.experimental_subjects == 0:
                raise ValueError('estimable analysis requires events and both treatment arms')
            assert self.benefit_z is not None
            assert self.p_one_sided is not None
            assert self.estimate is not None
            assert self.standard_error is not None
            if not math.isclose(
                self.benefit_z,
                -self.estimate / self.standard_error,
                rel_tol=1e-12,
                abs_tol=1e-12,
            ):
                raise ValueError('benefit z must equal -estimate / standard error')
            if not math.isclose(
                self.p_one_sided,
                NormalDist().cdf(-self.benefit_z),
                rel_tol=1e-12,
                abs_tol=1e-12,
            ):
                raise ValueError('one-sided p-value must equal Phi(-benefit z)')
            return self
        if self.insufficient_reason is None or any(metric is not None for metric in metrics):
            raise ValueError('insufficient analysis requires a reason and no inferential metrics')
        reason_is_consistent = {
            'no_enrollment': self.enrolled == 0,
            'missing_treatment_arm': self.enrolled > 0
            and (self.control_subjects == 0 or self.experimental_subjects == 0),
            'no_events': self.control_subjects > 0 and self.experimental_subjects > 0 and self.events == 0,
            'analysis_error': self.control_subjects > 0 and self.experimental_subjects > 0 and self.events > 0,
        }[self.insufficient_reason]
        if not reason_is_consistent:
            raise ValueError('insufficient analysis reason is inconsistent with counts')
        return self


class SimtrialOutputPayload(StrictModel):
    schema_version: Literal['simreplay.simtrial.output.v0.1'] = SIMTRIAL_OUTPUT_SCHEMA
    package_version: Literal['1.0.2']
    seed: int = Field(ge=0, le=2**31 - 1)
    benefit_sign_convention: Literal['positive_favors_experimental']
    latent_subjects: list[SimtrialLatentSubject] = Field(min_length=1)
    visible_subjects: list[SimtrialVisibleSubject]
    analysis: SimtrialAnalysis

    @field_validator('latent_subjects')
    @classmethod
    def require_sorted_enrollment(cls, value: list[SimtrialLatentSubject]) -> list[SimtrialLatentSubject]:
        enrollment = [subject.enroll_time for subject in value]
        if enrollment != sorted(enrollment):
            raise ValueError('latent subjects must retain simtrial enrollment order')
        return value

    @model_validator(mode='after')
    def validate_counts(self) -> Self:
        if self.analysis.enrolled != len(self.visible_subjects):
            raise ValueError('analysis enrolled count must match visible subject rows')
        if self.analysis.events != sum(subject.event for subject in self.visible_subjects):
            raise ValueError('analysis event count must match visible subject rows')
        if len(self.visible_subjects) > len(self.latent_subjects):
            raise ValueError('visible interim data cannot exceed the private latent trajectory')
        return self


class SimtrialPublicProtocol(StrictModel):
    subject_count: int = Field(ge=20, le=10_000)
    stratum_names: list[str] = Field(min_length=1)
    control_slots_per_block: int = Field(gt=0)
    experimental_slots_per_block: int = Field(gt=0)
    enrollment_periods: list[SimtrialEnrollmentPeriod] = Field(min_length=1)
    interim_cut_date: float = Field(gt=0.0, allow_inf_nan=False)


class SimtrialPublicObservation(StrictModel):
    schema_version: Literal['simreplay.simtrial.public-observation.v0.1'] = 'simreplay.simtrial.public-observation.v0.1'
    observation_id: str = Field(pattern=r'^simtrial-[0-9a-f]{24}$')
    truth_scope: Literal['within_committed_simtrial_model'] = 'within_committed_simtrial_model'
    package_version: Literal['1.0.2']
    protocol: SimtrialPublicProtocol
    visible_subjects: list[SimtrialVisibleSubject]
    interim_analysis: SimtrialAnalysis


class SimtrialPrivateWorld(StrictModel):
    schema_version: Literal['simreplay.simtrial.private-world.v0.1'] = 'simreplay.simtrial.private-world.v0.1'
    scenario: SimtrialScenario
    configuration: SimtrialConfiguration
    seed: int = Field(ge=0, le=2**31 - 1)
    latent_subjects: list[SimtrialLatentSubject] = Field(min_length=1)


def split_simtrial_output(
    scenario: SimtrialScenario,
    configuration: SimtrialConfiguration,
    output: SimtrialOutputPayload,
) -> tuple[SimtrialPublicObservation, SimtrialPrivateWorld]:
    """Separate model-visible interim data from latent effects, seed, and trajectories."""

    protocol = SimtrialPublicProtocol(
        subject_count=scenario.subject_count,
        stratum_names=[stratum.stratum for stratum in scenario.strata],
        control_slots_per_block=scenario.randomization_block.count('control'),
        experimental_slots_per_block=scenario.randomization_block.count('experimental'),
        enrollment_periods=scenario.enrollment_periods,
        interim_cut_date=scenario.interim_cut_date,
    )
    public_material = {
        'package_version': output.package_version,
        'protocol': protocol,
        'visible_subjects': output.visible_subjects,
        'interim_analysis': output.analysis,
    }
    public = SimtrialPublicObservation(
        observation_id=f'simtrial-{sha256_json(public_material)[:24]}',
        package_version=output.package_version,
        protocol=protocol,
        visible_subjects=output.visible_subjects,
        interim_analysis=output.analysis,
    )
    private = SimtrialPrivateWorld(
        scenario=scenario,
        configuration=configuration,
        seed=output.seed,
        latent_subjects=output.latent_subjects,
    )
    return public, private
