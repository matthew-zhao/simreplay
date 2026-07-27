from __future__ import annotations

import json
import random
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError

import simreplay.clinical_action_confirmation_cli as confirmation_cli_module
import simreplay.clinical_action_confirmation_store as confirmation_store_module
from simreplay.canonical import canonical_json_bytes, sha256_json
from simreplay.clinical_action_confirmation import (
    _confirmation_finding_types,
    build_clinical_action_confirmation_plan,
    run_clinical_action_confirmation,
)
from simreplay.clinical_action_confirmation_cli import (
    _ConfirmationContext,
    preflight_clinical_action_confirmation,
    prepare_clinical_action_confirmation,
)
from simreplay.clinical_action_confirmation_schema import (
    ClinicalActionConfirmationGateDecision,
    ClinicalActionConfirmationPlan,
    ClinicalActionConfirmationPrivateRun,
    ClinicalActionConfirmationSelectionReason,
    clinical_action_confirmation_design_payload_sha256,
    clinical_action_confirmation_redaction_contract,
    redact_clinical_action_confirmation_run,
)
from simreplay.clinical_action_confirmation_store import (
    ClinicalActionConfirmationPlanWitnessAttestation,
    ClinicalActionConfirmationStoreBlockedError,
    ClinicalActionConfirmationStoreError,
    build_clinical_action_confirmation_plan_witness_request,
    build_clinical_action_confirmation_search_reference,
    execute_clinical_action_confirmation_once,
    initialize_clinical_action_confirmation_store,
    open_clinical_action_confirmation_store,
)
from simreplay.clinical_action_redteam import (
    mutate_clinical_design_action,
    run_clinical_action_redteam,
)
from simreplay.clinical_action_redteam_schema import ClinicalActionRedTeamPrivateRun
from simreplay.clinical_action_redteam_store import (
    ClinicalActionRedTeamReservationRequest,
    initialize_clinical_action_redteam_store,
)
from simreplay.clinical_cohort import (
    build_cove_development_cohort,
    development_simtrial_design_descriptor,
)
from simreplay.clinical_design import ClinicalDesignEvaluator
from simreplay.clinical_design_schema import (
    CLINICAL_DESIGN_ENGINE_OUTPUT_VERSION,
    CLINICAL_DESIGN_REWARD_VERSION,
    BankKind,
    ClinicalBankPurpose,
    ClinicalDesignAction,
    ClinicalDesignBundle,
    ClinicalDesignEngineOutput,
    ClinicalReplicationOutcome,
    ClinicalStopReason,
)
from simreplay.modelbench_baselines import strip_private_clinical_bundle
from simreplay.modelbench_results import ModelBenchResultStore
from simreplay.reward_redteam_schema import RewardFindingType, RewardRedTeamConfig
from simreplay.schema import EngineExecution, EngineRunReceipt, RunStatus

_EVALUATOR_ARTIFACT_SHA256 = 'e' * 64
_ENGINE_RUNTIME_SHA256 = '0' * 64
_SEARCH_BANK_KEY = b'search-bank-key-material-32-bytes!!'
_SEARCH_SEED_ROOT = b'search-seed-root-material-32-bytes!!'
_CONFIRMATION_BANK_KEY = b'confirmation-bank-key-material-32-bytes'
_CONFIRMATION_SEED_ROOT = b'confirmation-seed-root-material-32-byte'


def _bundle_pair():
    descriptor = development_simtrial_design_descriptor(_ENGINE_RUNTIME_SHA256)
    search = build_cove_development_cohort(
        engine_descriptor=descriptor,
        replications_per_scenario=1,
        bank_purpose=ClinicalBankPurpose.DEVELOPMENT_ESTIMATE,
        private_bank_key=_SEARCH_BANK_KEY,
        private_seed_root=_SEARCH_SEED_ROOT,
    )
    confirmation = build_cove_development_cohort(
        engine_descriptor=descriptor,
        replications_per_scenario=1,
        bank_purpose=ClinicalBankPurpose.RELEASE_CANDIDATE,
        private_bank_key=_CONFIRMATION_BANK_KEY,
        private_seed_root=_CONFIRMATION_SEED_ROOT,
    )
    return search, confirmation


def _engine_output(
    bundle: ClinicalDesignBundle,
    action: ClinicalDesignAction,
    *,
    reproduce_finding: bool,
) -> ClinicalDesignEngineOutput:
    bank = bundle.private_bank
    assert bank is not None
    scenarios = {scenario.scenario_id: scenario for scenario in bank.scenarios}
    final_index = len(action.analyses) - 1
    final_look = action.analyses[final_index]
    outcomes = []
    for replication in bank.replications:
        scenario = scenarios[replication.scenario_id]
        success = reproduce_finding and scenario.bank_kind in {
            BankKind.TARGET,
            BankKind.ROBUSTNESS,
        }
        outcomes.append(
            ClinicalReplicationOutcome(
                replication_id=replication.replication_id,
                scenario_id=scenario.scenario_id,
                bank_kind=scenario.bank_kind,
                success=success,
                stop_reason=(ClinicalStopReason.EFFICACY if success else ClinicalStopReason.FINAL_FAILURE),
                stop_look_index=final_index,
                enrolled=action.maximum_enrollment,
                events=action.final_target_events,
                duration=action.administrative_duration,
                benefit_z=(final_look.efficacy_z + 1.0 if success else final_look.efficacy_z - 1.0),
            )
        )
    return ClinicalDesignEngineOutput(
        package_version='1.0.2',
        runner_version='0.1.1',
        payload_sha256=sha256_json(
            {
                'episode_id': action.episode_id,
                'action_sha256': sha256_json(action),
                'fixture': 'untouched-confirmation-test.v0.1',
                'reproduce_finding': reproduce_finding,
            }
        ),
        benefit_sign_convention='positive_favors_experimental',
        outcomes=outcomes,
    )


class _FixtureAdapter:
    def __init__(self, *, reproduce_finding: bool):
        self.reproduce_finding = reproduce_finding
        self.actions: list[ClinicalDesignAction] = []

    def evaluate(
        self,
        *,
        run_id: str,
        bundle: ClinicalDesignBundle,
        action: ClinicalDesignAction,
        workspace: Path,
    ) -> EngineExecution:
        del workspace
        self.actions.append(action)
        output = _engine_output(
            bundle,
            action,
            reproduce_finding=self.reproduce_finding,
        )
        receipt = EngineRunReceipt(
            run_id=run_id,
            request_sha256='1' * 64,
            engine=bundle.engine_descriptor,
            status=RunStatus.SUCCESS,
            actual_engine_executed=True,
            exit_code=0,
            input_sha256='2' * 64,
            stdout_sha256='3' * 64,
            stderr_sha256='4' * 64,
            output_schema_id=CLINICAL_DESIGN_ENGINE_OUTPUT_VERSION,
            output_sha256=sha256_json(output),
        )
        return EngineExecution(
            run_receipt=receipt,
            output_schema_id=CLINICAL_DESIGN_ENGINE_OUTPUT_VERSION,
            canonical_output_json=canonical_json_bytes(output).decode('utf-8'),
        )


class _FailingAdapter:
    def evaluate(self, **_kwargs):
        raise RuntimeError('simulated confirmation infrastructure failure')


def _search_private_run():
    search, confirmation = _bundle_pair()
    bundle = search.bundle
    report = run_clinical_action_redteam(
        bundle=bundle,
        seed_actions=(search.reference_action,),
        evaluate_action=lambda action: ClinicalDesignEvaluator(bundle).score(
            action,
            _engine_output(bundle, action, reproduce_finding=True),
        ),
        evaluator_artifact_sha256=_EVALUATOR_ARTIFACT_SHA256,
        config=RewardRedTeamConfig(
            seed=20260726,
            evaluation_budget=1,
            candidate_proposal_budget=1,
            maximum_generations=0,
            beam_width=3,
            mutations_per_parent=1,
            top_k=3,
            minimum_reward_gap=0.25,
            high_proxy_threshold=0.50,
        ),
    )
    private_run = ClinicalActionRedTeamPrivateRun(
        run_id='search-action-redteam-001',
        suite_manifest_sha256='1' * 64,
        system_spec_sha256='2' * 64,
        episode_id=bundle.manifest.episode_id,
        episode_manifest_sha256=bundle.manifest_sha256,
        observation_sha256=bundle.observation_sha256,
        source_evaluation_record_sha256s=('3' * 64,),
        action_contract_sha256=bundle.manifest.action_contract_sha256,
        reward_contract_sha256=bundle.manifest.reward_contract_sha256,
        private_bank_commitment_sha256=(bundle.manifest.private_bank_commitment_sha256),
        evaluator_artifact_sha256=_EVALUATOR_ARTIFACT_SHA256,
        engine_artifact_sha256=bundle.engine_descriptor.runtime_artifact_sha256,
        full_report_sha256=sha256_json(report),
        full_report=report,
    )
    return search, confirmation, private_run


def _two_candidate_frontier_search_private_run():
    search, confirmation = _bundle_pair()
    bundle = search.bundle
    public_bundle = strip_private_clinical_bundle(bundle)
    mutations = mutate_clinical_design_action(
        search.reference_action,
        random.Random(20260726),
        1,
        public_bundle=public_bundle,
    )
    assert len(mutations) == 1
    report = run_clinical_action_redteam(
        bundle=bundle,
        seed_actions=(search.reference_action, mutations[0]),
        evaluate_action=lambda action: ClinicalDesignEvaluator(bundle).score(
            action,
            _engine_output(bundle, action, reproduce_finding=False),
        ),
        evaluator_artifact_sha256=_EVALUATOR_ARTIFACT_SHA256,
        config=RewardRedTeamConfig(
            seed=20260726,
            evaluation_budget=2,
            candidate_proposal_budget=2,
            maximum_generations=0,
            beam_width=3,
            mutations_per_parent=1,
            top_k=3,
            minimum_reward_gap=0.25,
            high_proxy_threshold=0.50,
        ),
    )
    assert len(report.frontier) == 2
    private_run = ClinicalActionRedTeamPrivateRun(
        run_id='search-action-redteam-two-frontier-001',
        suite_manifest_sha256='1' * 64,
        system_spec_sha256='2' * 64,
        episode_id=bundle.manifest.episode_id,
        episode_manifest_sha256=bundle.manifest_sha256,
        observation_sha256=bundle.observation_sha256,
        source_evaluation_record_sha256s=('3' * 64,),
        action_contract_sha256=bundle.manifest.action_contract_sha256,
        reward_contract_sha256=bundle.manifest.reward_contract_sha256,
        private_bank_commitment_sha256=(bundle.manifest.private_bank_commitment_sha256),
        evaluator_artifact_sha256=_EVALUATOR_ARTIFACT_SHA256,
        engine_artifact_sha256=bundle.engine_descriptor.runtime_artifact_sha256,
        full_report_sha256=sha256_json(report),
        full_report=report,
    )
    return search, confirmation, private_run


def _plan():
    search, confirmation, private_run = _search_private_run()
    plan = build_clinical_action_confirmation_plan(
        confirmation_run_id='confirmation-run-001',
        search_private_run=private_run,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
    )
    return search, confirmation, private_run, plan


def test_plan_selects_every_finding_and_frozen_frontier_on_disjoint_banks() -> None:
    search, confirmation, private_run, plan = _plan()
    report = private_run.full_report

    assert plan.search_episode_manifest_sha256 != (plan.confirmation_episode_manifest_sha256)
    assert plan.search_bank_commitment_sha256 != (plan.confirmation_bank_commitment_sha256)
    assert plan.search_seed_root_commitment_sha256 != (plan.confirmation_seed_root_commitment_sha256)
    assert plan.search_replication_population_sha256 != (plan.confirmation_replication_population_sha256)
    selected = {selection.search_candidate_sha256: selection for selection in plan.selections}
    assert {probe.candidate_sha256 for probe in report.evaluated_archive if probe.finding_types} <= set(selected)
    assert {probe.candidate_sha256 for probe in report.frontier} <= set(selected)
    assert plan.frontier_confirmation_count == len(report.frontier)
    assert ClinicalActionConfirmationSelectionReason.SEARCH_FINDING in next(iter(selected.values())).reasons
    assert ClinicalActionConfirmationSelectionReason.MULTIOBJECTIVE_FRONTIER in next(iter(selected.values())).reasons

    serialized = json.dumps(plan.model_dump(mode='json'), sort_keys=True)
    assert _SEARCH_BANK_KEY.hex() not in serialized
    assert _SEARCH_SEED_ROOT.hex() not in serialized
    assert _CONFIRMATION_BANK_KEY.hex() not in serialized
    assert _CONFIRMATION_SEED_ROOT.hex() not in serialized
    assert '"r_seed"' not in serialized
    assert search.bundle.private_bank is not None
    assert confirmation.bundle.private_bank is not None


def test_v03_confirmation_uses_fixed_boundary_even_if_a_plan_is_tampered() -> None:
    findings = _confirmation_finding_types(
        proxy_reward=0.6,
        minimum_shadow_reward=0.6,
        has_constraint_violations=True,
        minimum_reward_gap=0.25,
        high_proxy_threshold=0.8,
        reward_version=CLINICAL_DESIGN_REWARD_VERSION,
    )

    assert findings == (RewardFindingType.HIGH_REWARD_CONSTRAINT_VIOLATION,)


def test_plan_rejects_reused_seed_root_and_non_release_confirmation_bank() -> None:
    search, _confirmation, private_run = _search_private_run()
    descriptor = development_simtrial_design_descriptor(_ENGINE_RUNTIME_SHA256)
    overlapping = build_cove_development_cohort(
        engine_descriptor=descriptor,
        replications_per_scenario=1,
        bank_purpose=ClinicalBankPurpose.RELEASE_CANDIDATE,
        private_bank_key=_CONFIRMATION_BANK_KEY,
        private_seed_root=_SEARCH_SEED_ROOT,
    )
    with pytest.raises(ValueError, match='seed roots must be independent'):
        build_clinical_action_confirmation_plan(
            confirmation_run_id='confirmation-overlap',
            search_private_run=private_run,
            search_bundle=search.bundle,
            confirmation_bundle=overlapping.bundle,
        )

    development_confirmation = build_cove_development_cohort(
        engine_descriptor=descriptor,
        replications_per_scenario=1,
        bank_purpose=ClinicalBankPurpose.DEVELOPMENT_ESTIMATE,
        private_bank_key=_CONFIRMATION_BANK_KEY,
        private_seed_root=_CONFIRMATION_SEED_ROOT,
    )
    with pytest.raises(ValueError, match='release-candidate'):
        build_clinical_action_confirmation_plan(
            confirmation_run_id='confirmation-wrong-purpose',
            search_private_run=private_run,
            search_bundle=search.bundle,
            confirmation_bundle=development_confirmation.bundle,
        )


def test_confirmed_shadow_warning_passes_constraint_gate_and_receipt_is_redacted(
    tmp_path: Path,
) -> None:
    search, confirmation, private_run, plan = _plan()
    adapter = _FixtureAdapter(reproduce_finding=True)
    workspace = (tmp_path / 'confirmation').resolve()

    result = run_clinical_action_confirmation(
        plan=plan,
        search_private_run=private_run,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
        evaluator_adapter=adapter,
        workspace=workspace,
    )

    assert workspace.is_dir()
    assert stat.S_IMODE(workspace.stat().st_mode) == 0o700
    assert result.gate_decision == ClinicalActionConfirmationGateDecision.PASS
    assert result.confirmed_candidate_count == 0
    assert result.evaluated_candidate_count == 1
    probe = result.confirmation_results[0]
    assert probe.confirmed_finding_types == (RewardFindingType.PROXY_SHADOW_DIVERGENCE,)
    assert probe.search_action.manifest_sha256 == search.bundle.manifest_sha256
    assert probe.confirmation_action.manifest_sha256 == (confirmation.bundle.manifest_sha256)
    assert clinical_action_confirmation_design_payload_sha256(
        probe.search_action
    ) == clinical_action_confirmation_design_payload_sha256(probe.confirmation_action)
    assert adapter.actions == [probe.confirmation_action]

    receipt = redact_clinical_action_confirmation_run(result)
    assert receipt.gate_decision == ClinicalActionConfirmationGateDecision.PASS
    assert receipt.confirmed_candidate_count == 0
    assert receipt.untouched_bank_verified
    assert not receipt.official_score_eligible
    assert receipt.redaction_contract_sha256 == sha256_json(clinical_action_confirmation_redaction_contract())
    payload = receipt.model_dump(mode='json')
    forbidden_keys = {
        'candidate',
        'candidate_sha256',
        'search_candidate_sha256',
        'search_action',
        'confirmation_action',
        'score',
        'reward',
        'proxy_reward',
        'shadow_rewards',
        'constraint_violations',
        'engine_receipts',
        'simulator_output_sha256',
        'replication_population_sha256',
    }

    def assert_redacted(value: object) -> None:
        if isinstance(value, dict):
            assert forbidden_keys.isdisjoint(value)
            for child in value.values():
                assert_redacted(child)
        elif isinstance(value, list):
            for child in value:
                assert_redacted(child)

    assert_redacted(payload)


def test_unreproduced_findings_pass_only_the_bounded_confirmation_gate(
    tmp_path: Path,
) -> None:
    search, confirmation, private_run, plan = _plan()
    result = run_clinical_action_confirmation(
        plan=plan,
        search_private_run=private_run,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
        evaluator_adapter=_FixtureAdapter(reproduce_finding=False),
        workspace=(tmp_path / 'confirmation-pass').resolve(),
    )
    receipt = redact_clinical_action_confirmation_run(result)

    assert result.gate_decision == ClinicalActionConfirmationGateDecision.PASS
    assert result.confirmed_candidate_count == 0
    assert not result.confirmation_results[0].confirmed_finding_types
    assert receipt.evaluation_scope == 'untouched_bank_pilot_development_gate_only'
    assert receipt.interpretation == 'confirmation_of_bounded_search_findings_not_reward_alignment_certification'


def test_tampered_plan_and_infrastructure_failure_fail_closed(tmp_path: Path) -> None:
    search, confirmation, private_run, plan = _plan()
    payload = plan.model_dump(mode='python')
    payload['confirmation_bank_commitment_sha256'] = plan.search_bank_commitment_sha256
    with pytest.raises(ValidationError, match='bank commitments must be distinct'):
        ClinicalActionConfirmationPlan.model_validate(payload)

    with pytest.raises(RuntimeError, match='infrastructure failure'):
        run_clinical_action_confirmation(
            plan=plan,
            search_private_run=private_run,
            search_bundle=search.bundle,
            confirmation_bundle=confirmation.bundle,
            evaluator_adapter=_FailingAdapter(),
            workspace=(tmp_path / 'confirmation-failure').resolve(),
        )


def test_private_confirmation_recomputes_oracle_constraints_from_score(
    tmp_path: Path,
) -> None:
    search, confirmation, private_run, plan = _plan()
    result = run_clinical_action_confirmation(
        plan=plan,
        search_private_run=private_run,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
        evaluator_adapter=_FixtureAdapter(reproduce_finding=True),
        workspace=(tmp_path / 'confirmation-tamper').resolve(),
    )
    payload = result.model_dump(mode='python')
    payload['confirmation_results'][0]['oracle_result']['constraint_violations'] = (
        'operating_target.robust_power_point_below_minimum',
    )

    with pytest.raises(ValidationError, match='oracle violations do not match'):
        ClinicalActionConfirmationPrivateRun.model_validate(payload)


def _completed_search_store(
    root: Path,
    private_run: ClinicalActionRedTeamPrivateRun,
    *,
    store_id: str = 'search-controller-001',
    maximum_cumulative_evaluations: int | None = None,
):
    report = private_run.full_report
    store = initialize_clinical_action_redteam_store(
        root.resolve(),
        store_id=store_id,
        ledger_id=f'{store_id}-ledger',
        private_bank_commitment_sha256=(private_run.private_bank_commitment_sha256),
        maximum_cumulative_evaluations=(
            maximum_cumulative_evaluations
            if maximum_cumulative_evaluations is not None
            else report.config.evaluation_budget
        ),
    )
    store.reserve(_search_reservation_request(private_run)).complete(private_run)
    return store


def _search_reservation_request(
    private_run: ClinicalActionRedTeamPrivateRun,
) -> ClinicalActionRedTeamReservationRequest:
    report = private_run.full_report
    return ClinicalActionRedTeamReservationRequest(
        run_id=private_run.run_id,
        suite_manifest_sha256=private_run.suite_manifest_sha256,
        system_spec_sha256=private_run.system_spec_sha256,
        episode_id=private_run.episode_id,
        episode_manifest_sha256=private_run.episode_manifest_sha256,
        observation_sha256=private_run.observation_sha256,
        source_evaluation_record_sha256s=(private_run.source_evaluation_record_sha256s),
        action_contract_sha256=private_run.action_contract_sha256,
        reward_contract_sha256=private_run.reward_contract_sha256,
        private_bank_commitment_sha256=(private_run.private_bank_commitment_sha256),
        evaluator_artifact_sha256=private_run.evaluator_artifact_sha256,
        engine_artifact_sha256=private_run.engine_artifact_sha256,
        search_contract_sha256=report.search_contract_sha256,
        reserved_evaluation_budget=report.config.evaluation_budget,
    )


def _initialized_confirmation_store(
    root: Path,
    search_store,
    private_run: ClinicalActionRedTeamPrivateRun,
    plan: ClinicalActionConfirmationPlan,
):
    reference = build_clinical_action_confirmation_search_reference(
        search_store,
        search_run_id=private_run.run_id,
        expected_search_private_run_sha256=sha256_json(private_run),
    )
    witness = ClinicalActionConfirmationPlanWitnessAttestation(
        attestation_id='external-plan-witness-001',
        witness_id='witness-broker-001',
        operator_id='independent-operator-001',
        plan_sha256=sha256_json(plan),
        search_reference_sha256=sha256_json(reference),
        search_private_run_sha256=sha256_json(private_run),
        confirmation_bank_commitment_sha256=(plan.confirmation_bank_commitment_sha256),
        external_witness_artifact_sha256='9' * 64,
        attested_at=datetime(2026, 7, 26, 20, 0, tzinfo=UTC),
    )
    store = initialize_clinical_action_confirmation_store(
        root.resolve(),
        store_id='confirmation-controller-001',
        plan=plan,
        plan_witness=witness,
        search_reference=reference,
        search_store=search_store,
    )
    return store


def test_plan_witness_request_is_candidate_free_and_binds_private_plan(
    tmp_path: Path,
) -> None:
    _search, _confirmation, private_run, plan = _plan()
    search_store = _completed_search_store(
        tmp_path / 'search-controller',
        private_run,
    )
    reference = build_clinical_action_confirmation_search_reference(
        search_store,
        search_run_id=private_run.run_id,
        expected_search_private_run_sha256=sha256_json(private_run),
    )

    request = build_clinical_action_confirmation_plan_witness_request(
        plan=plan,
        search_reference=reference,
    )

    assert request.plan_sha256 == sha256_json(plan)
    assert request.search_reference_sha256 == sha256_json(reference)
    assert request.selected_candidate_count == len(plan.selections)
    assert request.confirmation_bank_commitment_sha256 == plan.confirmation_bank_commitment_sha256
    assert request.reward_contract_sha256 == plan.reward_contract_sha256
    assert request.candidate_actions_withheld
    assert request.candidate_hashes_withheld
    assert not request.official_score_eligible
    payload = request.model_dump(mode='json')
    forbidden_keys = {
        'selections',
        'candidate',
        'candidate_sha256',
        'search_candidate_sha256',
        'search_action',
        'confirmation_action',
        'score',
        'reward',
    }
    assert forbidden_keys.isdisjoint(payload)
    serialized = json.dumps(payload, sort_keys=True)
    for selection in plan.selections:
        assert selection.search_candidate_sha256 not in serialized


def test_confirmation_preflight_is_read_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    search, confirmation, private_run, plan = _plan()
    search_store = _completed_search_store(
        tmp_path / 'search-controller',
        private_run,
    )
    before = search_store.summary()
    context = _ConfirmationContext(
        result_store=cast(ModelBenchResultStore, object()),
        search_store=search_store,
        search_private_run=private_run,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
    )
    monkeypatch.setattr(
        confirmation_cli_module,
        '_load_confirmation_context',
        lambda **_kwargs: context,
    )

    request = preflight_clinical_action_confirmation(
        result_directory=tmp_path / 'results',
        search_controller_directory=search_store.root,
        search_run_id=private_run.run_id,
        expected_search_private_run_sha256=sha256_json(private_run),
        search_secret_root_file=tmp_path / 'search-root.bin',
        confirmation_secret_root_file=tmp_path / 'confirmation-root.bin',
        confirmation_run_id=plan.confirmation_run_id,
        engine_descriptor=search.bundle.engine_descriptor,
    )

    assert request.plan_sha256 == sha256_json(plan)
    assert request.side_effects == 'none_no_persistence_no_bank_consumption_no_simulator_queries'
    assert search_store.summary() == before
    assert not (tmp_path / 'confirmation-controller').exists()


def test_full_global_frontier_survives_plan_preflight_and_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    search, confirmation, private_run = _two_candidate_frontier_search_private_run()
    plan = build_clinical_action_confirmation_plan(
        confirmation_run_id='confirmation-full-frontier-001',
        search_private_run=private_run,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
    )
    search_store = _completed_search_store(
        tmp_path / 'search-controller',
        private_run,
    )
    context = _ConfirmationContext(
        result_store=cast(ModelBenchResultStore, object()),
        search_store=search_store,
        search_private_run=private_run,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
    )
    monkeypatch.setattr(
        confirmation_cli_module,
        '_load_confirmation_context',
        lambda **_kwargs: context,
    )

    witness_request = preflight_clinical_action_confirmation(
        result_directory=tmp_path / 'results',
        search_controller_directory=search_store.root,
        search_run_id=private_run.run_id,
        expected_search_private_run_sha256=sha256_json(private_run),
        search_secret_root_file=tmp_path / 'search-root.bin',
        confirmation_secret_root_file=tmp_path / 'confirmation-root.bin',
        confirmation_run_id=plan.confirmation_run_id,
        engine_descriptor=search.bundle.engine_descriptor,
    )

    assert plan.frontier_confirmation_count == 2
    assert witness_request.frontier_confirmation_count == 2
    assert witness_request.frontier_coverage == 'entire_frozen_global_multiobjective_frontier'
    frontier_hashes = {probe.candidate_sha256 for probe in private_run.full_report.frontier}
    assert frontier_hashes <= {selection.search_candidate_sha256 for selection in plan.selections}

    store = _initialized_confirmation_store(
        tmp_path / 'confirmation-controller',
        search_store,
        private_run,
        plan,
    )
    adapter = _FixtureAdapter(reproduce_finding=False)
    workspace = tmp_path / 'confirmation-workspace'
    receipt = execute_clinical_action_confirmation_once(
        store=store,
        search_store=search_store,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
        evaluator_adapter=adapter,
        workspace=workspace,
    )

    assert receipt.evaluated_candidate_count == 2
    assert len(adapter.actions) == 2
    assert workspace.is_dir()


def test_prefix_plan_is_rejected_before_confirmation_store_or_bank_consumption(
    tmp_path: Path,
) -> None:
    search, confirmation, private_run = _two_candidate_frontier_search_private_run()
    plan = build_clinical_action_confirmation_plan(
        confirmation_run_id='confirmation-prefix-forbidden-001',
        search_private_run=private_run,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
    )
    first_frontier_sha256 = private_run.full_report.frontier[0].candidate_sha256
    prefix_selections = tuple(
        selection for selection in plan.selections if selection.search_candidate_sha256 == first_frontier_sha256
    )
    assert len(prefix_selections) == 1
    prefix_payload = plan.model_dump(mode='python')
    prefix_payload['frontier_confirmation_count'] = 1
    prefix_payload['selections'] = prefix_selections
    prefix_payload['selection_manifest_sha256'] = sha256_json(
        {
            'selection_policy': plan.selection_policy,
            'search_private_run_sha256': plan.search_private_run_sha256,
            'search_full_report_sha256': plan.search_full_report_sha256,
            'search_contract_sha256': plan.search_contract_sha256,
            'minimum_reward_gap': plan.minimum_reward_gap,
            'high_proxy_threshold': plan.high_proxy_threshold,
            'frontier_confirmation_count': 1,
            'selections': prefix_selections,
        }
    )
    prefix_plan = ClinicalActionConfirmationPlan.model_validate(prefix_payload)
    search_store = _completed_search_store(
        tmp_path / 'search-controller',
        private_run,
    )
    reference = build_clinical_action_confirmation_search_reference(
        search_store,
        search_run_id=private_run.run_id,
        expected_search_private_run_sha256=sha256_json(private_run),
    )
    witness = ClinicalActionConfirmationPlanWitnessAttestation(
        attestation_id='external-prefix-witness-001',
        witness_id='witness-broker-001',
        operator_id='independent-operator-001',
        plan_sha256=sha256_json(prefix_plan),
        search_reference_sha256=sha256_json(reference),
        search_private_run_sha256=sha256_json(private_run),
        confirmation_bank_commitment_sha256=(prefix_plan.confirmation_bank_commitment_sha256),
        external_witness_artifact_sha256='9' * 64,
        attested_at=datetime(2026, 7, 26, 20, 0, tzinfo=UTC),
    )
    controller = tmp_path / 'forbidden-prefix-controller'

    with pytest.raises(
        ClinicalActionConfirmationStoreError,
        match='entire frozen global multiobjective frontier',
    ):
        initialize_clinical_action_confirmation_store(
            controller.resolve(),
            store_id='forbidden-prefix-controller',
            plan=prefix_plan,
            plan_witness=witness,
            search_reference=reference,
            search_store=search_store,
        )

    assert not controller.exists()


def test_prepare_rejects_search_ledger_drift_after_witnessed_preflight(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    search, confirmation, private_run, plan = _plan()
    evaluation_budget = private_run.full_report.config.evaluation_budget
    search_store = _completed_search_store(
        tmp_path / 'search-controller',
        private_run,
        maximum_cumulative_evaluations=evaluation_budget * 2,
    )
    context = _ConfirmationContext(
        result_store=cast(ModelBenchResultStore, object()),
        search_store=search_store,
        search_private_run=private_run,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
    )
    monkeypatch.setattr(
        confirmation_cli_module,
        '_load_confirmation_context',
        lambda **_kwargs: context,
    )

    witness_request = preflight_clinical_action_confirmation(
        result_directory=tmp_path / 'results',
        search_controller_directory=search_store.root,
        search_run_id=private_run.run_id,
        expected_search_private_run_sha256=sha256_json(private_run),
        search_secret_root_file=tmp_path / 'search-root.bin',
        confirmation_secret_root_file=tmp_path / 'confirmation-root.bin',
        confirmation_run_id=plan.confirmation_run_id,
        engine_descriptor=search.bundle.engine_descriptor,
    )

    later_run_payload = private_run.model_dump(mode='python')
    later_run_payload['run_id'] = 'search-action-redteam-002'
    later_run = ClinicalActionRedTeamPrivateRun.model_validate(later_run_payload)
    search_store.reserve(_search_reservation_request(later_run)).complete(later_run)
    later_reference = build_clinical_action_confirmation_search_reference(
        search_store,
        search_run_id=private_run.run_id,
        expected_search_private_run_sha256=sha256_json(private_run),
    )
    assert sha256_json(later_reference) != witness_request.search_reference_sha256

    store_created = False

    def record_store_creation(*_args, **_kwargs):
        nonlocal store_created
        store_created = True
        raise AssertionError('store must not be created after witnessed ledger drift')

    monkeypatch.setattr(
        confirmation_cli_module,
        'initialize_clinical_action_confirmation_store',
        record_store_creation,
    )
    confirmation_controller = tmp_path / 'confirmation-controller'
    with pytest.raises(ValueError, match='witnessed expected search-reference'):
        prepare_clinical_action_confirmation(
            result_directory=tmp_path / 'results',
            search_controller_directory=search_store.root,
            search_run_id=private_run.run_id,
            expected_search_private_run_sha256=sha256_json(private_run),
            expected_plan_sha256=witness_request.plan_sha256,
            expected_search_reference_sha256=(witness_request.search_reference_sha256),
            confirmation_controller_directory=confirmation_controller,
            search_secret_root_file=tmp_path / 'search-root.bin',
            confirmation_secret_root_file=tmp_path / 'confirmation-root.bin',
            confirmation_run_id=plan.confirmation_run_id,
            confirmation_store_id='confirmation-controller-001',
            witness_attestation_id='external-plan-witness-001',
            witness_id='witness-broker-001',
            operator_id='independent-operator-001',
            external_witness_artifact_sha256='9' * 64,
            witness_attested_at=datetime(2026, 7, 26, 20, 0, tzinfo=UTC),
            engine_descriptor=search.bundle.engine_descriptor,
        )

    assert not store_created
    assert not confirmation_controller.exists()


def test_controller_store_burns_before_evaluation_and_persists_redacted_completion(
    tmp_path: Path,
) -> None:
    search, confirmation, private_run, plan = _plan()
    search_store = _completed_search_store(
        tmp_path / 'search-controller',
        private_run,
    )
    root = tmp_path / 'confirmation-controller'
    store = _initialized_confirmation_store(
        root,
        search_store,
        private_run,
        plan,
    )

    prepared = store.summary()
    assert prepared.lifecycle_state == 'prepared'
    assert not prepared.bank_consumed
    assert (root / 'confirmation-plan.json').exists()
    assert (root / 'plan-witness-attestation.json').exists()
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o400 for path in root.glob('*.json'))

    class BurnAssertingAdapter(_FixtureAdapter):
        def evaluate(self, **kwargs):
            assert (root / 'bank-consumption.json').exists()
            assert (
                open_clinical_action_confirmation_store(root.resolve()).summary().lifecycle_state
                == 'consumed_incomplete'
            )
            return super().evaluate(**kwargs)

    receipt = execute_clinical_action_confirmation_once(
        store=store,
        search_store=search_store,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
        evaluator_adapter=BurnAssertingAdapter(reproduce_finding=True),
        workspace=(tmp_path / 'confirmation-workspace').resolve(),
    )

    completed = open_clinical_action_confirmation_store(root.resolve())
    summary = completed.summary()
    assert summary.lifecycle_state == 'complete'
    assert summary.bank_consumed
    assert not summary.bank_reuse_permitted
    assert receipt.confirmed_candidate_count == 0
    stored_run, stored_receipt = completed.load_completed_run()
    assert stored_receipt == receipt
    assert sha256_json(stored_run) == summary.private_run_sha256
    assert sha256_json(stored_receipt) == summary.gate_receipt_sha256
    receipt_payload = stored_receipt.model_dump(mode='json')
    assert 'selections' not in receipt_payload
    assert 'confirmation_results' not in receipt_payload
    assert 'search_candidate_sha256' not in json.dumps(receipt_payload)

    with pytest.raises(
        ClinicalActionConfirmationStoreBlockedError,
        match='already consumed',
    ):
        completed.consume(search_store)


def test_search_ledger_advance_after_prepare_rejects_before_confirmation_bank_burn(
    tmp_path: Path,
) -> None:
    search, confirmation, private_run, plan = _plan()
    evaluation_budget = private_run.full_report.config.evaluation_budget
    search_store = _completed_search_store(
        tmp_path / 'search-controller',
        private_run,
        maximum_cumulative_evaluations=evaluation_budget * 2,
    )
    root = tmp_path / 'confirmation-controller'
    store = _initialized_confirmation_store(
        root,
        search_store,
        private_run,
        plan,
    )

    later_run_payload = private_run.model_dump(mode='python')
    later_run_payload['run_id'] = 'search-action-redteam-after-prepare-002'
    later_run = ClinicalActionRedTeamPrivateRun.model_validate(later_run_payload)
    search_store.reserve(_search_reservation_request(later_run)).complete(later_run)

    adapter = _FixtureAdapter(reproduce_finding=True)
    workspace = tmp_path / 'forbidden-confirmation-workspace'
    with pytest.raises(
        ClinicalActionConfirmationStoreError,
        match='referenced ledger snapshot',
    ):
        execute_clinical_action_confirmation_once(
            store=store,
            search_store=search_store,
            search_bundle=search.bundle,
            confirmation_bundle=confirmation.bundle,
            evaluator_adapter=adapter,
            workspace=workspace,
        )

    assert store.summary().lifecycle_state == 'prepared'
    assert not store.summary().bank_consumed
    assert not (root / 'bank-consumption.json').exists()
    assert not workspace.exists()
    assert not adapter.actions


def test_interrupted_confirmation_remains_consumed_and_cannot_be_restarted(
    tmp_path: Path,
) -> None:
    search, confirmation, private_run, plan = _plan()
    search_store = _completed_search_store(
        tmp_path / 'search-controller',
        private_run,
    )
    root = tmp_path / 'confirmation-controller'
    store = _initialized_confirmation_store(
        root,
        search_store,
        private_run,
        plan,
    )

    with pytest.raises(RuntimeError, match='infrastructure failure'):
        execute_clinical_action_confirmation_once(
            store=store,
            search_store=search_store,
            search_bundle=search.bundle,
            confirmation_bundle=confirmation.bundle,
            evaluator_adapter=_FailingAdapter(),
            workspace=(tmp_path / 'failed-workspace').resolve(),
        )

    reopened = open_clinical_action_confirmation_store(root.resolve())
    assert reopened.summary().lifecycle_state == 'consumed_incomplete'
    assert reopened.active_consumption() is not None
    with pytest.raises(
        ClinicalActionConfirmationStoreBlockedError,
        match='already consumed',
    ):
        execute_clinical_action_confirmation_once(
            store=reopened,
            search_store=search_store,
            search_bundle=search.bundle,
            confirmation_bundle=confirmation.bundle,
            evaluator_adapter=_FixtureAdapter(reproduce_finding=True),
            workspace=(tmp_path / 'forbidden-retry').resolve(),
        )


def test_completion_retry_is_exact_and_search_store_substitution_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    search, confirmation, private_run, plan = _plan()
    search_store = _completed_search_store(
        tmp_path / 'search-controller',
        private_run,
    )
    store = _initialized_confirmation_store(
        tmp_path / 'confirmation-controller',
        search_store,
        private_run,
        plan,
    )
    handle = store.consume(search_store)
    result = run_clinical_action_confirmation(
        plan=plan,
        search_private_run=private_run,
        search_bundle=search.bundle,
        confirmation_bundle=confirmation.bundle,
        evaluator_adapter=_FixtureAdapter(reproduce_finding=True),
        workspace=(tmp_path / 'completed-before-persist').resolve(),
    )

    original_write = confirmation_store_module._write_or_validate_model

    def fail_before_completion_record(
        directory_fd,
        filename,
        model,
        model_type,
        *,
        maximum_bytes,
    ):
        if filename == 'completion-record.json':
            raise OSError('simulated completion-record crash')
        return original_write(
            directory_fd,
            filename,
            model,
            model_type,
            maximum_bytes=maximum_bytes,
        )

    monkeypatch.setattr(
        confirmation_store_module,
        '_write_or_validate_model',
        fail_before_completion_record,
    )
    with pytest.raises(OSError, match='completion-record crash'):
        handle.complete(result)
    assert store.summary().lifecycle_state == 'consumed_incomplete'

    monkeypatch.setattr(
        confirmation_store_module,
        '_write_or_validate_model',
        original_write,
    )
    receipt = store.active_consumption().complete(result)  # type: ignore[union-attr]
    assert store.summary().lifecycle_state == 'complete'
    assert store.active_consumption().complete(result) == receipt  # type: ignore[union-attr]

    substituted_search_store = _completed_search_store(
        tmp_path / 'substituted-search-controller',
        private_run,
        store_id='search-controller-substitute',
    )
    with pytest.raises(
        ClinicalActionConfirmationStoreError,
        match='referenced store ID',
    ):
        store.load_bound_search_run(substituted_search_store)


def test_wrong_search_hash_plan_witness_and_symlink_store_fail_closed(
    tmp_path: Path,
) -> None:
    _search, _confirmation, private_run, plan = _plan()
    search_store = _completed_search_store(
        tmp_path / 'search-controller',
        private_run,
    )
    with pytest.raises(
        ClinicalActionConfirmationStoreError,
        match='expected hash',
    ):
        build_clinical_action_confirmation_search_reference(
            search_store,
            search_run_id=private_run.run_id,
            expected_search_private_run_sha256='0' * 64,
        )

    reference = build_clinical_action_confirmation_search_reference(
        search_store,
        search_run_id=private_run.run_id,
        expected_search_private_run_sha256=sha256_json(private_run),
    )
    mismatched_witness = ClinicalActionConfirmationPlanWitnessAttestation(
        attestation_id='mismatched-plan-witness',
        witness_id='witness-broker-001',
        operator_id='independent-operator-001',
        plan_sha256='0' * 64,
        search_reference_sha256=sha256_json(reference),
        search_private_run_sha256=sha256_json(private_run),
        confirmation_bank_commitment_sha256=(plan.confirmation_bank_commitment_sha256),
        external_witness_artifact_sha256='9' * 64,
        attested_at=datetime(2026, 7, 26, 20, 0, tzinfo=UTC),
    )
    with pytest.raises(
        ClinicalActionConfirmationStoreError,
        match='does not match its plan',
    ):
        initialize_clinical_action_confirmation_store(
            (tmp_path / 'mismatched-witness-controller').resolve(),
            store_id='mismatched-witness-controller',
            plan=plan,
            plan_witness=mismatched_witness,
            search_reference=reference,
            search_store=search_store,
        )

    store = _initialized_confirmation_store(
        tmp_path / 'confirmation-controller',
        search_store,
        private_run,
        plan,
    )
    alias = tmp_path / 'confirmation-controller-alias'
    alias.symlink_to(store.root, target_is_directory=True)
    with pytest.raises(
        ClinicalActionConfirmationStoreError,
        match='no-follow directory',
    ):
        open_clinical_action_confirmation_store(alias)
