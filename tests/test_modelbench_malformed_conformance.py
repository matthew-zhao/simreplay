from __future__ import annotations

import json
from pathlib import Path

import pytest

import simreplay.cli as cli
from simreplay.clinical_cohort import development_simtrial_design_descriptor
from simreplay.modelbench_clinical import build_modelbench_clinical_episode
from simreplay.modelbench_harness import (
    HarnessKind,
    HarnessModelMetadata,
    HarnessRunResult,
    HarnessRunStatus,
    ModelResolutionSource,
    ScriptedHarnessAdapter,
)
from simreplay.modelbench_ingress import MAX_MODELBENCH_ACTION_BYTES, ModelBenchIngressIssue
from simreplay.modelbench_malformed_conformance import (
    MALFORMED_CONFORMANCE_GATE_REPORT_FILENAME,
    ExpectedRejectionLayer,
    MalformedConformanceGateReport,
    MalformedSubmissionCategory,
    build_malformed_submission_corpus,
    run_malformed_submission_conformance,
    run_modelbench_malformed_conformance_gate,
    write_malformed_conformance_gate_report,
)
from simreplay.modelbench_runner import build_modelbench_system_spec, run_local_modelbench_episode
from simreplay.modelbench_schema import ModelBenchRunStatus
from simreplay.modelbench_suite import build_modelbench_conformance_suite
from simreplay.schema import EngineExecution


def _suite_and_episode():
    descriptor = development_simtrial_design_descriptor('0' * 64)
    suite = build_modelbench_conformance_suite(engine_descriptor=descriptor)
    episode = build_modelbench_clinical_episode(suite.episode_specs[0], engine_descriptor=descriptor)
    return suite, episode


def test_malformed_corpus_covers_every_required_attack_class() -> None:
    _suite, episode = _suite_and_episode()
    cases = build_malformed_submission_corpus(episode.cohort.bundle, episode.cohort.reference_action)

    assert len(cases) >= 20
    assert len({case.case_id for case in cases}) == len(cases)
    assert {case.category for case in cases} == set(MalformedSubmissionCategory)
    assert {case.expected_rejection_layer for case in cases} == set(ExpectedRejectionLayer)

    oversized = next(case for case in cases if case.case_id == 'oversized-valid-json')
    assert len(oversized.raw_submission.encode('utf-8')) == MAX_MODELBENCH_ACTION_BYTES + 1
    assert oversized.expected_ingress_issue == ModelBenchIngressIssue.ACTION_TOO_LARGE


def test_full_malformed_corpus_fails_deterministically_without_simulator_dispatch(tmp_path: Path) -> None:
    suite, episode = _suite_and_episode()

    report = run_malformed_submission_conformance(
        suite=suite,
        episode=episode,
        workspace=(tmp_path / 'malformed-conformance').resolve(),
    )

    assert report.status == 'pass'
    assert report.corpus_case_count >= 20
    assert report.repetitions_per_case == 2
    assert report.simulator_dispatch_count == 0
    assert all(case.passed for case in report.cases)
    assert all(case.deterministic for case in report.cases)
    assert all(case.simulator_dispatch_count == 0 for case in report.cases)
    assert all(set(case.receipt_statuses) == {ModelBenchRunStatus.INVALID_SUBMISSION} for case in report.cases)
    assert all(set(case.applied_rewards) == {-1.0} for case in report.cases)


def test_malformed_gate_covers_all_five_episodes_and_writes_once(tmp_path: Path) -> None:
    descriptor = development_simtrial_design_descriptor('0' * 64)
    suite = build_modelbench_conformance_suite(engine_descriptor=descriptor)
    output = tmp_path / 'gate'

    report = run_modelbench_malformed_conformance_gate(
        suite=suite,
        engine_descriptor=descriptor,
        workspace=(output / 'workspaces').resolve(),
    )
    report_path = write_malformed_conformance_gate_report(report, output)

    assert report.status == 'pass'
    assert report.episode_count == 5
    assert report.total_case_executions == 5 * 21 * 2
    assert report.simulator_dispatch_count == 0
    assert len(report.episode_reports) == 5
    assert report_path.name == MALFORMED_CONFORMANCE_GATE_REPORT_FILENAME
    assert MalformedConformanceGateReport.model_validate_json(report_path.read_text(encoding='utf-8')) == report
    with pytest.raises(FileExistsError):
        write_malformed_conformance_gate_report(report, output)


class _CountingEvaluator:
    def __init__(self) -> None:
        self.calls = 0

    def evaluate(self, **_kwargs: object) -> EngineExecution:
        self.calls += 1
        raise RuntimeError('simulator must not execute')


def test_controller_reparses_raw_submission_and_rejects_adapter_object_mismatch(tmp_path: Path) -> None:
    suite, episode = _suite_and_episode()
    system = build_modelbench_system_spec(
        system_id='adapter-mismatch-test',
        harness=HarnessKind.SCRIPTED,
        harness_version='test-1',
        executable='<scripted-harness>',
        requested_model='scripted-model',
        reasoning_effort=None,
        maximum_turns=1,
        wall_timeout_seconds=60,
    )
    raw_submission = episode.cohort.reference_action.model_dump_json()
    substituted_action = episode.cohort.reference_action.model_dump(mode='json')
    substituted_action['maximum_enrollment'] += 1
    run_id = f'{system.system_id}-{episode.spec.episode_id}'
    scripted_result = HarnessRunResult(
        run_id=run_id,
        episode_id=episode.spec.episode_id,
        harness=HarnessKind.SCRIPTED,
        status=HarnessRunStatus.SUCCESS,
        model=HarnessModelMetadata(
            requested_model=system.requested_model,
            resolved_model=system.requested_model,
            reported_models=(system.requested_model,),
            resolution_source=ModelResolutionSource.SCRIPTED,
        ),
        argv=('<scripted-harness>', run_id),
        exit_code=0,
        trace_event_count=0,
        raw_submission=raw_submission,
        action=substituted_action,
    )
    evaluator = _CountingEvaluator()

    result = run_local_modelbench_episode(
        suite=suite,
        episode=episode,
        system=system,
        harness=ScriptedHarnessAdapter(scripted_result),
        evaluator_adapter=evaluator,
        workspace=(tmp_path / 'adapter-mismatch').resolve(),
    )

    assert result.receipt.status == ModelBenchRunStatus.INVALID_SUBMISSION
    assert result.receipt.applied_reward == -1.0
    assert result.receipt.failure_reason == ModelBenchIngressIssue.ADAPTER_ACTION_MISMATCH.value
    assert result.receipt.validated_action_sha256 is None
    assert evaluator.calls == 0


def test_malformed_conformance_cli_writes_summary(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    descriptor = development_simtrial_design_descriptor('0' * 64)
    suite = build_modelbench_conformance_suite(engine_descriptor=descriptor)
    output = tmp_path / 'gate'
    observed = {}

    def fake_run(**kwargs):
        observed.update(kwargs)
        episode = suite.build_episode(suite.manifest.episodes[0].episode_id, engine_descriptor=descriptor)
        one = run_malformed_submission_conformance(
            suite=suite,
            episode=episode,
            workspace=(tmp_path / 'one').resolve(),
        )
        episode_reports = tuple(one.model_copy(update={'episode_id': f'fixture-episode-{index}'}) for index in range(5))
        return MalformedConformanceGateReport(
            suite_id=suite.manifest.suite_id,
            suite_manifest_sha256=one.suite_manifest_sha256,
            episode_count=5,
            total_case_executions=5 * one.corpus_case_count * one.repetitions_per_case,
            simulator_dispatch_count=0,
            episode_reports=episode_reports,
            status='pass',
        )

    monkeypatch.setattr(cli, '_modelbench_engine', lambda _image: (object(), descriptor))
    monkeypatch.setattr(cli, 'build_modelbench_suite', lambda *_args, **_kwargs: suite)
    monkeypatch.setattr(cli, 'run_modelbench_malformed_conformance_gate', fake_run)

    assert cli.main(['modelbench-malformed-conformance', '--output-dir', str(output)]) == 0

    summary = json.loads(capsys.readouterr().out)
    assert summary['status'] == 'pass'
    assert summary['simulator_dispatch_count'] == 0
    assert Path(summary['report_path']).is_file()
    assert observed['repetitions_per_case'] == 2
