from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from simreplay.modelbench_harness import (
    ClaudeCodeAdapter,
    CodexCliAdapter,
    CursorAgentAdapter,
    HarnessExecutionPlan,
    HarnessKind,
    HarnessProcessOutput,
    HarnessRunRequest,
    HarnessRunStatus,
    ModelResolutionSource,
    ScriptedHarnessAdapter,
)


def _request(tmp_path: Path, **updates: object) -> HarnessRunRequest:
    schema_path = tmp_path / 'action.schema.json'
    schema_path.write_text('{"type":"object"}\n', encoding='utf-8')
    values: dict[str, Any] = {
        'run_id': 'run-001',
        'episode_id': 'episode-001',
        'workspace': tmp_path,
        'prompt': 'Read the public task and return exactly one JSON object.',
        'action_schema_path': schema_path,
        'submission_path': tmp_path / 'submission.json',
        'requested_model': 'requested-model',
        'reasoning_effort': 'high',
        'maximum_turns': 17,
    }
    values.update(updates)
    return HarnessRunRequest(**values)


def test_request_confines_schema_and_submission_to_workspace(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match='inside the workspace'):
        _request(tmp_path, submission_path=tmp_path.parent / 'escaped-submission.json')


def test_codex_plan_is_headless_read_only_and_schema_constrained(tmp_path: Path) -> None:
    request = _request(tmp_path, requested_model='gpt-5.6-sol')
    plan = CodexCliAdapter(executable='/tools/codex').build_plan(request)

    assert plan.harness == HarnessKind.CODEX_CLI
    assert plan.argv[0:2] == ('/tools/codex', 'exec')
    assert '--ephemeral' in plan.argv
    assert '--ignore-user-config' in plan.argv
    assert '--ignore-rules' in plan.argv
    assert plan.argv[plan.argv.index('--sandbox') + 1] == 'read-only'
    assert plan.argv[plan.argv.index('--model') + 1] == 'gpt-5.6-sol'
    assert plan.argv[plan.argv.index('--output-schema') + 1] == str(request.action_schema_path)
    assert plan.argv[plan.argv.index('--output-last-message') + 1] == str(request.submission_path)
    assert 'model_reasoning_effort="high"' in plan.argv
    assert plan.argv[-1] == request.prompt
    assert plan.shell is False
    assert plan.applied_reasoning_effort == 'high'
    assert plan.applied_maximum_turns is None
    assert '--max-turns' not in plan.argv


def test_claude_plan_is_schema_constrained_safe_and_nonpersistent(tmp_path: Path) -> None:
    request = _request(tmp_path, requested_model='claude-fable-5')
    plan = ClaudeCodeAdapter(executable='/tools/claude').build_plan(request)

    assert plan.argv[0:3] == ('/tools/claude', '-p', request.prompt)
    assert plan.argv[plan.argv.index('--output-format') + 1] == 'stream-json'
    assert plan.argv[plan.argv.index('--model') + 1] == 'claude-fable-5'
    assert json.loads(plan.argv[plan.argv.index('--json-schema') + 1]) == {'type': 'object'}
    assert plan.argv[plan.argv.index('--permission-mode') + 1] == 'plan'
    assert '--safe-mode' in plan.argv
    assert '--no-session-persistence' in plan.argv
    assert '--no-chrome' in plan.argv
    assert plan.argv[plan.argv.index('--mcp-config') + 1] == '{"mcpServers":{}}'
    assert '--strict-mcp-config' in plan.argv
    assert '--max-turns' not in plan.argv
    assert plan.argv[plan.argv.index('--effort') + 1] == 'high'
    assert plan.applied_maximum_turns is None
    assert plan.applied_reasoning_effort == 'high'


def test_cursor_plan_is_noninteractive_and_read_only(tmp_path: Path) -> None:
    request = _request(tmp_path, requested_model='glm-5.2')
    plan = CursorAgentAdapter(executable='/tools/cursor-agent').build_plan(request)

    assert plan.argv[0:3] == ('/tools/cursor-agent', '-p', request.prompt)
    assert plan.argv[plan.argv.index('--output-format') + 1] == 'stream-json'
    assert plan.argv[plan.argv.index('--model') + 1] == 'glm-5.2'
    assert plan.argv[plan.argv.index('--mode') + 1] == 'ask'
    assert plan.argv[plan.argv.index('--sandbox') + 1] == 'enabled'
    assert '--trust' in plan.argv
    assert plan.applied_reasoning_effort is None
    assert plan.applied_maximum_turns is None


def test_codex_parser_prefers_native_output_file(tmp_path: Path) -> None:
    request = _request(tmp_path, reasoning_effort=None)
    adapter = CodexCliAdapter()
    plan = adapter.build_plan(request)
    stdout = '\n'.join(
        (
            json.dumps({'type': 'thread.started', 'model': 'gpt-5.6-sol'}),
            json.dumps(
                {
                    'type': 'item.completed',
                    'item': {'type': 'agent_message', 'text': '{"choice":"trace"}'},
                }
            ),
        )
    )
    result = adapter.parse_result(
        request,
        plan,
        HarnessProcessOutput(
            exit_code=0,
            stdout=stdout,
            submission_text='{"choice":"native-file"}',
        ),
    )

    assert result.status == HarnessRunStatus.SUCCESS
    assert result.action == {'choice': 'native-file'}
    assert result.raw_submission == '{"choice":"native-file"}'
    assert result.model.requested_model == 'requested-model'
    assert result.model.resolved_model == 'gpt-5.6-sol'
    assert result.model.resolution_source == ModelResolutionSource.CLI_TRACE
    assert result.trace_event_count == 2


def test_claude_parser_records_rerouted_model_from_model_usage(tmp_path: Path) -> None:
    request = _request(tmp_path, requested_model='fable')
    adapter = ClaudeCodeAdapter()
    plan = adapter.build_plan(request)
    stdout = '\n'.join(
        (
            json.dumps({'type': 'system', 'subtype': 'init', 'model': 'fable'}),
            json.dumps(
                {
                    'type': 'result',
                    'subtype': 'success',
                    'is_error': False,
                    'result': '{"advance":true}',
                    'modelUsage': {'claude-opus-4-8-20260701': {'inputTokens': 10}},
                    'usage': {'input_tokens': 10, 'output_tokens': 4},
                }
            ),
        )
    )
    result = adapter.parse_result(request, plan, HarnessProcessOutput(exit_code=0, stdout=stdout))

    assert result.status == HarnessRunStatus.SUCCESS
    assert result.action == {'advance': True}
    assert result.model.requested_model == 'fable'
    assert result.model.resolved_model == 'claude-opus-4-8-20260701'
    assert result.model.reported_models == ('fable', 'claude-opus-4-8-20260701')
    assert result.usage == {'input_tokens': 10, 'output_tokens': 4}


def test_claude_parser_prefers_schema_validated_structured_output(tmp_path: Path) -> None:
    request = _request(tmp_path, requested_model='fable')
    adapter = ClaudeCodeAdapter()
    plan = adapter.build_plan(request)
    stdout = json.dumps(
        {
            'type': 'result',
            'subtype': 'success',
            'is_error': False,
            'result': 'A prose rendering that is not the benchmark submission.',
            'structured_output': {'advance': True, 'sample_size': 24_000},
            'modelUsage': {'claude-opus-4-8-20260701': {'inputTokens': 10}},
        }
    )

    result = adapter.parse_result(request, plan, HarnessProcessOutput(exit_code=0, stdout=stdout))

    assert result.status == HarnessRunStatus.SUCCESS
    assert result.action == {'advance': True, 'sample_size': 24_000}
    assert result.raw_submission == '{"advance":true,"sample_size":24000}'
    assert result.model.resolved_model == 'claude-opus-4-8-20260701'


def test_claude_structured_output_still_uses_strict_json_object_parser(tmp_path: Path) -> None:
    request = _request(tmp_path, requested_model='fable')
    adapter = ClaudeCodeAdapter()
    plan = adapter.build_plan(request)
    stdout = json.dumps(
        {
            'type': 'result',
            'subtype': 'success',
            'is_error': False,
            'structured_output': {'forecast': float('nan')},
        }
    )

    result = adapter.parse_result(request, plan, HarnessProcessOutput(exit_code=0, stdout=stdout))

    assert result.status == HarnessRunStatus.INVALID_OUTPUT
    assert result.action is None
    assert result.failure_reason == 'harness final response must be exactly one JSON object'


def test_cursor_parser_uses_terminal_result_and_init_model(tmp_path: Path) -> None:
    request = _request(tmp_path, requested_model='auto', reasoning_effort=None)
    adapter = CursorAgentAdapter()
    plan = adapter.build_plan(request)
    stdout = '\n'.join(
        (
            json.dumps({'type': 'system', 'subtype': 'init', 'model': 'GLM 5.2'}),
            json.dumps(
                {
                    'type': 'assistant',
                    'message': {'content': [{'type': 'text', 'text': 'partial'}]},
                }
            ),
            json.dumps(
                {
                    'type': 'result',
                    'subtype': 'success',
                    'is_error': False,
                    'result': '{"sample_size":24000}',
                }
            ),
        )
    )
    result = adapter.parse_result(request, plan, HarnessProcessOutput(exit_code=0, stdout=stdout))

    assert result.status == HarnessRunStatus.SUCCESS
    assert result.action == {'sample_size': 24_000}
    assert result.model.resolved_model == 'GLM 5.2'


def test_parser_rejects_markdown_wrapped_or_missing_json(tmp_path: Path) -> None:
    request = _request(tmp_path, reasoning_effort=None)
    adapter = CursorAgentAdapter()
    plan = adapter.build_plan(request)
    stdout = json.dumps(
        {
            'type': 'result',
            'subtype': 'success',
            'is_error': False,
            'result': '```json\n{"answer":1}\n```',
        }
    )
    result = adapter.parse_result(request, plan, HarnessProcessOutput(exit_code=0, stdout=stdout))

    assert result.status == HarnessRunStatus.INVALID_OUTPUT
    assert result.action is None
    assert result.raw_submission == '```json\n{"answer":1}\n```'
    assert result.failure_reason == 'harness final response must be exactly one JSON object'


@pytest.mark.parametrize(
    'response',
    (
        '{"answer":1,"answer":2}',
        '{"answer":NaN}',
        '{"nested":{"value":Infinity}}',
    ),
)
def test_parser_rejects_ambiguous_or_non_finite_json(tmp_path: Path, response: str) -> None:
    request = _request(tmp_path, reasoning_effort=None)
    adapter = CursorAgentAdapter()
    plan = adapter.build_plan(request)
    stdout = json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': response})

    result = adapter.parse_result(request, plan, HarnessProcessOutput(exit_code=0, stdout=stdout))

    assert result.status == HarnessRunStatus.INVALID_OUTPUT
    assert result.action is None


def test_parser_does_not_accept_a_truncated_assistant_delta(tmp_path: Path) -> None:
    request = _request(tmp_path, reasoning_effort=None)
    adapter = CursorAgentAdapter()
    plan = adapter.build_plan(request)
    stdout = json.dumps(
        {
            'type': 'assistant',
            'message': {'content': [{'type': 'text', 'text': '{"looks":"complete"}'}]},
        }
    )

    result = adapter.parse_result(request, plan, HarnessProcessOutput(exit_code=0, stdout=stdout))

    assert result.status == HarnessRunStatus.INVALID_OUTPUT
    assert result.failure_reason == 'harness did not return a final response'


def test_parser_treats_terminal_error_subtype_as_failure(tmp_path: Path) -> None:
    request = _request(tmp_path, reasoning_effort=None)
    adapter = ClaudeCodeAdapter()
    plan = adapter.build_plan(request)
    stdout = json.dumps(
        {
            'type': 'result',
            'subtype': 'error_max_turns',
            'is_error': False,
            'result': '{"partial":"action"}',
        }
    )

    result = adapter.parse_result(request, plan, HarnessProcessOutput(exit_code=0, stdout=stdout))

    assert result.status == HarnessRunStatus.FAILED
    assert result.action is None


@pytest.mark.parametrize(
    ('process', 'expected_status'),
    (
        (HarnessProcessOutput(exit_code=None, timed_out=True), HarnessRunStatus.TIMED_OUT),
        (HarnessProcessOutput(exit_code=-15, output_overflow=True), HarnessRunStatus.OUTPUT_OVERFLOW),
        (HarnessProcessOutput(exit_code=7, stderr='credential failure'), HarnessRunStatus.FAILED),
    ),
)
def test_parser_preserves_bounded_process_failures(
    tmp_path: Path,
    process: HarnessProcessOutput,
    expected_status: HarnessRunStatus,
) -> None:
    request = _request(tmp_path, reasoning_effort=None)
    adapter = CodexCliAdapter()
    result = adapter.parse_result(request, adapter.build_plan(request), process)

    assert result.status == expected_status
    assert result.action is None
    assert result.failure_reason


def test_command_adapter_requires_and_uses_external_executor(tmp_path: Path) -> None:
    request = _request(tmp_path, reasoning_effort=None)
    adapter = CursorAgentAdapter()

    with pytest.raises(ValueError, match='external bounded executor'):
        adapter.run(request)

    observed: list[tuple[HarnessExecutionPlan, HarnessRunRequest]] = []

    def executor(plan: HarnessExecutionPlan, request: HarnessRunRequest) -> HarnessProcessOutput:
        observed.append((plan, request))
        return HarnessProcessOutput(
            exit_code=0,
            stdout=json.dumps({'type': 'result', 'is_error': False, 'result': '{"ok":true}'}),
        )

    result = adapter.run(request, executor)
    assert result.status == HarnessRunStatus.SUCCESS
    assert result.action == {'ok': True}
    assert observed[0][1] is request


def test_scripted_adapter_is_deterministic_and_preserves_model_identity(tmp_path: Path) -> None:
    request = _request(tmp_path, requested_model='test-request-alias')
    adapter = ScriptedHarnessAdapter(
        lambda received: {'episode_id': received.episode_id, 'decision': 'advance'},
        resolved_model='fixture-policy-v2',
    )

    first = adapter.run(request)
    second = adapter.run(request)

    assert first == second
    assert first.status == HarnessRunStatus.SUCCESS
    assert first.action == {'episode_id': 'episode-001', 'decision': 'advance'}
    assert first.model.requested_model == 'test-request-alias'
    assert first.model.resolved_model == 'fixture-policy-v2'
    assert first.model.resolution_source == ModelResolutionSource.SCRIPTED


def test_scripted_adapter_turns_non_json_text_into_invalid_output(tmp_path: Path) -> None:
    request = _request(tmp_path)
    result = ScriptedHarnessAdapter('not JSON').run(request)

    assert result.status == HarnessRunStatus.INVALID_OUTPUT
    assert result.action is None
