from __future__ import annotations

from dataclasses import replace
import math
from pathlib import Path

import pytest

from bottleneck_sim.refinement import (
    deterministic_refinement_paths,
    interpolate_reference_demand,
    refine_scenario,
    run_refinement,
)
from bottleneck_sim.reporting import OutputError
from bottleneck_sim.schema import ProjectConfig, RetirementConfig, load_scenario

ROOT = Path(__file__).parents[1]


def test_reference_demand_interpolation_length_endpoints_and_scale() -> None:
    assert interpolate_reference_demand((10.0, 14.0), 2) == (5.0, 6.0, 7.0, 7.0)
    assert interpolate_reference_demand((9.0,), 3) == (3.0, 3.0, 3.0)


@pytest.mark.parametrize("factor", [True, 1, 0, -2, 2.0])
def test_refinement_factor_requires_integer_at_least_two(factor) -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_ramp.json")
    with pytest.raises(ValueError, match="integer at least 2"):
        refine_scenario(scenario, factor)


def test_every_refinement_equation_and_unchanged_field() -> None:
    original = load_scenario(ROOT / "scenarios" / "v0_cycle.json")
    factor = 2
    refined = refine_scenario(original, factor)
    assert refined.periods_per_year == original.periods_per_year * factor
    assert refined.horizon_ticks == original.horizon_ticks * factor
    assert len(refined.reference_compute_demand) == original.horizon_ticks * factor
    assert refined.reference_compute_demand[:4] == (34.0, 34.0, 34.0, 34.0)
    for left, right in zip(original.markets, refined.markets, strict=True):
        assert right.adjustment_speed == left.adjustment_speed / factor
        assert right.damping_weight == pytest.approx(left.damping_weight ** (1 / factor))
        assert right.price == left.price
        assert right.price_floor == left.price_floor
        assert right.price_target_utilization == left.price_target_utilization
    for left, right in zip(original.sectors, refined.sectors, strict=True):
        assert right.capacity == left.capacity / factor
        assert right.build_lag == left.build_lag * factor
        assert right.economic_life == left.economic_life * factor
        assert right.minimum_project_size == left.minimum_project_size / factor
        assert right.maximum_project_size == left.maximum_project_size / factor
        assert right.construction_input_per_capacity == left.construction_input_per_capacity * factor
        assert right.expansion_cost_per_capacity == left.expansion_cost_per_capacity * factor
        assert right.quarterly_discount_rate == pytest.approx((1 + left.quarterly_discount_rate) ** (1 / factor) - 1)
        assert right.expectation_weight == pytest.approx(1 - (1 - left.expectation_weight) ** (1 / factor))
        assert right.maximum_expansion_fraction == pytest.approx((1 + left.maximum_expansion_fraction) ** (1 / factor) - 1)
        assert right.variable_cost_per_unit == left.variable_cost_per_unit
        assert right.operating_input_per_output == left.operating_input_per_output
        assert right.planning_target_utilization == left.planning_target_utilization
        assert right.trend_weight == left.trend_weight
    assert refined.initial_inventory == original.initial_inventory
    assert refined.demand_elasticity == original.demand_elasticity
    assert refined.reference_compute_price == original.reference_compute_price
    assert refined.acceptance.settling_window == original.acceptance.settling_window * factor


def test_initial_projects_retirements_physical_input_and_cost_are_preserved() -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_constant.json")
    project = ProjectConfig(
        "grid-existing", "grid", 10.0, 1, "under_construction",
        5.0, 5.0, 1, 21, 141, 62.5, 1.25,
    )
    scenario = replace(
        scenario,
        initial_projects=(project,),
        initial_retirements=(RetirementConfig("compute", 8, 10.0),),
    )
    refined = refine_scenario(scenario, 2)
    converted = refined.initial_projects[0]
    assert converted.capacity_size == 5.0
    assert (converted.decision_tick, converted.start_tick, converted.completion_tick, converted.retirement_tick) == (2, 2, 42, 282)
    assert converted.construction_input_required == 5.0
    assert converted.construction_input_reserved == 5.0
    assert converted.expected_total_cost == 62.5
    assert converted.actual_input_cost == 1.25
    assert refined.initial_retirements == (RetirementConfig("compute", 16, 5.0),)
    original_grid = next(item for item in scenario.sectors if item.id == "grid")
    refined_grid = next(item for item in refined.sectors if item.id == "grid")
    assert project.capacity_size * original_grid.construction_input_per_capacity == converted.capacity_size * refined_grid.construction_input_per_capacity
    assert project.capacity_size * original_grid.expansion_cost_per_capacity == converted.capacity_size * refined_grid.expansion_cost_per_capacity


@pytest.mark.parametrize("scenario_name,mode", [("v0_ramp.json", "E3"), ("v0_cycle.json", "E5")])
def test_factor_two_refinement_acceptance(scenario_name: str, mode: str, tmp_path: Path) -> None:
    scenario = load_scenario(ROOT / "scenarios" / scenario_name)
    comparison = run_refinement(scenario, 2, tmp_path / mode)
    assert comparison["mode"] == mode
    assert comparison["status"] == "passed"
    assert comparison["failed_criteria"] == []
    assert comparison["original_bottleneck_ordering"] == comparison["refined_bottleneck_ordering"]
    assert comparison["calendar_normalized_first_local_binding"]["original"] == comparison["calendar_normalized_first_local_binding"]["refined"]


def test_refinement_outputs_are_deterministic_and_overwrite_safe(tmp_path: Path) -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_ramp.json")
    first, second = tmp_path / "first", tmp_path / "second"
    run_refinement(scenario, 2, first)
    run_refinement(scenario, 2, second)
    first_files = {
        path.relative_to(first): path.read_bytes()
        for path in deterministic_refinement_paths(first)
    }
    second_files = {
        path.relative_to(second): path.read_bytes()
        for path in deterministic_refinement_paths(second)
    }
    assert first_files == second_files
    assert {item.name for item in first.iterdir()} == {
        "comparison.json", "normalized_original_scenario.json",
        "normalized_refined_scenario.json", "original", "refined",
        "refinement_metadata.json",
    }
    sentinel = first / "sentinel.txt"
    sentinel.write_text("keep", encoding="utf-8")
    with pytest.raises(OutputError, match="not empty"):
        run_refinement(scenario, 2, first)
    assert sentinel.read_text(encoding="utf-8") == "keep"
    run_refinement(scenario, 2, first, overwrite=True)
    assert not sentinel.exists()

