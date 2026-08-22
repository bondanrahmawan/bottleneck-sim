from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from bottleneck_sim.engine import run_simulation
from bottleneck_sim.investment import (
    adaptive_expected_price,
    annuity_factor,
    evaluate_investments,
    forecast_demand,
    update_expectations,
)
from bottleneck_sim.schema import ProjectConfig, load_scenario
from bottleneck_sim.state import ConstructionProjectState, initial_world

ROOT = Path(__file__).parents[1]
CONSTANT = ROOT / "scenarios" / "v0_constant.json"


def by_id(items):
    return {item.id: item for item in items}


def test_expected_price_recent_change_and_forecast_equations() -> None:
    assert adaptive_expected_price(2, 4, 0.25) == pytest.approx(2.5)
    assert forecast_demand(10, None, trend_weight=1, build_lag=4) == (0, 10)
    assert forecast_demand(12, 10, trend_weight=0, build_lag=4) == (2, 12)
    assert forecast_demand(12, 10, trend_weight=0.5, build_lag=4) == (2, 16)


def test_zero_and_positive_rate_annuities() -> None:
    assert annuity_factor(0, 12) == 12
    assert annuity_factor(0.02, 12) == pytest.approx((1 - 1.02**-12) / 0.02)


def test_simultaneous_expectations_and_expected_input_prices() -> None:
    scenario = load_scenario(CONSTANT)
    world = initial_world(scenario)
    markets = tuple(
        replace(item, demand=10, price={"grid": 0.3, "data_center": 0.4}.get(item.id, item.price))
        for item in reversed(world.markets)
    )
    sectors, changes = update_expectations(tuple(reversed(world.sectors)), markets, tick=0)
    sector_map = by_id(sectors)
    assert sector_map["grid"].expected_price == pytest.approx(0.15)
    assert sector_map["data_center"].expected_price == pytest.approx(0.175)
    _, decisions, _ = evaluate_investments(
        sectors, (), changes, investment_enabled=False, tick=0,
    )
    decision_map = {item.sector_id: item for item in decisions}
    assert decision_map["data_center"].expected_operating_input_price == pytest.approx(0.15)
    assert decision_map["compute"].expected_operating_input_price == pytest.approx(0.175)
    assert decision_map["grid"].expected_construction_input_price == pytest.approx(0.25)


def test_margin_npv_and_rejection_reasons_are_logged() -> None:
    scenario = load_scenario(CONSTANT)
    run = run_simulation(scenario)
    decisions = {item.sector_id: item for item in run.diagnostics[0].investment_decisions}
    assert decisions["compute"].expected_unit_margin == pytest.approx(0.75)
    assert decisions["compute"].rejection_reason == "investment_disabled"
    enabled = replace(
        scenario, horizon_ticks=1, reference_compute_demand=(68.0,),
        investment_enabled=True, acceptance=replace(
            scenario.acceptance, maximum_quantity_deviation=None,
            maximum_price_deviation=None, maximum_project_count=None,
        ),
    )
    enabled_decisions = {item.sector_id: item for item in run_simulation(enabled).diagnostics[0].investment_decisions}
    assert enabled_decisions["copper"].rejection_reason == "non_positive_npv"
    assert enabled_decisions["compute"].rejection_reason == "capacity_gap_below_minimum"


def test_project_size_below_minimum_growth_cap_and_identifier_collision() -> None:
    scenario = load_scenario(CONSTANT)
    sectors = tuple(
        replace(item, capacity=0.0) if item.id == "compute" else item
        for item in scenario.sectors
    )
    tiny = replace(
        scenario, horizon_ticks=1, reference_compute_demand=(68.0,),
        investment_enabled=True, sectors=sectors,
        acceptance=replace(
            scenario.acceptance, maximum_quantity_deviation=None,
            maximum_price_deviation=None, maximum_project_count=None,
        ),
    )
    decision = next(item for item in run_simulation(tiny).diagnostics[0].investment_decisions if item.sector_id == "compute")
    assert decision.growth_limit == pytest.approx(0.2)
    assert decision.rejection_reason == "project_size_below_minimum"

    world = initial_world(scenario)
    observed_markets = tuple(replace(item, demand=200) for item in world.markets)
    expected, changes = update_expectations(world.sectors, observed_markets, tick=0)
    collision = ConstructionProjectState.from_config(ProjectConfig(
        id="compute-000000-00", sector_id="compute", capacity_size=2,
        decision_tick=0, status="under_construction",
        construction_input_required=0, construction_input_reserved=0,
        start_tick=0, completion_tick=4, retirement_tick=36,
        expected_total_cost=4, actual_input_cost=0,
    ))
    projects, decisions, _ = evaluate_investments(
        expected, (collision,), changes, investment_enabled=True, tick=0,
    )
    compute = next(item for item in decisions if item.sector_id == "compute")
    assert compute.project_id == "compute-000000-01"
    assert compute.approved_project_size == pytest.approx(8.0)
    assert len([item for item in projects if item.sector_id == "compute" and item.decision_tick == 0]) == 2
