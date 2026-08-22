from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from bottleneck_sim.engine import run_simulation
from bottleneck_sim.markets import local_bottleneck_attribution
from bottleneck_sim.schema import AcceptanceConfig, ProjectConfig, load_scenario


ROOT = Path(__file__).parents[1]


def attribution(
    *,
    compute_demand: float,
    grid_demand: float = 80,
    data_center_demand: float = 80,
    grid_capacity: float = 100,
    data_center_capacity: float = 90,
    compute_capacity: float = 80,
    data_center_grid_input_per_output: float = 1,
):
    return local_bottleneck_attribution(
        {
            "copper": 0,
            "grid": grid_demand,
            "data_center": data_center_demand,
            "compute": compute_demand,
        },
        opening_inventory=10,
        copper_capacity=120,
        grid_capacity=grid_capacity,
        data_center_capacity=data_center_capacity,
        compute_capacity=compute_capacity,
        data_center_grid_input_per_output=data_center_grid_input_per_output,
        compute_data_center_input_per_output=1,
        epsilon=1e-9,
    )


def test_compute_is_local_bottleneck_below_demand_and_upstream_availability() -> None:
    result = attribution(compute_demand=100)
    assert result["compute"].upstream_available_capacity == 90
    assert result["compute"].local_required_quantity == 90
    assert result["compute"].locally_binding is True
    assert result["compute"].local_capacity_gap == 10


def test_downstream_shortage_is_propagated_when_upstream_is_lower_than_local_capacity() -> None:
    result = attribution(
        compute_demand=100,
        data_center_demand=80,
        data_center_capacity=60,
    )
    assert result["compute"].effective_potential_supply == 60
    assert result["compute"].service_shortage is True
    assert result["compute"].locally_binding is False
    assert result["compute"].propagated_upstream_gap == 40
    assert result["data_center"].locally_binding is True


def test_grid_local_attribution_uses_recipe_adjusted_market_demand() -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_constant.json")
    sectors = tuple(
        replace(item, operating_input_per_output=2)
        if item.id == "data_center" else item
        for item in scenario.sectors
    )
    scenario = replace(
        scenario,
        horizon_ticks=1,
        reference_compute_demand=(60.0,),
        sectors=sectors,
        acceptance=AcceptanceConfig(),
    )
    run = run_simulation(scenario)
    result = {item.market_id: item for item in run.diagnostics[0].market_attributions}
    assert result["grid"].market_demand == 120
    assert result["grid"].local_required_quantity == 120
    assert result["grid"].local_capacity == 100
    assert result["grid"].locally_binding is True
    assert result["data_center"].upstream_available_capacity == 50


def test_local_attribution_uses_current_project_adjusted_capacity() -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_constant.json")
    completing = ProjectConfig(
        id="compute-completing",
        sector_id="compute",
        capacity_size=10,
        decision_tick=0,
        status="under_construction",
        construction_input_required=0,
        construction_input_reserved=0,
        start_tick=0,
        completion_tick=4,
        retirement_tick=36,
        expected_total_cost=0,
        actual_input_cost=0,
    )
    scenario = replace(
        scenario,
        horizon_ticks=5,
        reference_compute_demand=(85.0,) * 5,
        initial_projects=(completing,),
        acceptance=AcceptanceConfig(),
    )
    run = run_simulation(scenario)
    compute = next(
        item for item in run.diagnostics[4].market_attributions
        if item.market_id == "compute"
    )
    assert compute.local_capacity == 90
    assert compute.local_capacity == next(
        item.capacity for item in run.snapshots[4].sectors if item.id == "compute"
    )
    assert compute.locally_binding is False
