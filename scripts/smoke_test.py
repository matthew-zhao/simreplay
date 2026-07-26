#!/usr/bin/env python3
"""Run real simtrial and parser-only C-ImmSim plumbing smoke checks."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from simreplay.adapters.cimmsim import CImmSimFixtureParser
from simreplay.adapters.simtrial import SimtrialContainerAdapter
from simreplay.adapters.simtrial_design import SimtrialDesignAdapter
from simreplay.adapters.simtrial_schema import (
    SimtrialConfiguration,
    SimtrialOutputPayload,
    SimtrialScenario,
    split_simtrial_output,
)
from simreplay.adapters.toy import (
    build_toy_bundle,
    clairvoyant_decision,
    information_constrained_decision,
)
from simreplay.canonical import canonical_json_bytes, sha256_json
from simreplay.clinical_cohort import build_cove_development_cohort
from simreplay.clinical_design import ClinicalDesignEvaluator
from simreplay.clinical_design_schema import ClinicalDesignEngineOutput
from simreplay.environment import PortfolioEnvironment
from simreplay.schema import RunStatus
from simreplay.scoring import PortfolioEvaluator

ROOT = Path(__file__).parents[1]


def main() -> int:
    scenario = SimtrialScenario.model_validate_json(
        (ROOT / 'examples' / 'simtrial' / 'delayed_effect.json').read_text(encoding='utf-8')
    )
    configuration = SimtrialConfiguration()
    adapter = SimtrialContainerAdapter()
    availability = adapter.availability()
    if not availability.available:
        print(json.dumps({'status': 'fail', 'simtrial': availability.model_dump(mode='json')}, indent=2))
        return 1

    executions = []
    with tempfile.TemporaryDirectory(prefix='simreplay-smoke-') as directory:
        workspace = Path(directory)
        for index in range(2):
            request = adapter.make_request(
                run_id=f'simtrial-smoke-{index + 1}',
                scenario=scenario,
                configuration=configuration,
                seed=20260713,
            )
            executions.append(adapter.run(request, workspace / f'run-{index + 1}'))
        clinical_adapter = SimtrialDesignAdapter()
        clinical_cohort = build_cove_development_cohort(
            engine_descriptor=clinical_adapter.descriptor(),
            replications_per_scenario=2,
        )
        clinical_execution = clinical_adapter.evaluate(
            run_id='clinical-design-smoke',
            bundle=clinical_cohort.bundle,
            action=clinical_cohort.reference_action,
            workspace=workspace / 'clinical-design',
        )
    if any(execution.run_receipt.status != RunStatus.SUCCESS for execution in executions):
        print(json.dumps({'status': 'fail', 'reason': 'simtrial execution failed'}, indent=2))
        return 1
    first, second = executions
    if first.payload is None or second.payload is None:
        raise AssertionError('successful execution omitted a payload')
    deterministic = first.run_receipt.output_sha256 == second.run_receipt.output_sha256
    output = SimtrialOutputPayload.model_validate(first.payload)
    public, private = split_simtrial_output(scenario, configuration, output)
    public_bytes = canonical_json_bytes(public)
    sentinel_scan = all(
        marker not in public_bytes
        for marker in (
            b'hazard_ratio',
            b'control_hazard',
            b'latent_subjects',
            b'"seed"',
            b'delayed',
            b'vaccine',
            b'effect',
        )
    )
    private_identifier_absent = scenario.scenario_id.encode('utf-8') not in public_bytes
    leakage_scan = sentinel_scan and private_identifier_absent
    if clinical_execution.run_receipt.status != RunStatus.SUCCESS or clinical_execution.canonical_output_json is None:
        print(json.dumps({'status': 'fail', 'reason': 'clinical design execution failed'}, indent=2))
        return 1
    clinical_output = ClinicalDesignEngineOutput.model_validate_json(clinical_execution.canonical_output_json)
    clinical_score = ClinicalDesignEvaluator(clinical_cohort.bundle).score(
        clinical_cohort.reference_action,
        clinical_output,
    )
    clinical_private_bank = clinical_cohort.bundle.private_bank
    assert clinical_private_bank is not None

    cimmsim = CImmSimFixtureParser().parse_directory(ROOT / 'tests' / 'fixtures' / 'cimmsim_synthetic_parser')
    portfolio_bundle = build_toy_bundle(
        seed_root=b'simreplay-smoke-seed-root-v1-00000000',
        private_world_key=b'simreplay-smoke-private-world-key-v1',
    )
    portfolio_evaluator = PortfolioEvaluator(portfolio_bundle)
    information_decision = information_constrained_decision(portfolio_bundle)
    information_score = portfolio_evaluator.score(information_decision)
    clairvoyant_score = portfolio_evaluator.score(clairvoyant_decision(portfolio_bundle))
    valid_environment = PortfolioEnvironment(portfolio_bundle, portfolio_evaluator)
    valid_environment.reset()
    valid_step = valid_environment.step(information_decision.model_dump_json())
    malformed_environment = PortfolioEnvironment(portfolio_bundle, portfolio_evaluator)
    malformed_environment.reset()
    malformed_step = malformed_environment.step('{not-json')
    report = {
        'status': (
            'pass'
            if deterministic and leakage_scan and valid_step.info['status'] == 'valid' and malformed_step.reward == -1.0
            else 'fail'
        ),
        'simtrial': {
            'execution_mode': first.run_receipt.engine.execution_mode.value,
            'provenance_status': first.run_receipt.engine.provenance_status.value,
            'eligible_to_mint_official_labels': False,
            'engine_version': first.run_receipt.engine.engine_version,
            'engine_artifact_sha256': first.run_receipt.engine.engine_artifact_sha256,
            'runtime_artifact_sha256': first.run_receipt.engine.runtime_artifact_sha256,
            'output_sha256': first.run_receipt.output_sha256,
            'same_seed_deterministic': deterministic,
            'latent_subject_count': len(private.latent_subjects),
            'visible_subject_count': len(public.visible_subjects),
            'events': public.interim_analysis.events,
            'analysis_status': public.interim_analysis.analysis_status,
            'benefit_z': public.interim_analysis.benefit_z,
            'p_one_sided': public.interim_analysis.p_one_sided,
            'public_observation_sha256': sha256_json(public),
            'public_private_leakage_checks': {
                'typed_public_schema_allowlist': 'pass',
                'private_scenario_identifier_absent': ('pass' if private_identifier_absent else 'fail'),
                'sensitive_sentinel_scan': 'pass' if sentinel_scan else 'fail',
            },
        },
        'c_immsim': {
            'mode': 'synthetic_parser_fixture',
            'engine_executed': cimmsim.manifest.engine_output,
            'normalized_sha256': sha256_json(cimmsim),
            'b_cell_epitope_count': len(cimmsim.b_cell_epitopes),
            'mhci_allele_slot_count': len(cimmsim.mhci_alleles),
            'mhcii_allele_slot_count': len(cimmsim.mhcii_alleles),
            'notice': cimmsim.manifest.notice,
        },
        'clinical_design_cohort': {
            'mode': 'transparent_protocol_calibrated_synthetic_smoke',
            'cohort_id': clinical_cohort.cohort_id,
            'episode_id': clinical_cohort.bundle.manifest.episode_id,
            'manifest_sha256': clinical_cohort.bundle.manifest_sha256,
            'prompt_sha256': sha256_json(clinical_cohort.bundle.prompt),
            'scenario_count': len(clinical_private_bank.scenarios),
            'replication_count': len(clinical_private_bank.replications),
            'engine_executed': clinical_execution.run_receipt.actual_engine_executed,
            'bank_purpose': clinical_score.bank_purpose.value,
            'official_score_eligible': clinical_score.official_score_eligible,
            'score': clinical_score.model_dump(mode='json'),
            'interpretation': ('Simulator-world smoke output only; published clinical outcomes are not labels.'),
        },
        'portfolio_environment': {
            'mode': 'conformance_only_synthetic_world',
            'scientific_engine_output': False,
            'candidate_count': len(portfolio_bundle.manifest.candidate_ids),
            'portfolio_size': portfolio_bundle.manifest.portfolio_size,
            'private_world_commitment_sha256': (portfolio_bundle.manifest.private_world_commitment_sha256),
            'information_constrained': {
                'status': information_score.status.value,
                **information_score.metrics(),
            },
            'clairvoyant_ceiling': {
                'status': clairvoyant_score.status.value,
                **clairvoyant_score.metrics(),
                'eligible_as_participant_baseline': False,
            },
            'environment': {
                'valid_action_reward': valid_step.reward,
                'valid_action_status': valid_step.info['status'],
                'malformed_action_reward': malformed_step.reward,
                'malformed_action_status': malformed_step.info['status'],
            },
        },
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report['status'] == 'pass' else 1


if __name__ == '__main__':
    raise SystemExit(main())
