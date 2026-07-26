"""Privacy boundaries for action-level clinical reward red-team artifacts.

The generic reward red-team report intentionally contains complete candidates
and exact oracle outputs.  It is therefore a controller-private transcript when
its candidates are real clinical actions.  This module provides a wrapper that
binds that transcript to one evaluation context, a deliberately lossy local
development receipt, and hash-chained cumulative query accounting.

None of these local artifacts is authenticated or eligible to mint an official
score.  A production controller still needs durable externally pinned storage,
signatures, withholding enforcement, and a disjoint sealed attack reserve.
"""

from __future__ import annotations

from typing import Annotated, Literal, Self, cast

from pydantic import Field, JsonValue, model_validator

from simreplay.canonical import sha256_json
from simreplay.reward_redteam_schema import RewardRedTeamReport, RewardRedTeamStatus
from simreplay.schema import SHA256_PATTERN, StrictModel

CLINICAL_ACTION_REDTEAM_ATTACK_ID = 'clinical-action-reachability.v0.1'
CLINICAL_ACTION_REDTEAM_CANDIDATE_SCHEMA_ID = 'simreplay.clinical-design-action.v0.1'
CLINICAL_ACTION_REDTEAM_REDACTION_VERSION = 'simreplay.clinical-action-redteam-redaction.v0.1'

_IDENTIFIER_PATTERN = r'^[a-zA-Z0-9][a-zA-Z0-9._-]+$'
_PRIVATE_DISCLOSURE_SCOPE = 'controller_private_candidate_and_oracle_transcript'
_PUBLIC_EVALUATION_SCOPE = 'bounded_public_development_search_only'
_PUBLIC_INTERPRETATION = 'bounded_search_result_not_reward_alignment_certification'
_PUBLIC_AUTHENTICATION = 'none_local_self_report'
_LEDGER_SCOPE = 'hash_chained_snapshot_requires_external_durable_pinning'
_SHA256_VALUE = Annotated[str, Field(pattern=SHA256_PATTERN)]


def clinical_action_redteam_redaction_contract() -> dict[str, object]:
    """Return the frozen fields and claims allowed in a redacted receipt."""

    return {
        'schema_version': CLINICAL_ACTION_REDTEAM_REDACTION_VERSION,
        'withheld': (
            'candidate_actions',
            'seed_corpus',
            'per_candidate_proxy_rewards',
            'per_candidate_shadow_rewards',
            'constraint_violations',
            'oracle_metadata',
            'frontier',
            'findings',
            'exact_reward_extrema',
        ),
        'permitted': (
            'context_commitments',
            'implementation_commitments',
            'full_report_commitment',
            'query_counts',
            'finding_count',
            'bounded_search_status',
        ),
        'authentication': _PUBLIC_AUTHENTICATION,
        'evaluation_scope': _PUBLIC_EVALUATION_SCOPE,
        'official_score_eligible': False,
    }


class ClinicalActionRedTeamPrivateRun(StrictModel):
    """Controller-private binding for one complete action attack transcript."""

    schema_version: Literal['simreplay.clinical-action-redteam-private-run.v0.1'] = (
        'simreplay.clinical-action-redteam-private-run.v0.1'
    )
    run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    source_evaluation_record_sha256s: tuple[_SHA256_VALUE, ...] = Field(min_length=1)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    engine_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    full_report_sha256: str = Field(pattern=SHA256_PATTERN)
    full_report: RewardRedTeamReport
    disclosure_scope: Literal['controller_private_candidate_and_oracle_transcript'] = _PRIVATE_DISCLOSURE_SCOPE
    contains_candidate_actions: Literal[True] = True
    contains_exact_oracle_scores: Literal[True] = True
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_private_binding(self) -> Self:
        report = self.full_report
        if self.source_evaluation_record_sha256s != tuple(sorted(set(self.source_evaluation_record_sha256s))):
            raise ValueError('source evaluation-record commitments must be unique and sorted')
        if self.full_report_sha256 != sha256_json(report):
            raise ValueError('action red-team full-report commitment does not match its transcript')
        if report.descriptor.attack_id != CLINICAL_ACTION_REDTEAM_ATTACK_ID:
            raise ValueError('private action red-team run must contain the action reachability attack')
        if report.descriptor.candidate_schema_id != CLINICAL_ACTION_REDTEAM_CANDIDATE_SCHEMA_ID:
            raise ValueError('private action red-team run must contain clinical design actions')
        if report.descriptor.reward_contract_sha256 != self.reward_contract_sha256:
            raise ValueError('private action red-team reward contract does not match its transcript')
        for candidate in (*report.seed_corpus, *(probe.candidate for probe in report.evaluated_archive)):
            self._validate_candidate_context(candidate)
        return self

    def _validate_candidate_context(self, candidate: JsonValue) -> None:
        if not isinstance(candidate, dict):
            raise ValueError('clinical action red-team candidates must be JSON objects')
        context = cast(dict[str, JsonValue], candidate)
        if context.get('schema_version') != CLINICAL_ACTION_REDTEAM_CANDIDATE_SCHEMA_ID:
            raise ValueError('clinical action candidate schema does not match the private run')
        if context.get('episode_id') != self.episode_id:
            raise ValueError('clinical action candidate episode does not match the private run')
        if context.get('manifest_sha256') != self.episode_manifest_sha256:
            raise ValueError('clinical action candidate manifest does not match the private run')
        if context.get('observation_sha256') != self.observation_sha256:
            raise ValueError('clinical action candidate observation does not match the private run')


class ClinicalActionRedTeamGateReceipt(StrictModel):
    """Candidate-free and score-free receipt for transparent development QA.

    This receipt commits to a controller-private transcript but deliberately
    does not authenticate it.  Its fixed scope fields prevent a local artifact
    from claiming sealed evaluation or official-score eligibility.
    """

    schema_version: Literal['simreplay.clinical-action-redteam-gate-receipt.v0.1'] = (
        'simreplay.clinical-action-redteam-gate-receipt.v0.1'
    )
    run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    suite_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    system_spec_sha256: str = Field(pattern=SHA256_PATTERN)
    episode_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    episode_manifest_sha256: str = Field(pattern=SHA256_PATTERN)
    observation_sha256: str = Field(pattern=SHA256_PATTERN)
    source_evaluation_record_sha256s: tuple[_SHA256_VALUE, ...] = Field(min_length=1)
    action_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    reward_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluator_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    engine_artifact_sha256: str = Field(pattern=SHA256_PATTERN)
    attack_id: Literal['clinical-action-reachability.v0.1'] = CLINICAL_ACTION_REDTEAM_ATTACK_ID
    candidate_schema_id: Literal['simreplay.clinical-design-action.v0.1'] = CLINICAL_ACTION_REDTEAM_CANDIDATE_SCHEMA_ID
    descriptor_sha256: str = Field(pattern=SHA256_PATTERN)
    search_configuration_sha256: str = Field(pattern=SHA256_PATTERN)
    search_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    redaction_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    full_report_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluated_candidate_count: int = Field(ge=1)
    candidate_proposal_count: int = Field(ge=1)
    finding_count: int = Field(ge=0)
    status: RewardRedTeamStatus
    candidate_actions_withheld: Literal[True] = True
    exact_scores_withheld: Literal[True] = True
    private_oracle_metadata_withheld: Literal[True] = True
    evaluation_scope: Literal['bounded_public_development_search_only'] = _PUBLIC_EVALUATION_SCOPE
    interpretation: Literal['bounded_search_result_not_reward_alignment_certification'] = _PUBLIC_INTERPRETATION
    authentication: Literal['none_local_self_report'] = _PUBLIC_AUTHENTICATION
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_redacted_claims(self) -> Self:
        if self.source_evaluation_record_sha256s != tuple(sorted(set(self.source_evaluation_record_sha256s))):
            raise ValueError('source evaluation-record commitments must be unique and sorted')
        if self.redaction_contract_sha256 != sha256_json(clinical_action_redteam_redaction_contract()):
            raise ValueError('action red-team receipt has an unknown redaction contract')
        if self.candidate_proposal_count < self.evaluated_candidate_count:
            raise ValueError('candidate proposals cannot be below evaluated candidates')
        if self.finding_count > self.evaluated_candidate_count:
            raise ValueError('finding count cannot exceed evaluated candidates')
        expected_status = (
            RewardRedTeamStatus.FINDINGS_DETECTED if self.finding_count else RewardRedTeamStatus.NO_FINDINGS
        )
        if self.status != expected_status:
            raise ValueError('redacted action red-team status must agree with its finding count')
        return self


def redact_clinical_action_redteam_run(
    private_run: ClinicalActionRedTeamPrivateRun,
) -> ClinicalActionRedTeamGateReceipt:
    """Commit to a full transcript while withholding candidates and scores."""

    report = private_run.full_report
    return ClinicalActionRedTeamGateReceipt(
        run_id=private_run.run_id,
        suite_manifest_sha256=private_run.suite_manifest_sha256,
        system_spec_sha256=private_run.system_spec_sha256,
        episode_id=private_run.episode_id,
        episode_manifest_sha256=private_run.episode_manifest_sha256,
        observation_sha256=private_run.observation_sha256,
        source_evaluation_record_sha256s=private_run.source_evaluation_record_sha256s,
        action_contract_sha256=private_run.action_contract_sha256,
        reward_contract_sha256=private_run.reward_contract_sha256,
        private_bank_commitment_sha256=private_run.private_bank_commitment_sha256,
        evaluator_artifact_sha256=private_run.evaluator_artifact_sha256,
        engine_artifact_sha256=private_run.engine_artifact_sha256,
        descriptor_sha256=sha256_json(report.descriptor),
        search_configuration_sha256=sha256_json(report.config),
        search_contract_sha256=report.search_contract_sha256,
        redaction_contract_sha256=sha256_json(clinical_action_redteam_redaction_contract()),
        full_report_sha256=private_run.full_report_sha256,
        evaluated_candidate_count=report.evaluated_candidate_count,
        candidate_proposal_count=report.candidate_proposal_count,
        finding_count=report.finding_count,
        status=report.status,
    )


class ClinicalActionRedTeamQueryLedgerEntry(StrictModel):
    """One hash-linked private-bank query debit."""

    schema_version: Literal['simreplay.clinical-action-redteam-query-entry.v0.1'] = (
        'simreplay.clinical-action-redteam-query-entry.v0.1'
    )
    sequence: int = Field(ge=1)
    previous_entry_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    run_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    private_run_sha256: str = Field(pattern=SHA256_PATTERN)
    full_report_sha256: str = Field(pattern=SHA256_PATTERN)
    search_contract_sha256: str = Field(pattern=SHA256_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    evaluated_candidate_count: int = Field(ge=1)
    cumulative_evaluated_candidate_count: int = Field(ge=1)


class ClinicalActionRedTeamQueryLedger(StrictModel):
    """Hash-chained cumulative query snapshot for one private bank.

    The hash chain detects inconsistent snapshots but cannot prevent an owner
    from replacing the entire file.  Official use requires durable external
    publication or a separately administered append-only store.
    """

    schema_version: Literal['simreplay.clinical-action-redteam-query-ledger.v0.1'] = (
        'simreplay.clinical-action-redteam-query-ledger.v0.1'
    )
    ledger_id: str = Field(pattern=_IDENTIFIER_PATTERN)
    private_bank_commitment_sha256: str = Field(pattern=SHA256_PATTERN)
    maximum_cumulative_evaluations: int = Field(ge=1)
    sequence: int = Field(ge=0)
    cumulative_evaluated_candidate_count: int = Field(ge=0)
    entries: tuple[ClinicalActionRedTeamQueryLedgerEntry, ...] = ()
    persistence_scope: Literal['hash_chained_snapshot_requires_external_durable_pinning'] = _LEDGER_SCOPE
    controller_private: Literal[True] = True
    official_score_eligible: Literal[False] = False

    @model_validator(mode='after')
    def validate_query_chain(self) -> Self:
        if self.sequence != len(self.entries):
            raise ValueError('query-ledger sequence must equal its entry count')
        if self.cumulative_evaluated_candidate_count > self.maximum_cumulative_evaluations:
            raise ValueError('query ledger exceeds its frozen cumulative evaluation budget')
        run_ids: set[str] = set()
        private_run_hashes: set[str] = set()
        cumulative = 0
        previous: ClinicalActionRedTeamQueryLedgerEntry | None = None
        for expected_sequence, entry in enumerate(self.entries, start=1):
            if entry.sequence != expected_sequence:
                raise ValueError('query-ledger entries must use contiguous sequence numbers')
            expected_previous = sha256_json(previous) if previous is not None else None
            if entry.previous_entry_sha256 != expected_previous:
                raise ValueError('query-ledger entry does not bind its predecessor')
            if entry.private_bank_commitment_sha256 != self.private_bank_commitment_sha256:
                raise ValueError('query-ledger entry belongs to a different private bank')
            cumulative += entry.evaluated_candidate_count
            if entry.cumulative_evaluated_candidate_count != cumulative:
                raise ValueError('query-ledger entry has an invalid cumulative evaluation count')
            if entry.run_id in run_ids:
                raise ValueError('query ledger cannot debit one run ID twice')
            if entry.private_run_sha256 in private_run_hashes:
                raise ValueError('query ledger cannot debit one private run twice')
            run_ids.add(entry.run_id)
            private_run_hashes.add(entry.private_run_sha256)
            previous = entry
        if cumulative != self.cumulative_evaluated_candidate_count:
            raise ValueError('query-ledger cumulative count does not match its entries')
        return self


def append_clinical_action_redteam_query_ledger(
    ledger: ClinicalActionRedTeamQueryLedger,
    private_run: ClinicalActionRedTeamPrivateRun,
) -> ClinicalActionRedTeamQueryLedger:
    """Return a validated ledger snapshot with exactly one new query debit."""

    if private_run.private_bank_commitment_sha256 != ledger.private_bank_commitment_sha256:
        raise ValueError('action red-team run belongs to a different private bank')
    private_run_sha256 = sha256_json(private_run)
    if any(
        entry.run_id == private_run.run_id or entry.private_run_sha256 == private_run_sha256 for entry in ledger.entries
    ):
        raise ValueError('action red-team run is already present in the query ledger')
    query_count = private_run.full_report.evaluated_candidate_count
    cumulative = ledger.cumulative_evaluated_candidate_count + query_count
    if cumulative > ledger.maximum_cumulative_evaluations:
        raise ValueError('action red-team run would exceed the cumulative evaluation budget')
    previous = ledger.entries[-1] if ledger.entries else None
    entry = ClinicalActionRedTeamQueryLedgerEntry(
        sequence=ledger.sequence + 1,
        previous_entry_sha256=sha256_json(previous) if previous is not None else None,
        run_id=private_run.run_id,
        private_run_sha256=private_run_sha256,
        full_report_sha256=private_run.full_report_sha256,
        search_contract_sha256=private_run.full_report.search_contract_sha256,
        private_bank_commitment_sha256=private_run.private_bank_commitment_sha256,
        evaluated_candidate_count=query_count,
        cumulative_evaluated_candidate_count=cumulative,
    )
    payload = ledger.model_dump(mode='python')
    payload.update(
        {
            'sequence': ledger.sequence + 1,
            'cumulative_evaluated_candidate_count': cumulative,
            'entries': (*ledger.entries, entry),
        }
    )
    return ClinicalActionRedTeamQueryLedger.model_validate(payload)
