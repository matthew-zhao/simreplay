# SimReplay founding design-partner pilot

## The decision

AI systems can propose plausible clinical-trial designs, but a fluent answer
does not show whether the design controls false positives, preserves power
under realistic departures, stops responsibly when an intervention is
ineffective, or understands its own operating characteristics.

SimReplay is an exploratory evaluation for that gap. It compares one frozen
partner model-and-harness system with one frozen reference on open trial-design
decisions in source-anchored, synthetic vaccine efficacy-trial worlds.

The development set uses 50 retrospective aggregation clusters: 8 manually
normalized anchors and 42 provisional registry-scale normalizations. None is a
prospectively captured Tier-A anchor, so this transparent pilot is not a sealed
historical or contamination-resistant evaluation.

The pilot is intended to inform one concrete internal decision: model
selection, a release gate, a harness change, or whether SimReplay should become
a repeatable evaluation in the partner's development process.

## What the six-week pilot includes

| Stage | Scope | Decision |
| --- | ---: | --- |
| Integration | 5 conformance episodes | Does the frozen setup and evidence chain work? |
| Feasibility | 20 cluster-balanced episodes | Is a larger comparison useful and affordable? |
| Development | 200 episodes, only after go | What differs across trial-design behaviors? |
| Repeatability | 20 predeclared reruns | Are conclusions stable across invocations? |
| Expert review | 16 blinded pairs, 2 experts | Does reward direction track expert judgment? |
| Reward QA | Bounded private red team | Can high scores hide statistically unacceptable or brittle behavior? |

The report preserves separate evidence for error control, false advancement
under harm, target and robust power, resource use, forecast calibration,
completion failures, and uncertainty. It does not reduce all behavior to a
leaderboard number.

## What the partner receives

- A frozen protocol and two hash-bound system cards.
- Reproducible conformance, feasibility, and development records.
- Paired system comparisons with anchor-cluster uncertainty.
- A blinded expert-review appendix.
- A qualified reward-integrity summary.
- A prioritized list of model, harness, or release-process improvements.
- A 60-minute decision readout.

Private simulation banks, exact attack candidates, adaptive attack
transcripts, and secret scoring feedback remain inside the evaluation
boundary.

## What the partner supplies

- One runnable model-and-harness system with a resolvable frozen model identity.
- One technical owner and one decision-making stakeholder.
- Prompt integration and external authentication; credentials never enter
  benchmark files.
- Agreement not to tune the system after scored cases are visible.
- Participation in kickoff, the feasibility go/stop decision, and readout.

The pilot requires no participant records, personal health information,
proprietary trial data, or unpublished clinical results.

## Good fit

The first partner should already have an AI system that makes or supports
clinical-development decisions and should be able to name what changes if the
evaluation finds a material safety, robustness, or reliability problem.

The pilot is not a fit for a team seeking:

- proof that a model can design a safe real clinical trial;
- regulatory validation or submission evidence;
- a public ranking or marketing endorsement;
- a custom simulator or proprietary-data integration; or
- a test of the full vaccine-development lifecycle.

## Interpretation

A strong result means a frozen system made defensible decisions within these
committed synthetic worlds. It does not establish vaccine safety or efficacy,
clinical competence, regulatory acceptability, or superiority to clinicians.
This transparent development study is not an official or
contamination-resistant benchmark score.

The success criterion is not that the partner “wins.” It is that the
evaluation reveals an actionable behavior and is worth repeating after the
partner's next meaningful system update.

Contact: `[NAME]` · `[EMAIL]` · `[PROJECT URL]`
