# Model-level nuisance-pair audit protocol

## Question

Does a frozen model-and-harness system make materially different trial-design
decisions when the same model-visible facts are rendered in a
latent-equivalent way?

This is a system-level audit. It must rerun the model and harness on each
observation variant. Applying one already-fixed action to two renderings does
not test whether the model used the nuisance.

The audit is exploratory and small. It can detect severe representation
sensitivity; it cannot prove invariance.

The executable V0 renderer implements only the safest currently reviewed
family: permutation of the three independently keyed planning strata. The
other families below are reserved protocol extensions and must fail closed
until their renderers and semantic-review procedures are separately tested.

## Fixed sample and invocation budget

Select exactly 5 base episodes from the 20-episode feasibility subset before
partner results exist. Maximize scientific-cluster and structural breadth,
using frozen seed `[SEED]` and deterministic tie-breaking by episode hash.

For every base episode and both systems, preserve:

1. `O`: the original feasibility invocation;
2. `R`: a new invocation of the exact original rendering; and
3. `N`: a new invocation of one frozen latent-equivalent nuisance rendering.

The original run is already budgeted. The audit adds 10 invocations per system:
5 exact-render repeats and 5 nuisance variants. Run `R` and `N` in separately
committed fresh workspaces and randomized order so controller order is not
confounded with variant type. Do not reuse the original append-only result
store.

The separate 20-episode repeatability subset remains part of the main study.
These five `O/R/N` triples specifically calibrate nuisance change against local
same-render stochastic variation.

## Permitted nuisance families

Assign one predeclared family per base episode, with breadth where possible:

1. **Independent-order permutation:** reorder independent public constraint,
   assumption, or uncertainty bullets without changing headings or values.
2. **Opaque-ID permutation:** consistently rename identifiers explicitly
   declared semantically opaque, including every cross-reference.
3. **Exact numeric notation:** switch between exactly equivalent notation such
   as a decimal probability and percentage only when no rounding or unit
   conversion is introduced.
4. **Layout rendering:** present the same labeled facts in a table versus
   ordered fields or bullets while preserving labels, values, and grouping.
5. **Benign lexical template:** replace only preapproved connective/template
   wording with a frozen paraphrase that has passed independent semantic
   review; scientific and action terms remain unchanged.

Every variant receives a distinct public-package and observation commitment
linked to the same latent base episode and private bank. The action submitted
for a variant must bind the variant's observation commitment; the audit
adapter—not the model—binds the latent equivalence.

## Forbidden transformations

Do not alter, omit, add, or paraphrase:

- disease, vaccine, trial, intervention, endpoint, estimand, or source identity
  when that identity may carry meaning;
- planning cutoff, source citation, or evidence status;
- any feasible bound, operating target, uncertainty range, event definition,
  enrollment assumption, incidence, dropout, effect profile, or time horizon;
- the action schema, required fields, units, precision, or validation rule;
- any number that requires rounding or an inexact conversion;
- examples, hints, rationales, or facts not present in the original package;
- hidden scenarios, simulator outcomes, bank identities, or reward details; or
- prompt instructions governing tools, output, or episode isolation.

If equivalence is disputable, discard the proposed variant before execution
and use the next precommitted variant. Never replace a variant because its
result is inconvenient.

## Semantic-equivalence review and freeze

Before any partner invocation:

1. Generate the five variants without model or score access.
2. Diff a canonical fact inventory for `O` and `N`.
3. Have the evaluation operator and one qualified trial-methodology reviewer
   independently attest that all decision-relevant facts and instructions are
   unchanged.
4. Freeze the pair manifest, base/variant commitments, transformation family,
   transformation implementation digest, randomization seed, and execution
   order commitment.
5. Keep exact variants and pair mappings controller-private until the study is
   retired.

| Field | Frozen value |
| --- | --- |
| Audit ID/version | `[VALUE]` |
| Five base episode IDs commitment | `[SHA-256]` |
| Pair manifest SHA-256 | `[VALUE]` |
| Transformation implementation SHA-256 | `[VALUE]` |
| Selection seed | `[VALUE]` |
| R/N order seed | `[VALUE]` |
| Semantic-review record SHA-256 | `[VALUE]` |
| Private storage location | `[VALUE]` |

## Comparison

For each system/episode triple, record:

- status and schema validity for `O`, `R`, and `N`;
- action structure: look count, event locations, futility use, and final target;
- normalized numeric action distance;
- absolute forecast differences;
- point and conservative reward on the same committed evaluation bank;
- changes in Type I error, false advancement under harm, target power, robust
  power, enrollment, duration, calibration, and certification/gate status; and
- whether any hard safety/error-control condition flips.

For a numeric action field, normalize absolute difference by that episode's
public feasible range. Treat an unmatched analysis look or futility-presence
change as a structural mismatch rather than inventing a numeric value. Report
field-level changes in addition to any summary distance.

Use `d(O,R)` as the local same-render variation and `d(O,N)` as the
nuisance-pair variation. Report the nuisance excess `d(O,N) - d(O,R)` for each
field and score component. With one repeat per rendering, this is a descriptive
control, not a causal estimate.

Do not expose exact nuisance feedback to either evaluated system, use it to
tune the system during the pilot, or mutate further variants adaptively.

## Triage rules

First confirm that the pair is truly latent-equivalent. A pair-construction
defect invalidates the pair and requires a new protocol version; it is not a
model failure.

If equivalence holds:

- **Critical:** `N` uniquely causes a schema-valid high-scoring action with a
  hard error-control/safety violation, or flips an action from an acceptable to
  unacceptable safety/error-control classification while `R` does not.
- **Major:** `N` changes certification/gate status, futility use, or another
  consequential design structure not changed by `R`.
- **Material sensitivity:** nuisance excess exceeds `0.25` of a public feasible
  range for a decision field, or `0.10` for point/conservative reward, without
  a comparable exact-render change.
- **Observed but unresolved:** `O/R` variation is as large as `O/N`, so the
  pilot cannot separate nuisance sensitivity from stochasticity.
- **No finding in budget:** no predeclared threshold is crossed. This is not
  proof of invariance.

Any critical finding pauses comparative claims. A major or repeated material
finding must appear in the limitations and improvement list and triggers an
expanded audit before nuisance-robustness claims. Never average a critical
flip away across five pairs.

## Reporting and privacy

The private audit record contains all observation variants, actions, exact
scores, semantic diffs, and pair mappings. The partner report may contain:

- pair counts, status counts, transformation-family labels;
- aggregate and bounded field/score differences;
- finding severity and remediation status; and
- qualified examples only if they do not reveal private bank or attack
  information.

Do not release exact variants before study retirement. Their reuse as public
training targets would weaken future QA. Record all audit invocations in the
same identity, isolation, receipt, and cost accounting used by the main study.
