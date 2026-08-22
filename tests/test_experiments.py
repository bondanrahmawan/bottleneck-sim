from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from bottleneck_sim.engine import run_simulation
from bottleneck_sim.reporting import build_summary
from bottleneck_sim.schema import AcceptanceConfig, load_scenario

ROOT = Path(__file__).parents[1]


def by_id(items):
    return {item.id: item for item in items}


def test_e1_static_fixed_point_accepts() -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_constant.json")
    run = run_simulation(scenario)
    summary = build_summary(scenario, run)
    assert summary["acceptance_status"] == "passed"
    assert {by_id(snapshot.markets)["compute"].price for snapshot in run.snapshots} == {1.0}
    assert all(len(snapshot.projects) == 0 for snapshot in run.snapshots)


def test_e2_step_fixed_point_and_unique_initial_bottleneck() -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_step.json")
    run = run_simulation(scenario)
    summary = build_summary(scenario, run)
    assert summary["acceptance_status"] == "passed"
    shock = by_id(run.snapshots[4].markets)
    assert shock["compute"].demand > shock["compute"].potential_supply
    assert all(shock[item].demand <= shock[item].potential_supply for item in ("grid", "data_center", "copper"))
    evidence = {item["criterion"]: item for item in summary["acceptance"]["criteria"]}
    assert evidence["maximum_final_compute_price_relative_error"]["actual"] <= 0.01
    assert evidence["maximum_final_absolute_raw_compute_pressure"]["actual"] <= 0.005
    assert evidence["maximum_final_compute_unmet_share"]["actual"] == 0


def test_deliberate_acceptance_failure_is_evidenced() -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_step.json")
    scenario = replace(scenario, acceptance=AcceptanceConfig(maximum_price_deviation=0))
    summary = build_summary(scenario, run_simulation(scenario))
    assert summary["acceptance_status"] == "failed"
    assert summary["acceptance"]["criteria"] == [{
        "actual": pytest.approx(1.149896810655596),
        "comparator": "at_most",
        "criterion": "maximum_price_deviation", "limit": 0, "passed": False,
    }]


def test_e3_acceptance_and_e4_direct_comparative_evidence() -> None:
    e3 = load_scenario(ROOT / "scenarios" / "v0_ramp.json")
    e4 = load_scenario(ROOT / "scenarios" / "v0_remove_constraint.json")
    run3, run4 = run_simulation(e3), run_simulation(e4)
    summary3, summary4 = build_summary(e3, run3), build_summary(e4, run4)
    assert summary3["acceptance_status"] == "passed"
    assert summary4["acceptance_status"] == "passed"
    assert summary3["service_shortage_intervals"]["compute"] == [{"start_tick": 6, "end_tick": 32}]
    assert summary3["local_bottleneck_intervals"]["compute"] == [{"start_tick": 6, "end_tick": 8}]
    assert summary3["local_bottleneck_intervals"]["data_center"] == [{"start_tick": 9, "end_tick": 32}]
    assert summary3["local_bottleneck_intervals"]["grid"] == []
    assert summary3["local_bottleneck_intervals"]["copper"] == []
    assert [
        (item["from_market"], item["to_market"], item["tick"])
        for item in summary3["local_bottleneck_transitions"]
    ] == [(None, "compute", 6), ("compute", "data_center", 9), ("data_center", None, 33)]
    assert next(item for item in e3.sectors if item.id == "compute").capacity == 80
    assert next(item for item in e4.sectors if item.id == "compute").capacity == 100
    assert e3.reference_compute_demand == e4.reference_compute_demand
    assert e3.markets == e4.markets
    assert e3.initial_inventory == e4.initial_inventory
    assert e3.initial_projects == e4.initial_projects
    assert e3.initial_retirements == e4.initial_retirements
    assert tuple(
        replace(item, capacity=80) if item.id == "compute" else item
        for item in e4.sectors
    ) == e3.sectors
    normalized3 = e3.normalized_dict()
    normalized4 = e4.normalized_dict()
    for normalized in (normalized3, normalized4):
        normalized.pop("scenario_id")
        normalized.pop("description")
        normalized.pop("acceptance")
    next(
        item for item in normalized4["sectors"] if item["id"] == "compute"
    )["capacity"] = 80.0
    assert normalized4 == normalized3

    assert summary4["service_shortage_intervals"]["compute"] == [{"start_tick": 8, "end_tick": 33}]
    assert summary4["local_bottleneck_intervals"]["compute"] == []
    assert summary4["local_bottleneck_intervals"]["data_center"] == [{"start_tick": 8, "end_tick": 33}]
    assert summary4["local_bottleneck_intervals"]["grid"] == []
    assert summary4["local_bottleneck_intervals"]["copper"] == []
    assert [
        (item["from_market"], item["to_market"], item["tick"])
        for item in summary4["local_bottleneck_transitions"]
    ] == [(None, "data_center", 8), ("data_center", None, 34)]

    tick8 = {item.market_id: item for item in run4.diagnostics[8].market_attributions}
    assert tick8["compute"].service_shortage is True
    assert tick8["compute"].locally_binding is False
    assert tick8["compute"].propagated_upstream_gap > 0
    assert tick8["data_center"].locally_binding is True
    comparative = next(
        item for item in summary4["acceptance"]["criteria"]
        if item["criterion"] == "maximum_original_local_binding_ticks_in_interval"
    )
    assert comparative["actual"] == 0
    assert comparative["limit"] == 0 and comparative["passed"] is True
    assert comparative["market_id"] == "compute"
    assert comparative["interval_start_tick"] == 6
    assert comparative["interval_end_tick"] == 8
    assert "upstream availability" in comparative["local_attribution_rule"]
