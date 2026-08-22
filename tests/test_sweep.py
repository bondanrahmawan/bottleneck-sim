from __future__ import annotations

from pathlib import Path

import pytest

from bottleneck_sim.reporting import OutputError
from bottleneck_sim.schema import SweepMatrix, load_scenario, load_sweep_matrix
from bottleneck_sim.sweep import (
    analyze_stable_regions,
    build_aggregate_summary,
    derive_sweep_scenario,
    deterministic_sweep_paths,
    run_sweep,
    sweep_combinations,
)

ROOT = Path(__file__).parents[1]


def small_matrix() -> SweepMatrix:
    return SweepMatrix(
        "v0-sweep",
        (0.1, 0.2),
        (0.0, 0.5),
        {"low": 0.25, "baseline": 0.5, "high": 1.0},
        (0.5,),
    )


def record(alpha: float, beta: float, label: str = "baseline", trend: float = 0.5):
    return {
        "alpha": alpha,
        "beta": beta,
        "candidate_cycle_count": 0,
        "candidate_cycle_sectors": [],
        "completion_status": "complete",
        "cycle_durations": [],
        "elasticity_label": label,
        "first_local_binding_tick": 6,
        "invariant_status": "passed",
        "local_bottleneck_ordering": ["compute", "data_center"],
        "run_id": f"{alpha}-{beta}-{label}-{trend}",
        "settled": True,
        "trend_weight": trend,
    }


def test_canonical_matrix_has_exact_stable_cartesian_order_and_ids() -> None:
    matrix = load_sweep_matrix(ROOT / "scenarios" / "v0_sweep.json")
    combinations = sweep_combinations(matrix)
    assert len(combinations) == 108
    assert len({item["run_id"] for item in combinations}) == 108
    assert combinations[0] == {
        "alpha": 0.02,
        "beta": 0.0,
        "demand_elasticity": 0.25,
        "elasticity_label": "low",
        "run_id": "a-0p02_b-0p0_e-low-0p25_t-0p0",
        "trend_weight": 0.0,
    }
    assert combinations[1]["trend_weight"] == 0.5
    assert combinations[3]["elasticity_label"] == "baseline"
    assert combinations[9]["beta"] == 0.5


def test_derived_scenario_applies_parameters_everywhere_and_is_copy_safe() -> None:
    base = load_scenario(ROOT / "scenarios" / "v0_cycle.json")
    before = base.normalized_dict()
    combination = sweep_combinations(load_sweep_matrix(ROOT / "scenarios" / "v0_sweep.json"))[17]
    derived = derive_sweep_scenario(base, combination)
    assert all(item.adjustment_speed == combination["alpha"] for item in derived.markets)
    assert all(item.damping_weight == combination["beta"] for item in derived.markets)
    assert all(item.trend_weight == combination["trend_weight"] for item in derived.sectors)
    assert derived.demand_elasticity == combination["demand_elasticity"]
    assert derived.acceptance.normalized_dict() == {}
    assert base.normalized_dict() == before


def test_stable_region_requires_a_complete_adjacent_rectangle() -> None:
    matrix = small_matrix()
    rows = [record(alpha, beta) for alpha in matrix.alpha for beta in matrix.beta]
    stable = analyze_stable_regions(rows, matrix)
    baseline = [
        item for item in stable["qualifying_rectangles"]
        if item["elasticity_label"] == "baseline"
    ]
    assert len(baseline) == 1
    assert baseline[0]["shared_bottleneck_ordering"] == ["compute", "data_center"]
    assert baseline[0]["first_binding_range"] == {"minimum": 6, "maximum": 6}
    rows[0]["settled"] = False
    rejected = analyze_stable_regions(rows, matrix)["rejected_rectangles"]
    assert any("unsettled_run" in item["reasons"] for item in rejected)


def test_no_qualifying_stable_region_and_failed_run_are_reported() -> None:
    matrix = small_matrix()
    rows = [
        record(alpha, beta, label)
        for label in ("low", "baseline", "high")
        for alpha in matrix.alpha for beta in matrix.beta
    ]
    for item in rows:
        item["settled"] = False
    rows[0]["completion_status"] = "failed"
    rows[0]["invariant_status"] = "failed"
    summary = build_aggregate_summary(rows, matrix)
    assert summary["total_expected_runs"] == summary["total_recorded_runs"] == 12
    assert summary["invariant_failures"] == 1
    assert summary["stable_parameter_regions"] == []
    assert summary["stable_region_gate_passed"] is False
    assert summary["overall_status"] == "failed"


def test_small_sweep_output_is_complete_deterministic_and_overwrite_safe(tmp_path: Path) -> None:
    base = load_scenario(ROOT / "scenarios" / "v0_constant.json")
    matrix = small_matrix()
    first, second = tmp_path / "first", tmp_path / "second"
    first_summary = run_sweep(base, matrix, first)
    second_summary = run_sweep(base, matrix, second)
    assert first_summary["total_recorded_runs"] == 12
    assert first_summary["cartesian_product_reconciliation"] == {
        "all_combinations_once": True,
        "exact_record_count": True,
        "unique_run_ids": True,
    }
    first_files = {
        path.relative_to(first): path.read_bytes()
        for path in deterministic_sweep_paths(first)
    }
    second_files = {
        path.relative_to(second): path.read_bytes()
        for path in deterministic_sweep_paths(second)
    }
    assert first_files == second_files
    lines = (first / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 12
    assert len(list((first / "runs").iterdir())) == 12
    assert all(
        (directory / "summary.json").exists()
        for directory in (first / "runs").iterdir()
    )
    sentinel = first / "sentinel.txt"
    sentinel.write_text("keep", encoding="utf-8")
    with pytest.raises(OutputError, match="not empty"):
        run_sweep(base, matrix, first)
    assert sentinel.read_text(encoding="utf-8") == "keep"
    run_sweep(base, matrix, first, overwrite=True)
    assert not sentinel.exists()

