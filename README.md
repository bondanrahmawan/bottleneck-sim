# Bottleneck Economy Simulator

WP0–WP3 implemented the deterministic four-node V0 economy and its robustness
harness. WP4 reviewed the controlled evidence and selected **Stop** on
2026-08-22. Version 0.4.0 is the final V0 experimental implementation; it is
not a validated product foundation.

```text
Copper → Grid service → Data-center service → Compute service
```

The repository preserves the WP0–WP3 schema, demand, allocation, price,
expectation, investment, project-lifecycle, reconciliation, attribution,
candidate-cycle, sweep, and refinement machinery.

Prices, costs, profits, and NPV use a numeraire. The model still has no cash,
credit, ownership, monetary closure, substitution, randomness, agents, or
player mechanics.

The [authoritative V0 specification and dated WP4 decision](./bottleneck_economy_simulator_assessment.md)
govern interpretation of this repository.

## Final V0 result

| Claim | Result |
|---|---|
| Numerical integrity | **Passed.** All 89 tests passed, and the sweep had zero invariant failures. |
| E1–E4 controlled mechanics | **Passed.** Settling, lagged capacity, accounting, and local-versus-propagated bottleneck behavior met their acceptance criteria. |
| Canonical investment-cycle hypothesis | **Failed.** Canonical E5 and the minimum-lag control each produced zero candidate cycles. |
| Robustness across the sweep | **Failed.** Only 10 of 108 runs contained a candidate cycle, and none of the 19 stable regions contained one. |
| Development decision | **Stop.** WP4 is complete; V0 does not justify continued product development. |

The cycles detected in 10 isolated sweep runs were horizon-edge linkages, not
robust lag-driven cycles: approvals occurred long after the original binding
episode and every reported price trough was the final simulated tick. Factor-2
refinement preserved numerical behavior and bottleneck ordering, but E5 only
preserved zero cycles versus zero cycles. It therefore reproduced the failed
economic result rather than rescuing the hypothesis.

## Quick start on Windows

Double-click [`launch.cmd`](./launch.cmd) for a guided menu. The launcher needs
Python 3.12 or newer but does not require package installation when started from
this checkout. It lists the bundled scenarios, constructs the CLI commands, and
writes reports to unique directories under `outputs/launcher/`.

The guided actions are Validate, Run, E5 comparison, the complete 108-case
sweep, and factor-2 refinement. E5 and Sweep still report the expected preserved
exit code 3 result; the launcher explains that this is completed evidence, not a
launcher crash.

After package installation, the same menu is available from a terminal:

```powershell
bottleneck-sim-launcher
```

This launcher changes only access to the existing V0 commands. It does not
change the model, scenarios, parameters, acceptance criteria, or WP4 **Stop**
decision.

## Requirements and reproducibility

Python 3.12 or newer is required. Runtime code uses only the standard library;
the test extra installs pytest.

```powershell
python -m pip install -e ".[test]"
```

Run the following from the repository root. The first commands create a unique
temporary directory, so reproduction never writes into the repository's
`outputs/` directory.

```powershell
$reproRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("bottleneck-sim-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $reproRoot | Out-Null

python -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "Tests returned $LASTEXITCODE; expected 0." }

python -m bottleneck_sim e5 "scenarios/v0_cycle.json" "scenarios/v0_cycle_min_lag.json" --output (Join-Path $reproRoot "e5")
if ($LASTEXITCODE -ne 3) { throw "E5 returned $LASTEXITCODE; expected 3." }

python -m bottleneck_sim sweep "scenarios/v0_cycle.json" --matrix "scenarios/v0_sweep.json" --output (Join-Path $reproRoot "sweep")
if ($LASTEXITCODE -ne 3) { throw "Sweep returned $LASTEXITCODE; expected 3." }

python -m bottleneck_sim refine "scenarios/v0_ramp.json" --factor 2 --output (Join-Path $reproRoot "e3-refinement")
if ($LASTEXITCODE -ne 0) { throw "E3 refinement returned $LASTEXITCODE; expected 0." }

python -m bottleneck_sim refine "scenarios/v0_cycle.json" --factor 2 --output (Join-Path $reproRoot "e5-refinement")
if ($LASTEXITCODE -ne 0) { throw "E5 refinement returned $LASTEXITCODE; expected 0." }

$reproRoot
```

Expected command results are:

| Reproduction command | Expected exit code | Meaning |
|---|---:|---|
| `python -m pytest -q` | 0 | Automated suite passes. |
| Canonical/minimum-lag E5 comparison | 3 | Preserved E5 acceptance failure: neither fixture has a candidate cycle. |
| 108-run sweep | 3 | Sweep completes without invariant failure, but its E5 robustness acceptance fails. |
| E3 factor-2 refinement | 0 | E3 refinement comparison passes. |
| E5 factor-2 refinement | 0 | Refinement faithfully agrees on zero cycle presence. |

Exit code 3 from the E5 and sweep commands is the expected, preserved
acceptance result for final V0. It is not an installation or runtime error.
Invalid input, invariant failure, or unsafe/incomplete output instead returns
exit code 2.

Every output command refuses a non-empty directory. `--overwrite` removes
children only inside the exact named directory; it is unnecessary with the
unique temporary paths above. Validation and E5 scenario comparison occur
before sweep output creation.

## Candidate-cycle evidence

A candidate cycle is not ordinary price movement. For one locally constrained
sector, the detector requires this evidence chain in order:

1. A local-bottleneck episode.
2. At least two consecutive ticks of `pressure_signal > epsilon`.
3. Project approval and its matching deterministic start event.
4. Completion exactly one configured build lag after start.
5. Operating capacity above
   `expected_demand / planning_target_utilization + epsilon`.
6. At least two consecutive ticks of `pressure_signal < -epsilon`.
7. A post-binding price peak followed by a lower trough.

Equal-price peak and trough ties use the earliest tick. Amplitude is
`peak_price / trough_price - 1`; duration is negative-pressure start minus
local-binding start. Projects with no modeled construction input retain WP2’s
same-tick approval/start semantics, with deterministic intra-tick event order.

At most one cycle is selected per local-binding episode and sector. If several
projects complete the chain, the earliest approval wins and project ID breaks a
tie. A project is never reused. Reports retain rejected sequences and their
reasons. Upstream-propagated service shortage is never substituted for local
bottleneck evidence.

Normal `summary.json` now contains `candidate_cycles`,
`candidate_cycle_rejections`, and a real detection status.

## E5 canonical versus minimum lag

`v0_cycle.json` is the E3 ramp economics with canonical
`trend_weight = 0.5` and build lags 40, 20, 8, and 4. The minimum-lag control
changes only all four build lags to one tick; a strict comparison rejects any
other economic difference.

Canonical E5 requires at least one complete candidate cycle. The control is
materially reduced under the declared rule:

- Rule A: zero control cycles; or
- Rule B: control maximum amplitude and total local-binding duration are each
  at most half their canonical values.

The comparison always states which rule was evaluated and writes the evidence
even when E5 fails. A candidate cycle becomes a validated robust cycle only
after E5 and time-step refinement pass; detection alone makes no such claim.

The E5 output contains `canonical/`, `minimum_lag/`,
`e5_comparison.json`, and volatile `e5_metadata.json`.

## Sweep and stable regions

The canonical matrix is the ordered Cartesian product of:

- alpha: 0.02, 0.05, 0.10, 0.20
- beta: 0.00, 0.50, 0.80
- elasticity: low 0.25, baseline 0.50, high 1.00
- trend weight: 0.00, 0.50, 1.00

It produces exactly 108 sequential runs. Every derived run applies alpha and
beta to every market, elasticity globally, and trend weight to every sector,
while clearing scenario-specific acceptance and preserving the loaded base
scenario.

The final eight quarterly ticks classify a run as settled only when maximum
absolute price change is at most 0.02, maximum unmet share is at most 0.01, no
project is approved, and no invariant fails.

A stable region is an adjacent 2×2 alpha/beta rectangle at fixed elasticity and
trend weight whose four completed, settled runs share compressed local
bottleneck ordering and cycle presence. First local-binding times must span at
most two quarters. If cycles exist, each representative duration must lie
within 25% of the rectangle median. Every qualifying and rejected rectangle is
reported; a single run cannot pass the gate.

The sweep layout is:

```text
sweep_metadata.json              volatile wall-clock metadata
normalized_base_scenario.json
normalized_matrix.json
runs.jsonl
aggregate_summary.json
runs/<run-id>/                   normal per-run output layout
```

All records, including failed and unsettled combinations, remain in
`runs.jsonl`.

## Time-step refinement

`refine_scenario(scenario, factor)` is pure and requires an integer factor of
at least two. It scales horizons, lags, lives, flow capacities, project sizes,
construction coefficients, costs, discounting, price adjustment, damping,
expectation weight, and expansion limits according to the authoritative
specification. Prices, floors, unit variable costs, elasticities, service
recipes, utilizations, trend weight, absolute copper inventory, reserved
construction input, and recorded total/input costs are preserved.

Reference demand is treated as a quarterly-rate observation at each original
tick boundary. Each subperiod linearly interpolates toward the next boundary,
then divides the rate by the factor. The final observation is held flat, and
the path length is exactly `original_horizon_ticks * factor`.

Refinement writes:

```text
refinement_metadata.json         volatile wall-clock metadata
normalized_original_scenario.json
normalized_refined_scenario.json
original/
refined/
comparison.json
```

Reports convert refined service flows and capacities back to quarterly rates
and ticks back to calendar quarters. E3 compares bottleneck ordering,
first-binding time, settled classification, and invariants. E5 additionally
compares cycle presence, evidence-stage order, sector order, duration, and
amplitude; project IDs need not match across time steps.

## Deterministic outputs and attribution

Every normal run writes:

- `run_metadata.json`
- `normalized_scenario.json`
- `snapshots.jsonl`
- `investment_decisions.jsonl`
- `projects.jsonl`
- `summary.json`

Only metadata contains wall-clock time. Deterministic JSON uses UTF-8, LF
endings, sorted keys, finite numbers, stable record order, and no absolute
paths.

A **service shortage** means demand exceeds effective potential supply after
upstream constraints. A **local bottleneck** means the node’s own capacity is
binding after upstream availability is accounted for. Both remain separately
reported throughout run, cycle, sweep, and refinement evidence.

## Reopening rule

WP4 is complete. Continued work requires an explicit new specification
decision from the user. Reopening is not authorized merely by finding favorable
parameters. Any future experiment must predeclare its causal contract,
canonical fixture, control, sweep, refinement test, and failure rule before
code changes. The present Stop decision must not be silently rewritten as
Revise or Proceed.

WP3R, V1, UI, player, portfolio, AI, monetary closure, parameter retuning, and
all later feature work remain unauthorized.
