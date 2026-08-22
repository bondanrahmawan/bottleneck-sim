"""Immutable state and audit records for Work Package 2."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any

from .schema import ProjectConfig, Scenario


@dataclass(frozen=True, slots=True)
class MarketState:
    id: str
    kind: str
    price: float
    price_floor: float
    adjustment_speed: float
    damping_weight: float
    previous_pressure_signal: float
    price_target_utilization: float
    demand: float = 0.0
    potential_supply: float = 0.0
    transacted: float = 0.0
    unmet_demand: float = 0.0
    raw_pressure: float = 0.0
    pressure_signal: float = 0.0


@dataclass(frozen=True, slots=True)
class SectorState:
    id: str
    market_id: str
    capacity: float
    variable_cost_per_unit: float
    operating_input_market_id: str | None
    operating_input_per_output: float
    expected_price: float
    expectation_weight: float
    trend_weight: float
    planning_target_utilization: float
    expansion_cost_per_capacity: float
    construction_input_market_id: str | None
    construction_input_per_capacity: float
    build_lag: int
    economic_life: int
    quarterly_discount_rate: float
    minimum_project_size: float
    maximum_project_size: float
    maximum_expansion_fraction: float
    expected_demand: float = 0.0
    previous_observed_demand: float | None = None
    output_transacted: float = 0.0
    operating_input_transacted: float = 0.0
    revenue: float = 0.0
    operating_input_cost: float = 0.0
    variable_cost: float = 0.0
    operating_profit: float = 0.0


@dataclass(frozen=True, slots=True)
class CopperInventoryState:
    opening_inventory: float
    production: float
    sales: float
    ending_inventory: float
    target_inventory: float


@dataclass(frozen=True, slots=True)
class ConstructionProjectState:
    id: str
    sector_id: str
    capacity_size: float
    decision_tick: int
    status: str
    construction_input_required: float
    construction_input_reserved: float
    start_tick: int | None
    completion_tick: int | None
    retirement_tick: int | None
    expected_total_cost: float
    actual_input_cost: float

    @classmethod
    def from_config(cls, project: ProjectConfig) -> "ConstructionProjectState":
        return cls(**asdict(project))


@dataclass(frozen=True, slots=True)
class WorldState:
    tick: int
    markets: tuple[MarketState, ...]
    sectors: tuple[SectorState, ...]
    copper_inventory: CopperInventoryState
    projects: tuple[ConstructionProjectState, ...]
    applied_initial_retirements: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True, slots=True)
class TickSnapshot:
    tick: int
    markets: tuple[MarketState, ...]
    sectors: tuple[SectorState, ...]
    copper_inventory: CopperInventoryState
    projects: tuple[ConstructionProjectState, ...]

    def normalized_dict(self) -> dict[str, Any]:
        return {
            "copper_inventory": asdict(self.copper_inventory),
            "markets": [asdict(item) for item in self.markets],
            "projects": [asdict(item) for item in self.projects],
            "sectors": [asdict(item) for item in self.sectors],
            "tick": self.tick,
        }


@dataclass(frozen=True, slots=True)
class MarketAttribution:
    market_id: str
    market_demand: float
    local_capacity: float
    local_available_capacity: float
    upstream_available_capacity: float | None
    local_required_quantity: float
    effective_potential_supply: float
    locally_binding: bool
    service_shortage: bool
    local_capacity_gap: float
    propagated_upstream_gap: float
    attribution_rule: str

    def normalized_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CopperAllocation:
    tick: int
    project_id: str
    quantity_allocated: float
    cumulative_reserved_quantity: float
    actual_cumulative_input_cost: float

    def normalized_dict(self) -> dict[str, Any]:
        return {
            "actual_cumulative_input_cost": self.actual_cumulative_input_cost,
            "cumulative_reserved_quantity": self.cumulative_reserved_quantity,
            "project_id": self.project_id,
            "quantity_allocated": self.quantity_allocated,
            "record_type": "copper_reservation",
            "tick": self.tick,
        }


@dataclass(frozen=True, slots=True)
class InvestmentDecision:
    tick: int
    sector_id: str
    investment_enabled: bool
    observed_demand: float
    previous_observed_demand: float | None
    recent_demand_change: float
    build_lag: int
    trend_weight: float
    forecast_demand_at_completion: float
    updated_expected_output_price: float
    expected_operating_input_price: float
    expected_construction_input_price: float
    expected_unit_margin: float
    planning_target_utilization: float
    target_capacity: float
    operating_capacity: float
    waiting_capacity: float
    under_construction_capacity: float
    committed_capacity: float
    capacity_gap: float
    annuity_factor: float
    expected_operating_value: float
    expected_construction_input_cost: float
    unit_npv: float
    growth_limit: float
    minimum_project_size: float
    maximum_project_size: float
    approved_project_size: float | None
    project_id: str | None
    outcome: str
    rejection_reason: str | None

    def normalized_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ProjectEvent:
    record_type: str
    tick: int
    sector_id: str
    project_id: str | None = None
    capacity_affected: float | None = None
    decision_tick: int | None = None
    start_tick: int | None = None
    completion_tick: int | None = None
    retirement_tick: int | None = None
    quantity_allocated: float | None = None
    cumulative_reserved_quantity: float | None = None
    actual_cumulative_input_cost: float | None = None

    def normalized_dict(self) -> dict[str, Any]:
        return {key: value for key, value in asdict(self).items() if value is not None}


@dataclass(frozen=True, slots=True)
class TickDiagnostics:
    copper_allocations: tuple[CopperAllocation, ...]
    investment_decisions: tuple[InvestmentDecision, ...]
    project_events: tuple[ProjectEvent, ...]
    invariant_check_count: int
    market_attributions: tuple[MarketAttribution, ...] = ()


@dataclass(frozen=True, slots=True)
class SimulationRun:
    snapshots: tuple[TickSnapshot, ...]
    diagnostics: tuple[TickDiagnostics, ...]

    @property
    def project_records(self) -> tuple[dict[str, Any], ...]:
        return tuple(
            event.normalized_dict()
            for diagnostic in self.diagnostics
            for event in diagnostic.project_events
        )

    @property
    def investment_decision_records(self) -> tuple[dict[str, Any], ...]:
        return tuple(
            decision.normalized_dict()
            for diagnostic in self.diagnostics
            for decision in diagnostic.investment_decisions
        )


def initial_world(scenario: Scenario) -> WorldState:
    markets = tuple(
        MarketState(
            id=item.id,
            kind=item.kind,
            price=item.price,
            price_floor=item.price_floor,
            adjustment_speed=item.adjustment_speed,
            damping_weight=item.damping_weight,
            previous_pressure_signal=item.previous_pressure_signal,
            price_target_utilization=item.price_target_utilization,
        )
        for item in scenario.markets
    )
    sectors = tuple(
        SectorState(
            id=item.id,
            market_id=item.market_id,
            capacity=item.capacity,
            variable_cost_per_unit=item.variable_cost_per_unit,
            operating_input_market_id=item.operating_input_market_id,
            operating_input_per_output=item.operating_input_per_output,
            expected_price=item.expected_price,
            expectation_weight=item.expectation_weight,
            trend_weight=item.trend_weight,
            planning_target_utilization=item.planning_target_utilization,
            expansion_cost_per_capacity=item.expansion_cost_per_capacity,
            construction_input_market_id=item.construction_input_market_id,
            construction_input_per_capacity=item.construction_input_per_capacity,
            build_lag=item.build_lag,
            economic_life=item.economic_life,
            quarterly_discount_rate=item.quarterly_discount_rate,
            minimum_project_size=item.minimum_project_size,
            maximum_project_size=item.maximum_project_size,
            maximum_expansion_fraction=item.maximum_expansion_fraction,
        )
        for item in scenario.sectors
    )
    inventory = CopperInventoryState(
        opening_inventory=scenario.initial_inventory.opening_inventory,
        production=0.0,
        sales=0.0,
        ending_inventory=scenario.initial_inventory.opening_inventory,
        target_inventory=scenario.initial_inventory.target_inventory,
    )
    projects = tuple(ConstructionProjectState.from_config(item) for item in scenario.initial_projects)
    additional_capacity = {
        sector.id: sum(
            project.capacity_size
            for project in projects
            if project.sector_id == sector.id and project.status == "complete"
        )
        for sector in sectors
    }
    sectors = tuple(
        replace(sector, capacity=sector.capacity + additional_capacity[sector.id])
        for sector in sectors
    )
    return WorldState(0, markets, sectors, inventory, projects)
