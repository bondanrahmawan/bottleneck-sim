"""Adaptive expectations and deterministic Work Package 2 investment decisions."""

from __future__ import annotations

from dataclasses import replace
import math

from .invariants import InvariantError
from .state import (
    ConstructionProjectState,
    InvestmentDecision,
    MarketState,
    ProjectEvent,
    SectorState,
)


def _finite(value: float, *, tick: int, sector_id: str, field: str) -> float:
    if not math.isfinite(value):
        raise InvariantError(f"tick {tick}: sector {sector_id!r}.{field}: non-finite calculation")
    return value


def adaptive_expected_price(prior: float, observed: float, weight: float) -> float:
    return weight * observed + (1.0 - weight) * prior


def forecast_demand(
    observed: float,
    previous: float | None,
    *,
    trend_weight: float,
    build_lag: int,
) -> tuple[float, float]:
    recent_change = 0.0 if previous is None else observed - previous
    forecast = max(0.0, observed + trend_weight * build_lag * recent_change)
    return recent_change, forecast


def annuity_factor(quarterly_discount_rate: float, economic_life: int) -> float:
    if quarterly_discount_rate == 0.0:
        return float(economic_life)
    return (1.0 - (1.0 + quarterly_discount_rate) ** (-economic_life)) / quarterly_discount_rate


def update_expectations(
    sectors: tuple[SectorState, ...],
    markets: tuple[MarketState, ...],
    *,
    tick: int,
) -> tuple[tuple[SectorState, ...], dict[str, tuple[float | None, float]]]:
    """Update all expectations from the same observed market state."""
    market_by_id = {item.id: item for item in markets}
    updated: list[SectorState] = []
    changes: dict[str, tuple[float | None, float]] = {}
    for sector in sorted(sectors, key=lambda item: item.id):
        observed = market_by_id[sector.market_id].demand
        recent, expected_demand = forecast_demand(
            observed,
            sector.previous_observed_demand,
            trend_weight=sector.trend_weight,
            build_lag=sector.build_lag,
        )
        expected_price = adaptive_expected_price(
            sector.expected_price,
            market_by_id[sector.market_id].price,
            sector.expectation_weight,
        )
        for field, value in (("expected_price", expected_price), ("expected_demand", expected_demand)):
            _finite(value, tick=tick, sector_id=sector.id, field=field)
        changes[sector.id] = (sector.previous_observed_demand, recent)
        updated.append(replace(
            sector,
            expected_price=expected_price,
            expected_demand=expected_demand,
            previous_observed_demand=observed,
        ))
    return tuple(updated), changes


def _next_project_id(sector_id: str, tick: int, existing_ids: set[str]) -> str:
    sequence = 0
    while True:
        candidate = f"{sector_id}-{tick:06d}-{sequence:02d}"
        if candidate not in existing_ids:
            return candidate
        sequence += 1


def evaluate_investments(
    sectors: tuple[SectorState, ...],
    projects: tuple[ConstructionProjectState, ...],
    expectation_changes: dict[str, tuple[float | None, float]],
    *,
    investment_enabled: bool,
    tick: int,
) -> tuple[
    tuple[ConstructionProjectState, ...],
    tuple[InvestmentDecision, ...],
    tuple[ProjectEvent, ...],
]:
    """Evaluate one stable, auditable decision for every sector."""
    sector_by_market = {item.market_id: item for item in sectors}
    existing_ids = {item.id for item in projects}
    updated_projects = list(projects)
    decisions: list[InvestmentDecision] = []
    events: list[ProjectEvent] = []
    for sector in sorted(sectors, key=lambda item: item.id):
        previous_observed, recent_change = expectation_changes[sector.id]
        observed_demand = sector.previous_observed_demand
        assert observed_demand is not None
        expected_input_price = (
            0.0 if sector.operating_input_market_id is None
            else sector_by_market[sector.operating_input_market_id].expected_price
        )
        expected_construction_price = (
            0.0 if sector.construction_input_market_id is None
            else sector_by_market[sector.construction_input_market_id].expected_price
        )
        expected_margin = (
            sector.expected_price
            - sector.operating_input_per_output * expected_input_price
            - sector.variable_cost_per_unit
        )
        factor = annuity_factor(sector.quarterly_discount_rate, sector.economic_life)
        operating_value = expected_margin * sector.planning_target_utilization * factor
        construction_cost = sector.construction_input_per_capacity * expected_construction_price
        unit_npv = operating_value - sector.expansion_cost_per_capacity - construction_cost
        waiting_capacity = sum(
            item.capacity_size for item in updated_projects
            if item.sector_id == sector.id and item.status == "waiting_for_input"
        )
        construction_capacity = sum(
            item.capacity_size for item in updated_projects
            if item.sector_id == sector.id and item.status == "under_construction"
        )
        committed = sector.capacity + waiting_capacity + construction_capacity
        target = sector.expected_demand / sector.planning_target_utilization
        gap = max(0.0, target - committed)
        growth_limit = sector.maximum_expansion_fraction * max(
            sector.capacity, sector.minimum_project_size
        )
        project_size = min(gap, growth_limit, sector.maximum_project_size)
        for field, value in (
            ("expected_operating_input_price", expected_input_price),
            ("expected_construction_input_price", expected_construction_price),
            ("expected_unit_margin", expected_margin), ("annuity_factor", factor),
            ("expected_operating_value", operating_value),
            ("expected_construction_input_cost", construction_cost),
            ("unit_npv", unit_npv), ("target_capacity", target),
            ("committed_capacity", committed), ("capacity_gap", gap),
            ("growth_limit", growth_limit), ("project_size", project_size),
        ):
            _finite(value, tick=tick, sector_id=sector.id, field=field)

        approved_size: float | None = None
        project_id: str | None = None
        if not investment_enabled:
            outcome, reason = "rejected", "investment_disabled"
        elif unit_npv <= 0.0:
            outcome, reason = "rejected", "non_positive_npv"
        elif gap < sector.minimum_project_size:
            outcome, reason = "rejected", "capacity_gap_below_minimum"
        elif project_size < sector.minimum_project_size:
            outcome, reason = "rejected", "project_size_below_minimum"
        else:
            outcome, reason = "approved", None
            approved_size = project_size
            project_id = _next_project_id(sector.id, tick, existing_ids)
            existing_ids.add(project_id)
            construction_required = project_size * sector.construction_input_per_capacity
            if sector.construction_input_market_id is None:
                status = "under_construction"
                start_tick = tick
                completion_tick = tick + sector.build_lag
                retirement_tick = completion_tick + sector.economic_life
            else:
                status = "waiting_for_input"
                start_tick = completion_tick = retirement_tick = None
            project = ConstructionProjectState(
                id=project_id, sector_id=sector.id, capacity_size=project_size,
                decision_tick=tick, status=status,
                construction_input_required=construction_required,
                construction_input_reserved=0.0, start_tick=start_tick,
                completion_tick=completion_tick, retirement_tick=retirement_tick,
                expected_total_cost=project_size * (
                    sector.expansion_cost_per_capacity + construction_cost
                ), actual_input_cost=0.0,
            )
            updated_projects.append(project)
            events.append(ProjectEvent(
                "project_approval", tick, sector.id, project_id, project_size,
                tick, start_tick, completion_tick, retirement_tick,
            ))
            if status == "under_construction":
                events.append(ProjectEvent(
                    "project_start", tick, sector.id, project_id, project_size,
                    tick, start_tick, completion_tick, retirement_tick,
                    cumulative_reserved_quantity=0.0,
                    actual_cumulative_input_cost=0.0,
                ))

        decisions.append(InvestmentDecision(
            tick=tick, sector_id=sector.id, investment_enabled=investment_enabled,
            observed_demand=observed_demand,
            previous_observed_demand=previous_observed,
            recent_demand_change=recent_change, build_lag=sector.build_lag,
            trend_weight=sector.trend_weight,
            forecast_demand_at_completion=sector.expected_demand,
            updated_expected_output_price=sector.expected_price,
            expected_operating_input_price=expected_input_price,
            expected_construction_input_price=expected_construction_price,
            expected_unit_margin=expected_margin,
            planning_target_utilization=sector.planning_target_utilization,
            target_capacity=target, operating_capacity=sector.capacity,
            waiting_capacity=waiting_capacity,
            under_construction_capacity=construction_capacity,
            committed_capacity=committed, capacity_gap=gap,
            annuity_factor=factor, expected_operating_value=operating_value,
            expected_construction_input_cost=construction_cost, unit_npv=unit_npv,
            growth_limit=growth_limit,
            minimum_project_size=sector.minimum_project_size,
            maximum_project_size=sector.maximum_project_size,
            approved_project_size=approved_size, project_id=project_id,
            outcome=outcome, rejection_reason=reason,
        ))
    return (
        tuple(sorted(updated_projects, key=lambda item: (item.decision_tick, item.id))),
        tuple(decisions), tuple(events),
    )
