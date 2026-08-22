from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import pytest

from bottleneck_sim.engine import run_empty_ticks, run_simulation
from bottleneck_sim.reporting import DETERMINISTIC_FILES, write_run_outputs
from bottleneck_sim.schema import ProjectConfig, load_scenario

ROOT = Path(__file__).parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "v0_no_activity.json"


def test_three_tick_fixture_emits_exactly_three_immutable_snapshots() -> None:
    scenario = load_scenario(FIXTURE)
    before = scenario.normalized_dict()
    snapshots = run_empty_ticks(scenario)
    assert [item.tick for item in snapshots] == [0, 1, 2]
    assert scenario.normalized_dict() == before
    assert snapshots[0].markets != snapshots[-1].markets
    assert all(item.price >= item.price_floor for item in snapshots[-1].markets)
    with pytest.raises(FrozenInstanceError):
        snapshots[0].tick = 9  # type: ignore[misc]


def test_repeated_runs_have_byte_identical_deterministic_files(tmp_path: Path) -> None:
    scenario = load_scenario(FIXTURE)
    snapshots = run_empty_ticks(scenario)
    first, second = tmp_path / "first", tmp_path / "second"
    write_run_outputs(first, scenario, snapshots)
    write_run_outputs(second, scenario, snapshots)
    for filename in DETERMINISTIC_FILES:
        assert (first / filename).read_bytes() == (second / filename).read_bytes(), filename
        if filename not in {"investment_decisions.jsonl", "projects.jsonl"}:
            assert (first / filename).read_bytes().endswith(b"\n")
    assert (first / "investment_decisions.jsonl").read_bytes() == b""
    assert (first / "projects.jsonl").read_bytes() == b""


def test_runtime_modules_do_not_import_ui_or_notebook_code() -> None:
    package = ROOT / "src" / "bottleneck_sim"
    forbidden = ("notebook", "jupyter", "streamlit", "flask", "django", "fastapi")
    for path in package.glob("*.py"):
        source = path.read_text(encoding="utf-8").lower()
        assert not any(f"import {name}" in source or f"from {name}" in source for name in forbidden), path


def test_project_report_contains_only_real_initial_and_reservation_records(tmp_path: Path) -> None:
    scenario = load_scenario(ROOT / "scenarios" / "v0_constant.json")
    configured_project = ProjectConfig(
        id="grid-a", sector_id="grid", capacity_size=40, decision_tick=0,
        status="waiting_for_input", construction_input_required=20,
        construction_input_reserved=0, start_tick=None, completion_tick=None,
        retirement_tick=None, expected_total_cost=0, actual_input_cost=0,
    )
    scenario = replace(
        scenario, horizon_ticks=1, reference_compute_demand=(68.0,),
        initial_projects=(configured_project,),
        acceptance=replace(
            scenario.acceptance, maximum_project_count=None,
            maximum_quantity_deviation=None, maximum_price_deviation=None,
        ),
    )
    output = tmp_path / "project-output"
    write_run_outputs(output, scenario, run_simulation(scenario))
    records = [
        __import__("json").loads(line)
        for line in (output / "projects.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [item["record_type"] for item in records] == ["initial_project", "copper_reservation", "project_start"]
    assert records[1]["project_id"] == "grid-a"
    assert records[1]["quantity_allocated"] == 20
    assert records[1]["cumulative_reserved_quantity"] == 20
    assert records[1]["actual_cumulative_input_cost"] == 5


@pytest.mark.parametrize("scenario_name", ["v0_ramp.json", "v0_remove_constraint.json"])
def test_investment_enabled_outputs_are_byte_identical(
    tmp_path: Path, scenario_name: str,
) -> None:
    scenario = load_scenario(ROOT / "scenarios" / scenario_name)
    first, second = tmp_path / "first", tmp_path / "second"
    write_run_outputs(first, scenario, run_simulation(scenario))
    write_run_outputs(second, scenario, run_simulation(scenario))
    for filename in DETERMINISTIC_FILES:
        assert (first / filename).read_bytes() == (second / filename).read_bytes(), filename
