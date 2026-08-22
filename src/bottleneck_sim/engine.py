"""Deterministic Work Package 2 simulation engine."""

from __future__ import annotations

from dataclasses import replace

from .investment import evaluate_investments, update_expectations
from .invariants import InvariantError, check_wp2_snapshot
from .markets import (
    backward_service_requests,
    copper_production,
    final_compute_demand,
    forward_service_allocation,
    local_bottleneck_attribution,
    price_update,
    structural_potential_supply,
)
from .schema import Scenario
from .state import (
    ConstructionProjectState,
    CopperAllocation,
    CopperInventoryState,
    MarketState,
    ProjectEvent,
    SectorState,
    SimulationRun,
    TickDiagnostics,
    TickSnapshot,
    WorldState,
    initial_world,
)


def _by_id(items: tuple[object, ...]) -> dict[str, object]:
    return {getattr(item, "id"): item for item in items}


def _process_lifecycle(
    world: WorldState,
    scenario: Scenario,
    tick: int,
) -> tuple[tuple[SectorState, ...], tuple[ConstructionProjectState, ...], tuple[tuple[str, int], ...], tuple[ProjectEvent, ...]]:
    sectors = {item.id: item for item in world.sectors}
    projects = {item.id: item for item in world.projects}
    applied = set(world.applied_initial_retirements)
    events: list[ProjectEvent] = []

    for retirement in scenario.initial_retirements:
        key = (retirement.sector_id, retirement.retirement_tick)
        if retirement.retirement_tick == tick and key not in applied:
            sector = sectors[retirement.sector_id]
            capacity = sector.capacity - retirement.capacity
            if capacity < -scenario.epsilon:
                raise InvariantError(
                    f"tick {tick}: sector {sector.id!r}: initial retirement makes capacity negative"
                )
            sectors[sector.id] = replace(sector, capacity=max(0.0, capacity))
            applied.add(key)
            events.append(ProjectEvent(
                "initial_capacity_retirement", tick, sector.id,
                capacity_affected=retirement.capacity,
                retirement_tick=tick,
            ))

    for project in sorted(projects.values(), key=lambda item: (item.decision_tick, item.id)):
        if project.status == "under_construction" and project.completion_tick == tick:
            sector = sectors[project.sector_id]
            sectors[sector.id] = replace(sector, capacity=sector.capacity + project.capacity_size)
            projects[project.id] = replace(project, status="complete")
            events.append(ProjectEvent(
                "project_completion", tick, project.sector_id, project.id,
                project.capacity_size, project.decision_tick, project.start_tick,
                project.completion_tick, project.retirement_tick,
                cumulative_reserved_quantity=project.construction_input_reserved,
                actual_cumulative_input_cost=project.actual_input_cost,
            ))

    for project in sorted(projects.values(), key=lambda item: (item.decision_tick, item.id)):
        if project.status == "complete" and project.retirement_tick == tick:
            sector = sectors[project.sector_id]
            capacity = sector.capacity - project.capacity_size
            if capacity < -scenario.epsilon:
                raise InvariantError(
                    f"tick {tick}: project {project.id!r}: retirement makes capacity negative"
                )
            sectors[sector.id] = replace(sector, capacity=max(0.0, capacity))
            projects[project.id] = replace(project, status="retired")
            events.append(ProjectEvent(
                "project_retirement", tick, project.sector_id, project.id,
                project.capacity_size, project.decision_tick, project.start_tick,
                project.completion_tick, project.retirement_tick,
                cumulative_reserved_quantity=project.construction_input_reserved,
                actual_cumulative_input_cost=project.actual_input_cost,
            ))
    return (
        tuple(sorted(sectors.values(), key=lambda item: item.id)),
        tuple(sorted(projects.values(), key=lambda item: (item.decision_tick, item.id))),
        tuple(sorted(applied, key=lambda item: (item[1], item[0]))),
        tuple(events),
    )


def _allocate_copper(
    projects: tuple[ConstructionProjectState, ...],
    sectors: tuple[SectorState, ...],
    *,
    sales: float,
    copper_price: float,
    tick: int,
) -> tuple[tuple[ConstructionProjectState, ...], tuple[CopperAllocation, ...], tuple[ProjectEvent, ...]]:
    remaining = sales
    sector_by_id = {item.id: item for item in sectors}
    updated: list[ConstructionProjectState] = []
    allocations: list[CopperAllocation] = []
    events: list[ProjectEvent] = []
    for project in sorted(projects, key=lambda item: (item.decision_tick, item.id)):
        quantity = 0.0
        sector = sector_by_id[project.sector_id]
        if project.status == "waiting_for_input" and sector.construction_input_market_id == "copper":
            outstanding = max(0.0, project.construction_input_required - project.construction_input_reserved)
            quantity = min(outstanding, remaining)
        if quantity > 0.0:
            project = replace(
                project,
                construction_input_reserved=project.construction_input_reserved + quantity,
                actual_input_cost=project.actual_input_cost + quantity * copper_price,
            )
            remaining -= quantity
            allocation = CopperAllocation(
                tick, project.id, quantity, project.construction_input_reserved,
                project.actual_input_cost,
            )
            allocations.append(allocation)
            events.append(ProjectEvent(
                "copper_reservation", tick, project.sector_id, project.id,
                project.capacity_size, project.decision_tick, project.start_tick,
                project.completion_tick, project.retirement_tick, quantity,
                project.construction_input_reserved, project.actual_input_cost,
            ))
        updated.append(project)
    if remaining > 1e-7:
        raise InvariantError(f"tick {tick}: copper allocation left {remaining!r} sold units unassigned")
    return tuple(updated), tuple(allocations), tuple(events)


def _start_reserved_projects(
    projects: tuple[ConstructionProjectState, ...],
    sectors: tuple[SectorState, ...],
    *,
    epsilon: float,
    tick: int,
) -> tuple[tuple[ConstructionProjectState, ...], tuple[ProjectEvent, ...]]:
    sector_by_id = {item.id: item for item in sectors}
    updated: list[ConstructionProjectState] = []
    events: list[ProjectEvent] = []
    for project in sorted(projects, key=lambda item: (item.decision_tick, item.id)):
        if (
            project.status == "waiting_for_input"
            and abs(project.construction_input_required - project.construction_input_reserved) <= epsilon
        ):
            sector = sector_by_id[project.sector_id]
            completion = tick + sector.build_lag
            retirement = completion + sector.economic_life
            project = replace(
                project, status="under_construction", start_tick=tick,
                completion_tick=completion, retirement_tick=retirement,
            )
            events.append(ProjectEvent(
                "project_start", tick, project.sector_id, project.id,
                project.capacity_size, project.decision_tick, tick, completion,
                retirement, cumulative_reserved_quantity=project.construction_input_reserved,
                actual_cumulative_input_cost=project.actual_input_cost,
            ))
        updated.append(project)
    return tuple(updated), tuple(events)


def _sector_diagnostics(
    sectors: tuple[SectorState, ...],
    markets: dict[str, MarketState],
    transactions: dict[str, float],
    *,
    copper_produced: float,
) -> tuple[SectorState, ...]:
    result: list[SectorState] = []
    for sector in sectors:
        output = transactions[sector.market_id]
        if sector.operating_input_market_id is None:
            operating_input = input_cost = 0.0
        else:
            operating_input = output * sector.operating_input_per_output
            input_cost = operating_input * markets[sector.operating_input_market_id].price
        revenue = output * markets[sector.market_id].price
        variable_cost = (
            copper_produced if sector.market_id == "copper" else output
        ) * sector.variable_cost_per_unit
        result.append(replace(
            sector, output_transacted=output,
            operating_input_transacted=operating_input, revenue=revenue,
            operating_input_cost=input_cost, variable_cost=variable_cost,
            operating_profit=revenue - input_cost - variable_cost,
        ))
    return tuple(sorted(result, key=lambda item: item.id))


def step_world(
    current_world: WorldState,
    scenario: Scenario,
    tick: int,
) -> tuple[TickSnapshot, WorldState, TickDiagnostics]:
    sectors, lifecycle_projects, applied_retirements, lifecycle_events = _process_lifecycle(
        current_world, scenario, tick
    )
    market_by_id = _by_id(current_world.markets)
    sector_by_id = _by_id(sectors)
    compute_demand = final_compute_demand(
        scenario.reference_compute_demand[tick], market_by_id["compute"].price,
        scenario.reference_compute_price, scenario.demand_elasticity, tick=tick,
    )
    potentials = structural_potential_supply(
        opening_inventory=current_world.copper_inventory.opening_inventory,
        copper_capacity=sector_by_id["copper"].capacity,
        grid_capacity=sector_by_id["grid"].capacity,
        data_center_capacity=sector_by_id["data_center"].capacity,
        compute_capacity=sector_by_id["compute"].capacity,
        data_center_grid_input_per_output=sector_by_id["data_center"].operating_input_per_output,
        compute_data_center_input_per_output=sector_by_id["compute"].operating_input_per_output,
    )
    requested_data_center, requested_grid = backward_service_requests(
        compute_demand, compute_capacity=sector_by_id["compute"].capacity,
        data_center_capacity=sector_by_id["data_center"].capacity,
        compute_data_center_input_per_output=sector_by_id["compute"].operating_input_per_output,
        data_center_grid_input_per_output=sector_by_id["data_center"].operating_input_per_output,
    )
    configured_sectors = {item.id: item for item in scenario.sectors}
    copper_demand = sum(
        max(0.0, item.construction_input_required - item.construction_input_reserved)
        for item in lifecycle_projects
        if item.status == "waiting_for_input"
        and configured_sectors[item.sector_id].construction_input_market_id == "copper"
    )
    produced, copper_sales, ending_inventory = copper_production(
        copper_demand,
        opening_inventory=current_world.copper_inventory.opening_inventory,
        target_inventory=current_world.copper_inventory.target_inventory,
        copper_capacity=sector_by_id["copper"].capacity,
    )
    projects, allocations, reservation_events = _allocate_copper(
        lifecycle_projects, sectors, sales=copper_sales,
        copper_price=market_by_id["copper"].price, tick=tick,
    )
    projects, start_events = _start_reserved_projects(
        projects, sectors, epsilon=scenario.epsilon, tick=tick,
    )
    services = forward_service_allocation(
        compute_demand, requested_data_center, requested_grid,
        grid_capacity=sector_by_id["grid"].capacity,
        data_center_capacity=sector_by_id["data_center"].capacity,
        compute_capacity=sector_by_id["compute"].capacity,
        data_center_grid_input_per_output=sector_by_id["data_center"].operating_input_per_output,
        compute_data_center_input_per_output=sector_by_id["compute"].operating_input_per_output,
    )
    demands = {
        "copper": copper_demand, "grid": requested_grid,
        "data_center": requested_data_center, "compute": compute_demand,
    }
    transactions = {"copper": copper_sales, **services}
    attributions = local_bottleneck_attribution(
        demands,
        opening_inventory=current_world.copper_inventory.opening_inventory,
        copper_capacity=sector_by_id["copper"].capacity,
        grid_capacity=sector_by_id["grid"].capacity,
        data_center_capacity=sector_by_id["data_center"].capacity,
        compute_capacity=sector_by_id["compute"].capacity,
        data_center_grid_input_per_output=sector_by_id["data_center"].operating_input_per_output,
        compute_data_center_input_per_output=sector_by_id["compute"].operating_input_per_output,
        epsilon=scenario.epsilon,
    )
    current_markets: list[MarketState] = []
    next_markets: list[MarketState] = []
    for configured in current_world.markets:
        market = replace(
            configured, demand=demands[configured.id],
            potential_supply=potentials[configured.id],
            transacted=transactions[configured.id],
            unmet_demand=max(0.0, demands[configured.id] - transactions[configured.id]),
        )
        reference_supply = (
            market.price_target_utilization * sector_by_id["copper"].capacity
            + current_world.copper_inventory.opening_inventory
            if market.id == "copper"
            else market.price_target_utilization * market.potential_supply
        )
        raw, signal, next_price = price_update(
            market, reference_supply=reference_supply, epsilon=scenario.epsilon, tick=tick,
        )
        current_markets.append(replace(market, raw_pressure=raw, pressure_signal=signal))
        next_markets.append(replace(
            market, price=next_price, previous_pressure_signal=signal,
            demand=0.0, potential_supply=0.0, transacted=0.0,
            unmet_demand=0.0, raw_pressure=0.0, pressure_signal=0.0,
        ))
    current_markets_tuple = tuple(sorted(current_markets, key=lambda item: item.id))
    diagnostic_sectors = _sector_diagnostics(
        sectors, _by_id(current_markets_tuple), transactions, copper_produced=produced,
    )
    expected_sectors, expectation_changes = update_expectations(
        diagnostic_sectors, current_markets_tuple, tick=tick,
    )
    projects, decisions, investment_events = evaluate_investments(
        expected_sectors, projects, expectation_changes,
        investment_enabled=scenario.investment_enabled, tick=tick,
    )
    inventory = CopperInventoryState(
        current_world.copper_inventory.opening_inventory, produced, copper_sales,
        ending_inventory, current_world.copper_inventory.target_inventory,
    )
    events = (*lifecycle_events, *reservation_events, *start_events, *investment_events)
    snapshot = TickSnapshot(
        tick, current_markets_tuple, expected_sectors, inventory, projects,
    )
    invariant_count = check_wp2_snapshot(
        snapshot, current_world, scenario, allocations, decisions, tuple(events),
        applied_retirements,
    )
    next_sectors = tuple(replace(
        item, output_transacted=0.0, operating_input_transacted=0.0,
        revenue=0.0, operating_input_cost=0.0, variable_cost=0.0,
        operating_profit=0.0,
    ) for item in expected_sectors)
    next_world = WorldState(
        tick + 1, tuple(sorted(next_markets, key=lambda item: item.id)),
        next_sectors,
        CopperInventoryState(
            ending_inventory, 0.0, 0.0, ending_inventory, inventory.target_inventory,
        ),
        projects, applied_retirements,
    )
    return snapshot, next_world, TickDiagnostics(
        allocations, decisions, tuple(events), invariant_count,
        tuple(attributions[market_id] for market_id in sorted(attributions)),
    )


def run_simulation(scenario: Scenario) -> SimulationRun:
    world = initial_world(scenario)
    snapshots: list[TickSnapshot] = []
    diagnostics: list[TickDiagnostics] = []
    for tick in range(scenario.horizon_ticks):
        snapshot, world, tick_diagnostics = step_world(world, scenario, tick)
        snapshots.append(snapshot)
        diagnostics.append(tick_diagnostics)
    if len(snapshots) != scenario.horizon_ticks:
        raise RuntimeError("simulation did not emit exactly one snapshot per configured tick")
    return SimulationRun(tuple(snapshots), tuple(diagnostics))


def run_empty_ticks(scenario: Scenario) -> tuple[TickSnapshot, ...]:
    """Compatibility wrapper returning snapshots from the active WP2 engine."""
    return run_simulation(scenario).snapshots
