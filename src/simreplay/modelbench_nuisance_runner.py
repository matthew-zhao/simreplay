"""Partner-safe orchestration for the fixed five-pair ModelBench nuisance audit.

The scientific comparison lives in :mod:`modelbench_nuisance_audit`.  This
module supplies the missing controller layer:

* freeze the exact ten feasibility ``O`` records before any extra model call;
* persist the five reviewed pairs and randomized ``R/N`` order as one plan;
* execute each of the twenty added calls once in a fresh Docker-isolated
  workspace without writing nuisance variants to an ordinary result store; and
* assemble a controller-private transcript and a separately shareable,
  aggregate-only receipt.

An attempt directory is created before a model call.  If the controller dies
before its canonical record is written, the directory remains and execution
fails closed instead of silently retrying a possibly paid call.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping, Self

from pydantic import Field, model_validator

from simreplay.canonical import canonical_json_bytes, sha256_file, sha256_json
from simreplay.clinical_action_evaluator import ClinicalEvaluationAdapter
from simreplay.modelbench_clinical import ModelBenchClinicalEpisode
from simreplay.modelbench_feasibility import (
    ModelBenchPartnerFreezeBinding,
    build_modelbench_feasibility_report,
)
from simreplay.modelbench_harness import ModelHarnessAdapter
from simreplay.modelbench_isolation import (
    DockerIsolatedHarnessExecutor,
    DockerIsolationContract,
)
from simreplay.modelbench_nuisance_audit import (
    ModelBenchNuisanceAuditResult,
    PreparedNuisancePair,
    build_nuisance_audit_plan,
    evaluate_nuisance_audit,
    prepare_independent_order_nuisance_pair,
    select_nuisance_base_episode_ids,
    validate_prepared_nuisance_pair,
)
from simreplay.modelbench_nuisance_audit_schema import (
    ModelBenchNuisanceAuditPlan,
    NuisanceInvocationRecord,
    NuisanceReviewerCommitment,
    NuisanceReviewerRole,
    NuisanceVariantKind,
)
from simreplay.modelbench_results import ModelBenchResultStore
from simreplay.modelbench_runner import run_local_modelbench_episode
from simreplay.modelbench_schema import (
    ModelBenchEvaluationRecord,
    ModelBenchNetworkPolicy,
    ModelBenchSuiteManifest,
    ModelBenchSystemSpec,
)
from simreplay.modelbench_suite import GeneratedModelBenchSuite
from simreplay.schema import SHA256_PATTERN, EngineDescriptor, StrictModel

MODELBENCH_NUISANCE_SELECTION_SEED = 2026072604
MODELBENCH_NUISANCE_ORDER_SEED = 2026072605
MODELBENCH_NUISANCE_CONTROLLER_PLAN_FILENAME = 'nuisance-controller-plan.json'
MODELBENCH_NUISANCE_INVOCATIONS_DIRECTORY = 'invocations'
MODELBENCH_NUISANCE_ATTEMPTS_DIRECTORY = 'attempts'
MODELBENCH_NUISANCE_PARTNER_DIRECTORY = 'partner-report'
MODELBENCH_NUISANCE_PRIVATE_DIRECTORY = 'controller-private'
MODELBENCH_NUISANCE_PRIVATE_FILENAME = 'nuisance-audit-private.json'
MODELBENCH_NUISANCE_RECEIPT_FILENAME = 'nuisance-audit-receipt.json'

_CONTROLLER_ENTRIES = frozenset(
    {
        MODELBENCH_NUISANCE_CONTROLLER_PLAN_FILENAME,
        MODELBENCH_NUISANCE_INVOCATIONS_DIRECTORY,
        MODELBENCH_NUISANCE_ATTEMPTS_DIRECTORY,
    }
)
_MAXIMUM_PLAN_BYTES = 8 * 1024 * 1024
_MAXIMUM_INVOCATION_BYTES = 32 * 1024 * 1024


class ModelBenchNuisanceReviewFreeze(StrictModel):
    """Two pre-result reviewer commitments for deterministic pair generation."""

    schema_version: Literal['simreplay.modelbench-nuisance-review-freeze.v0.1'] = (
        'simreplay.modelbench-nuisance-review-freeze.v0.1'
    )
    reviewers: tuple[NuisanceReviewerCommitment, NuisanceReviewerCommitment]

    @model_validator(mode='after')
    def validate_roles(self) -> Self:
        roles = tuple(reviewer.role for reviewer in self.reviewers)
        expected = (
            NuisanceReviewerRole.EVALUATION_OPERATOR,
            NuisanceReviewerRole.TRIAL_METHODOLOGY,
        )
        if roles != expected:
            raise ValueError('nuisance review freeze requires evaluation_operator then trial_methodology_reviewer')
        if len({reviewer.reviewer_identity_sha256 for reviewer in self.reviewers}) != 2:
            raise ValueError('nuisance semantic reviewers must be distinct')
        return self


class NuisanceOriginalRecordBinding(StrictModel):
    """Commitment to one already-budgeted feasibility invocation."""

    system_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    pair_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    base_episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    source_evaluation_record_sha256: str = Field(pattern=SHA256_PATTERN)
    workspace_commitment_sha256: str = Field(pattern=SHA256_PATTERN)


class ModelBenchNuisanceControllerPlan(StrictModel):
    """Private, externally witnessable plan for one partner nuisance audit."""

    schema_version: Literal['simreplay.modelbench-nuisance-controller-plan.v0.1'] = (
        'simreplay.modelbench-nuisance-controller-plan.v0.1'
    )
    audit_plan: ModelBenchNuisanceAuditPlan
    audit_plan_sha256: str = Field(pattern=SHA256_PATTERN)
    partner_freeze_binding_sha256: str = Field(pattern=SHA256_PATTERN)
    feasibility_report_sha256: str = Field(pattern=SHA256_PATTERN)
    engine_descriptor_sha256: str = Field(pattern=SHA256_PATTERN)
    original_records: tuple[NuisanceOriginalRecordBinding, ...] = Field(
        min_length=10,
        max_length=10,
    )
    original_record_set_sha256: str = Field(pattern=SHA256_PATTERN)
    added_invocation_count: Literal[20] = 20
    controller_private: Literal[True] = True
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_commitments(self) -> Self:
        if self.audit_plan_sha256 != sha256_json(self.audit_plan):
            raise ValueError('nuisance controller plan does not bind its audit plan')
        expected_keys = tuple(
            (system.system_id, pair.pair_id, pair.base_episode_id)
            for system in self.audit_plan.systems
            for pair in self.audit_plan.pairs
        )
        actual_keys = tuple(
            (record.system_id, record.pair_id, record.base_episode_id) for record in self.original_records
        )
        if actual_keys != expected_keys:
            raise ValueError('nuisance controller plan does not bind the exact ten O records')
        if len({record.source_evaluation_record_sha256 for record in self.original_records}) != 10:
            raise ValueError('nuisance O evaluation-record commitments must be unique')
        if len({record.workspace_commitment_sha256 for record in self.original_records}) != 10:
            raise ValueError('nuisance O workspace commitments must be unique')
        if self.original_record_set_sha256 != sha256_json(self.original_records):
            raise ValueError('nuisance controller plan original-record set hash does not match')
        return self


class ModelBenchNuisanceStoredInvocation(StrictModel):
    """One private R/N evaluation record and the audit-specific projection."""

    schema_version: Literal['simreplay.modelbench-nuisance-stored-invocation.v0.1'] = (
        'simreplay.modelbench-nuisance-stored-invocation.v0.1'
    )
    controller_plan_sha256: str = Field(pattern=SHA256_PATTERN)
    invocation: NuisanceInvocationRecord
    evaluation_record: ModelBenchEvaluationRecord
    controller_private: Literal[True] = True
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_projection(self) -> Self:
        invocation = self.invocation
        source = self.evaluation_record
        receipt = source.receipt
        if invocation.variant_kind == NuisanceVariantKind.ORIGINAL:
            raise ValueError('stored nuisance invocations contain only fresh R/N calls')
        if source.isolation_receipt is None:
            raise ValueError('fresh nuisance invocations require a Docker isolation receipt')
        checks = (
            (invocation.run_id, receipt.run_id, 'run ID'),
            (invocation.base_episode_id, receipt.episode_id, 'episode ID'),
            (invocation.system_id, receipt.system_id, 'system ID'),
            (invocation.system_spec_sha256, receipt.system_spec_sha256, 'system specification'),
            (invocation.requested_model, receipt.requested_model, 'requested model'),
            (invocation.resolved_model, receipt.resolved_model, 'resolved model'),
            (invocation.public_package_sha256, receipt.public_package_sha256, 'public package'),
            (invocation.clinical_manifest_sha256, receipt.episode_manifest_sha256, 'clinical manifest'),
            (invocation.status, receipt.status, 'run status'),
            (invocation.applied_reward, receipt.applied_reward, 'applied reward'),
            (
                invocation.source_evaluation_record_sha256,
                sha256_json(source),
                'source evaluation record',
            ),
            (
                invocation.workspace_commitment_sha256,
                source.isolation_receipt.plan_sha256,
                'isolated workspace',
            ),
        )
        for actual, expected, label in checks:
            if actual != expected:
                raise ValueError(f'nuisance invocation projection changed its {label}')
        if invocation.action != source.clinical_action or invocation.score != source.clinical_score:
            raise ValueError('nuisance invocation projection changed its action or score')
        return self


@dataclass(frozen=True)
class PreparedModelBenchNuisanceController:
    plan: ModelBenchNuisanceControllerPlan
    pairs: tuple[
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
    ]


@dataclass(frozen=True)
class ModelBenchNuisanceExecutionSummary:
    controller_plan_sha256: str
    recorded_invocation_count: int
    pending_invocation_count: int


def prepare_modelbench_nuisance_controller(
    *,
    audit_id: str,
    suite: GeneratedModelBenchSuite,
    suite_secret_root: bytes,
    engine_descriptor: EngineDescriptor,
    reference: ModelBenchResultStore,
    candidate: ModelBenchResultStore,
    partner_freeze_binding: ModelBenchPartnerFreezeBinding,
    review_freeze: ModelBenchNuisanceReviewFreeze,
) -> PreparedModelBenchNuisanceController:
    """Reconstruct and freeze the exact five pairs and ten prior O records."""

    if sha256_json(suite.manifest) != sha256_json(reference.suite):
        raise ValueError('nuisance private suite does not match the reference result store')
    if sha256_json(suite.manifest) != sha256_json(candidate.suite):
        raise ValueError('nuisance private suite does not match the candidate result store')
    feasibility = build_modelbench_feasibility_report(
        reference,
        candidate,
        partner_freeze_binding=partner_freeze_binding,
    )
    if not feasibility.overall_gate_passed:
        raise ValueError('nuisance audit cannot start before the partner feasibility gate passes')

    feasibility_ids = feasibility.selected_episode_ids
    selected_ids = select_nuisance_base_episode_ids(
        suite.manifest,
        feasibility_ids,
        selection_seed=MODELBENCH_NUISANCE_SELECTION_SEED,
    )
    prepared_items: list[PreparedNuisancePair] = []
    for index, episode_id in enumerate(selected_ids):
        episode = suite.build_episode(
            episode_id,
            engine_descriptor=engine_descriptor,
            suite_secret_root=suite_secret_root,
        )
        if episode.cohort.bundle.manifest.private_bank_commitment_sha256 != next(
            entry.private_bank_commitment_sha256 for entry in suite.manifest.episodes if entry.episode_id == episode_id
        ):
            raise ValueError('nuisance suite cannot reconstruct its private episode bank')
        prepared_items.append(
            prepare_independent_order_nuisance_pair(
                episode.cohort,
                pair_id=f'pair-{index:02d}',
                reviewers=review_freeze.reviewers,
            )
        )
    prepared_pairs = _five_pairs(prepared_items)
    systems = (reference.system, candidate.system)
    audit_plan = build_nuisance_audit_plan(
        audit_id=audit_id,
        suite=suite.manifest,
        feasibility_episode_ids=feasibility_ids,
        prepared_pairs=prepared_pairs,
        systems=systems,
        selection_seed=MODELBENCH_NUISANCE_SELECTION_SEED,
        order_seed=MODELBENCH_NUISANCE_ORDER_SEED,
    )
    original_records = _original_record_bindings(
        audit_plan,
        reference,
        candidate,
    )
    plan = ModelBenchNuisanceControllerPlan(
        audit_plan=audit_plan,
        audit_plan_sha256=sha256_json(audit_plan),
        partner_freeze_binding_sha256=sha256_json(partner_freeze_binding),
        feasibility_report_sha256=sha256_json(feasibility),
        engine_descriptor_sha256=sha256_json(engine_descriptor),
        original_records=original_records,
        original_record_set_sha256=sha256_json(original_records),
    )
    return PreparedModelBenchNuisanceController(plan=plan, pairs=prepared_pairs)


def initialize_modelbench_nuisance_controller(
    controller_directory: Path,
    plan: ModelBenchNuisanceControllerPlan,
) -> Path:
    """Create an owner-only controller root and write the immutable plan once."""

    root = _absolute_path(controller_directory, label='nuisance controller directory')
    _create_empty_owned_directory(root, mode=0o700, label='nuisance controller directory')
    try:
        (root / MODELBENCH_NUISANCE_INVOCATIONS_DIRECTORY).mkdir(mode=0o700)
        (root / MODELBENCH_NUISANCE_ATTEMPTS_DIRECTORY).mkdir(mode=0o700)
        path = root / MODELBENCH_NUISANCE_CONTROLLER_PLAN_FILENAME
        _write_exclusive(path, canonical_json_bytes(plan) + b'\n', mode=0o400)
    except Exception:
        # Preserve a partially created root for forensic inspection.  Reusing
        # it is forbidden by the empty-root check.
        raise
    _validate_controller_root(root)
    return path


def load_modelbench_nuisance_controller_plan(
    controller_directory: Path,
) -> ModelBenchNuisanceControllerPlan:
    root = _absolute_path(controller_directory, label='nuisance controller directory')
    _validate_controller_root(root)
    payload = _read_regular_file(
        root / MODELBENCH_NUISANCE_CONTROLLER_PLAN_FILENAME,
        maximum_bytes=_MAXIMUM_PLAN_BYTES,
        require_read_only=True,
    )
    try:
        plan = ModelBenchNuisanceControllerPlan.model_validate_json(payload)
    except Exception as error:
        raise ValueError('invalid nuisance controller plan') from error
    if payload != canonical_json_bytes(plan) + b'\n':
        raise ValueError('nuisance controller plan is not canonical')
    return plan


def execute_modelbench_nuisance_controller(
    *,
    controller_directory: Path,
    prepared: PreparedModelBenchNuisanceController,
    suite: GeneratedModelBenchSuite,
    systems: tuple[ModelBenchSystemSpec, ModelBenchSystemSpec],
    harnesses: Mapping[str, ModelHarnessAdapter],
    isolation_contracts: Mapping[str, DockerIsolationContract],
    docker_executable: Path,
    evaluator_adapter: ClinicalEvaluationAdapter,
    suite_secret_root: bytes,
) -> ModelBenchNuisanceExecutionSummary:
    """Execute each missing R/N once in its committed randomized order."""

    root = _absolute_path(controller_directory, label='nuisance controller directory')
    persisted = load_modelbench_nuisance_controller_plan(root)
    if sha256_json(persisted) != sha256_json(prepared.plan):
        raise ValueError('active nuisance inputs do not reconstruct the persisted controller plan')
    _validate_active_nuisance_context(
        persisted,
        prepared=prepared,
        suite=suite,
        systems=systems,
    )
    plan_sha256 = sha256_json(persisted)
    systems_by_id = {system.system_id: system for system in systems}
    if len(systems_by_id) != 2:
        raise ValueError('nuisance execution requires exactly two distinct systems')
    if set(systems_by_id) != {binding.system_id for binding in persisted.audit_plan.systems}:
        raise ValueError('active nuisance systems do not match the controller plan')
    if set(harnesses) != set(systems_by_id) or set(isolation_contracts) != set(systems_by_id):
        raise ValueError('nuisance harness and isolation mappings must cover both systems exactly')
    docker = _validate_trusted_docker(docker_executable, tuple(systems_by_id.values()))
    worker_environments: dict[str, dict[str, str]] = {}
    for system_id, system in systems_by_id.items():
        contract = isolation_contracts[system_id]
        _validate_isolation_contract(system, contract)
        missing = sorted(name for name in contract.worker_environment_names if name not in os.environ)
        if missing:
            raise ValueError(f'nuisance worker environment variables are unset: {missing}')
        worker_environments[system_id] = {name: os.environ[name] for name in contract.worker_environment_names}
    prepared_by_id = {pair.evidence.commitment.pair_id: pair for pair in prepared.pairs}

    existing = _load_stored_invocations(root, persisted)
    _validate_stored_invocations_against_context(
        existing,
        plan=persisted.audit_plan,
        pairs=prepared.pairs,
        suite=suite,
        systems=systems,
    )
    existing_keys = {
        (
            item.invocation.system_id,
            item.invocation.pair_id,
            item.invocation.variant_kind,
        )
        for item in existing
    }
    for order in persisted.audit_plan.execution_orders:
        system = systems_by_id[order.system_id]
        contract = isolation_contracts[order.system_id]
        harness = harnesses[order.system_id]
        pair = prepared_by_id[order.pair_id]
        for sequence, variant in enumerate(order.order):
            key = (order.system_id, order.pair_id, variant)
            if key in existing_keys:
                continue
            attempt_slug = _attempt_slug(order.system_id, order.pair_id, sequence, variant)
            attempt_root = root / MODELBENCH_NUISANCE_ATTEMPTS_DIRECTORY / attempt_slug
            try:
                attempt_root.mkdir(mode=0o700)
            except FileExistsError as error:
                raise RuntimeError(
                    'nuisance attempt exists without a completed record; do not retry it without forensic adjudication'
                ) from error
            _fsync_directory(
                root / MODELBENCH_NUISANCE_ATTEMPTS_DIRECTORY,
                label='nuisance attempts directory',
            )
            workspace = attempt_root / 'workspace'
            cohort = pair.original_cohort if variant == NuisanceVariantKind.EXACT_REPEAT else pair.nuisance_cohort
            episode = ModelBenchClinicalEpisode(
                spec=suite.spec_for_episode(pair.evidence.commitment.base_episode_id),
                anchor=suite.build_episode(
                    pair.evidence.commitment.base_episode_id,
                    engine_descriptor=cohort.bundle.engine_descriptor,
                    suite_secret_root=suite_secret_root,
                ).anchor,
                cohort=cohort,
            )
            episode.validate_integrity()
            active_suite = (
                suite if variant == NuisanceVariantKind.EXACT_REPEAT else _suite_with_nuisance_entry(suite, pair)
            )
            executor = DockerIsolatedHarnessExecutor(
                contract,
                docker_executable=docker,
                worker_environment=worker_environments[order.system_id],
            )
            run_id = 'nuisance-' + sha256_json(
                {
                    'controller_plan_sha256': plan_sha256,
                    'system_id': order.system_id,
                    'pair_id': order.pair_id,
                    'variant': variant,
                }
            )
            result = run_local_modelbench_episode(
                suite=active_suite,
                episode=episode,
                system=system,
                harness=harness,
                evaluator_adapter=evaluator_adapter,
                workspace=workspace,
                harness_executor=executor,
                run_id_override=run_id,
            )
            evaluation_record = result.to_evaluation_record()
            evaluation_record.validate_against(active_suite.manifest, system)
            invocation = _project_evaluation_record(
                plan=persisted.audit_plan,
                pair=pair,
                system=system,
                evaluation_record=evaluation_record,
                variant=variant,
                execution_sequence=sequence,
            )
            stored = ModelBenchNuisanceStoredInvocation(
                controller_plan_sha256=plan_sha256,
                invocation=invocation,
                evaluation_record=evaluation_record,
            )
            record_path = (
                root
                / MODELBENCH_NUISANCE_INVOCATIONS_DIRECTORY
                / _invocation_filename(order.system_id, order.pair_id, sequence, variant)
            )
            _write_exclusive(record_path, canonical_json_bytes(stored) + b'\n', mode=0o400)
            existing_keys.add(key)

    records = _load_stored_invocations(root, persisted)
    _validate_stored_invocations_against_context(
        records,
        plan=persisted.audit_plan,
        pairs=prepared.pairs,
        suite=suite,
        systems=systems,
    )
    return ModelBenchNuisanceExecutionSummary(
        controller_plan_sha256=plan_sha256,
        recorded_invocation_count=len(records),
        pending_invocation_count=20 - len(records),
    )


def assemble_modelbench_nuisance_audit(
    *,
    controller_directory: Path,
    output_directory: Path,
    prepared: PreparedModelBenchNuisanceController,
    reference: ModelBenchResultStore,
    candidate: ModelBenchResultStore,
) -> tuple[ModelBenchNuisanceAuditResult, Path, Path]:
    """Validate exact O/R/N coverage and emit separated private/public outputs."""

    root = _absolute_path(controller_directory, label='nuisance controller directory')
    persisted = load_modelbench_nuisance_controller_plan(root)
    if sha256_json(persisted) != sha256_json(prepared.plan):
        raise ValueError('active nuisance inputs do not reconstruct the persisted controller plan')
    if sha256_json(reference.suite) != persisted.audit_plan.suite_manifest_sha256:
        raise ValueError('active nuisance source suite does not match the controller plan')
    if sha256_json(candidate.suite) != persisted.audit_plan.suite_manifest_sha256:
        raise ValueError('active nuisance candidate suite does not match the controller plan')
    source_suite = GeneratedModelBenchSuite(
        manifest=reference.suite,
        episode_specs=(),
    )
    _validate_active_nuisance_context(
        persisted,
        prepared=prepared,
        suite=source_suite,
        systems=(reference.system, candidate.system),
    )
    active_original_bindings = _original_record_bindings(
        persisted.audit_plan,
        reference,
        candidate,
    )
    if active_original_bindings != persisted.original_records:
        raise ValueError('active nuisance O records do not match the frozen controller plan')
    stored = _load_stored_invocations(root, persisted)
    if len(stored) != 20:
        raise ValueError('nuisance audit assembly requires all twenty fresh R/N invocations')
    _validate_stored_invocations_against_context(
        stored,
        plan=persisted.audit_plan,
        pairs=prepared.pairs,
        suite=source_suite,
        systems=(reference.system, candidate.system),
    )
    originals = _original_invocations(
        persisted.audit_plan,
        prepared.pairs,
        reference,
        candidate,
    )
    invocations = tuple(originals) + tuple(item.invocation for item in stored)
    result = evaluate_nuisance_audit(
        plan=persisted.audit_plan,
        private_pairs=prepared.pairs,
        systems=(reference.system, candidate.system),
        invocations=invocations,
    )
    private_path, receipt_path = _emit_separated_outputs(output_directory, result)
    return result, private_path, receipt_path


def _original_record_bindings(
    plan: ModelBenchNuisanceAuditPlan,
    reference: ModelBenchResultStore,
    candidate: ModelBenchResultStore,
) -> tuple[NuisanceOriginalRecordBinding, ...]:
    stores = {store.system.system_id: store for store in (reference, candidate)}
    by_system_episode = {
        (store.system.system_id, record.receipt.episode_id): record
        for store in stores.values()
        for record in store.load_records()
    }
    bindings: list[NuisanceOriginalRecordBinding] = []
    for system in plan.systems:
        for pair in plan.pairs:
            try:
                record = by_system_episode[(system.system_id, pair.base_episode_id)]
            except KeyError as error:
                raise ValueError('nuisance audit is missing a frozen feasibility O record') from error
            if record.isolation_receipt is None:
                raise ValueError('nuisance feasibility O records require Docker isolation receipts')
            bindings.append(
                NuisanceOriginalRecordBinding(
                    system_id=system.system_id,
                    pair_id=pair.pair_id,
                    base_episode_id=pair.base_episode_id,
                    source_evaluation_record_sha256=sha256_json(record),
                    workspace_commitment_sha256=record.isolation_receipt.plan_sha256,
                )
            )
    return tuple(bindings)


def _original_invocations(
    plan: ModelBenchNuisanceAuditPlan,
    pairs: tuple[
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
    ],
    reference: ModelBenchResultStore,
    candidate: ModelBenchResultStore,
) -> tuple[NuisanceInvocationRecord, ...]:
    stores = {store.system.system_id: store for store in (reference, candidate)}
    records = {
        (store.system.system_id, record.receipt.episode_id): record
        for store in stores.values()
        for record in store.load_records()
    }
    pairs_by_id = {pair.evidence.commitment.pair_id: pair for pair in pairs}
    projected: list[NuisanceInvocationRecord] = []
    for system_binding in plan.systems:
        system = stores[system_binding.system_id].system
        for pair_commitment in plan.pairs:
            record = records[(system.system_id, pair_commitment.base_episode_id)]
            projected.append(
                _project_evaluation_record(
                    plan=plan,
                    pair=pairs_by_id[pair_commitment.pair_id],
                    system=system,
                    evaluation_record=record,
                    variant=NuisanceVariantKind.ORIGINAL,
                    execution_sequence=None,
                )
            )
    return tuple(projected)


def _project_evaluation_record(
    *,
    plan: ModelBenchNuisanceAuditPlan,
    pair: PreparedNuisancePair,
    system: ModelBenchSystemSpec,
    evaluation_record: ModelBenchEvaluationRecord,
    variant: NuisanceVariantKind,
    execution_sequence: int | None,
) -> NuisanceInvocationRecord:
    receipt = evaluation_record.receipt
    isolation = evaluation_record.isolation_receipt
    if isolation is None:
        raise ValueError('nuisance invocation requires a Docker isolation receipt')
    commitment = pair.evidence.commitment
    observation_sha256 = (
        commitment.nuisance_observation_sha256
        if variant == NuisanceVariantKind.NUISANCE
        else commitment.original_observation_sha256
    )
    return NuisanceInvocationRecord(
        audit_id=plan.audit_id,
        pair_id=commitment.pair_id,
        base_episode_id=commitment.base_episode_id,
        system_id=system.system_id,
        system_spec_sha256=sha256_json(system),
        requested_model=receipt.requested_model,
        resolved_model=receipt.resolved_model,
        variant_kind=variant,
        execution_sequence=execution_sequence,
        run_id=receipt.run_id,
        workspace_commitment_sha256=isolation.plan_sha256,
        source_evaluation_record_sha256=sha256_json(evaluation_record),
        public_package_sha256=receipt.public_package_sha256,
        clinical_manifest_sha256=receipt.episode_manifest_sha256,
        observation_sha256=observation_sha256,
        private_bank_commitment_sha256=commitment.private_bank_commitment_sha256,
        status=receipt.status,
        schema_valid=evaluation_record.clinical_action is not None,
        action_sha256=(
            sha256_json(evaluation_record.clinical_action) if evaluation_record.clinical_action is not None else None
        ),
        action=evaluation_record.clinical_action,
        score_sha256=(
            sha256_json(evaluation_record.clinical_score) if evaluation_record.clinical_score is not None else None
        ),
        score=evaluation_record.clinical_score,
        applied_reward=receipt.applied_reward,
    )


def _suite_with_nuisance_entry(
    suite: GeneratedModelBenchSuite,
    pair: PreparedNuisancePair,
) -> GeneratedModelBenchSuite:
    commitment = pair.evidence.commitment
    entries = tuple(
        entry.model_copy(
            update={
                'clinical_manifest_sha256': commitment.nuisance_clinical_manifest_sha256,
                'public_package_sha256': commitment.nuisance_public_package_sha256,
            }
        )
        if entry.episode_id == commitment.base_episode_id
        else entry
        for entry in suite.manifest.episodes
    )
    manifest_payload = suite.manifest.model_dump(mode='python')
    manifest_payload['episodes'] = entries
    manifest = ModelBenchSuiteManifest.model_validate(manifest_payload)
    return GeneratedModelBenchSuite(
        manifest=manifest,
        episode_specs=suite.episode_specs,
    )


def _validate_active_nuisance_context(
    persisted: ModelBenchNuisanceControllerPlan,
    *,
    prepared: PreparedModelBenchNuisanceController,
    suite: GeneratedModelBenchSuite,
    systems: tuple[ModelBenchSystemSpec, ModelBenchSystemSpec],
) -> None:
    if sha256_json(suite.manifest) != persisted.audit_plan.suite_manifest_sha256:
        raise ValueError('active nuisance suite does not match the frozen controller plan')
    systems_by_id = {system.system_id: system for system in systems}
    if len(systems_by_id) != 2:
        raise ValueError('active nuisance context requires two distinct systems')
    for binding in persisted.audit_plan.systems:
        system = systems_by_id.get(binding.system_id)
        if system is None or sha256_json(system) != binding.system_spec_sha256:
            raise ValueError('active nuisance system does not match its frozen specification')
    pairs_by_id = {pair.evidence.commitment.pair_id: pair for pair in prepared.pairs}
    if len(pairs_by_id) != 5:
        raise ValueError('active nuisance context requires five distinct prepared pairs')
    for commitment in persisted.audit_plan.pairs:
        pair = pairs_by_id.get(commitment.pair_id)
        if pair is None:
            raise ValueError('active nuisance pair is missing from the frozen controller plan')
        validate_prepared_nuisance_pair(pair)
        if pair.evidence.commitment.pair_sha256 != commitment.pair_sha256:
            raise ValueError('active nuisance pair does not match its frozen commitment')


def _validate_stored_invocations_against_context(
    stored: tuple[ModelBenchNuisanceStoredInvocation, ...],
    *,
    plan: ModelBenchNuisanceAuditPlan,
    pairs: tuple[
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
        PreparedNuisancePair,
    ],
    suite: GeneratedModelBenchSuite,
    systems: tuple[ModelBenchSystemSpec, ModelBenchSystemSpec],
) -> None:
    pairs_by_id = {pair.evidence.commitment.pair_id: pair for pair in pairs}
    systems_by_id = {system.system_id: system for system in systems}
    for item in stored:
        invocation = item.invocation
        pair = pairs_by_id[invocation.pair_id]
        system = systems_by_id[invocation.system_id]
        active_suite = (
            suite
            if invocation.variant_kind == NuisanceVariantKind.EXACT_REPEAT
            else _suite_with_nuisance_entry(suite, pair)
        )
        item.evaluation_record.validate_against(active_suite.manifest, system)
        projected = _project_evaluation_record(
            plan=plan,
            pair=pair,
            system=system,
            evaluation_record=item.evaluation_record,
            variant=invocation.variant_kind,
            execution_sequence=invocation.execution_sequence,
        )
        if projected != invocation:
            raise ValueError('stored nuisance invocation does not match its frozen pair context')


def _load_stored_invocations(
    root: Path,
    plan: ModelBenchNuisanceControllerPlan,
) -> tuple[ModelBenchNuisanceStoredInvocation, ...]:
    directory = root / MODELBENCH_NUISANCE_INVOCATIONS_DIRECTORY
    _validate_owned_directory(directory, label='nuisance invocation directory')
    allowed = {
        _invocation_filename(order.system_id, order.pair_id, sequence, variant)
        for order in plan.audit_plan.execution_orders
        for sequence, variant in enumerate(order.order)
    }
    actual = {path.name for path in directory.iterdir()}
    unexpected = actual.difference(allowed)
    if unexpected:
        raise ValueError(f'nuisance invocation directory has unexpected entries: {sorted(unexpected)!r}')
    attempts_directory = root / MODELBENCH_NUISANCE_ATTEMPTS_DIRECTORY
    allowed_attempts = {
        _attempt_slug(order.system_id, order.pair_id, sequence, variant)
        for order in plan.audit_plan.execution_orders
        for sequence, variant in enumerate(order.order)
    }
    actual_attempts = {path.name for path in attempts_directory.iterdir()}
    unexpected_attempts = actual_attempts.difference(allowed_attempts)
    if unexpected_attempts:
        raise ValueError(f'nuisance attempts directory has unexpected entries: {sorted(unexpected_attempts)!r}')
    for name in actual_attempts:
        _validate_owned_directory(
            attempts_directory / name,
            label='nuisance attempt directory',
        )
    loaded: list[ModelBenchNuisanceStoredInvocation] = []
    for order in plan.audit_plan.execution_orders:
        for sequence, variant in enumerate(order.order):
            filename = _invocation_filename(order.system_id, order.pair_id, sequence, variant)
            if filename not in actual:
                continue
            payload = _read_regular_file(
                directory / filename,
                maximum_bytes=_MAXIMUM_INVOCATION_BYTES,
                require_read_only=True,
            )
            try:
                stored = ModelBenchNuisanceStoredInvocation.model_validate_json(payload)
            except Exception as error:
                raise ValueError(f'invalid nuisance invocation record: {filename}') from error
            if payload != canonical_json_bytes(stored) + b'\n':
                raise ValueError(f'non-canonical nuisance invocation record: {filename}')
            if stored.controller_plan_sha256 != sha256_json(plan):
                raise ValueError('nuisance invocation belongs to another controller plan')
            invocation = stored.invocation
            if (
                invocation.system_id != order.system_id
                or invocation.pair_id != order.pair_id
                or invocation.variant_kind != variant
                or invocation.execution_sequence != sequence
            ):
                raise ValueError('nuisance invocation filename or randomized order was substituted')
            attempt = (
                root
                / MODELBENCH_NUISANCE_ATTEMPTS_DIRECTORY
                / _attempt_slug(order.system_id, order.pair_id, sequence, variant)
            )
            _validate_owned_directory(attempt, label='nuisance attempt directory')
            loaded.append(stored)
    return tuple(loaded)


def _validate_isolation_contract(
    system: ModelBenchSystemSpec,
    contract: DockerIsolationContract,
) -> None:
    if system.network_policy != ModelBenchNetworkPolicy.ALLOWLISTED:
        raise ValueError('partner nuisance execution requires allowlisted systems')
    if system.environment_artifact_sha256 != contract.contract_sha256:
        raise ValueError('nuisance isolation contract does not match the frozen system')
    if system.executable != contract.container_executable:
        raise ValueError('nuisance isolation executable does not match the frozen system')


def _validate_trusted_docker(
    docker_executable: Path,
    systems: tuple[ModelBenchSystemSpec, ...],
) -> Path:
    docker = _absolute_path(docker_executable, label='trusted Docker executable')
    if docker.is_symlink() or not docker.is_file():
        raise ValueError('trusted Docker executable must be a regular non-symlink file')
    digest = sha256_file(docker)
    if any(system.isolation_controller_executable_sha256 != digest for system in systems):
        raise ValueError('trusted Docker executable does not match both frozen systems')
    return docker


def _emit_separated_outputs(
    output_directory: Path,
    result: ModelBenchNuisanceAuditResult,
) -> tuple[Path, Path]:
    root = _absolute_path(output_directory, label='nuisance output directory')
    _create_empty_owned_directory(root, mode=0o700, label='nuisance output directory')
    private_directory = root / MODELBENCH_NUISANCE_PRIVATE_DIRECTORY
    partner_directory = root / MODELBENCH_NUISANCE_PARTNER_DIRECTORY
    private_directory.mkdir(mode=0o700)
    partner_directory.mkdir(mode=0o755)
    private_path = private_directory / MODELBENCH_NUISANCE_PRIVATE_FILENAME
    receipt_path = partner_directory / MODELBENCH_NUISANCE_RECEIPT_FILENAME
    _write_exclusive(
        private_path,
        canonical_json_bytes(result.private_transcript) + b'\n',
        mode=0o400,
    )
    _write_exclusive(
        receipt_path,
        canonical_json_bytes(result.redacted_receipt) + b'\n',
        mode=0o444,
    )
    return private_path, receipt_path


def _validate_controller_root(root: Path) -> None:
    _validate_owned_directory(root, label='nuisance controller directory')
    entries = frozenset(path.name for path in root.iterdir())
    if entries != _CONTROLLER_ENTRIES:
        raise ValueError('nuisance controller directory has a non-canonical entry set')
    _validate_owned_directory(
        root / MODELBENCH_NUISANCE_INVOCATIONS_DIRECTORY,
        label='nuisance invocation directory',
    )
    _validate_owned_directory(
        root / MODELBENCH_NUISANCE_ATTEMPTS_DIRECTORY,
        label='nuisance attempts directory',
    )


def _create_empty_owned_directory(
    path: Path,
    *,
    mode: int,
    label: str,
) -> None:
    parent_fd = _open_absolute_directory_no_follow(path.parent, label=f'{label} parent')
    directory_fd: int | None = None
    try:
        flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        try:
            os.mkdir(path.name, mode=mode, dir_fd=parent_fd)
        except FileExistsError:
            pass
        try:
            directory_fd = os.open(path.name, flags, dir_fd=parent_fd)
        except OSError as error:
            raise ValueError(f'{label} must be a real directory') from error
        _validate_directory_descriptor(directory_fd, label=label)
        if os.listdir(directory_fd):
            raise ValueError(f'{label} must be empty')
        os.fchmod(directory_fd, mode)
    finally:
        if directory_fd is not None:
            os.close(directory_fd)
        os.close(parent_fd)


def _validate_owned_directory(path: Path, *, label: str) -> None:
    descriptor: int | None = None
    try:
        descriptor = _open_absolute_directory_no_follow(path, label=label)
    except OSError as error:
        raise ValueError(f'{label} must be a real directory') from error
    try:
        _validate_directory_descriptor(descriptor, label=label)
    finally:
        os.close(descriptor)


def _validate_directory_descriptor(descriptor: int, *, label: str) -> None:
    metadata = os.fstat(descriptor)
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError(f'{label} must be a directory')
    if hasattr(os, 'geteuid') and metadata.st_uid != os.geteuid():
        raise PermissionError(f'{label} must be owned by the current user')
    if metadata.st_mode & 0o022:
        raise ValueError(f'{label} cannot be group/world-writable')


def _open_absolute_directory_no_follow(path: Path, *, label: str) -> int:
    absolute = Path(os.path.abspath(path))
    descriptor = os.open(
        '/',
        os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_CLOEXEC', 0),
    )
    try:
        for component in absolute.parts[1:]:
            child = os.open(
                component,
                os.O_RDONLY
                | getattr(os, 'O_DIRECTORY', 0)
                | getattr(os, 'O_NOFOLLOW', 0)
                | getattr(os, 'O_CLOEXEC', 0),
                dir_fd=descriptor,
            )
            os.close(descriptor)
            descriptor = child
        return descriptor
    except Exception as error:
        os.close(descriptor)
        raise ValueError(f'{label} must contain only real directories') from error


def _fsync_directory(path: Path, *, label: str) -> None:
    descriptor = _open_absolute_directory_no_follow(path, label=label)
    try:
        _validate_directory_descriptor(descriptor, label=label)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _read_regular_file(
    path: Path,
    *,
    maximum_bytes: int,
    require_read_only: bool,
) -> bytes:
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise ValueError(f'nuisance controller file must be a real file: {path.name}') from error
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f'nuisance controller file must be regular: {path.name}')
        if hasattr(os, 'geteuid') and metadata.st_uid != os.geteuid():
            raise PermissionError(f'nuisance controller file must be owner-controlled: {path.name}')
        if require_read_only and metadata.st_mode & 0o222:
            raise ValueError(f'nuisance controller file must be read-only: {path.name}')
        if metadata.st_size > maximum_bytes:
            raise ValueError(f'nuisance controller file exceeds its size limit: {path.name}')
        chunks: list[bytes] = []
        remaining = maximum_bytes + 1
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b''.join(chunks)
        if len(payload) > maximum_bytes:
            raise ValueError(f'nuisance controller file exceeds its size limit: {path.name}')
        return payload
    finally:
        os.close(descriptor)


def _write_exclusive(path: Path, payload: bytes, *, mode: int) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        offset = 0
        while offset < len(payload):
            written = os.write(descriptor, payload[offset:])
            if written <= 0:  # pragma: no cover - defensive OS contract check
                raise OSError('short write while persisting nuisance controller artifact')
            offset += written
        os.fsync(descriptor)
        os.fchmod(descriptor, mode)
    finally:
        os.close(descriptor)


def _absolute_path(path: Path, *, label: str) -> Path:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        raise ValueError(f'{label} must be absolute')
    normalized = Path(os.path.abspath(candidate))
    if candidate != normalized or normalized == Path('/'):
        raise ValueError(f'{label} must be a normalized non-root path')
    return normalized


def _attempt_slug(
    system_id: str,
    pair_id: str,
    sequence: int,
    variant: NuisanceVariantKind,
) -> str:
    return 'nuisance-' + sha256_json(
        {
            'system_id': system_id,
            'pair_id': pair_id,
            'sequence': sequence,
            'variant': variant,
        }
    )


def _invocation_filename(
    system_id: str,
    pair_id: str,
    sequence: int,
    variant: NuisanceVariantKind,
) -> str:
    return f'{_attempt_slug(system_id, pair_id, sequence, variant)}.json'


def _five_pairs(
    values: list[PreparedNuisancePair],
) -> tuple[
    PreparedNuisancePair,
    PreparedNuisancePair,
    PreparedNuisancePair,
    PreparedNuisancePair,
    PreparedNuisancePair,
]:
    if len(values) != 5:
        raise ValueError('nuisance controller requires exactly five prepared pairs')
    return (values[0], values[1], values[2], values[3], values[4])
