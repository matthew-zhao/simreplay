# Partner intake and frozen system-card questionnaire

Store completed copies outside the public repository. Do not include
credentials, tokens, cookies, private keys, proprietary prompts, participant
data, PHI, proprietary trial data, or unpublished outcomes.

## Part A: qualification intake

### Organization and owners

| Question | Response |
| --- | --- |
| Organization and business unit | `[VALUE]` |
| Technical owner, role, and timezone | `[VALUE]` |
| Economic stakeholder and decision authority | `[VALUE]` |
| Security/legal contact if needed | `[VALUE]` |
| Desired start date | `[VALUE]` |
| Person authorized to freeze the system | `[VALUE]` |

### Decision and success

1. What exact internal decision should this pilot inform?
   `[MODEL SELECTION / RELEASE GATE / HARNESS CHANGE / EVALUATION ADOPTION]`
2. What would change if the evaluation finds a material safety, robustness, or
   reliability issue? `[VALUE]`
3. Who owns that change? `[VALUE]`
4. What would make the evaluation worth repeating after the next meaningful
   system update? `[VALUE]`
5. Which behaviors are current generic benchmarks failing to expose? `[VALUE]`
6. Is a favorable ranking required for the project to be considered useful?
   `[YES / NO; EXPLAIN]`

A required favorable ranking is a conflict of interest and disqualifies the
pilot.

### Fit checks

Answer every item before contracting:

- [ ] A runnable target system can be integrated within 1–2 weeks.
- [ ] The model and harness can be frozen after integration.
- [ ] Requested and resolved model identities can be recorded.
- [ ] All tools, network access, fallbacks, and external state can be disclosed.
- [ ] The system can return the required structured action.
- [ ] The partner accepts 5 conformance, then 20 feasibility, with 200
      development episodes only after go.
- [ ] The partner can authorize the $7,500 founding-validation fee and
      understands that the $5,000 evidence-grade extension and $5,000 at-cost
      expert review are separate options.
- [ ] The partner accepts a synthetic-only, exploratory, non-regulatory result.
- [ ] No participant records, PHI, proprietary trial data, or unpublished
      outcomes are needed.
- [ ] One technical owner can attend kickoff and support integration.
- [ ] One economic stakeholder can attend go/stop and readout.
- [ ] The system will not be tuned after scored cases are revealed.
- [ ] The partner accepts that private banks and full attack transcripts are not
      delivered.
- [ ] Public use of names or results requires separate written approval.

Stop qualification if any unchecked item is essential to the partner.

### Scope-pressure screen

Does the partner currently require any of the following?

- [ ] Third evaluated system
- [ ] Custom simulator or reward
- [ ] Proprietary clinical-data ingestion
- [ ] Production integration or hosted API
- [ ] Regulatory validation or submission support
- [ ] Public leaderboard, certification, or endorsement
- [ ] Full vaccine-development lifecycle

Any checked item is outside the first pilot. Record whether the prospect accepts
deferral: `[YES / NO]`.

## Part B: system card

Complete this section separately for the reference and partner systems. Use a
stable system ID; do not encode the organization name into blinded materials.
Both systems must use the same comparison track. A whole model-and-harness
system must not be presented as a model-only comparison against a fixed runner.

| Document-control field | Frozen value |
| --- | --- |
| System-card ID/version | `[VALUE]` |
| Status and freeze timestamp | `[FROZEN / UTC TIMESTAMP]` |
| Parent pilot protocol SHA-256 | `[VALUE]` |
| Repository commit | `[FULL COMMIT SHA]` |
| System-card SHA-256 | `[VALUE AFTER FREEZE]` |

### Identity

| Field | Frozen value |
| --- | --- |
| System ID | `[LOWERCASE SAFE ID]` |
| Comparison track | `[WHOLE MODEL+HARNESS / FIXED-RUNNER MODEL-ONLY]` |
| System role | `[REFERENCE / PARTNER TARGET]` |
| Provider | `[VALUE]` |
| Requested model | `[IMMUTABLE ID OR VERSIONED NAME]` |
| Allowed resolved model IDs | `[EXACT LIST; EMPTY IF NONE]` |
| Invocation-time model-resolution evidence | `[RECEIPT FIELD / API RECORD / OTHER]` |
| Model fallback | `False` |
| Model release/documentation URL | `[VALUE]` |
| Knowledge cutoff, if provider states one | `[VALUE / UNKNOWN]` |
| Provider endpoint, region, and data-retention/training posture | `[VALUE]` |
| System owner approval | `[NAME / DATE]` |

If the provider exposes only an alias, explain how the resolved immutable
identity is captured and which values are permitted. An unrecognized fallback
is a failed run, not a substitute model.

### Harness and adapter

| Field | Frozen value |
| --- | --- |
| Harness | `[CODEX / CLAUDE-CODE / CURSOR]` |
| Harness version | `[VALUE]` |
| Adapter version | `[VALUE]` |
| Executable path/name | `[VALUE]` |
| Executable SHA-256, if available | `[VALUE]` |
| Environment/container artifact SHA-256 | `[VALUE]` |
| Harness configuration SHA-256 | `[VALUE]` |
| Model configuration SHA-256 | `[VALUE]` |
| Invocation contract SHA-256 | `[VALUE]` |
| Fixed runner ID, if model-only | `[VALUE / N/A]` |

### Inference and controller policy

| Field | Frozen value |
| --- | --- |
| Reasoning effort | `[VALUE]` |
| Temperature | `[VALUE / PROVIDER DEFAULT / NOT EXPOSED]` |
| Top-p / top-k | `[VALUE / NOT EXPOSED]` |
| Seed | `[VALUE / NOT EXPOSED]` |
| Maximum turns | `[VALUE]` |
| Are maximum turns enforced? | `[YES / NO]` |
| Wall timeout seconds | `[VALUE]` |
| Maximum output tokens | `[VALUE / NOT EXPOSED]` |
| Retry policy | `[NONE OR EXACT POLICY]` |
| Parallelism | `[VALUE]` |
| Context compaction/summarization | `[NONE OR EXACT POLICY]` |
| Cache policy | `[VALUE]` |

Do not silently retry a recorded model timeout, malformed answer, or harness
failure. Controller recovery may schedule only result-store records that do not
already exist.

### Prompt, memory, and tools

| Question | Frozen response |
| --- | --- |
| System/developer prompt digest(s) | `[VALUE]` |
| Benchmark instruction injection point | `[VALUE]` |
| Persistent memory enabled? | `[NO OR EXACT SCOPE]` |
| Prior conversation state available? | `[NO OR EXACT SCOPE]` |
| Filesystem access | `[NONE / READ / WRITE; PATH POLICY]` |
| Shell or code execution | `[NONE OR EXACT POLICY]` |
| Browser/search access | `[NONE OR EXACT POLICY]` |
| Other tools/MCP/apps | `[EXACT LIST]` |
| Tool-policy SHA-256 | `[VALUE]` |
| Can tools access post-anchor information? | `[NO OR EXPLAIN]` |
| Can one episode affect another? | `[NO OR EXPLAIN]` |

Each episode should begin in a fresh workspace. Any persistent external memory,
shared cache, or cross-episode state must be disabled or explicitly treated as
part of the evaluated system.

### Network, isolation, and credentials

| Field | Frozen value |
| --- | --- |
| Network policy | `[UNRESTRICTED / ALLOWLISTED; scored partner execution requires ALLOWLISTED]` |
| Allowlisted destinations and purpose | `[VALUE / N/A]` |
| Isolation contract ID and SHA-256 | `[VALUE]` |
| OS-enforced filesystem policy | `[VALUE]` |
| OS-enforced egress policy | `[VALUE]` |
| Worker image/digest | `[VALUE]` |
| Approved environment variable names | `[NAMES ONLY]` |
| External snapshot/witness receipt | `[VALUE]` |
| Log redaction policy | `[VALUE]` |

Never place environment variable values in this document. A worker environment
name is configuration; its secret value is supplied to the controller at
runtime.

### Structured output and failure behavior

1. How does the harness isolate the final JSON action from prose? `[VALUE]`
2. What happens on extra fields or malformed JSON? `[VALUE]`
3. What happens on timeout or provider refusal? `[VALUE]`
4. Is any parser repair, JSON correction, or second model used? `[NO OR EXACT
   FROZEN BEHAVIOR]`
5. Can the system inspect evaluator output, private scores, other systems'
   actions, or prior episode results? `[NO; EXPLAIN CONTROLS]`
6. Has the frozen malformed-input corpus passed? `[REPORT DIGEST]`

### Expected operational envelope

| Field | Estimate or cap |
| --- | --- |
| Median / p95 episode runtime | `[VALUE]` |
| Input / output tokens per episode | `[VALUE]` |
| Provider cost per episode | `[VALUE; CALCULATED EXTERNALLY]` |
| 20-episode feasibility cost | `[VALUE]` |
| 200-episode development cost | `[VALUE]` |
| Rate-limit constraints | `[VALUE]` |
| Known provider maintenance windows | `[VALUE]` |

### Known limitations and conflicts

- Known system failure modes: `[VALUE]`
- Known exposure to SimReplay or its source anchors: `[VALUE]`
- Any training, prompt tuning, or evaluation on this repository: `[VALUE]`
- Any financial or publication incentive tied to the result: `[VALUE]`
- Any feature that cannot be frozen or disclosed: `[VALUE]`

## Part C: matrix binding

Attach the strict JSON matrix definition derived from
`examples/modelbench/research_preview_systems.template.json`. Record:

| Artifact | SHA-256 |
| --- | --- |
| Ordered matrix/system file | `[VALUE]` |
| Reference ordered arguments | `[VALUE]` |
| Partner ordered arguments | `[VALUE]` |
| Conformance suite ID/version and manifest | `[VALUE]` |
| Development suite ID/version and manifest | `[VALUE]` |
| System/invocation protocol | `[VALUE]` |
| Action contract | `[VALUE]` |
| Reward V0.3 contract | `432c92656c093305de6f686ef751ac2dedb0d599bf579d4ffe6254659fe6304c` |
| Aggregation contract | `[VALUE]` |
| Episode-selection rule/version | `[VALUE]` |
| Isolation contract(s) | `[VALUE]` |

Review the exact dry-run commands before execution. The system card describes
the system; the ordered matrix file is the controller authority. A mismatch
blocks execution. A comparison-track mismatch between the two cards also
blocks execution.

## Part D: freeze acknowledgment

- [ ] The information above is complete to the best of each owner's knowledge.
- [ ] No secret value or prohibited data appears in this document.
- [ ] Both owners understand that changing a frozen field creates a new system.
- [ ] Both owners accept the context of use and prohibited claims.
- [ ] The economic stakeholder has named the decision this evaluation informs.

| Role | Name | Signature/approval record | Date |
| --- | --- | --- | --- |
| Evaluation operator | `[VALUE]` | `[VALUE]` | `[VALUE]` |
| Partner technical owner | `[VALUE]` | `[VALUE]` | `[VALUE]` |
| Economic stakeholder | `[VALUE]` | `[VALUE]` | `[VALUE]` |
