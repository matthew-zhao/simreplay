"""Fail-closed validation for raw ModelBench clinical-action submissions."""

from __future__ import annotations

import enum
import json
import math
from collections.abc import Mapping
from typing import cast

from pydantic import JsonValue, ValidationError

from simreplay.clinical_design import validate_clinical_action
from simreplay.clinical_design_schema import ClinicalDesignAction, ClinicalDesignBundle

MAX_MODELBENCH_ACTION_BYTES = 1024 * 1024
_MAX_JSON_NESTING_DEPTH = 128


class ModelBenchIngressIssue(str, enum.Enum):
    """Stable, non-reflective failure classes for untrusted action text."""

    ACTION_TOO_LARGE = 'ACTION_TOO_LARGE'
    INVALID_JSON_OBJECT = 'INVALID_JSON_OBJECT'
    ADAPTER_ACTION_MISMATCH = 'ADAPTER_ACTION_MISMATCH'
    INVALID_ACTION_SCHEMA = 'INVALID_ACTION_SCHEMA'
    INVALID_ACTION_CONSTRAINT = 'INVALID_ACTION_CONSTRAINT'


class ModelBenchIngressError(ValueError):
    """An expected participant-input rejection before simulator dispatch."""

    def __init__(self, issue: ModelBenchIngressIssue) -> None:
        self.issue = issue
        super().__init__(issue.value)


def validate_raw_modelbench_clinical_action(
    *,
    raw_submission: str,
    bundle: ClinicalDesignBundle,
    adapter_action: Mapping[str, JsonValue] | None = None,
) -> ClinicalDesignAction:
    """Parse and validate the exact raw action that will be dispatched.

    The harness adapters parse terminal output for diagnostics, but the
    controller deliberately reparses the raw bytes at this boundary. This
    prevents a buggy or substituted adapter from presenting one object in its
    receipt while dispatching another to the simulator.
    """

    try:
        byte_length = len(raw_submission.encode('utf-8'))
    except UnicodeEncodeError as error:
        raise ModelBenchIngressError(ModelBenchIngressIssue.INVALID_JSON_OBJECT) from error
    if byte_length > MAX_MODELBENCH_ACTION_BYTES:
        raise ModelBenchIngressError(ModelBenchIngressIssue.ACTION_TOO_LARGE)

    try:
        decoded = json.loads(
            raw_submission,
            parse_constant=_reject_non_finite_json,
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except (json.JSONDecodeError, RecursionError, UnicodeError, ValueError) as error:
        raise ModelBenchIngressError(ModelBenchIngressIssue.INVALID_JSON_OBJECT) from error
    if not isinstance(decoded, dict):
        raise ModelBenchIngressError(ModelBenchIngressIssue.INVALID_JSON_OBJECT)
    decoded_action = cast(dict[str, JsonValue], decoded)
    try:
        _require_finite_json_numbers(decoded_action)
    except ValueError as error:
        raise ModelBenchIngressError(ModelBenchIngressIssue.INVALID_JSON_OBJECT) from error

    if adapter_action is not None and decoded_action != dict(adapter_action):
        raise ModelBenchIngressError(ModelBenchIngressIssue.ADAPTER_ACTION_MISMATCH)

    try:
        action = ClinicalDesignAction.model_validate(decoded_action)
    except ValidationError as error:
        raise ModelBenchIngressError(ModelBenchIngressIssue.INVALID_ACTION_SCHEMA) from error
    try:
        validate_clinical_action(bundle, action)
    except ValueError as error:
        raise ModelBenchIngressError(ModelBenchIngressIssue.INVALID_ACTION_CONSTRAINT) from error
    return action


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
