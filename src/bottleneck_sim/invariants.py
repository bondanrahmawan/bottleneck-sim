"""Tick-aware Work Package 2 physical, lifecycle, and numerical invariants."""

from __future__ import annotations

import math
from typing import Any

from .schema import Scenario
from .state import (
    CopperAllocation,
    InvestmentDecision,
    ProjectEvent,
    TickSnapshot,
    WorldState,
)


class InvariantError(RuntimeError):
    """Raised when simulation state violates a named invariant."""


def _fail(tick: int, identifier: str, explanation: str) -> None:
    raise InvariantError(f"tick {tick}: {identifier}: {explanation}")


def _walk_numbers(value: Any, path: str = "state") -> list[tuple[str, float]]:
    result: list[tuple[str, float]] = []
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return result
    if isinstance(value, (int, float)):
        result.append((path, float(value)))
    elif isinstance(value, dict):
        for key, child in value.items():
            result.extend(_walk_numbers(child, f"{path}.{key}"))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            result.extend(_walk_numbers(child, f"{path}[{index}]"))
    return result


def _close(left: float, right: float, tolerance: float) -> bool:
    return math.isclose(left, right, rel_tol=0.0, abs_tol=tolerance)


def check_wp2_snapshot(
    snapshot: TickSnapshot,
    prior_world: WorldState,
    scenario: Scenario,
    allocations: tuple[CopperAllocation, ...],
    decisions: tuple[InvestmentDecision, ...],
    events: tuple[ProjectEvent, ...],
    applied_initial_retirements: tuple[tuple[str, int], ...],
) -> int:
    tick = snapshot.tick
    tolerance = scenario.epsilon
    if not 0 <= tick < scenario.horizon_ticks:
        _fail(tick, "snapshot", "outside configured horizon")
    for path, value in _walk_numbers({
        "snapshot": snapshot.normalized_dict(),
        "decisions": [item.normalized_dict() for item in decisions],
        "events": [item.normalized_dict() for item in events],
    }):
        if not math.isfinite(value):
            _fail(tick, path, "non-finite numeric state")

    market_ids = tuple(item.id for item in snapshot.markets)
    sector_ids = tuple(item.id for item in snapshot.sectors)
    project_order = tuple((item.decision_tick, item.id) for item in snapshot.projects)
    if market_ids != tuple(sorted(market_ids)):
        _fail(tick, "markets", "not in stable identifier order")
    if sector_ids != tuple(sorted(sector_ids)):
        _fail(tick, "sectors", "not in stable identifier order")
    if project_order != tuple(sorted(project_order)):
        _fail(tick, "projects", "not in stable FIFO identifier order")
    if len({item.id for item in snapshot.projects}) != len(snapshot.projects):
        _fail(tick, "projects", "duplicate project identifier")

    for market in snapshot.markets:
        if market.price_floor <= 0 or market.price < market.price_floor:
            _fail(tick, f"market {market.id!r}", "price violates positive floor")
        for field in ("demand", "potential_supply", "transacted", "unmet_demand"):
            if getattr(market, field) < 0:
                _fail(tick, f"market {market.id!r}.{field}", "negative quantity")
        if market.transacted > market.demand + tolerance:
            _fail(tick, f"market {market.id!r}", "transacted exceeds demand")
        if market.transacted > market.potential_supply + tolerance:
            _fail(tick, f"market {market.id!r}", "transacted exceeds potential supply")
        if not _close(market.unmet_demand, max(0.0, market.demand - market.transacted), tolerance):
            _fail(tick, f"market {market.id!r}", "unmet demand does not reconcile")

    prior_sectors = {item.id: item for item in prior_world.sectors}
    market_by_id = {item.id: item for item in snapshot.markets}
    for sector in snapshot.sectors:
        prior = prior_sectors[sector.id]
        for field in (
            "capacity", "variable_cost_per_unit", "operating_input_per_output",
            "expected_price", "expected_demand", "output_transacted",
            "operating_input_transacted", "revenue", "operating_input_cost",
            "variable_cost",
        ):
            if getattr(sector, field) < 0:
                _fail(tick, f"sector {sector.id!r}.{field}", "negative value")
        expected_price = (
            sector.expectation_weight * market_by_id[sector.market_id].price
            + (1.0 - sector.expectation_weight) * prior.expected_price
        )
        if not _close(sector.expected_price, expected_price, tolerance):
            _fail(tick, f"sector {sector.id!r}.expected_price", "adaptive expectation does not reconcile")
        observed = market_by_id[sector.market_id].demand
        recent = 0.0 if prior.previous_observed_demand is None else observed - prior.previous_observed_demand
        expected_demand = max(0.0, observed + sector.trend_weight * sector.build_lag * recent)
        if not _close(sector.expected_demand, expected_demand, tolerance):
            _fail(tick, f"sector {sector.id!r}.expected_demand", "myopic forecast does not reconcile")
        if sector.previous_observed_demand != observed:
            _fail(tick, f"sector {sector.id!r}.previous_observed_demand", "current observation not retained")

    inventory = snapshot.copper_inventory
    for field in ("opening_inventory", "production", "sales", "ending_inventory", "target_inventory"):
        if getattr(inventory, field) < 0:
            _fail(tick, f"copper_inventory.{field}", "negative value")
    if not _close(
        inventory.opening_inventory + inventory.production,
        inventory.sales + inventory.ending_inventory,
        tolerance,
    ):
        _fail(tick, "copper_inventory", "opening + production != sales + ending")
    if not _close(sum(item.quantity_allocated for item in allocations), inventory.sales, tolerance):
        _fail(tick, "copper allocations", "allocated quantity does not equal sales")

    prior_projects = {item.id: item for item in prior_world.projects}
    current_projects = {item.id: item for item in snapshot.projects}
    reservation_increase = sum(
        project.construction_input_reserved
        - prior_projects.get(project.id, project).construction_input_reserved
        for project in snapshot.projects
    )
    if not _close(reservation_increase, inventory.sales, tolerance):
        _fail(tick, "projects", "reservation increase does not equal copper sales")
    configured_sectors = {item.id: item for item in scenario.sectors}
    for project in snapshot.projects:
        sector = configured_sectors[project.sector_id]
        for field in (
            "capacity_size", "construction_input_required",
            "construction_input_reserved", "expected_total_cost", "actual_input_cost",
        ):
            if getattr(project, field) < 0:
                _fail(tick, f"project {project.id!r}.{field}", "negative value")
        if project.construction_input_reserved > project.construction_input_required + tolerance:
            _fail(tick, f"project {project.id!r}", "reservation exceeds required input")
        prior = prior_projects.get(project.id)
        if prior and project.construction_input_reserved + tolerance < prior.construction_input_reserved:
            _fail(tick, f"project {project.id!r}", "cumulative reservation decreased")
        ticks = (project.start_tick, project.completion_tick, project.retirement_tick)
        if project.status == "waiting_for_input":
            if ticks != (None, None, None):
                _fail(tick, f"project {project.id!r}", "waiting project has lifecycle ticks")
        else:
            if any(item is None for item in ticks):
                _fail(tick, f"project {project.id!r}", f"{project.status} project lacks lifecycle tick")
            assert project.start_tick is not None and project.completion_tick is not None and project.retirement_tick is not None
            if project.completion_tick != project.start_tick + sector.build_lag:
                _fail(tick, f"project {project.id!r}", "completion tick violates build lag")
            if project.retirement_tick != project.completion_tick + sector.economic_life:
                _fail(tick, f"project {project.id!r}", "retirement tick violates economic life")
            if project.construction_input_reserved + tolerance < project.construction_input_required:
                _fail(tick, f"project {project.id!r}", "construction began before full input reservation")
        if prior and prior.status == "under_construction":
            expected_status = "complete" if prior.completion_tick == tick else "under_construction"
            if project.status != expected_status:
                _fail(tick, f"project {project.id!r}", "completion did not occur exactly once on completion_tick")
        if prior and prior.status == "complete":
            expected_status = "retired" if prior.retirement_tick == tick else "complete"
            if project.status != expected_status:
                _fail(tick, f"project {project.id!r}", "retirement did not occur exactly once on retirement_tick")

    expected_applied = {
        (item.sector_id, item.retirement_tick)
        for item in scenario.initial_retirements if item.retirement_tick <= tick
    }
    if set(applied_initial_retirements) != expected_applied:
        _fail(tick, "initial retirements", "configured retirement was not applied exactly once")
    sector_by_id = {item.id: item for item in snapshot.sectors}
    for configured in scenario.sectors:
        retired_base = sum(
            item.capacity for item in scenario.initial_retirements
            if item.sector_id == configured.id and item.retirement_tick <= tick
        )
        completed = sum(
            item.capacity_size for item in snapshot.projects
            if item.sector_id == configured.id and item.status == "complete"
        )
        expected_capacity = configured.capacity - retired_base + completed
        if not _close(sector_by_id[configured.id].capacity, expected_capacity, tolerance):
            _fail(tick, f"sector {configured.id!r}", "capacity does not reconcile to base, retirements, and completed projects")

    if tuple(item.sector_id for item in decisions) != tuple(sorted(item.id for item in snapshot.sectors)):
        _fail(tick, "investment decisions", "must contain one record per sector in stable order")
    approved = [item for item in decisions if item.outcome == "approved"]
    if len({item.sector_id for item in approved}) != len(approved):
        _fail(tick, "investment decisions", "more than one project approved for a sector")
    if not scenario.investment_enabled and approved:
        _fail(tick, "investment decisions", "project created while investment disabled")
    approval_events = {item.project_id for item in events if item.record_type == "project_approval"}
    for decision in approved:
        if decision.project_id not in current_projects or decision.project_id not in approval_events:
            _fail(tick, f"sector {decision.sector_id!r}", "approved decision lacks matching project and event")
        project = current_projects[decision.project_id]
        if not _close(project.capacity_size, decision.approved_project_size or -1.0, tolerance):
            _fail(tick, f"project {project.id!r}", "approved size does not match decision")
    new_ids = set(current_projects) - set(prior_projects)
    if new_ids != {item.project_id for item in approved}:
        _fail(tick, "projects", "created projects do not exactly match approved decisions")

    event_phase = {
        "initial_capacity_retirement": 0, "project_completion": 1,
        "project_retirement": 2, "copper_reservation": 3,
        "project_start": 4, "project_approval": 5,
    }
    # Project starts emitted with same-tick approvals remain paired after approval.
    keys: list[tuple[int, int, str, int]] = []
    for event in events:
        phase = event_phase[event.record_type]
        if event.record_type == "project_start" and event.decision_tick == tick:
            phase = 5
        subrank = 1 if event.record_type == "project_start" else 0
        keys.append((phase, event.decision_tick or -1, event.project_id or event.sector_id, subrank))
    if keys != sorted(keys):
        _fail(tick, "project events", "records are not in deterministic lifecycle order")
    return 16


# Compatibility alias for callers that deliberately exercise the old API.
def check_wp1_snapshot(*args: Any, **kwargs: Any) -> int:
    raise InvariantError("check_wp1_snapshot is unavailable after the WP2 lifecycle boundary")
