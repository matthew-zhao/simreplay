"""Headless model-harness contracts and command adapters for ModelBench.

The adapters in this module are deliberately split into two phases.  They build
an inert execution plan, then parse a bounded process result supplied by the
caller.  Credential handling, process isolation, and subprocess execution stay
in the benchmark runner rather than leaking into harness-specific code.
"""

from __future__ import annotations

import enum
import json
import math
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Literal, Protocol, Self, TypeAlias, cast

from pydantic import Field, JsonValue, model_validator

from simreplay.schema import StrictModel

MODELBENCH_HARNESS_SCHEMA_VERSION = 'simreplay.modelbench-harness.v0.1'
_EMPTY_CLAUDE_MCP_CONFIG = '{"mcpServers":{}}'
_MAX_JSON_NESTING_DEPTH = 128


class HarnessKind(str, enum.Enum):
    CODEX_CLI = 'codex_cli'
    CLAUDE_CODE = 'claude_code'
    CURSOR_AGENT = 'cursor_agent'
    SCRIPTED = 'scripted'


class HarnessRunStatus(str, enum.Enum):
    SUCCESS = 'success'
    FAILED = 'failed'
    TIMED_OUT = 'timed_out'
    OUTPUT_OVERFLOW = 'output_overflow'
    INVALID_OUTPUT = 'invalid_output'


class ModelResolutionSource(str, enum.Enum):
    CLI_TRACE = 'cli_trace'
    SCRIPTED = 'scripted'
    UNREPORTED = 'unreported'


class HarnessRunRequest(StrictModel):
    """Public inputs needed to ask one harness for one benchmark action."""

    schema_version: Literal['simreplay.modelbench-harness.v0.1'] = MODELBENCH_HARNESS_SCHEMA_VERSION
    run_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    workspace: Path
    prompt: str = Field(min_length=1)
    action_schema_path: Path
    submission_path: Path
    requested_model: str = Field(min_length=1)
    reasoning_effort: str | None = Field(default=None, min_length=1)
    maximum_turns: int = Field(default=32, ge=1, le=10_000)
    timeout_seconds: float = Field(default=900.0, gt=0.0, allow_inf_nan=False)
    maximum_output_bytes: int = Field(default=16 * 1024 * 1024, ge=1)

    @model_validator(mode='after')
    def validate_workspace_paths(self) -> Self:
        paths = (self.workspace, self.action_schema_path, self.submission_path)
        if any(not path.is_absolute() for path in paths):
            raise ValueError('workspace, action schema, and submission paths must be absolute')
        workspace = self.workspace.resolve()
        for path in (self.action_schema_path, self.submission_path):
            try:
                path.resolve().relative_to(workspace)
            except ValueError as error:
                raise ValueError('action schema and submission paths must remain inside the workspace') from error
        if self.action_schema_path.resolve() == self.submission_path.resolve():
            raise ValueError('action schema and submission paths must be distinct')
        return self


class HarnessExecutionPlan(StrictModel):
    """Shell-free command declaration for an external, policy-enforcing runner."""

    schema_version: Literal['simreplay.modelbench-harness.v0.1'] = MODELBENCH_HARNESS_SCHEMA_VERSION
    harness: HarnessKind
    argv: tuple[str, ...] = Field(min_length=1)
    cwd: Path
    requested_model: str = Field(min_length=1)
    submission_path: Path
    trace_format: Literal['jsonl', 'in_memory']
    shell: Literal[False] = False
    applied_maximum_turns: int | None = Field(default=None, ge=1)
    applied_reasoning_effort: str | None = Field(default=None, min_length=1)

    @model_validator(mode='after')
    def validate_plan(self) -> Self:
        if any(not argument for argument in self.argv):
            raise ValueError('harness argv entries cannot be empty')
        if not self.cwd.is_absolute() or not self.submission_path.is_absolute():
            raise ValueError('harness plan paths must be absolute')
        return self


class HarnessProcessOutput(StrictModel):
    """Bounded process data returned by the benchmark runner."""

    exit_code: int | None
    stdout: str = ''
    stderr: str = ''
    timed_out: bool = False
    output_overflow: bool = False
    submission_text: str | None = None

    @model_validator(mode='after')
    def validate_terminal_state(self) -> Self:
        if self.timed_out and self.output_overflow:
            raise ValueError('a harness process cannot be both timed out and output-overflowed')
        return self


class HarnessModelMetadata(StrictModel):
    requested_model: str = Field(min_length=1)
    resolved_model: str | None = Field(default=None, min_length=1)
    reported_models: tuple[str, ...] = ()
    resolution_source: ModelResolutionSource

    @model_validator(mode='after')
    def validate_reported_models(self) -> Self:
        if len(self.reported_models) != len(set(self.reported_models)):
            raise ValueError('reported model identifiers must be unique')
        if self.resolved_model is not None and self.resolved_model not in self.reported_models:
            raise ValueError('resolved model must be one of the trace-reported models')
        if self.resolution_source == ModelResolutionSource.UNREPORTED:
            if self.resolved_model is not None or self.reported_models:
                raise ValueError('unreported model resolution cannot include resolved model identifiers')
        elif not self.reported_models:
            raise ValueError('reported model resolution requires at least one model identifier')
        return self


class HarnessRunResult(StrictModel):
    schema_version: Literal['simreplay.modelbench-harness.v0.1'] = MODELBENCH_HARNESS_SCHEMA_VERSION
    run_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    episode_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$')
    harness: HarnessKind
    status: HarnessRunStatus
    model: HarnessModelMetadata
    argv: tuple[str, ...] = Field(min_length=1)
    exit_code: int | None
    trace_event_count: int = Field(ge=0)
    usage: dict[str, JsonValue] | None = None
    raw_submission: str | None = None
    action: dict[str, JsonValue] | None = None
    failure_reason: str | None = None

    @model_validator(mode='after')
    def validate_result(self) -> Self:
        if self.status == HarnessRunStatus.SUCCESS:
            if (
                self.exit_code != 0
                or self.raw_submission is None
                or self.action is None
                or self.failure_reason is not None
            ):
                raise ValueError(
                    'successful harness runs require exit code 0, a raw submission, an action, and no failure reason'
                )
        else:
            if self.action is not None or not self.failure_reason:
                raise ValueError('unsuccessful harness runs require a failure reason and cannot expose an action')
        return self


class HarnessExecutor(Protocol):
    def __call__(
        self,
        plan: HarnessExecutionPlan,
        request: HarnessRunRequest,
    ) -> HarnessProcessOutput: ...


class ModelHarnessAdapter(Protocol):
    kind: HarnessKind

    def build_plan(self, request: HarnessRunRequest) -> HarnessExecutionPlan: ...

    def parse_result(
        self,
        request: HarnessRunRequest,
        plan: HarnessExecutionPlan,
        process: HarnessProcessOutput,
    ) -> HarnessRunResult: ...

    def run(
        self,
        request: HarnessRunRequest,
        executor: HarnessExecutor | None = None,
    ) -> HarnessRunResult: ...


class _CommandAdapter:
    kind: HarnessKind

    def build_plan(self, request: HarnessRunRequest) -> HarnessExecutionPlan:
        raise NotImplementedError

    def run(
        self,
        request: HarnessRunRequest,
        executor: HarnessExecutor | None = None,
    ) -> HarnessRunResult:
        if executor is None:
            raise ValueError('command harnesses require an external bounded executor')
        plan = self.build_plan(request)
        return self.parse_result(request, plan, executor(plan, request))

    def parse_result(
        self,
        request: HarnessRunRequest,
        plan: HarnessExecutionPlan,
        process: HarnessProcessOutput,
    ) -> HarnessRunResult:
        if plan.harness != self.kind:
            raise ValueError('execution plan belongs to a different harness adapter')
        events = _parse_jsonl(process.stdout)
        model = _model_metadata(self.kind, request.requested_model, events)
        usage = _reported_usage(events)
        if process.timed_out:
            return _failed_result(
                request,
                plan,
                process,
                HarnessRunStatus.TIMED_OUT,
                model,
                events,
                usage,
                'harness process exceeded its time limit',
            )
        if process.output_overflow:
            return _failed_result(
                request,
                plan,
                process,
                HarnessRunStatus.OUTPUT_OVERFLOW,
                model,
                events,
                usage,
                'harness process exceeded its output limit',
            )
        trace_error = _trace_failure(events)
        if process.exit_code != 0 or trace_error is not None:
            detail = trace_error or _bounded_failure_detail(process.stderr, process.exit_code)
            return _failed_result(
                request,
                plan,
                process,
                HarnessRunStatus.FAILED,
                model,
                events,
                usage,
                detail,
            )
        response = process.submission_text
        if response is None:
            structured_output = _final_structured_output(self.kind, events)
            if structured_output is not None:
                response = json.dumps(structured_output, sort_keys=True, separators=(',', ':'))
            else:
                response = _final_response_text(self.kind, events)
        try:
            action = _parse_exact_json_object(response)
        except ValueError as error:
            return _failed_result(
                request,
                plan,
                process,
                HarnessRunStatus.INVALID_OUTPUT,
                model,
                events,
                usage,
                str(error),
                raw_submission=response,
            )
        return HarnessRunResult(
            run_id=request.run_id,
            episode_id=request.episode_id,
            harness=self.kind,
            status=HarnessRunStatus.SUCCESS,
            model=model,
            argv=plan.argv,
            exit_code=process.exit_code,
            trace_event_count=len(events),
            usage=usage,
            raw_submission=response,
            action=action,
        )


class CodexCliAdapter(_CommandAdapter):
    """Build `codex exec` commands with native JSON-schema output enforcement."""

    kind = HarnessKind.CODEX_CLI

    def __init__(self, executable: str = 'codex') -> None:
        if not executable:
            raise ValueError('Codex executable cannot be empty')
        self._executable = executable

    def build_plan(self, request: HarnessRunRequest) -> HarnessExecutionPlan:
        argv = [
            self._executable,
            'exec',
            '--ephemeral',
            '--ignore-user-config',
            '--ignore-rules',
            '--skip-git-repo-check',
            '--sandbox',
            'read-only',
            '--model',
            request.requested_model,
            '--json',
            '--output-schema',
            str(request.action_schema_path),
            '--output-last-message',
            str(request.submission_path),
        ]
        if request.reasoning_effort is not None:
            argv.extend(('--config', f'model_reasoning_effort={json.dumps(request.reasoning_effort)}'))
        argv.append(request.prompt)
        return HarnessExecutionPlan(
            harness=self.kind,
            argv=tuple(argv),
            cwd=request.workspace,
            requested_model=request.requested_model,
            submission_path=request.submission_path,
            trace_format='jsonl',
            applied_maximum_turns=None,
            applied_reasoning_effort=request.reasoning_effort,
        )


class ClaudeCodeAdapter(_CommandAdapter):
    """Build non-interactive Claude Code commands with streamed JSON events."""

    kind = HarnessKind.CLAUDE_CODE

    def __init__(self, executable: str = 'claude') -> None:
        if not executable:
            raise ValueError('Claude Code executable cannot be empty')
        self._executable = executable

    def build_plan(self, request: HarnessRunRequest) -> HarnessExecutionPlan:
        action_schema = _action_schema_argument(request.action_schema_path)
        argv = (
            self._executable,
            '-p',
            request.prompt,
            '--output-format',
            'stream-json',
            '--verbose',
            '--model',
            request.requested_model,
            '--json-schema',
            action_schema,
            '--permission-mode',
            'plan',
            '--safe-mode',
            '--no-session-persistence',
            '--no-chrome',
            '--mcp-config',
            _EMPTY_CLAUDE_MCP_CONFIG,
            '--strict-mcp-config',
        )
        if request.reasoning_effort is not None:
            argv += ('--effort', request.reasoning_effort)
        return HarnessExecutionPlan(
            harness=self.kind,
            argv=argv,
            cwd=request.workspace,
            requested_model=request.requested_model,
            submission_path=request.submission_path,
            trace_format='jsonl',
            applied_maximum_turns=None,
            applied_reasoning_effort=request.reasoning_effort,
        )


class CursorAgentAdapter(_CommandAdapter):
    """Build non-interactive Cursor agent commands with streamed JSON events."""

    kind = HarnessKind.CURSOR_AGENT

    def __init__(self, executable: str = 'cursor-agent') -> None:
        if not executable:
            raise ValueError('Cursor agent executable cannot be empty')
        self._executable = executable

    def build_plan(self, request: HarnessRunRequest) -> HarnessExecutionPlan:
        argv = (
            self._executable,
            '-p',
            request.prompt,
            '--output-format',
            'stream-json',
            '--model',
            request.requested_model,
            '--mode',
            'ask',
            '--sandbox',
            'enabled',
            '--trust',
        )
        return HarnessExecutionPlan(
            harness=self.kind,
            argv=argv,
            cwd=request.workspace,
            requested_model=request.requested_model,
            submission_path=request.submission_path,
            trace_format='jsonl',
        )


ScriptValue: TypeAlias = Mapping[str, JsonValue] | str | HarnessRunResult
Script: TypeAlias = Callable[[HarnessRunRequest], ScriptValue]


class ScriptedHarnessAdapter:
    """In-memory deterministic harness for runner and conformance tests."""

    kind = HarnessKind.SCRIPTED

    def __init__(
        self,
        script: Script | ScriptValue,
        *,
        resolved_model: str = 'scripted-model',
    ) -> None:
        if not resolved_model:
            raise ValueError('scripted resolved model cannot be empty')
        if callable(script):
            self._script: Script = cast(Script, script)
        else:
            scripted_value = cast(ScriptValue, script)
            self._script = lambda _request: scripted_value
        self._resolved_model = resolved_model

    def build_plan(self, request: HarnessRunRequest) -> HarnessExecutionPlan:
        return HarnessExecutionPlan(
            harness=self.kind,
            argv=('<scripted-harness>', request.run_id),
            cwd=request.workspace,
            requested_model=request.requested_model,
            submission_path=request.submission_path,
            trace_format='in_memory',
        )

    def parse_result(
        self,
        request: HarnessRunRequest,
        plan: HarnessExecutionPlan,
        process: HarnessProcessOutput,
    ) -> HarnessRunResult:
        command_adapter = cast(_CommandAdapter, self)
        result = _CommandAdapter.parse_result(command_adapter, request, plan, process)
        return result.model_copy(update={'model': self._model_metadata(request)})

    def run(
        self,
        request: HarnessRunRequest,
        executor: HarnessExecutor | None = None,
    ) -> HarnessRunResult:
        del executor
        scripted = self._script(request)
        if isinstance(scripted, HarnessRunResult):
            if scripted.run_id != request.run_id or scripted.episode_id != request.episode_id:
                raise ValueError('scripted result is bound to a different run or episode')
            return scripted
        try:
            text = scripted if isinstance(scripted, str) else json.dumps(dict(scripted), allow_nan=False)
        except (TypeError, ValueError):
            text = None
        try:
            action = _parse_exact_json_object(text)
        except ValueError as error:
            return HarnessRunResult(
                run_id=request.run_id,
                episode_id=request.episode_id,
                harness=self.kind,
                status=HarnessRunStatus.INVALID_OUTPUT,
                model=self._model_metadata(request),
                argv=self.build_plan(request).argv,
                exit_code=0,
                trace_event_count=0,
                raw_submission=text,
                failure_reason=str(error),
            )
        return HarnessRunResult(
            run_id=request.run_id,
            episode_id=request.episode_id,
            harness=self.kind,
            status=HarnessRunStatus.SUCCESS,
            model=self._model_metadata(request),
            argv=self.build_plan(request).argv,
            exit_code=0,
            trace_event_count=0,
            raw_submission=text,
            action=action,
        )

    def _model_metadata(self, request: HarnessRunRequest) -> HarnessModelMetadata:
        return HarnessModelMetadata(
            requested_model=request.requested_model,
            resolved_model=self._resolved_model,
            reported_models=(self._resolved_model,),
            resolution_source=ModelResolutionSource.SCRIPTED,
        )


def _failed_result(
    request: HarnessRunRequest,
    plan: HarnessExecutionPlan,
    process: HarnessProcessOutput,
    status: HarnessRunStatus,
    model: HarnessModelMetadata,
    events: list[dict[str, JsonValue]],
    usage: dict[str, JsonValue] | None,
    failure_reason: str,
    raw_submission: str | None = None,
) -> HarnessRunResult:
    return HarnessRunResult(
        run_id=request.run_id,
        episode_id=request.episode_id,
        harness=plan.harness,
        status=status,
        model=model,
        argv=plan.argv,
        exit_code=process.exit_code,
        trace_event_count=len(events),
        usage=usage,
        raw_submission=raw_submission,
        failure_reason=failure_reason,
    )


def _parse_jsonl(payload: str) -> list[dict[str, JsonValue]]:
    events: list[dict[str, JsonValue]] = []
    for line in payload.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            decoded = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(decoded, dict):
            events.append(cast(dict[str, JsonValue], decoded))
    if not events and payload.strip():
        try:
            decoded = json.loads(payload)
        except json.JSONDecodeError:
            return []
        if isinstance(decoded, dict):
            events.append(cast(dict[str, JsonValue], decoded))
    return events


def _model_metadata(
    harness: HarnessKind,
    requested_model: str,
    events: list[dict[str, JsonValue]],
) -> HarnessModelMetadata:
    reported: list[str] = []
    resolved_candidates: list[str] = []
    for event in events:
        event_type = event.get('type')
        subtype = event.get('subtype')
        if event_type == 'system' and subtype == 'init':
            _append_model(reported, event.get('model'))
            if harness == HarnessKind.CURSOR_AGENT:
                _append_model(resolved_candidates, event.get('model'))
        if event_type in {'thread.started', 'turn.started', 'result'}:
            _append_model(reported, event.get('model'))
            if harness == HarnessKind.CODEX_CLI:
                _append_model(resolved_candidates, event.get('model'))
        if harness == HarnessKind.CLAUDE_CODE and event_type == 'result':
            model_usage = event.get('modelUsage')
            if isinstance(model_usage, dict):
                for model in model_usage:
                    _append_model(reported, model)
                    _append_model(resolved_candidates, model)
    unique = tuple(dict.fromkeys(reported))
    if not unique:
        return HarnessModelMetadata(
            requested_model=requested_model,
            resolution_source=ModelResolutionSource.UNREPORTED,
        )
    unique_candidates = tuple(dict.fromkeys(resolved_candidates))
    return HarnessModelMetadata(
        requested_model=requested_model,
        resolved_model=unique_candidates[0] if len(unique_candidates) == 1 else None,
        reported_models=unique,
        resolution_source=ModelResolutionSource.CLI_TRACE,
    )


def _append_model(models: list[str], value: JsonValue | object) -> None:
    if isinstance(value, str) and value.strip():
        models.append(value.strip())


def _reported_usage(events: list[dict[str, JsonValue]]) -> dict[str, JsonValue] | None:
    for event in reversed(events):
        usage = event.get('usage')
        if isinstance(usage, dict):
            return cast(dict[str, JsonValue], usage)
    return None


def _trace_failure(events: list[dict[str, JsonValue]]) -> str | None:
    for event in reversed(events):
        if event.get('type') == 'error':
            message = event.get('message')
            return message if isinstance(message, str) and message else 'harness trace reported an error'
        if event.get('type') == 'result' and (
            event.get('is_error') is True
            or (isinstance(event.get('subtype'), str) and event.get('subtype') != 'success')
        ):
            result = event.get('result')
            return result if isinstance(result, str) and result else 'harness trace reported an error'
    return None


def _final_structured_output(
    harness: HarnessKind,
    events: list[dict[str, JsonValue]],
) -> dict[str, JsonValue] | None:
    if harness != HarnessKind.CLAUDE_CODE:
        return None
    for event in reversed(events):
        if event.get('type') == 'result':
            structured_output = event.get('structured_output')
            if isinstance(structured_output, dict):
                return cast(dict[str, JsonValue], structured_output)
    return None


def _final_response_text(harness: HarnessKind, events: list[dict[str, JsonValue]]) -> str | None:
    for event in reversed(events):
        event_type = event.get('type')
        if event_type == 'result':
            result = event.get('result')
            if isinstance(result, str):
                return result
        if harness == HarnessKind.CODEX_CLI and event_type == 'item.completed':
            item = event.get('item')
            if isinstance(item, dict) and item.get('type') == 'agent_message':
                text = item.get('text')
                if isinstance(text, str):
                    return text
    return None


def _parse_exact_json_object(response: str | None) -> dict[str, JsonValue]:
    if response is None or not response.strip():
        raise ValueError('harness did not return a final response')
    try:
        decoded = json.loads(
            response,
            parse_constant=_reject_non_finite_json,
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except (json.JSONDecodeError, RecursionError, UnicodeError, ValueError) as error:
        raise ValueError('harness final response must be exactly one JSON object') from error
    if not isinstance(decoded, dict):
        raise ValueError('harness final response must be a JSON object')
    try:
        _require_finite_json_numbers(decoded)
    except ValueError as error:
        raise ValueError('harness final response must be exactly one JSON object') from error
    return cast(dict[str, JsonValue], decoded)


def _action_schema_argument(path: Path) -> str:
    try:
        decoded = json.loads(
            path.read_text(encoding='utf-8'),
            parse_constant=_reject_non_finite_json,
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except (OSError, json.JSONDecodeError, ValueError) as error:
        raise ValueError('action schema must be one finite JSON object') from error
    if not isinstance(decoded, dict):
        raise ValueError('action schema must be a JSON object')
    _require_finite_json_numbers(decoded)
    return json.dumps(decoded, allow_nan=False, sort_keys=True, separators=(',', ':'))


def _reject_non_finite_json(value: str) -> None:
    raise ValueError(f'non-finite JSON number is forbidden: {value}')


def _reject_duplicate_json_keys(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON key is forbidden: {key}')
        result[key] = value
    return result


def _require_finite_json_numbers(value: JsonValue) -> None:
    pending: list[tuple[JsonValue, int]] = [(value, 0)]
    while pending:
        current, depth = pending.pop()
        if depth > _MAX_JSON_NESTING_DEPTH:
            raise ValueError('JSON nesting depth exceeds the input limit')
        if isinstance(current, float) and not math.isfinite(current):
            raise ValueError('non-finite JSON number is forbidden')
        if isinstance(current, dict):
            pending.extend((nested, depth + 1) for nested in current.values())
        elif isinstance(current, list):
            pending.extend((nested, depth + 1) for nested in current)


def _bounded_failure_detail(stderr: str, exit_code: int | None) -> str:
    compact = ' '.join(stderr.strip().split())
    if compact:
        return compact[:500]
    return f'harness process exited with code {exit_code}'
