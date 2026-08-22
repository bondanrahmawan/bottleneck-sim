from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from bottleneck_sim.engine import run_simulation, step_world
from bottleneck_sim.invariants import InvariantError, check_wp2_snapshot
from bottleneck_sim.schema import ProjectConfig, load_scenario
from bottleneck_sim.state import initial_world

ROOT = Path(__file__).parents[1]
CONSTANT = ROOT / "scenarios" / "v0_constant.json"


def by_id(items):
    return {item.id: item for item in items}


def project(identifier: str, required: float, decision_tick: int = 0) -> ProjectConfig:
    return ProjectConfig(
        id=identifier, sector_id="grid", capacity_size=required * 2,
        decision_tick=decision_tick, status="waiting_for_input",
        construction_input_required=required, construction_input_reserved=0,
        start_tick=None, completion_tick=None, retirement_tick=None,
        expected_total_cost=0, actual_input_cost=0,
    )


def with_projects(*projects: ProjectConfig, horizon: int = 3):
    scenario = load_scenario(CONSTANT)
    markets = tuple(
        replace(item, adjustment_speed=0.0) if item.id == "copper" else item
        for item in scenario.markets
    )
    return replace(
        scenario, horizon_ticks=horizon,
        reference_compute_demand=(68.0,) * horizon,
        markets=markets,
        initial_projects=tuple(sorted(projects, key=lambda item: (item.decision_tick, item.id))),
        acceptance=replace(
            scenario.acceptance, maximum_project_count=None,
            maximum_quantity_deviation=None, maximum_price_deviation=None,
        ),
    )


def test_service_unmet_demand_and_price_activates_next_tick() -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_step.json")
    run = run_simulation(scenario)
    before = by_id(run.snapshots[3].markets)["compute"]
    shock = by_id(run.snapshots[4].markets)["compute"]
    following = by_id(run.snapshots[5].markets)["compute"]
    assert before.price == shock.price == 1
    assert shock.demand == 100 and shock.transacted == 80 and shock.unmet_demand == 20
    assert following.price > shock.price
    assert by_id(run.snapshots[4].markets)["grid"].unmet_demand == 0
    assert by_id(run.snapshots[4].markets)["data_center"].unmet_demand == 0


def test_fifo_partial_reservations_actual_cost_and_status_transition() -> None:
    scenario = with_projects(project("grid-b", 200), project("grid-a", 100))
    run = run_simulation(scenario)
    tick0 = by_id(run.snapshots[0].projects)
    tick1 = by_id(run.snapshots[1].projects)
    tick2 = by_id(run.snapshots[2].projects)
    assert tick0["grid-a"].construction_input_reserved == 100
    assert tick0["grid-b"].construction_input_reserved == 30
    assert tick1["grid-b"].construction_input_reserved == 150
    assert tick2["grid-b"].construction_input_reserved == 200
    assert tick2["grid-b"].actual_input_cost == pytest.approx(50)
    assert tick0["grid-a"].status == "under_construction"
    assert tick1["grid-b"].status == "waiting_for_input"
    assert tick2["grid-b"].status == "under_construction"
    assert [item.project_id for item in run.diagnostics[0].copper_allocations] == ["grid-a", "grid-b"]


def test_profit_diagnostics_for_all_sectors() -> None:
    snapshot = run_simulation(load_scenario(CONSTANT)).snapshots[0]
    sectors = by_id(snapshot.sectors)
    assert sectors["copper"].operating_profit == 0
    assert sectors["grid"].operating_profit == pytest.approx(3.4)
    assert sectors["data_center"].operating_profit == pytest.approx(-5.44)
    assert sectors["compute"].operating_profit == pytest.approx(51.0)
    copper_scenario = with_projects(project("grid-a", 20), horizon=1)
    copper = by_id(run_simulation(copper_scenario).snapshots[0].sectors)["copper"]
    assert (copper.output_transacted, copper.revenue, copper.variable_cost, copper.operating_profit) == pytest.approx((20, 5, 5, 0))


def test_invariants_identify_tick_and_market() -> None:
    scenario = load_scenario(CONSTANT)
    prior = initial_world(scenario)
    snapshot, _, diagnostics = step_world(prior, scenario, 0)
    markets = tuple(
        replace(item, transacted=item.demand + 1) if item.id == "compute" else item
        for item in snapshot.markets
    )
    with pytest.raises(InvariantError, match=r"tick 0: market 'compute'.*exceeds demand"):
        check_wp2_snapshot(
            replace(snapshot, markets=markets), prior, scenario,
            diagnostics.copper_allocations, diagnostics.investment_decisions,
            diagnostics.project_events, (),
        )


def test_investment_disabled_updates_expectations_and_allows_configured_lifecycle() -> None:
    scenario = with_projects(project("grid-a", 20), horizon=3)
    run = run_simulation(scenario)
    configured = by_id(scenario.sectors)
    for snapshot in run.snapshots:
        for sector in snapshot.sectors:
            assert sector.capacity == configured[sector.id].capacity
            assert sector.expected_price == configured[sector.id].expected_price
            assert sector.expected_demand >= 0
        item = snapshot.projects[0]
        assert item.status == "under_construction"
        assert item.start_tick == 0


def test_investment_enabled_creates_deterministic_projects_in_wp2() -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_ramp.json")
    assert scenario.investment_enabled is True
    run = run_simulation(scenario)
    assert run.snapshots[-1].projects
    assert run.snapshots[-1].projects[0].id == "compute-000004-00"
    assert all(len(item.investment_decisions) == 4 for item in run.diagnostics)
