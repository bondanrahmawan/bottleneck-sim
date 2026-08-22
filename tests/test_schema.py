from __future__ import annotations

import json
from pathlib import Path

import pytest

from bottleneck_sim.schema import (
    ScenarioValidationError,
    load_scenario,
    load_sweep_matrix,
    parse_scenario,
)

ROOT = Path(__file__).parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "v0_no_activity.json"


def raw_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_all_committed_scenarios_validate() -> None:
    for path in sorted((ROOT / "scenarios").glob("*.json")):
        if path.name == "v0_sweep.json":
            load_sweep_matrix(path)
        else:
            load_scenario(path)


def test_canonical_demand_paths_and_experiment_switches() -> None:
    constant = load_scenario(ROOT / "scenarios" / "v0_constant.json")
    step = load_scenario(ROOT / "scenarios" / "v0_step.json")
    ramp = load_scenario(ROOT / "scenarios" / "v0_ramp.json")
    assert constant.reference_compute_demand == (68.0,) * 24
    assert constant.investment_enabled is False
    assert step.reference_compute_demand[:4] == (68.0,) * 4
    assert step.reference_compute_demand[4:] == (100.0,) * 96
    assert step.investment_enabled is False
    assert ramp.reference_compute_demand[:4] == (68.0,) * 4
    assert ramp.reference_compute_demand[15] == pytest.approx(120.0)
    assert ramp.reference_compute_demand[16:] == (120.0,) * 84
    increments = [ramp.reference_compute_demand[index] - ramp.reference_compute_demand[index - 1] for index in range(4, 16)]
    assert increments == pytest.approx([52 / 12] * 12)
    assert ramp.investment_enabled is True
    assert all(sector.trend_weight == 0 for sector in ramp.sectors)


def test_canonical_market_and_sector_tables_are_encoded() -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_constant.json")
    markets = {item.id: item for item in scenario.markets}
    sectors = {item.id: item for item in scenario.sectors}
    assert (markets["copper"].price, markets["copper"].price_floor) == (0.25, 0.25)
    assert (markets["compute"].price, markets["compute"].price_floor) == (1.0, 0.25)
    assert all(item.adjustment_speed == 0.1 and item.damping_weight == 0.5 for item in markets.values())
    assert {key: (item.capacity, item.variable_cost_per_unit, item.expansion_cost_per_capacity, item.build_lag, item.economic_life) for key, item in sectors.items()} == {
        "copper": (120.0, 0.25, 8.0, 40, 120),
        "grid": (100.0, 0.05, 6.0, 20, 120),
        "data_center": (90.0, 0.08, 4.0, 8, 60),
        "compute": (80.0, 0.15, 2.0, 4, 32),
    }


def test_no_activity_fixture_validates() -> None:
    scenario = load_scenario(FIXTURE)
    assert scenario.horizon_ticks == 3
    assert len(scenario.markets) == len(scenario.sectors) == 4


def test_missing_required_field_has_path() -> None:
    raw = raw_fixture()
    del raw["epsilon"]
    with pytest.raises(ScenarioValidationError, match=r"\$\.epsilon: required field"):
        parse_scenario(raw)


def test_unknown_top_level_field_fails() -> None:
    raw = raw_fixture()
    raw["surprise"] = True
    with pytest.raises(ScenarioValidationError, match=r"\$\.surprise: unknown field"):
        parse_scenario(raw)


def test_unknown_nested_field_fails() -> None:
    raw = raw_fixture()
    raw["markets"][0]["surprise"] = True
    with pytest.raises(ScenarioValidationError, match=r"\$\.markets\[0\]\.surprise: unknown field"):
        parse_scenario(raw)


def test_incorrect_demand_path_length_fails() -> None:
    raw = raw_fixture()
    raw["reference_compute_demand"].pop()
    with pytest.raises(ScenarioValidationError, match=r"\$\.reference_compute_demand: length"):
        parse_scenario(raw)


def test_non_finite_value_fails_at_value_path() -> None:
    raw = raw_fixture()
    raw["markets"][0]["price"] = float("nan")
    with pytest.raises(ScenarioValidationError, match=r"\$\.markets\[0\]\.price: must be finite"):
        parse_scenario(raw)


def test_invalid_build_lag_fails() -> None:
    raw = raw_fixture()
    raw["sectors"][0]["build_lag"] = 0
    with pytest.raises(ScenarioValidationError, match=r"build_lag: must be at least 1"):
        parse_scenario(raw)


def test_broken_market_reference_fails() -> None:
    raw = raw_fixture()
    raw["sectors"][0]["market_id"] = "missing"
    with pytest.raises(ScenarioValidationError, match=r"\$\.sectors\[0\]\.market_id: references unknown market 'missing'"):
        parse_scenario(raw)


@pytest.mark.parametrize("collection", ["markets", "sectors"])
def test_duplicate_identifiers_fail(collection: str) -> None:
    raw = raw_fixture()
    raw[collection][1]["id"] = raw[collection][0]["id"]
    with pytest.raises(ScenarioValidationError, match="duplicate"):
        parse_scenario(raw)


def test_project_and_retirement_references_are_strict() -> None:
    raw = raw_fixture()
    raw["initial_retirements"] = [{"sector_id": "missing", "retirement_tick": 2, "capacity": 1}]
    with pytest.raises(ScenarioValidationError, match=r"sector_id: references unknown sector"):
        parse_scenario(raw)


def test_nested_project_fields_and_enums_are_strict() -> None:
    raw = raw_fixture()
    raw["initial_projects"] = [{
        "id": "grid-000000-00",
        "sector_id": "grid",
        "capacity_size": 2,
        "decision_tick": 0,
        "status": "imaginary",
        "construction_input_required": 1,
        "construction_input_reserved": 0,
        "start_tick": None,
        "completion_tick": None,
        "retirement_tick": None,
        "expected_total_cost": 12,
        "actual_input_cost": 0,
    }]
    with pytest.raises(ScenarioValidationError, match=r"\$\.initial_projects\[0\]\.status: expected one of"):
        parse_scenario(raw)


def test_project_lifecycle_fields_and_initial_retirements_are_strict() -> None:
    raw = raw_fixture()
    raw["initial_projects"] = [{
        "id": "grid-000000-00", "sector_id": "grid", "capacity_size": 2,
        "decision_tick": 0, "status": "waiting_for_input",
        "construction_input_required": 1, "construction_input_reserved": 0,
        "start_tick": 0, "completion_tick": None, "retirement_tick": None,
        "expected_total_cost": 12, "actual_input_cost": 0,
    }]
    with pytest.raises(ScenarioValidationError, match=r"\$\.initial_projects\[0\]\.start_tick"):
        parse_scenario(raw)

    raw = raw_fixture()
    raw["initial_retirements"] = [
        {"sector_id": "grid", "retirement_tick": 1, "capacity": 60},
        {"sector_id": "grid", "retirement_tick": 2, "capacity": 50},
    ]
    with pytest.raises(ScenarioValidationError, match=r"\$\.initial_retirements\[1\]\.capacity"):
        parse_scenario(raw)

    raw = raw_fixture()
    raw["initial_retirements"] = [
        {"sector_id": "grid", "retirement_tick": 1, "capacity": 5},
        {"sector_id": "grid", "retirement_tick": 1, "capacity": 5},
    ]
    with pytest.raises(ScenarioValidationError, match=r"\$\.initial_retirements\[1\]\.retirement_tick"):
        parse_scenario(raw)


def test_normalized_output_is_copy_safe_and_sorted() -> None:
    scenario = load_scenario(FIXTURE)
    first = scenario.normalized_dict()
    second = scenario.normalized_dict()
    first["markets"][0]["price"] = 999
    assert second["markets"][0]["price"] != 999
    assert [item["id"] for item in second["markets"]] == sorted(item["id"] for item in second["markets"])


def test_strict_primitive_types_are_not_coerced() -> None:
    raw = raw_fixture()
    raw["horizon_ticks"] = 3.0
    with pytest.raises(ScenarioValidationError, match=r"\$\.horizon_ticks: expected integer"):
        parse_scenario(raw)
    raw = raw_fixture()
    raw["investment_enabled"] = 0
    with pytest.raises(ScenarioValidationError, match=r"investment_enabled: expected boolean"):
        parse_scenario(raw)


def test_sweep_matrix_unknown_nested_field_fails() -> None:
    raw = json.loads((ROOT / "scenarios" / "v0_sweep.json").read_text(encoding="utf-8"))
    raw["matrix"]["unknown"] = []
    path = ROOT / "scenarios" / "v0_sweep.json"
    assert path.exists()
    from bottleneck_sim.schema import parse_sweep_matrix
    with pytest.raises(ScenarioValidationError, match=r"\$\.matrix\.unknown: unknown field"):
        parse_sweep_matrix(raw)


def test_analytical_price_acceptance_requires_positive_elasticity() -> None:
    raw = raw_fixture()
    raw["demand_elasticity"] = 0
    raw["acceptance"] = {"maximum_final_compute_price_relative_error": 0.01}
    with pytest.raises(ScenarioValidationError, match="requires positive demand_elasticity"):
        parse_scenario(raw)


def test_old_ambiguous_remove_constraint_acceptance_field_is_rejected() -> None:
    raw = json.loads(
        (ROOT / "scenarios" / "v0_remove_constraint.json").read_text(encoding="utf-8")
    )
    raw["acceptance"]["maximum_original_binding_ticks_in_interval"] = (
        raw["acceptance"].pop("maximum_original_local_binding_ticks_in_interval")
    )
    with pytest.raises(
        ScenarioValidationError,
        match=r"maximum_original_binding_ticks_in_interval: unknown field",
    ):
        parse_scenario(raw)
