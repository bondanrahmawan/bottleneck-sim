# Bottleneck Economy Simulator — Development Specification

**Status:** Authoritative V0 specification  
**Version:** 1.0  
**Date:** 2026-08-19

## 1. Purpose and authority

This document defines the first development target for the Bottleneck Economy
Simulator. V0 is a deterministic aggregate-sector simulation of a four-node
production chain:

```text
Copper → Grid service → Data-center service → Compute service
```

The arrow does not always mean that the source is consumed as a recurring
operating input:

- Copper is a storable commodity used to construct grid capacity.
- Grid service is a non-storable operating input for data-center service.
- Data-center service is a non-storable operating input for compute service.
- Compute service is sold into an exogenous, price-sensitive final market.

Sections 1–16 are the implementation contract for V0. Section 17 describes
future work and is not part of V0 acceptance. Section 18 restates the binding
development rule.

If code and this document disagree, either change the code or amend this
document deliberately. Do not silently introduce additional sectors, agents,
market mechanisms, or player features.

## 2. Product hypothesis

The broader product asks:

> When one production constraint becomes abundant, which constraint becomes
> binding next, how long does it remain binding, and who captures the resulting
> economic rent?

AI is a later scenario driver, not the foundational mechanism. The foundational
mechanism is delayed capacity response in a dependency network.

V0 does not attempt to prove an AI investment thesis. It tests whether a small,
auditable dynamic model can produce stable and explainable bottleneck movement
without confusing economic lag with numerical instability.

## 3. V0 delivery boundary

### 3.1 Required

V0 must provide:

1. One aggregate sector for each of copper, grid service, data-center service,
   and compute service.
2. Explicit separation of commodity inventory, service flows, capacity stocks,
   and construction projects.
3. Quarterly deterministic simulation ticks.
4. Price-sensitive final compute demand.
5. Derived upstream demand.
6. Quantity rationing when capacity is insufficient.
7. Adaptive price discovery with bounded inputs and positive prices.
8. Adaptive sector expectations and endogenous capacity investment.
9. Fixed construction lags and project pipelines.
10. Machine-readable scenario input and JSON output.
11. Invariant checks, controlled experiments, and parameter sweeps.
12. A CLI runner and automated tests.

### 3.2 Explicitly excluded

V0 must not include:

- Individual consumers or companies.
- LLM agents.
- AI capability or productivity shocks.
- Energy, labor, land, chips, or government.
- Credit, banks, interest-rate policy, or a closed monetary economy.
- Asset markets, portfolio management, or a player.
- Substitution between production recipes.
- Randomness or seed-dependent behavior.
- A web UI.
- Calibration claims about the real economy.

The V0 engine is an aggregate dynamic model, not an agent-based model and not a
general-equilibrium model.

## 4. Success and failure

V0 succeeds only if all of the following are true:

1. Static cases converge to their expected fixed point or documented price
   floor.
2. A one-time demand shock has bounded overshoot and settles after the shock.
3. A finite demand ramp can be tracked with bounded error.
4. Capacity never appears before its construction lag expires.
5. Copper and project-capacity accounting reconcile every tick.
6. The same scenario produces byte-equivalent deterministic result files on
   repeated runs; volatile run metadata is excluded from this comparison.
7. Qualitative bottleneck ordering survives a documented stable region of price
   parameters and a smaller integration time step.
8. Any boom–investment–overcapacity–bust cycle survives time-step refinement
   and is traceable to expectations and build lags.

V0 fails if:

- No price-parameter region both reacts to shortage and avoids persistent
  solver-generated oscillation.
- Small changes to damping, adjustment speed, or tick duration arbitrarily
  reorder the bottlenecks.
- Results depend on unlogged state or iteration order.
- A reported cycle disappears under time-step refinement.
- The implementation cannot explain every quantity and price transition from
  the prior snapshot.

Surprising output is not a validation criterion. A model can be surprising and
wrong.

## 5. Time, units, and numerical conventions

### 5.1 Canonical time step

One V0 tick is one quarter. All rates and lags in scenario files are expressed
per quarter.

The engine must retain a `periods_per_year` configuration value so the same
scenario can later be transformed and run at a smaller time step. The default
is `4`.

### 5.2 Units

V0 uses normalized units. They are explicit but not presented as empirical
estimates.

| Quantity | Unit |
|---|---|
| Commodity or service flow | units per quarter |
| Capacity | maximum units per quarter |
| Copper inventory | copper units |
| Price | numeraire units per output unit |
| Construction cost | numeraire units per capacity unit |
| Build lag and economic life | quarters |
| Discount rate | fraction per quarter |

All recipe coefficients must carry a clear interpretation such as “grid-service
units required per data-center-service unit.” Do not mix annual and quarterly
values inside engine state.

### 5.3 Numerical rules

- Quantities, capacities, inventories, prices, and project sizes must never be
  negative.
- Use a scenario-configured `epsilon` for safe division; default `1e-9`.
- Use full floating-point precision in engine state.
- Round only when rendering reports.
- Iterate markets and projects in stable identifier order.
- Reject non-finite values immediately with the tick and field path included in
  the error.

## 6. Domain model

### 6.1 Market

Each market contains:

```text
id
kind                         commodity | service
price
price_floor
adjustment_speed             alpha
damping_weight               beta
previous_pressure_signal
price_target_utilization
demand
potential_supply
transacted
unmet_demand
pressure_signal
```

`demand`, `potential_supply`, `transacted`, and `unmet_demand` are recomputed
each tick and retained in the snapshot for diagnosis.

### 6.2 Sector

Each sector contains:

```text
id
market_id
capacity
variable_cost_per_unit
operating_input_market_id    nullable
operating_input_per_output
expected_price
expected_demand
expectation_weight
trend_weight
planning_target_utilization
expansion_cost_per_capacity
construction_input_market_id nullable
construction_input_per_capacity
build_lag
economic_life
quarterly_discount_rate
minimum_project_size
maximum_project_size
maximum_expansion_fraction
```

There is one sector per market in V0. The schema must not assume this remains
true in later versions.

### 6.3 Copper inventory

Only copper is storable in V0. Its state is:

```text
opening_inventory
production
sales
ending_inventory
target_inventory
```

Grid, data-center, and compute services expire within the tick and have no
inventory.

### 6.4 Construction project

Each project contains:

```text
id
sector_id
capacity_size
decision_tick
status                       waiting_for_input | under_construction |
                             complete | retired
construction_input_required
construction_input_reserved
start_tick                   nullable
completion_tick              nullable
retirement_tick              nullable
expected_total_cost
actual_input_cost
```

Projects waiting for copper are served in `(decision_tick, id)` order. Copper
may be reserved over multiple ticks. A project starts only when its entire
construction-input requirement has been reserved.

`construction_input_reserved` is cumulative assigned input. It is not reset
when construction starts, so the ledger continues to identify copper embedded
in projects after they leave the waiting queue.

Projects that require no modeled construction input start on their decision
tick. A project completes at the beginning of `completion_tick`, exactly
`build_lag` ticks after `start_tick`. Completed capacity becomes operational
before demand is planned for that tick.

Completed projects retire at the beginning of `retirement_tick`. Initial
capacity has a scenario-configured retirement schedule; the default V0 fixture
does not retire initial capacity within its horizon.

## 7. V0 production network

The canonical network is:

| Sector | Operating input | Construction input | Default build lag |
|---|---|---|---:|
| Copper | None | None modeled | 40 quarters |
| Grid service | None modeled | Copper | 20 quarters |
| Data-center service | Grid service | None modeled | 8 quarters |
| Compute service | Data-center service | None modeled | 4 quarters |

The lags are normalized scenario assumptions, not forecasts.

Every V0 build lag must be an integer of at least one tick. A one-tick lag is
the minimum-delay control used in experiments; same-tick capacity activation is
not permitted.

For default recipe coefficients of `1.0`, potential service capacity is:

```text
grid_potential = grid_capacity

data_center_potential = min(
    data_center_capacity,
    grid_capacity / data_center_grid_input_per_output
)

compute_potential = min(
    compute_capacity,
    data_center_potential / compute_data_center_input_per_output
)
```

The implementation must use configured coefficients rather than assuming
`1.0`.

`data_center_grid_input_per_output` and
`compute_data_center_input_per_output` below are readable aliases for the
corresponding sector’s generic `operating_input_per_output` field.
`grid_copper_input_per_capacity` is the grid sector’s
`construction_input_per_capacity` field.

### 7.1 Canonical normalized fixture

The initial scenario files use the following normalized values. These values
exist to make development reproducible; they are not empirical claims.

| Market | Initial price | Price floor | Alpha | Beta | Price target utilization |
|---|---:|---:|---:|---:|---:|
| Copper | 0.25 | 0.25 | 0.10 | 0.50 | 0.85 |
| Grid service | 0.10 | 0.10 | 0.10 | 0.50 | 0.85 |
| Data-center service | 0.10 | 0.10 | 0.10 | 0.50 | 0.85 |
| Compute service | 1.00 | 0.25 | 0.10 | 0.50 | 0.85 |

| Sector | Initial capacity | Variable cost | Expansion cost | Build lag | Economic life |
|---|---:|---:|---:|---:|---:|
| Copper | 120 | 0.25 | 8.0 | 40 | 120 |
| Grid service | 100 | 0.05 | 6.0 | 20 | 120 |
| Data-center service | 90 | 0.08 | 4.0 | 8 | 60 |
| Compute service | 80 | 0.15 | 2.0 | 4 | 32 |

Additional canonical values are:

```text
data_center_grid_input_per_output       = 1.0
compute_data_center_input_per_output    = 1.0
grid_copper_input_per_capacity          = 0.5
copper_target_inventory                 = 10.0
expectation_weight                      = 0.25
trend_weight                            = 0.50
planning_target_utilization             = 0.85
quarterly_discount_rate                 = 0.02
minimum_project_size                    = 2.0
maximum_project_size                    = 20.0
maximum_expansion_fraction              = 0.10
reference_compute_price                 = 1.0
demand_elasticity                       = 0.5
epsilon                                 = 1e-9
initial_pressure_signal                 = 0.0
```

All sectors use the same project-size parameters in the canonical fixture.
Expected prices begin at the corresponding initial market prices. The
canonical constant scenario uses reference compute demand `68`, because
`0.85 * 80 = 68`; this places the compute market at its initial fixed point.

The constant scenario runs for 24 quarters. The canonical step scenario runs
for 100 quarters, holds demand at `68` for four ticks, then changes it once to
`100` and holds it there.

The canonical ramp scenario runs for 100 quarters: demand is `68` for four
warm-up ticks, rises linearly to `120` over the next twelve ticks, and then
remains at `120`. E1 and E2 disable investment. E3–E5 enable it unless the
experiment specifies otherwise.

Changing a fixture to make a failing experiment pass is a specification change,
not ordinary tuning. Record the reason and retain the prior fixture for
comparison.

## 8. Demand, allocation, and production

### 8.1 Final compute demand

Each scenario supplies a reference-demand path `reference_compute_demand[t]`.
Actual compute demand is:

```text
D_compute(t) = max(
    0,
    reference_compute_demand(t)
    * (P_compute(t) / reference_compute_price) ^ (-demand_elasticity)
)
```

`reference_compute_price` and `demand_elasticity` are scenario parameters. A
zero elasticity is allowed for controlled tests but must not be the default
dynamic scenario.

### 8.2 Backward demand planning

Demand is propagated from compute toward grid before production executes:

```text
requested_data_center = min(D_compute, compute_capacity)
                        * compute_data_center_input_per_output

requested_grid = min(requested_data_center, data_center_capacity)
                 * data_center_grid_input_per_output
```

This represents desired production subject to the requesting sector’s own
capacity, but before it knows how much upstream input will actually be
allocated.

Copper demand is the remaining unreserved copper requirement of all
`waiting_for_input` grid projects.

Accordingly, market demand is defined as follows:

```text
copper market demand       = outstanding project copper requirement
grid market demand         = requested_grid
data-center market demand  = requested_data_center
compute market demand      = D_compute
```

Upstream operating demand is fixed-coefficient and price-inelastic in V0. Its
prices affect profits and investment, but do not cause operating substitution.

### 8.3 Forward allocation and production

V0 has one buyer in each service market, so allocation is deterministic:

```text
grid_transacted = min(requested_grid, grid_capacity)

data_center_transacted = min(
    requested_data_center,
    data_center_capacity,
    grid_transacted / data_center_grid_input_per_output
)

compute_transacted = min(
    D_compute,
    compute_capacity,
    data_center_transacted / compute_data_center_input_per_output
)
```

The service-market `potential_supply` values are the structural potentials from
Section 7, before current-tick demand is applied. Market `transacted` values are
`grid_transacted`, `data_center_transacted`, and `compute_transacted`
respectively.

Unmet service demand is lost at the end of the tick. It is reported but not
backlogged.

Copper production is:

```text
desired_copper_production = max(
    0,
    copper_demand + target_inventory - opening_inventory
)

copper_production = min(copper_capacity, desired_copper_production)
copper_available = opening_inventory + copper_production
copper_sales = min(copper_demand, copper_available)
ending_inventory = copper_available - copper_sales
```

For the copper market:

```text
copper_potential_supply = opening_inventory + copper_capacity
copper_transacted = copper_sales
```

Copper sales are assigned to waiting projects in stable FIFO order and increase
their reserved input. Unfilled project demand remains queued.

### 8.4 Transactions and profits

For each service sector:

```text
revenue = output_transacted * output_price
input_cost = operating_input_transacted * operating_input_price
variable_cost = output_transacted * variable_cost_per_unit
operating_profit = revenue - input_cost - variable_cost
```

For copper, inventory sales generate revenue and production generates variable
cost. Construction-input purchases are recorded on the project at the observed
copper price.

Profit is a diagnostic and an investment signal in V0. It is not a cash balance
and does not claim monetary closure.

Existing capacity supplies requested output whenever physical inputs are
available, even when current operating profit is negative. V0 has no shutdown,
bankruptcy, entry, or exit decision. Copper production likewise follows the
inventory-and-orders rule rather than a current-price supply curve.

## 9. Price discovery

V0 uses price discovery with quantity rationing, not instantaneous market
clearing.

### 9.1 Capacity pressure

For service markets:

```text
reference_supply = price_target_utilization * potential_supply

raw_pressure = (demand - reference_supply)
               / max(demand, reference_supply, epsilon)
```

For copper:

```text
reference_supply = price_target_utilization * copper_capacity
                   + opening_inventory

raw_pressure = (copper_demand - reference_supply)
               / max(copper_demand, reference_supply, epsilon)
```

If both demand and reference supply are below `epsilon`, raw pressure is zero.
Clamp raw pressure to `[-1, 1]`.

### 9.2 Damping and price update

```text
signal(t) = beta * signal(t-1) + (1 - beta) * raw_pressure(t)

P(t+1) = max(
    price_floor,
    P(t) * exp(alpha * signal(t))
)
```

`alpha` and `beta` are configured per market. Baseline scenarios must begin
with the same values for all service markets so that later per-market tuning is
visible and justified.

No code may silently clamp price changes beyond the formula above. If an
additional safety bound becomes necessary, add it to this specification and to
the output diagnostics.

## 10. Expectations and investment

### 10.1 Adaptive expectations

After transactions, each sector updates expected price:

```text
expected_price(t+1) =
    expectation_weight * observed_price(t)
    + (1 - expectation_weight) * expected_price(t)
```

Demand at the sector’s market is forecast over its build lag with a deliberately
myopic linear trend:

```text
recent_change = observed_demand(t) - observed_demand(t-1)

forecast_demand_at_completion = max(
    0,
    observed_demand(t)
    + trend_weight * build_lag * recent_change
)
```

At tick zero, `recent_change` is defined as zero. `expected_demand` in sector
state stores `forecast_demand_at_completion` from the most recent decision.

The forecast ignores competitors’ future projects and substitution. This is an
explicit behavioral assumption intended to permit overbuilding; it must be
logged with every investment decision.

### 10.2 Capacity target

```text
target_capacity = forecast_demand_at_completion / planning_target_utilization

committed_capacity = operating_capacity
                     + waiting_project_capacity
                     + under_construction_capacity

capacity_gap = max(0, target_capacity - committed_capacity)
```

### 10.3 Profitability test

Expected unit operating margin is:

```text
expected_margin = expected_output_price
                  - operating_input_per_output * expected_input_price
                  - variable_cost_per_unit
```

The present-value annuity factor for quarterly discount rate `r` and economic
life `n` is:

```text
annuity_factor = n                         when r = 0
annuity_factor = (1 - (1 + r)^(-n)) / r   otherwise
```

Expected value per capacity unit is:

```text
expected_operating_value = expected_margin
                           * planning_target_utilization
                           * annuity_factor

expected_construction_input_cost =
    construction_input_per_capacity * expected_construction_input_price

unit_npv = expected_operating_value
           - expansion_cost_per_capacity
           - expected_construction_input_cost
```

A sector may approve a project only when `unit_npv > 0` and `capacity_gap` is at
least `minimum_project_size`.

For a sector without an operating input, the input-price term is zero. For a
sector with an operating input, `expected_input_price` is the expected output
price held by the upstream sector that supplies that market. The investment
decision in step 12 uses the expectations just updated in step 11.

### 10.4 Project size

```text
growth_limit = maximum_expansion_fraction * max(capacity, minimum_project_size)

project_size = min(
    capacity_gap,
    growth_limit,
    maximum_project_size
)
```

Do not round project size unless a scenario explicitly supplies a construction
lot size.

At most one project per sector may be approved per tick in V0. The investment
decision log must include the forecast, committed capacity, gap, expected
margin, annuity factor, unit NPV, approved size, and rejection reason.

Project identifiers use the deterministic form
`{sector_id}-{decision_tick:06d}-{sequence:02d}`. Sequence starts at zero within
each sector and decision tick.

## 11. Tick execution order

The engine must execute each tick in this order:

```text
1.  Complete and retire projects scheduled for this tick.
2.  Load the tick’s reference compute demand.
3.  Calculate price-sensitive final compute demand.
4.  Propagate desired service demand backward through the chain.
5.  Calculate outstanding copper demand from waiting grid projects.
6.  Produce and allocate copper; update project reservations.
7.  Start newly fully reserved grid projects.
8.  Allocate service inputs and produce forward through the chain.
9.  Calculate revenue, costs, operating profit, and unmet demand.
10. Calculate market pressure and next-tick prices.
11. Update sector expectations.
12. Evaluate investment and create new project decisions.
13. Check all invariants.
14. Emit the immutable end-of-tick snapshot.
15. Advance the tick.
```

Newly approved projects do not receive copper until the next tick. This avoids
iteration-order dependence between investment and allocation.

Prices calculated in step 10 become active at the beginning of the next tick.

## 12. Accounting boundary and invariants

### 12.1 Monetary boundary

V0 uses a numeraire for prices, costs, profits, and NPV calculations. It does
not model money stocks, funding constraints, household income, saving, debt, or
ownership. Therefore V0 must not assert that total money is conserved or call
itself stock-flow consistent.

A closed monetary economy is a V1 design task. It will require explicit sector
balance sheets and double-entry transaction rules rather than a single
total-money assertion.

### 12.2 Required invariants

The engine must assert after every tick:

```text
all finite numeric fields are finite
all prices >= their price floors > 0
all quantities, capacities, inventories, and project sizes >= 0
transacted <= demand + epsilon
transacted <= potential supply + epsilon
unmet demand = max(0, demand - transacted), within tolerance

opening copper inventory + copper production
    = copper sales + ending copper inventory, within tolerance

sum(copper assigned to projects this tick) = copper sales, within tolerance
sum(project reserved input at tick end)
    = sum(project reserved input at tick start) + copper sales, within tolerance
for every project: reserved construction input <= required input + epsilon

sector capacity
    = configured surviving initial capacity
      + completed non-retired project capacity, within tolerance

no project completes before start_tick + build_lag
project identifiers are unique
exactly one snapshot exists per completed tick
```

Invariant failure terminates the run with a non-zero exit status. Do not repair
state silently.

## 13. Bottleneck and cycle diagnostics

For each market, report:

```text
utilization = transacted / max(potential_supply, epsilon)
unmet_share = unmet_demand / max(demand, epsilon)
capacity_pressure = demand / max(potential_supply, epsilon)
price_change = price(t) / price(t-1) - 1
pipeline_ratio = project_capacity_in_pipeline / max(capacity, epsilon)
```

A market is operationally binding when:

```text
demand > potential_supply + tolerance
```

The primary bottleneck is the binding market with the highest `unmet_share`.
Ties are resolved by stable market identifier order. This is an operational
diagnostic, not a claim about a formal general-equilibrium shadow price.

A candidate boom–bust cycle must show all of the following in order:

```text
binding capacity
→ persistent positive price pressure
→ approved investment
→ delayed capacity completion
→ capacity above forecast demand
→ negative price pressure and falling price
```

The report must link each stage to the relevant ticks and project identifiers.

## 14. Scenario and output contracts

### 14.1 Scenario file

Scenario files are JSON and must contain:

```text
schema_version
scenario_id
description
horizon_ticks
periods_per_year
epsilon
reference_compute_price
demand_elasticity
investment_enabled
reference_compute_demand[]
markets{}
sectors{}
initial_inventory{}
initial_projects[]
initial_retirements[]
acceptance{}
```

Unknown fields must produce a validation error. Missing required fields must
produce a validation error that includes the JSON path. Defaults are permitted
only when documented in the schema and included in the normalized scenario
written to the output directory.

`reference_compute_demand` must contain exactly `horizon_ticks` finite,
non-negative values. `investment_enabled` is global in V0. The optional
`acceptance` object supplies numeric limits such as maximum overshoot, settling
window, and calendar-time tolerance for experiment scenarios; it is not used by
ordinary exploratory runs.

### 14.2 Output directory

Every run writes:

```text
run_metadata.json
normalized_scenario.json
snapshots.jsonl
investment_decisions.jsonl
projects.jsonl
summary.json
```

`run_metadata.json` includes the schema version, scenario hash, engine version,
command, start time, completion status, and numeric tolerances. Wall-clock time
must not enter `normalized_scenario.json`, JSONL event files, or `summary.json`.
Those files—not `run_metadata.json`—form the byte-equivalence set for the
determinism check.

Deterministic JSON files use UTF-8, LF line endings, sorted object keys, finite
JSON numbers, no absolute filesystem paths, and a final newline. JSONL writes
one compact object per line in tick and stable identifier order. The scenario
hash is calculated from the same canonical encoding used for
`normalized_scenario.json`.

`summary.json` includes:

- Final market and sector state.
- Maximum and average unmet share by market.
- First binding tick and binding duration by market.
- Project approvals, starts, completions, and retirements.
- Price minima, maxima, and maximum single-tick change.
- Candidate cycles and their evidence ticks.
- Invariant-check count.

### 14.3 CLI

The minimum commands are:

```text
python -m bottleneck_sim validate scenarios/v0_constant.json
python -m bottleneck_sim run scenarios/v0_constant.json --output outputs/v0_constant
python -m bottleneck_sim sweep scenarios/v0_ramp.json --matrix scenarios/v0_sweep.json --output outputs/v0_sweep
```

Commands return non-zero status for invalid input, invariant failure, or
incomplete output. A run or sweep configured to evaluate an `acceptance` object
also returns non-zero when those criteria fail.

The CLI must refuse to write into a non-empty output directory. An explicit
`--overwrite` flag may replace files only inside the exact output directory
named by the command; it must not delete or recreate a parent directory.

## 15. Validation plan

Validation has four layers. Passing a higher layer does not excuse failure at a
lower layer.

Experiment scenario files and their numeric `acceptance` objects must be
committed before evaluating the run. If a threshold changes after observing a
failure, preserve the failed scenario, create a new scenario version, and state
the model reason for the change.

### 15.1 Unit and invariant tests

Required tests include:

- Zero pressure leaves price unchanged.
- Shortage increases next-tick price.
- Surplus decreases next-tick price without crossing the floor.
- Damping uses the prior signal exactly once.
- Demand elasticity has the correct sign.
- Production and transactions never exceed effective capacity.
- Copper is conserved with and without inventory.
- Partial copper reservation persists across ticks.
- A project starts only after full input reservation.
- A project completes and retires on the specified ticks.
- Pipeline capacity is not counted as operating capacity.
- Repeated runs produce identical files in the documented byte-equivalence set.

### 15.2 Controlled experiments

#### E1 — Static fixed point

- Constant reference compute demand.
- Investment disabled.
- Capacities configured above demand.
- Prices initialized at their analytically expected compute-market fixed point
  or service-market floor.

For positive elasticity `e`, reference demand `D_ref`, compute potential `C`,
and compute price-target utilization `u`, the compute fixed-point price is:

```text
P_fixed = reference_compute_price * (D_ref / (u * C)) ^ (1 / e)
```

E1 must use positive elasticity. Upstream service and copper prices begin at
their floors in the canonical fixture.

**Pass:** quantities remain constant within tolerance; prices remain at the
fixed point or floor; no projects appear.

#### E2 — One-time compute-demand shock

- Begin from E1.
- Apply one permanent step increase in reference compute demand.
- Investment disabled.
- Retain compute as the unique lowest effective-capacity node in the fixture.

**Pass:** compute reports unmet demand immediately after the step; no other node
binds first; the final compute price is within 1% of the analytical fixed point;
final absolute raw compute pressure is at most `0.005`; final compute unmet share
is zero; and no single-tick price increase exceeds `exp(alpha) - 1` plus numeric
tolerance.

#### E3 — Finite demand ramp

- Increase reference demand for a fixed number of ticks, then hold it constant.
- Investment enabled.
- Set `trend_weight = 0` to test delayed capacity response without trend
  extrapolation.

**Pass:** new projects obey their lags; tracking error is bounded; prices settle
after the ramp and construction response; every bottleneck transition is
explainable from snapshots.

#### E4 — Remove one constraint

- Duplicate E3 but add sufficient initial capacity to the first binding node.

**Pass:** the original node no longer binds during the same interval. Any new
bottleneck must be downstream- or upstream-consistent with the production
network. This test checks comparative statics, not emergence.

#### E5 — Investment-cycle test

- Use a finite ramp and myopic expectations.
- Restore the canonical non-zero `trend_weight`.
- Run once with canonical construction lags and once with all lags set to the
  one-tick minimum.

**Pass:** a reported cycle with lags has the complete evidence chain from
Section 13; it is materially reduced or absent in the minimum-lag control.

### 15.3 Sensitivity sweep

At minimum sweep:

```text
alpha:               0.02, 0.05, 0.10, 0.20
beta:                0.00, 0.50, 0.80
demand_elasticity:   low, baseline, high
trend_weight:        0.00, baseline, 1.00
```

The scenario matrix must define the numeric `low`, `baseline`, and `high`
values. The sweep report must identify a stable parameter region. It must not
select a single attractive run and discard the rest.

Compare:

- Whether each market binds.
- First binding tick.
- Bottleneck ordering.
- Maximum unmet share.
- Price overshoot.
- Cycle presence and approximate period.

### 15.4 Time-step refinement

Transform at least E3 and E5 from quarterly to a smaller time step. For
refinement factor `k` subperiods per quarter, apply these rules:

```text
periods_per_year_refined             = periods_per_year * k
horizon_ticks_refined                = horizon_ticks * k
build_lag_refined                    = build_lag * k
economic_life_refined                = economic_life * k

flow_demand_refined                  = interpolated_quarterly_rate / k
flow_capacity_refined                = quarterly_capacity / k
project_capacity_size_refined        = quarterly_capacity_size / k
minimum_project_size_refined         = minimum_project_size / k
maximum_project_size_refined         = maximum_project_size / k

construction_input_per_capacity_refined
                                      = construction_input_per_capacity * k
expansion_cost_per_capacity_refined  = expansion_cost_per_capacity * k

discount_rate_refined                = (1 + quarterly_rate)^(1/k) - 1
alpha_refined                        = alpha / k
beta_refined                         = beta^(1/k)
expectation_weight_refined           = 1 - (1 - expectation_weight)^(1/k)
maximum_expansion_fraction_refined   = (1 + quarterly_fraction)^(1/k) - 1
```

Prices, per-unit variable costs, elasticities, recipe coefficients between flow
services, target utilizations, trend weight, and absolute copper inventory are
unchanged. Interpolate the reference-demand rate before dividing it by `k`.
When comparing runs, convert refined flow capacities back to quarterly rates.

**Pass:** bottleneck ordering is unchanged; first-binding times remain within a
documented calendar-time tolerance; candidate cycles do not appear or disappear
solely because of tick size.

## 16. Architecture and work packages

### 16.1 Repository layout

Use this initial structure:

```text
bottleneck-sim/
├── pyproject.toml
├── README.md
├── src/
│   └── bottleneck_sim/
│       ├── __init__.py
│       ├── cli.py
│       ├── schema.py
│       ├── state.py
│       ├── engine.py
│       ├── markets.py
│       ├── investment.py
│       ├── invariants.py
│       └── reporting.py
├── scenarios/
│   ├── v0_constant.json
│   ├── v0_step.json
│   ├── v0_ramp.json
│   └── v0_sweep.json
├── tests/
│   ├── test_schema.py
│   ├── test_markets.py
│   ├── test_projects.py
│   ├── test_invariants.py
│   ├── test_determinism.py
│   └── test_experiments.py
└── outputs/
    └── .gitkeep
```

The engine must not import UI or notebook code. Prefer the Python standard
library plus a test runner for V0. Add numerical or dataframe dependencies only
when a measured need appears.

### 16.2 Work Package 0 — Skeleton and schema

Implement:

- Package structure and CLI entry point.
- Strict scenario parser and normalized scenario output.
- Immutable or copy-safe state objects.
- Empty deterministic tick loop and JSONL snapshots.

**Exit criteria:** scenario validation tests pass; a three-tick, no-activity
four-node fixture produces identical deterministic files twice; invalid and
unknown fields fail clearly.

### 16.3 Work Package 1 — Production and price core

Implement:

- Final demand equation.
- Backward requests and forward service allocation.
- Copper production, inventory, and FIFO allocation.
- Pressure, damping, and next-tick prices.
- Profit diagnostics and core invariants.

**Exit criteria:** all Section 15.1 tests relevant to markets and accounting
pass; E1 and E2 pass with investment disabled.

### 16.4 Work Package 2 — Projects and investment

Implement:

- Expectations and demand forecast.
- NPV test and project sizing.
- Waiting, reservation, construction, completion, and retirement.
- Investment decision log.

**Exit criteria:** project lifecycle tests pass; E3 and E4 pass; every capacity
change is attributable to a configured initial retirement or completed project.

### 16.5 Work Package 3 — Robustness harness

Implement:

- Parameter-matrix runner.
- Aggregate sweep report.
- Time-step scenario transformation.
- Candidate-cycle evidence report.

**Exit criteria:** E5, the sensitivity sweep, and time-step refinement complete
without invariant failure; a stable parameter region is documented.

### 16.6 Work Package 4 — Development decision

Review the evidence and make exactly one decision:

- **Proceed:** V0 is stable and sufficiently explanatory; design V1.
- **Revise:** the mechanism is promising but a named contract or equation must
  change; amend this document before coding further.
- **Stop:** results are solver artifacts, tautological, or too fragile to support
  the proposed product.

**Exit criteria:** a written decision cites controlled experiments, sensitivity
results, and time-step results. A visually interesting run alone is not enough.

#### Work Package 4 Development Decision — 2026-08-22

**Decision: Stop.** The deterministic engine has numerical integrity and the
accepted E1–E4 experiments demonstrate settling and explainable bottleneck
propagation, but the investment-cycle hypothesis did not survive its controlled
gate. Canonical E5 and its minimum-lag control both produced zero candidate
cycles. The only candidate cycles in the 108-run sweep appeared in 10 isolated
runs, all in compute and in no stable parameter region; their reported durations
were 77–90 ticks, their approvals occurred at ticks 79–85 long after the original
tick-6/7 binding episode, and every price trough was the final simulated tick 99.
This is a fragile horizon-edge linkage of separated events, not stable evidence
that build lags generate a boom–investment–overcapacity–bust mechanism. No
further controlled revision is justified under the V0 development rule.

The following evidence was rerun with generated artifacts outside the repository
in a unique temporary directory. Exit code 3 records a preserved acceptance
failure; it is not a command-execution error.

| Controlled evidence | Exact observed result | Command exit code |
|---|---|---:|
| Full automated suite | 89 tests passed. | 0 |
| E1 — static fixed point | 24 snapshots; maximum quantity deviation `0.0`, maximum price deviation `0.0`, and zero projects; acceptance passed. | 0 |
| E2 — permanent demand step | 100 snapshots; final compute-price relative error `0.0058877147528526306`, final absolute raw pressure `0.002948203327857404`, final unmet share `0.0`, and zero projects; acceptance passed. | 0 |
| E3 — finite demand ramp | 21 approvals, starts, and completions; compute locally bound at ticks 6–8, then data center at ticks 9–32; compute service shortage persisted through tick 32; final-window price change `0.0013650928978097276`, unmet share `0.0`, and approvals `0`; acceptance passed. | 0 |
| E4 — remove compute constraint | Zero compute-local-binding ticks in the controlled ticks 6–8; compute had no local interval, data center locally bound at ticks 8–33, and propagated compute shortage remained at ticks 8–33; acceptance passed. | 0 |
| Canonical E5 | Canonical lags `40/20/8/4`; zero candidate cycles; total local-binding duration 27 ticks; candidate-cycle gate failed and E5 status was `failed`. Rejections were dominated by 17 instances each of missing persistent positive pressure, missing persistent negative pressure, and no price fall after the peak. | 3 for the paired E5 command |
| Minimum-lag control | All four lags were one tick and were the only economic differences; zero candidate cycles and total local-binding duration 24 ticks. Comparator A reported material reduction only because both runs had zero cycles, so it cannot establish lag causality. | 3 for the paired E5 command |
| Complete 108-run sweep | 108 expected, recorded, and completed; zero invariant failures; 81 settled and 27 unsettled; bottleneck ordering was `compute>data_center` in 100 runs and `compute>data_center>compute` in 8; 10 runs had one candidate cycle, all attributed to compute; overall status `failed`. | 3 |
| Stable-region analysis | 19 qualifying stable parameter regions and 35 rejected region candidates; the structural stable-region gate passed, but zero qualifying regions contained candidate-cycle presence. | 3 as part of the sweep command |
| E3 factor-2 refinement | Status `passed`; `compute>data_center` ordering and calendar first-binding times 6 and 9 were unchanged; both original and refined runs settled; invariant checks were 1,600 and 3,200. | 0 |
| E5 factor-2 refinement | Status `passed`; ordering and calendar first-binding times were unchanged, invariants passed, and candidate-cycle presence agreed only as zero versus zero. | 0 |

These results must remain separated by claim. **Numerical integrity** is supported
by 89 passing tests and zero sweep invariant failures. **Settling stability** is
supported by 81 settled sweep runs and the accepted E1–E4 settling checks.
**Bottleneck propagation** is supported by E3 and E4's local-versus-propagated
intervals. **Candidate-cycle evidence** is absent in canonical E5 and its
minimum-lag control. **Candidate-cycle robustness** is not established because
none of the 19 stable regions contains a cycle and factor-2 E5 refinement merely
preserves zero versus zero. Passing numerical, settling, and refinement checks
therefore cannot compensate for canonical E5 producing zero cycles: those checks
show that the failed economic result is reproducible, not that the economic
hypothesis passed.

This Stop decision authorizes no V1 design or implementation. UI, player,
portfolio, AI, monetary-closure, and additional-sector work all remain explicitly
unauthorized, as do any later work package and any retuning of the canonical
fixtures to manufacture candidate-cycle presence.

## 17. Deferred product roadmap

Nothing in this section is authorized for V0 implementation.

### 17.1 V1 wider economy

Candidate additions after V0 passes:

- Resources: labor, energy, copper, and land.
- Intermediate capacity: chips, grid, and data centers.
- Final sectors: AI services, traditional software, and consumer goods.
- Multiple firms per market, entry, exit, and explicit allocation rules.
- Alternative recipes and substitution.
- Scenario uncertainty.

Before V1 implementation, define a closed accounting model with explicit
household and firm balance sheets, ownership, wages, dividends, investment
funding, depreciation, and—if included—credit. Every financial transaction must
have matching entries. Total-money conservation alone is not sufficient.

### 17.2 Investment game

The player role remains an investor or capital allocator. The game is not ready
until the model distinguishes:

```text
physical scarcity
→ scarcity rent
→ party able to capture the rent
→ cash flow available to an investable claim
→ market expectation embedded in asset price
→ player return after valuation and timing
```

A binding constraint is not automatically a good investment. Regulation,
competition, ownership, capital intensity, dilution, and substitution decide
who captures the value.

The asset-pricing contract must eventually define:

- The market forecaster’s observable information.
- Its deliberate forecasting weakness.
- Forecast horizon and discount rate.
- Earnings, dividends, terminal value, and price changes.
- Player information, trade timing, liquidity, and transaction costs.
- How market beliefs update after surprises.

The initial market forecaster should be deterministic and deliberately myopic,
not an LLM. Its blindness is part of the game design and must be explicit.

### 17.3 Interface

After the model passes validation, expose it first as an interactive explanatory
tool. The primary view should show:

- Dependency links and their meanings.
- Current demand, potential supply, utilization, price, and unmet share.
- Capacity under construction and expected completion.
- The reason a node is binding.
- The evidence chain behind any reported cycle.

Do not build a portfolio game or polished graph UI before the V0 development
decision in Work Package 4.

## 18. Final development rule

The first implementation goal is not “make the game playable” and not “make a
bottleneck move.” It is:

> Build the smallest deterministic model whose quantities reconcile, whose
> price behavior is stable over a documented parameter region, and whose delayed
> capacity response remains qualitatively consistent under time-step refinement.

Only after that result is demonstrated should the project add AI scenarios,
more sectors, a monetary economy, market expectations, or a player.
