"""Auditable Work Package 1 demand, production, and price equations."""

from __future__ import annotations

import math
from typing import Mapping

from .invariants import InvariantError
from .state import MarketAttribution, MarketState


LOCAL_ATTRIBUTION_RULE = (
    "local_required_quantity > local_available_capacity + epsilon after "
    "accounting for upstream availability"
)


def _finite(value: float, *, tick: int, path: str) -> float:
    if not math.isfinite(value):
        raise InvariantError(f"tick {tick}: {path} is non-finite")
    return value


def final_compute_demand(
    reference_demand: float,
    compute_price: float,
    reference_compute_price: float,
    demand_elasticity: float,
    *,
    tick: int = 0,
) -> float:
    try:
        demand = max(
            0.0,
            reference_demand
            * (compute_price / reference_compute_price) ** (-demand_elasticity),
        )
    except (OverflowError, ZeroDivisionError) as exc:
        raise InvariantError(f"tick {tick}: market 'compute' demand is non-finite") from exc
    return _finite(demand, tick=tick, path="market 'compute' demand")


def structural_potential_supply(
    *,
    opening_inventory: float,
    copper_capacity: float,
    grid_capacity: float,
    data_center_capacity: float,
    compute_capacity: float,
    data_center_grid_input_per_output: float,
    compute_data_center_input_per_output: float,
) -> dict[str, float]:
    data_center = min(
        data_center_capacity,
        grid_capacity / data_center_grid_input_per_output,
    )
    compute = min(
        compute_capacity,
        data_center / compute_data_center_input_per_output,
    )
    return {
        "copper": opening_inventory + copper_capacity,
        "grid": grid_capacity,
        "data_center": data_center,
        "compute": compute,
    }


def local_bottleneck_attribution(
    market_demands: Mapping[str, float],
    *,
    opening_inventory: float,
    copper_capacity: float,
    grid_capacity: float,
    data_center_capacity: float,
    compute_capacity: float,
    data_center_grid_input_per_output: float,
    compute_data_center_input_per_output: float,
    epsilon: float,
) -> dict[str, MarketAttribution]:
    """Separate a node's own constraint from propagated service shortage."""
    capacities = {
        "copper": copper_capacity,
        "grid": grid_capacity,
        "data_center": data_center_capacity,
        "compute": compute_capacity,
    }
    effective = structural_potential_supply(
        opening_inventory=opening_inventory,
        copper_capacity=copper_capacity,
        grid_capacity=grid_capacity,
        data_center_capacity=data_center_capacity,
        compute_capacity=compute_capacity,
        data_center_grid_input_per_output=data_center_grid_input_per_output,
        compute_data_center_input_per_output=compute_data_center_input_per_output,
    )
    data_center_upstream = grid_capacity / data_center_grid_input_per_output
    data_center_structural = min(data_center_capacity, data_center_upstream)
    compute_upstream = data_center_structural / compute_data_center_input_per_output
    upstream: dict[str, float | None] = {
        "copper": None,
        "grid": None,
        "data_center": data_center_upstream,
        "compute": compute_upstream,
    }
    local_available = {
        "copper": opening_inventory + copper_capacity,
        "grid": grid_capacity,
        "data_center": data_center_capacity,
        "compute": compute_capacity,
    }
    local_required = {
        "copper": market_demands["copper"],
        "grid": market_demands["grid"],
        "data_center": min(market_demands["data_center"], data_center_upstream),
        "compute": min(market_demands["compute"], compute_upstream),
    }
    result: dict[str, MarketAttribution] = {}
    for market_id in sorted(capacities):
        demand = market_demands[market_id]
        available_upstream = upstream[market_id]
        result[market_id] = MarketAttribution(
            market_id=market_id,
            market_demand=demand,
            local_capacity=capacities[market_id],
            local_available_capacity=local_available[market_id],
            upstream_available_capacity=available_upstream,
            local_required_quantity=local_required[market_id],
            effective_potential_supply=effective[market_id],
            locally_binding=(
                local_required[market_id]
                > local_available[market_id] + epsilon
            ),
            service_shortage=demand > effective[market_id] + epsilon,
            local_capacity_gap=max(
                0.0, local_required[market_id] - local_available[market_id]
            ),
            propagated_upstream_gap=(
                0.0 if available_upstream is None
                else max(0.0, demand - available_upstream)
            ),
            attribution_rule=LOCAL_ATTRIBUTION_RULE,
        )
    return result


def backward_service_requests(
    compute_demand: float,
    *,
    compute_capacity: float,
    data_center_capacity: float,
    compute_data_center_input_per_output: float,
    data_center_grid_input_per_output: float,
) -> tuple[float, float]:
    requested_data_center = (
        min(compute_demand, compute_capacity)
        * compute_data_center_input_per_output
    )
    requested_grid = (
        min(requested_data_center, data_center_capacity)
        * data_center_grid_input_per_output
    )
    return requested_data_center, requested_grid


def forward_service_allocation(
    compute_demand: float,
    requested_data_center: float,
    requested_grid: float,
    *,
    grid_capacity: float,
    data_center_capacity: float,
    compute_capacity: float,
    data_center_grid_input_per_output: float,
    compute_data_center_input_per_output: float,
) -> dict[str, float]:
    grid = min(requested_grid, grid_capacity)
    data_center = min(
        requested_data_center,
        data_center_capacity,
        grid / data_center_grid_input_per_output,
    )
    compute = min(
        compute_demand,
        compute_capacity,
        data_center / compute_data_center_input_per_output,
    )
    return {"grid": grid, "data_center": data_center, "compute": compute}


def copper_production(
    copper_demand: float,
    *,
    opening_inventory: float,
    target_inventory: float,
    copper_capacity: float,
) -> tuple[float, float, float]:
    desired_production = max(
        0.0,
        copper_demand + target_inventory - opening_inventory,
    )
    production = min(copper_capacity, desired_production)
    available = opening_inventory + production
    sales = min(copper_demand, available)
    ending_inventory = available - sales
    return production, sales, ending_inventory


def price_update(
    market: MarketState,
    *,
    reference_supply: float,
    epsilon: float,
    tick: int = 0,
) -> tuple[float, float, float]:
    if market.demand < epsilon and reference_supply < epsilon:
        raw_pressure = 0.0
    else:
        raw_pressure = (
            (market.demand - reference_supply)
            / max(market.demand, reference_supply, epsilon)
        )
    raw_pressure = max(-1.0, min(1.0, raw_pressure))
    signal = (
        market.damping_weight * market.previous_pressure_signal
        + (1.0 - market.damping_weight) * raw_pressure
    )
    try:
        next_price = max(
            market.price_floor,
            market.price * math.exp(market.adjustment_speed * signal),
        )
    except OverflowError as exc:
        raise InvariantError(
            f"tick {tick}: market {market.id!r} next price is non-finite"
        ) from exc
    for name, value in (
        ("raw pressure", raw_pressure),
        ("pressure signal", signal),
        ("next price", next_price),
    ):
        _finite(value, tick=tick, path=f"market {market.id!r} {name}")
    return raw_pressure, signal, next_price
