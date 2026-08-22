"""Strict V0 scenario and parameter-matrix parsing.

The parser deliberately performs no coercion. Every object is closed to
unknown fields and every error carries a JSON-style path.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from typing import Any, Callable, Mapping, TypeVar

SCHEMA_VERSION = "v0"
SWEEP_SCHEMA_VERSION = "v0-sweep"
REQUIRED_MARKETS = frozenset({"copper", "grid", "data_center", "compute"})
REQUIRED_SECTORS = frozenset({"copper", "grid", "data_center", "compute"})


class ScenarioValidationError(ValueError):
    """A strict schema error tied to a JSON path."""

    def __init__(self, path: str, explanation: str) -> None:
        self.path = path
        self.explanation = explanation
        super().__init__(f"{path}: {explanation}")


@dataclass(frozen=True, slots=True)
class MarketConfig:
    id: str
    kind: str
    price: float
    price_floor: float
    adjustment_speed: float
    damping_weight: float
    previous_pressure_signal: float
    price_target_utilization: float


@dataclass(frozen=True, slots=True)
class SectorConfig:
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


@dataclass(frozen=True, slots=True)
class InventoryConfig:
    market_id: str
    opening_inventory: float
    target_inventory: float


@dataclass(frozen=True, slots=True)
class ProjectConfig:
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


@dataclass(frozen=True, slots=True)
class RetirementConfig:
    sector_id: str
    retirement_tick: int
    capacity: float


@dataclass(frozen=True, slots=True)
class AcceptanceConfig:
    maximum_quantity_deviation: float | None = None
    maximum_price_deviation: float | None = None
    maximum_project_count: int | None = None
    maximum_final_compute_price_relative_error: float | None = None
    maximum_final_absolute_raw_compute_pressure: float | None = None
    maximum_final_compute_unmet_share: float | None = None
    maximum_single_tick_compute_price_increase: float | None = None
    settling_window: int | None = None
    calendar_time_tolerance: float | None = None
    minimum_project_approvals: int | None = None
    minimum_project_starts: int | None = None
    minimum_project_completions: int | None = None
    maximum_settling_window_price_change: float | None = None
    maximum_settling_window_unmet_share: float | None = None
    maximum_settling_window_project_approvals: int | None = None
    remove_constraint_market: str | None = None
    remove_constraint_interval_start_tick: int | None = None
    remove_constraint_interval_end_tick: int | None = None
    maximum_original_local_binding_ticks_in_interval: int | None = None

    def normalized_dict(self) -> dict[str, int | float | str]:
        return {key: value for key, value in asdict(self).items() if value is not None}


@dataclass(frozen=True, slots=True)
class Scenario:
    schema_version: str
    scenario_id: str
    description: str
    horizon_ticks: int
    periods_per_year: int
    epsilon: float
    reference_compute_price: float
    demand_elasticity: float
    investment_enabled: bool
    reference_compute_demand: tuple[float, ...]
    markets: tuple[MarketConfig, ...]
    sectors: tuple[SectorConfig, ...]
    initial_inventory: InventoryConfig
    initial_projects: tuple[ProjectConfig, ...]
    initial_retirements: tuple[RetirementConfig, ...]
    acceptance: AcceptanceConfig

    def normalized_dict(self) -> dict[str, Any]:
        """Return a new JSON-compatible representation in stable ID order."""
        return {
            "acceptance": self.acceptance.normalized_dict(),
            "demand_elasticity": self.demand_elasticity,
            "description": self.description,
            "epsilon": self.epsilon,
            "horizon_ticks": self.horizon_ticks,
            "initial_inventory": asdict(self.initial_inventory),
            "initial_projects": [asdict(item) for item in self.initial_projects],
            "initial_retirements": [asdict(item) for item in self.initial_retirements],
            "investment_enabled": self.investment_enabled,
            "markets": [asdict(item) for item in self.markets],
            "periods_per_year": self.periods_per_year,
            "reference_compute_demand": list(self.reference_compute_demand),
            "reference_compute_price": self.reference_compute_price,
            "scenario_id": self.scenario_id,
            "schema_version": self.schema_version,
            "sectors": [asdict(item) for item in self.sectors],
        }


@dataclass(frozen=True, slots=True)
class SweepMatrix:
    schema_version: str
    alpha: tuple[float, ...]
    beta: tuple[float, ...]
    demand_elasticity: Mapping[str, float]
    trend_weight: tuple[float, ...]

    def normalized_dict(self) -> dict[str, Any]:
        return {
            "matrix": {
                "alpha": list(self.alpha),
                "beta": list(self.beta),
                "demand_elasticity": dict(sorted(self.demand_elasticity.items())),
                "trend_weight": list(self.trend_weight),
            },
            "schema_version": self.schema_version,
        }


T = TypeVar("T")


def _object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ScenarioValidationError(path, "expected object")
    return value


def _closed(obj: dict[str, Any], path: str, required: set[str], optional: set[str] | None = None) -> None:
    optional = optional or set()
    missing = sorted(required - obj.keys())
    if missing:
        raise ScenarioValidationError(f"{path}.{missing[0]}", "required field is missing")
    unknown = sorted(obj.keys() - required - optional)
    if unknown:
        raise ScenarioValidationError(f"{path}.{unknown[0]}", "unknown field")


def _string(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise ScenarioValidationError(path, "expected string")
    if not value:
        raise ScenarioValidationError(path, "must not be empty")
    return value


def _boolean(value: Any, path: str) -> bool:
    if type(value) is not bool:
        raise ScenarioValidationError(path, "expected boolean")
    return value


def _number(value: Any, path: str, *, minimum: float | None = None, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScenarioValidationError(path, "expected number")
    result = float(value)
    if not math.isfinite(result):
        raise ScenarioValidationError(path, "must be finite")
    if positive and result <= 0:
        raise ScenarioValidationError(path, "must be greater than zero")
    if minimum is not None and result < minimum:
        raise ScenarioValidationError(path, f"must be at least {minimum:g}")
    return result


def _integer(value: Any, path: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ScenarioValidationError(path, "expected integer")
    if minimum is not None and value < minimum:
        raise ScenarioValidationError(path, f"must be at least {minimum}")
    return value


def _nullable(value: Any, path: str, parser: Callable[[Any, str], T]) -> T | None:
    return None if value is None else parser(value, path)


def _array(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ScenarioValidationError(path, "expected array")
    return value


def _enum(value: Any, path: str, legal: set[str]) -> str:
    result = _string(value, path)
    if result not in legal:
        raise ScenarioValidationError(path, f"expected one of {', '.join(sorted(legal))}")
    return result


def _market(value: Any, path: str) -> MarketConfig:
    obj = _object(value, path)
    fields = {"id", "kind", "price", "price_floor", "adjustment_speed", "damping_weight", "previous_pressure_signal", "price_target_utilization"}
    _closed(obj, path, fields)
    price = _number(obj["price"], f"{path}.price", positive=True)
    floor = _number(obj["price_floor"], f"{path}.price_floor", positive=True)
    if price < floor:
        raise ScenarioValidationError(f"{path}.price", "must be at least price_floor")
    alpha = _number(obj["adjustment_speed"], f"{path}.adjustment_speed", minimum=0)
    beta = _number(obj["damping_weight"], f"{path}.damping_weight", minimum=0)
    if beta > 1:
        raise ScenarioValidationError(f"{path}.damping_weight", "must be at most 1")
    utilization = _number(obj["price_target_utilization"], f"{path}.price_target_utilization", positive=True)
    if utilization > 1:
        raise ScenarioValidationError(f"{path}.price_target_utilization", "must be at most 1")
    return MarketConfig(
        id=_string(obj["id"], f"{path}.id"),
        kind=_enum(obj["kind"], f"{path}.kind", {"commodity", "service"}),
        price=price,
        price_floor=floor,
        adjustment_speed=alpha,
        damping_weight=beta,
        previous_pressure_signal=_number(obj["previous_pressure_signal"], f"{path}.previous_pressure_signal"),
        price_target_utilization=utilization,
    )


def _sector(value: Any, path: str) -> SectorConfig:
    obj = _object(value, path)
    fields = {"id", "market_id", "capacity", "variable_cost_per_unit", "operating_input_market_id", "operating_input_per_output", "expected_price", "expectation_weight", "trend_weight", "planning_target_utilization", "expansion_cost_per_capacity", "construction_input_market_id", "construction_input_per_capacity", "build_lag", "economic_life", "quarterly_discount_rate", "minimum_project_size", "maximum_project_size", "maximum_expansion_fraction"}
    _closed(obj, path, fields)
    expectation = _number(obj["expectation_weight"], f"{path}.expectation_weight", minimum=0)
    expansion_fraction = _number(obj["maximum_expansion_fraction"], f"{path}.maximum_expansion_fraction", minimum=0)
    planning = _number(obj["planning_target_utilization"], f"{path}.planning_target_utilization", positive=True)
    for key, val in (("expectation_weight", expectation), ("maximum_expansion_fraction", expansion_fraction), ("planning_target_utilization", planning)):
        if val > 1:
            raise ScenarioValidationError(f"{path}.{key}", "must be at most 1")
    minimum_project = _number(obj["minimum_project_size"], f"{path}.minimum_project_size", positive=True)
    maximum_project = _number(obj["maximum_project_size"], f"{path}.maximum_project_size", positive=True)
    if maximum_project < minimum_project:
        raise ScenarioValidationError(f"{path}.maximum_project_size", "must be at least minimum_project_size")
    return SectorConfig(
        id=_string(obj["id"], f"{path}.id"),
        market_id=_string(obj["market_id"], f"{path}.market_id"),
        capacity=_number(obj["capacity"], f"{path}.capacity", minimum=0),
        variable_cost_per_unit=_number(obj["variable_cost_per_unit"], f"{path}.variable_cost_per_unit", minimum=0),
        operating_input_market_id=_nullable(obj["operating_input_market_id"], f"{path}.operating_input_market_id", _string),
        operating_input_per_output=_number(obj["operating_input_per_output"], f"{path}.operating_input_per_output", minimum=0),
        expected_price=_number(obj["expected_price"], f"{path}.expected_price", positive=True),
        expectation_weight=expectation,
        trend_weight=_number(obj["trend_weight"], f"{path}.trend_weight", minimum=0),
        planning_target_utilization=planning,
        expansion_cost_per_capacity=_number(obj["expansion_cost_per_capacity"], f"{path}.expansion_cost_per_capacity", minimum=0),
        construction_input_market_id=_nullable(obj["construction_input_market_id"], f"{path}.construction_input_market_id", _string),
        construction_input_per_capacity=_number(obj["construction_input_per_capacity"], f"{path}.construction_input_per_capacity", minimum=0),
        build_lag=_integer(obj["build_lag"], f"{path}.build_lag", minimum=1),
        economic_life=_integer(obj["economic_life"], f"{path}.economic_life", minimum=1),
        quarterly_discount_rate=_number(obj["quarterly_discount_rate"], f"{path}.quarterly_discount_rate", minimum=0),
        minimum_project_size=minimum_project,
        maximum_project_size=maximum_project,
        maximum_expansion_fraction=expansion_fraction,
    )


def _inventory(value: Any, path: str) -> InventoryConfig:
    obj = _object(value, path)
    fields = {"market_id", "opening_inventory", "target_inventory"}
    _closed(obj, path, fields)
    return InventoryConfig(
        market_id=_string(obj["market_id"], f"{path}.market_id"),
        opening_inventory=_number(obj["opening_inventory"], f"{path}.opening_inventory", minimum=0),
        target_inventory=_number(obj["target_inventory"], f"{path}.target_inventory", minimum=0),
    )


def _project(value: Any, path: str) -> ProjectConfig:
    obj = _object(value, path)
    fields = {"id", "sector_id", "capacity_size", "decision_tick", "status", "construction_input_required", "construction_input_reserved", "start_tick", "completion_tick", "retirement_tick", "expected_total_cost", "actual_input_cost"}
    _closed(obj, path, fields)
    required = _number(obj["construction_input_required"], f"{path}.construction_input_required", minimum=0)
    reserved = _number(obj["construction_input_reserved"], f"{path}.construction_input_reserved", minimum=0)
    if reserved > required:
        raise ScenarioValidationError(f"{path}.construction_input_reserved", "must not exceed construction_input_required")
    nullable_tick = lambda val, item_path: _nullable(val, item_path, lambda raw, raw_path: _integer(raw, raw_path, minimum=0))
    return ProjectConfig(
        id=_string(obj["id"], f"{path}.id"),
        sector_id=_string(obj["sector_id"], f"{path}.sector_id"),
        capacity_size=_number(obj["capacity_size"], f"{path}.capacity_size", minimum=0),
        decision_tick=_integer(obj["decision_tick"], f"{path}.decision_tick", minimum=0),
        status=_enum(obj["status"], f"{path}.status", {"waiting_for_input", "under_construction", "complete", "retired"}),
        construction_input_required=required,
        construction_input_reserved=reserved,
        start_tick=nullable_tick(obj["start_tick"], f"{path}.start_tick"),
        completion_tick=nullable_tick(obj["completion_tick"], f"{path}.completion_tick"),
        retirement_tick=nullable_tick(obj["retirement_tick"], f"{path}.retirement_tick"),
        expected_total_cost=_number(obj["expected_total_cost"], f"{path}.expected_total_cost", minimum=0),
        actual_input_cost=_number(obj["actual_input_cost"], f"{path}.actual_input_cost", minimum=0),
    )


def _retirement(value: Any, path: str) -> RetirementConfig:
    obj = _object(value, path)
    fields = {"sector_id", "retirement_tick", "capacity"}
    _closed(obj, path, fields)
    return RetirementConfig(
        sector_id=_string(obj["sector_id"], f"{path}.sector_id"),
        retirement_tick=_integer(obj["retirement_tick"], f"{path}.retirement_tick", minimum=0),
        capacity=_number(obj["capacity"], f"{path}.capacity", minimum=0),
    )


def _acceptance(value: Any, path: str) -> AcceptanceConfig:
    obj = _object(value, path)
    numeric = {
        "maximum_quantity_deviation", "maximum_price_deviation",
        "maximum_final_compute_price_relative_error",
        "maximum_final_absolute_raw_compute_pressure",
        "maximum_final_compute_unmet_share",
        "maximum_single_tick_compute_price_increase", "calendar_time_tolerance",
        "maximum_settling_window_price_change",
        "maximum_settling_window_unmet_share",
    }
    integers = {
        "maximum_project_count", "settling_window", "minimum_project_approvals",
        "minimum_project_starts", "minimum_project_completions",
        "maximum_settling_window_project_approvals",
        "remove_constraint_interval_start_tick",
        "remove_constraint_interval_end_tick",
        "maximum_original_local_binding_ticks_in_interval",
    }
    strings = {"remove_constraint_market"}
    _closed(obj, path, set(), numeric | integers | strings)
    values: dict[str, int | float | str | None] = {key: None for key in numeric | integers | strings}
    for key in numeric & obj.keys():
        values[key] = _number(obj[key], f"{path}.{key}", minimum=0)
    for key in integers & obj.keys():
        values[key] = _integer(
            obj[key], f"{path}.{key}", minimum=1 if key == "settling_window" else 0,
        )
    for key in strings & obj.keys():
        values[key] = _string(obj[key], f"{path}.{key}")
    settling_metrics = {
        "maximum_settling_window_price_change",
        "maximum_settling_window_unmet_share",
        "maximum_settling_window_project_approvals",
    }
    if settling_metrics & obj.keys() and "settling_window" not in obj:
        field = sorted(settling_metrics & obj.keys())[0]
        raise ScenarioValidationError(f"{path}.{field}", "requires settling_window")
    remove_constraint_fields = {
        "remove_constraint_market", "remove_constraint_interval_start_tick",
        "remove_constraint_interval_end_tick",
        "maximum_original_local_binding_ticks_in_interval",
    }
    configured_remove_fields = remove_constraint_fields & obj.keys()
    if configured_remove_fields and configured_remove_fields != remove_constraint_fields:
        missing = sorted(remove_constraint_fields - configured_remove_fields)[0]
        raise ScenarioValidationError(f"{path}.{missing}", "required for remove-one-constraint acceptance")
    if configured_remove_fields and values["remove_constraint_interval_end_tick"] < values["remove_constraint_interval_start_tick"]:
        raise ScenarioValidationError(
            f"{path}.remove_constraint_interval_end_tick",
            "must be at least remove_constraint_interval_start_tick",
        )
    return AcceptanceConfig(**values)


def parse_scenario(raw: Any) -> Scenario:
    root = _object(raw, "$")
    fields = {"schema_version", "scenario_id", "description", "horizon_ticks", "periods_per_year", "epsilon", "reference_compute_price", "demand_elasticity", "investment_enabled", "reference_compute_demand", "markets", "sectors", "initial_inventory", "initial_projects", "initial_retirements", "acceptance"}
    _closed(root, "$", fields)
    version = _string(root["schema_version"], "$.schema_version")
    if version != SCHEMA_VERSION:
        raise ScenarioValidationError("$.schema_version", f"expected {SCHEMA_VERSION!r}")
    horizon = _integer(root["horizon_ticks"], "$.horizon_ticks", minimum=1)
    demand_items = _array(root["reference_compute_demand"], "$.reference_compute_demand")
    if len(demand_items) != horizon:
        raise ScenarioValidationError("$.reference_compute_demand", f"length must equal horizon_ticks ({horizon})")
    demand = tuple(_number(item, f"$.reference_compute_demand[{index}]", minimum=0) for index, item in enumerate(demand_items))
    markets = tuple(_market(item, f"$.markets[{index}]") for index, item in enumerate(_array(root["markets"], "$.markets")))
    sectors = tuple(_sector(item, f"$.sectors[{index}]") for index, item in enumerate(_array(root["sectors"], "$.sectors")))
    projects = tuple(_project(item, f"$.initial_projects[{index}]") for index, item in enumerate(_array(root["initial_projects"], "$.initial_projects")))
    retirements = tuple(_retirement(item, f"$.initial_retirements[{index}]") for index, item in enumerate(_array(root["initial_retirements"], "$.initial_retirements")))
    market_ids = [item.id for item in markets]
    sector_ids = [item.id for item in sectors]
    _unique(market_ids, "$.markets", "market id")
    _unique(sector_ids, "$.sectors", "sector id")
    _unique([item.id for item in projects], "$.initial_projects", "project id")
    if set(market_ids) != REQUIRED_MARKETS:
        raise ScenarioValidationError("$.markets", f"must contain exactly the V0 ids {', '.join(sorted(REQUIRED_MARKETS))}")
    if set(sector_ids) != REQUIRED_SECTORS:
        raise ScenarioValidationError("$.sectors", f"must contain exactly the V0 ids {', '.join(sorted(REQUIRED_SECTORS))}")
    market_set, sector_set = set(market_ids), set(sector_ids)
    for index, sector in enumerate(sectors):
        for field_name in ("market_id", "operating_input_market_id", "construction_input_market_id"):
            ref = getattr(sector, field_name)
            if ref is not None and ref not in market_set:
                raise ScenarioValidationError(f"$.sectors[{index}].{field_name}", f"references unknown market {ref!r}")
    for index, project in enumerate(projects):
        if project.sector_id not in sector_set:
            raise ScenarioValidationError(f"$.initial_projects[{index}].sector_id", f"references unknown sector {project.sector_id!r}")
    for index, retirement in enumerate(retirements):
        if retirement.sector_id not in sector_set:
            raise ScenarioValidationError(f"$.initial_retirements[{index}].sector_id", f"references unknown sector {retirement.sector_id!r}")
    sector_by_id = {item.id: item for item in sectors}
    for index, project in enumerate(projects):
        sector = sector_by_id[project.sector_id]
        base = f"$.initial_projects[{index}]"
        lifecycle = (project.start_tick, project.completion_tick, project.retirement_tick)
        if project.status == "waiting_for_input":
            if lifecycle != (None, None, None):
                field = ("start_tick", "completion_tick", "retirement_tick")[next(i for i, item in enumerate(lifecycle) if item is not None)]
                raise ScenarioValidationError(f"{base}.{field}", "must be null for waiting_for_input project")
        else:
            for field, value in zip(("start_tick", "completion_tick", "retirement_tick"), lifecycle):
                if value is None:
                    raise ScenarioValidationError(f"{base}.{field}", f"must be present for {project.status} project")
            assert project.start_tick is not None and project.completion_tick is not None and project.retirement_tick is not None
            if project.completion_tick != project.start_tick + sector.build_lag:
                raise ScenarioValidationError(f"{base}.completion_tick", "must equal start_tick plus owning sector build_lag")
            if project.retirement_tick != project.completion_tick + sector.economic_life:
                raise ScenarioValidationError(f"{base}.retirement_tick", "must equal completion_tick plus owning sector economic_life")
            if project.construction_input_required > project.construction_input_reserved:
                raise ScenarioValidationError(
                    f"{base}.construction_input_reserved",
                    "must fully reserve required modeled input before construction or completion",
                )
    seen_retirements: set[tuple[str, int]] = set()
    retirement_totals: dict[str, float] = {}
    for index, retirement in enumerate(retirements):
        key = (retirement.sector_id, retirement.retirement_tick)
        if key in seen_retirements:
            raise ScenarioValidationError(
                f"$.initial_retirements[{index}].retirement_tick",
                "duplicate (sector_id, retirement_tick) pair",
            )
        seen_retirements.add(key)
        retirement_totals[retirement.sector_id] = retirement_totals.get(retirement.sector_id, 0.0) + retirement.capacity
        if retirement_totals[retirement.sector_id] > sector_by_id[retirement.sector_id].capacity:
            raise ScenarioValidationError(
                f"$.initial_retirements[{index}].capacity",
                "cumulative configured retirement exceeds configured base capacity",
            )
    inventory = _inventory(root["initial_inventory"], "$.initial_inventory")
    if inventory.market_id != "copper":
        raise ScenarioValidationError("$.initial_inventory.market_id", "V0 inventory must reference 'copper'")
    market_by_id = {item.id: item for item in markets}
    if market_by_id["copper"].kind != "commodity":
        raise ScenarioValidationError("$.markets", "the copper market must have kind 'commodity'")
    for identifier in REQUIRED_MARKETS - {"copper"}:
        if market_by_id[identifier].kind != "service":
            raise ScenarioValidationError("$.markets", f"the {identifier!r} market must have kind 'service'")
    if {item.market_id for item in sectors} != REQUIRED_MARKETS:
        raise ScenarioValidationError("$.sectors", "V0 sectors must reference each required market exactly once")
    expected_links = {
        "copper": ("copper", None, None),
        "grid": ("grid", None, "copper"),
        "data_center": ("data_center", "grid", None),
        "compute": ("compute", "data_center", None),
    }
    for index, sector in enumerate(sectors):
        actual = (sector.market_id, sector.operating_input_market_id, sector.construction_input_market_id)
        if actual != expected_links[sector.id]:
            raise ScenarioValidationError(
                f"$.sectors[{index}]",
                "does not match the required V0 output, operating-input, and construction-input links",
            )
        coefficient_pairs = (
            ("operating_input_market_id", "operating_input_per_output"),
            ("construction_input_market_id", "construction_input_per_capacity"),
        )
        for reference_name, coefficient_name in coefficient_pairs:
            reference = getattr(sector, reference_name)
            coefficient = getattr(sector, coefficient_name)
            if reference is None and coefficient != 0:
                raise ScenarioValidationError(f"$.sectors[{index}].{coefficient_name}", f"must be zero when {reference_name} is null")
            if reference is not None and coefficient <= 0:
                raise ScenarioValidationError(f"$.sectors[{index}].{coefficient_name}", f"must be greater than zero when {reference_name} is configured")
    acceptance = _acceptance(root["acceptance"], "$.acceptance")
    if acceptance.remove_constraint_market is not None:
        if acceptance.remove_constraint_market not in market_set:
            raise ScenarioValidationError("$.acceptance.remove_constraint_market", "references unknown market")
        assert acceptance.remove_constraint_interval_end_tick is not None
        if acceptance.remove_constraint_interval_end_tick >= horizon:
            raise ScenarioValidationError(
                "$.acceptance.remove_constraint_interval_end_tick",
                "must be less than horizon_ticks",
            )
    if (
        acceptance.maximum_final_compute_price_relative_error is not None
        and _number(root["demand_elasticity"], "$.demand_elasticity", minimum=0) == 0
    ):
        raise ScenarioValidationError(
            "$.acceptance.maximum_final_compute_price_relative_error",
            "requires positive demand_elasticity for the analytical fixed point",
        )
    return Scenario(
        schema_version=version,
        scenario_id=_string(root["scenario_id"], "$.scenario_id"),
        description=_string(root["description"], "$.description"),
        horizon_ticks=horizon,
        periods_per_year=_integer(root["periods_per_year"], "$.periods_per_year", minimum=1),
        epsilon=_number(root["epsilon"], "$.epsilon", positive=True),
        reference_compute_price=_number(root["reference_compute_price"], "$.reference_compute_price", positive=True),
        demand_elasticity=_number(root["demand_elasticity"], "$.demand_elasticity", minimum=0),
        investment_enabled=_boolean(root["investment_enabled"], "$.investment_enabled"),
        reference_compute_demand=demand,
        markets=tuple(sorted(markets, key=lambda item: item.id)),
        sectors=tuple(sorted(sectors, key=lambda item: item.id)),
        initial_inventory=inventory,
        initial_projects=tuple(sorted(projects, key=lambda item: (item.decision_tick, item.id))),
        initial_retirements=tuple(sorted(retirements, key=lambda item: (item.retirement_tick, item.sector_id))),
        acceptance=acceptance,
    )


def _unique(values: list[str], path: str, label: str) -> None:
    seen: set[str] = set()
    for index, value in enumerate(values):
        if value in seen:
            raise ScenarioValidationError(f"{path}[{index}].id", f"duplicate {label} {value!r}")
        seen.add(value)


def parse_sweep_matrix(raw: Any) -> SweepMatrix:
    root = _object(raw, "$")
    _closed(root, "$", {"schema_version", "matrix"})
    version = _string(root["schema_version"], "$.schema_version")
    if version != SWEEP_SCHEMA_VERSION:
        raise ScenarioValidationError("$.schema_version", f"expected {SWEEP_SCHEMA_VERSION!r}")
    matrix = _object(root["matrix"], "$.matrix")
    _closed(matrix, "$.matrix", {"alpha", "beta", "demand_elasticity", "trend_weight"})
    alpha = _numeric_vector(matrix["alpha"], "$.matrix.alpha", minimum=0)
    beta = _numeric_vector(matrix["beta"], "$.matrix.beta", minimum=0, maximum=1)
    trend = _numeric_vector(matrix["trend_weight"], "$.matrix.trend_weight", minimum=0)
    elasticity = _object(matrix["demand_elasticity"], "$.matrix.demand_elasticity")
    _closed(elasticity, "$.matrix.demand_elasticity", {"low", "baseline", "high"})
    elastic_values = {key: _number(elasticity[key], f"$.matrix.demand_elasticity.{key}", minimum=0) for key in ("low", "baseline", "high")}
    if not elastic_values["low"] < elastic_values["baseline"] < elastic_values["high"]:
        raise ScenarioValidationError("$.matrix.demand_elasticity", "values must satisfy low < baseline < high")
    return SweepMatrix(version, alpha, beta, elastic_values, trend)


def _numeric_vector(value: Any, path: str, *, minimum: float, maximum: float | None = None) -> tuple[float, ...]:
    items = _array(value, path)
    if not items:
        raise ScenarioValidationError(path, "must not be empty")
    result = tuple(_number(item, f"{path}[{index}]", minimum=minimum) for index, item in enumerate(items))
    if maximum is not None and any(item > maximum for item in result):
        raise ScenarioValidationError(path, f"values must be at most {maximum:g}")
    return result


def _load_json(path: str | Path) -> Any:
    source = Path(path)
    try:
        with source.open("r", encoding="utf-8") as handle:
            return json.load(handle, parse_constant=lambda value: (_ for _ in ()).throw(ScenarioValidationError("$", f"non-finite JSON number {value}")))
    except ScenarioValidationError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise ScenarioValidationError("$", f"cannot read valid JSON: {exc}") from exc


def load_scenario(path: str | Path) -> Scenario:
    return parse_scenario(_load_json(path))


def load_sweep_matrix(path: str | Path) -> SweepMatrix:
    return parse_sweep_matrix(_load_json(path))
