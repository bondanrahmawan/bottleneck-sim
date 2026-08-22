from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from bottleneck_sim.engine import run_simulation
from bottleneck_sim.invariants import InvariantError, check_wp2_snapshot
from bottleneck_sim.schema import ProjectConfig, RetirementConfig, load_scenario
from bottleneck_sim.state import initial_world

ROOT = Path(__file__).parents[1]
CONSTANT = ROOT / "scenarios" / "v0_constant.json"


def by_id(items):
    return {item.id: item for item in items}


def neutral_acceptance(scenario):
    return replace(
        scenario.acceptance, maximum_quantity_deviation=None,
        maximum_price_deviation=None, maximum_project_count=None,
    )


def test_new_grid_project_waits_until_next_tick_for_copper() -> None:
    scenario = load_scenario(CONSTANT)
    sectors = tuple(
        replace(item, capacity=20, expected_price=2, expansion_cost_per_capacity=0.1, build_lag=2)
        if item.id == "grid" else item for item in scenario.sectors
    )
    markets = tuple(replace(item, price=2) if item.id == "grid" else item for item in scenario.markets)
    scenario = replace(
        scenario, horizon_ticks=3, reference_compute_demand=(68.0,) * 3,
        sectors=sectors, markets=markets, investment_enabled=True,
        acceptance=neutral_acceptance(scenario),
    )
    run = run_simulation(scenario)
    grid_project = next(item for item in run.snapshots[0].projects if item.sector_id == "grid")
    assert grid_project.status == "waiting_for_input"
    assert grid_project.construction_input_reserved == 0
    assert grid_project.start_tick is None
    following = by_id(run.snapshots[1].projects)[grid_project.id]
    assert following.status == "under_construction"
    assert following.start_tick == 1
    assert following.completion_tick == 3
    assert following.actual_input_cost == pytest.approx(following.construction_input_required * 0.25)


def test_completion_and_retirement_change_capacity_before_demand_planning() -> None:
    scenario = load_scenario(CONSTANT)
    sectors = tuple(
        replace(item, build_lag=1, economic_life=2) if item.id == "compute" else item
        for item in scenario.sectors
    )
    project = ProjectConfig(
        id="compute-initial", sector_id="compute", capacity_size=10,
        decision_tick=0, status="under_construction",
        construction_input_required=0, construction_input_reserved=0,
        start_tick=0, completion_tick=1, retirement_tick=3,
        expected_total_cost=20, actual_input_cost=0,
    )
    scenario = replace(
        scenario, horizon_ticks=4, reference_compute_demand=(100.0,) * 4,
        sectors=sectors, initial_projects=(project,),
        acceptance=neutral_acceptance(scenario),
    )
    run = run_simulation(scenario)
    assert by_id(run.snapshots[0].sectors)["compute"].capacity == 80
    assert by_id(run.snapshots[1].sectors)["compute"].capacity == 90
    assert by_id(run.snapshots[1].markets)["compute"].potential_supply == 90
    assert by_id(run.snapshots[3].sectors)["compute"].capacity == 80
    assert by_id(run.snapshots[3].projects)["compute-initial"].status == "retired"
    assert [
        event.record_type for diagnostic in run.diagnostics for event in diagnostic.project_events
        if event.project_id == "compute-initial"
    ] == ["project_completion", "project_retirement"]


def test_initial_complete_and_retired_project_semantics() -> None:
    scenario = load_scenario(CONSTANT)
    compute = next(item for item in scenario.sectors if item.id == "compute")
    complete = ProjectConfig(
        "complete", "compute", 5, 0, "complete", 0, 0,
        0, compute.build_lag, compute.build_lag + compute.economic_life, 10, 0,
    )
    retired = ProjectConfig(
        "retired", "compute", 7, 0, "retired", 0, 0,
        0, compute.build_lag, compute.build_lag + compute.economic_life, 14, 0,
    )
    world = initial_world(replace(scenario, initial_projects=(complete, retired)))
    assert by_id(world.sectors)["compute"].capacity == 85


def test_initial_capacity_retirement_is_applied_once() -> None:
    scenario = load_scenario(CONSTANT)
    scenario = replace(
        scenario, horizon_ticks=3, reference_compute_demand=(68.0,) * 3,
        initial_retirements=(RetirementConfig("grid", 1, 5),),
        acceptance=neutral_acceptance(scenario),
    )
    run = run_simulation(scenario)
    assert [by_id(item.sectors)["grid"].capacity for item in run.snapshots] == [100, 95, 95]
    events = [event for diagnostic in run.diagnostics for event in diagnostic.project_events if event.record_type == "initial_capacity_retirement"]
    assert len(events) == 1 and events[0].tick == 1 and events[0].capacity_affected == 5


def test_project_event_order_is_stable() -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_ramp.json")
    run = run_simulation(scenario)
    for diagnostic in run.diagnostics:
        records = diagnostic.project_events
        assert len({(item.record_type, item.tick, item.project_id, item.sector_id) for item in records}) == len(records)


def test_deliberate_lifecycle_invariant_failure_names_tick_and_project() -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_ramp.json")
    run = run_simulation(scenario)
    snapshot = run.snapshots[4]
    project = snapshot.projects[0]
    broken = replace(project, completion_tick=project.completion_tick + 1)
    diagnostic = run.diagnostics[4]
    prior_world = initial_world(scenario)
    for tick in range(4):
        from bottleneck_sim.engine import step_world
        _, prior_world, _ = step_world(prior_world, scenario, tick)
    with pytest.raises(InvariantError, match=r"tick 4: project 'compute-000004-00'.*build lag"):
        check_wp2_snapshot(
            replace(snapshot, projects=(broken, *snapshot.projects[1:])),
            prior_world, scenario, diagnostic.copper_allocations,
            diagnostic.investment_decisions, diagnostic.project_events,
            prior_world.applied_initial_retirements,
        )


def test_combined_partial_reservation_no_input_completion_and_retirement_probe() -> None:
    scenario = load_scenario(CONSTANT)
    sectors = tuple(
        replace(item, capacity=1) if item.id == "copper"
        else replace(item, build_lag=1, economic_life=2) if item.id == "compute"
        else item
        for item in scenario.sectors
    )
    projects = (
        ProjectConfig(
            "grid-partial", "grid", 6, 0, "waiting_for_input", 3, 0,
            None, None, None, 36, 0,
        ),
        ProjectConfig(
            "compute-no-input", "compute", 4, 0, "under_construction", 0, 0,
            0, 1, 3, 8, 0,
        ),
    )
    scenario = replace(
        scenario, horizon_ticks=4, reference_compute_demand=(68.0,) * 4,
        sectors=sectors, initial_projects=projects,
        initial_inventory=replace(
            scenario.initial_inventory, opening_inventory=0, target_inventory=0,
        ),
        acceptance=neutral_acceptance(scenario),
    )
    run = run_simulation(scenario)
    grid = [by_id(snapshot.projects)["grid-partial"] for snapshot in run.snapshots]
    assert [item.construction_input_reserved for item in grid[:3]] == [1, 2, 3]
    assert [item.status for item in grid[:3]] == [
        "waiting_for_input", "waiting_for_input", "under_construction",
    ]
    compute = [by_id(snapshot.projects)["compute-no-input"] for snapshot in run.snapshots]
    assert [item.status for item in compute] == [
        "under_construction", "complete", "complete", "retired",
    ]
