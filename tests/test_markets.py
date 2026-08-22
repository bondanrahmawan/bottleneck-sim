from __future__ import annotations

from dataclasses import replace
import math

import pytest

from bottleneck_sim.markets import (
    backward_service_requests,
    copper_production,
    final_compute_demand,
    forward_service_allocation,
    price_update,
    structural_potential_supply,
)
from bottleneck_sim.state import MarketState


def market(**changes: float) -> MarketState:
    baseline = MarketState(
        id="compute", kind="service", price=1.0, price_floor=0.25,
        adjustment_speed=0.1, damping_weight=0.5,
        previous_pressure_signal=0.0, price_target_utilization=0.85,
        demand=68.0, potential_supply=80.0, transacted=68.0,
    )
    return replace(baseline, **changes)


def test_compute_demand_elasticity_and_zero_elasticity() -> None:
    assert final_compute_demand(100, 4, 1, 0.5) == pytest.approx(50)
    assert final_compute_demand(100, 4, 1, 0) == pytest.approx(100)


def test_structural_potential_supply_uses_recipe_coefficients() -> None:
    assert structural_potential_supply(
        opening_inventory=7, copper_capacity=11, grid_capacity=100,
        data_center_capacity=90, compute_capacity=80,
        data_center_grid_input_per_output=2,
        compute_data_center_input_per_output=0.5,
    ) == {"copper": 18, "grid": 100, "data_center": 50, "compute": 80}


def test_backward_requests_and_forward_bottlenecks() -> None:
    requested_dc, requested_grid = backward_service_requests(
        100, compute_capacity=80, data_center_capacity=90,
        compute_data_center_input_per_output=2,
        data_center_grid_input_per_output=3,
    )
    assert (requested_dc, requested_grid) == (160, 270)
    common = dict(
        compute_demand=100, requested_data_center=80, requested_grid=80,
        data_center_grid_input_per_output=1,
        compute_data_center_input_per_output=1,
    )
    assert forward_service_allocation(**common, grid_capacity=50, data_center_capacity=90, compute_capacity=80) == {"grid": 50, "data_center": 50, "compute": 50}
    assert forward_service_allocation(**common, grid_capacity=100, data_center_capacity=60, compute_capacity=80) == {"grid": 80, "data_center": 60, "compute": 60}
    assert forward_service_allocation(**common, grid_capacity=100, data_center_capacity=90, compute_capacity=40) == {"grid": 80, "data_center": 80, "compute": 40}


def test_copper_production_with_and_without_opening_inventory() -> None:
    assert copper_production(20, opening_inventory=10, target_inventory=10, copper_capacity=100) == (20, 20, 10)
    assert copper_production(8, opening_inventory=10, target_inventory=0, copper_capacity=100) == (0, 8, 2)
    assert copper_production(200, opening_inventory=0, target_inventory=10, copper_capacity=120) == (120, 120, 0)


def test_price_pressure_damping_floor_and_activation_equation() -> None:
    raw, signal, next_price = price_update(market(demand=100), reference_supply=68, epsilon=1e-9)
    assert raw == pytest.approx(0.32)
    assert signal == pytest.approx(0.16)
    assert next_price == pytest.approx(math.exp(0.016))

    raw, signal, next_price = price_update(
        market(price=0.26, previous_pressure_signal=0.4, damping_weight=0.25, demand=0),
        reference_supply=68, epsilon=1e-9,
    )
    assert raw == -1
    assert signal == pytest.approx(-0.65)
    assert next_price == 0.25

    raw, signal, next_price = price_update(market(), reference_supply=68, epsilon=1e-9)
    assert (raw, signal, next_price) == pytest.approx((0, 0, 1))
