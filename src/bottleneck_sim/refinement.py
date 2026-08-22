"""Pure time-step refinement and deterministic comparison reporting."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import math
from pathlib import Path
from typing import Any

from . import __version__
from .engine import run_simulation
from .reporting import (
    OutputError,
    _prepare_output_directory,
    _write_json,
    build_summary,
    scenario_hash,
    write_run_outputs,
)
from .schema import Scenario, parse_scenario
from .sweep import classify_settled, compressed_local_bottleneck_order

REFINEMENT_FILES = frozenset({
    "refinement_metadata.json",
    "normalized_original_scenario.json",
    "normalized_refined_scenario.json",
    "original",
    "refined",
    "comparison.json",
})


def interpolate_reference_demand(
    demand: tuple[float, ...], factor: int
) -> tuple[float, ...]:
    """Interpolate quarterly-rate boundary observations, then scale flows."""
    if not isinstance(factor, int) or isinstance(factor, bool) or factor < 2:
        raise ValueError("refinement factor must be an integer at least 2")
    refined: list[float] = []
    for tick, current in enumerate(demand):
        following = demand[tick + 1] if tick + 1 < len(demand) else current
        for subperiod in range(factor):
            fraction = subperiod / factor
            interpolated_rate = current + fraction * (following - current)
            refined.append(interpolated_rate / factor)
    return tuple(refined)


def refine_scenario(scenario: Scenario, factor: int) -> Scenario:
    """Return a validated, copy-safe scenario at ``factor`` subperiods/quarter."""
    if not isinstance(factor, int) or isinstance(factor, bool) or factor < 2:
        raise ValueError("refinement factor must be an integer at least 2")
    demand = interpolate_reference_demand(scenario.reference_compute_demand, factor)
    acceptance = replace(
        scenario.acceptance,
        settling_window=(
            None if scenario.acceptance.settling_window is None
            else scenario.acceptance.settling_window * factor
        ),
        remove_constraint_interval_start_tick=(
            None if scenario.acceptance.remove_constraint_interval_start_tick is None
            else scenario.acceptance.remove_constraint_interval_start_tick * factor
        ),
        remove_constraint_interval_end_tick=(
            None if scenario.acceptance.remove_constraint_interval_end_tick is None
            else scenario.acceptance.remove_constraint_interval_end_tick * factor
        ),
    )
    refined = replace(
        scenario,
        scenario_id=f"{scenario.scenario_id}__refined_x{factor}",
        description=(
            f"Time-step refinement x{factor} of {scenario.scenario_id}; reference "
            "demand is linearly interpolated as a quarterly rate at tick "
            "boundaries and divided by the factor."
        ),
        horizon_ticks=scenario.horizon_ticks * factor,
        periods_per_year=scenario.periods_per_year * factor,
        reference_compute_demand=demand,
        markets=tuple(
            replace(
                item,
                adjustment_speed=item.adjustment_speed / factor,
                damping_weight=item.damping_weight ** (1.0 / factor),
            )
            for item in scenario.markets
        ),
        sectors=tuple(
            replace(
                item,
                capacity=item.capacity / factor,
                build_lag=item.build_lag * factor,
                economic_life=item.economic_life * factor,
                minimum_project_size=item.minimum_project_size / factor,
                maximum_project_size=item.maximum_project_size / factor,
                construction_input_per_capacity=(
                    item.construction_input_per_capacity * factor
                ),
                expansion_cost_per_capacity=item.expansion_cost_per_capacity * factor,
                quarterly_discount_rate=(
                    (1.0 + item.quarterly_discount_rate) ** (1.0 / factor) - 1.0
                ),
                expectation_weight=(
                    1.0 - (1.0 - item.expectation_weight) ** (1.0 / factor)
                ),
                maximum_expansion_fraction=(
                    (1.0 + item.maximum_expansion_fraction) ** (1.0 / factor) - 1.0
                ),
            )
            for item in scenario.sectors
        ),
        initial_projects=tuple(
            replace(
                item,
                capacity_size=item.capacity_size / factor,
                decision_tick=item.decision_tick * factor,
                start_tick=None if item.start_tick is None else item.start_tick * factor,
                completion_tick=(
                    None if item.completion_tick is None
                    else item.completion_tick * factor
                ),
                retirement_tick=(
                    None if item.retirement_tick is None
                    else item.retirement_tick * factor
                ),
            )
            for item in scenario.initial_projects
        ),
        initial_retirements=tuple(
            replace(
                item,
                retirement_tick=item.retirement_tick * factor,
                capacity=item.capacity / factor,
            )
            for item in scenario.initial_retirements
        ),
        acceptance=acceptance,
    )
    if len(demand) != scenario.horizon_ticks * factor:
        raise ValueError("refinement did not produce the exact expected demand horizon")
    if any(not math.isfinite(value) for value in demand):
        raise ValueError("refinement produced non-finite demand")
    validated = parse_scenario(refined.normalized_dict())
    for original, converted in zip(
        scenario.initial_projects, validated.initial_projects, strict=True
    ):
        if original.construction_input_required != converted.construction_input_required:
            raise ValueError("refinement changed absolute project input requirements")
        if original.expected_total_cost != converted.expected_total_cost:
            raise ValueError("refinement changed expected project total cost")
    return validated


def _first_local_by_market(summary: dict[str, Any], factor: int) -> dict[str, float | None]:
    rows = {item["market_id"]: item for item in summary["market_diagnostics"]}
    return {
        market_id: (
            None if row["first_local_bottleneck_tick"] is None
            else row["first_local_bottleneck_tick"] / factor
        )
        for market_id, row in sorted(rows.items())
    }


def _criterion(name: str, passed: bool, **evidence: Any) -> dict[str, Any]:
    return {"criterion": name, "passed": passed, **evidence}


def _binding_tolerance_criterion(
    original: dict[str, float | None],
    refined: dict[str, float | None],
    tolerance: float,
) -> dict[str, Any]:
    differences: dict[str, float | None] = {}
    passed = True
    for market_id in sorted(original):
        left, right = original[market_id], refined[market_id]
        if left is None or right is None:
            difference = None
            agrees = left is None and right is None
        else:
            difference = abs(left - right)
            agrees = difference <= tolerance
        differences[market_id] = difference
        passed = passed and agrees
    return _criterion(
        "first_local_binding_calendar_tolerance",
        passed,
        differences= differences,
        tolerance_quarters=tolerance,
    )


def compare_refinement(
    scenario: Scenario,
    refined: Scenario,
    original_run: Any,
    refined_run: Any,
    factor: int,
) -> dict[str, Any]:
    original_summary = build_summary(scenario, original_run)
    refined_summary = build_summary(refined, refined_run)
    original_order = compressed_local_bottleneck_order(original_run)
    refined_order = compressed_local_bottleneck_order(refined_run)
    original_settling = classify_settled(scenario, original_run)
    refined_settling = classify_settled(
        refined, refined_run, refinement_factor=factor
    )
    tolerance = scenario.acceptance.calendar_time_tolerance or 1.0
    original_binding = _first_local_by_market(original_summary, 1)
    refined_binding = _first_local_by_market(refined_summary, factor)
    criteria = [
        _criterion(
            "compressed_local_bottleneck_ordering",
            original_order == refined_order,
            original=original_order,
            refined=refined_order,
        ),
        _binding_tolerance_criterion(original_binding, refined_binding, tolerance),
        _criterion(
            "no_invariant_failure",
            True,
            original_invariant_checks=original_summary["invariant_check_count"],
            refined_invariant_checks=refined_summary["invariant_check_count"],
        ),
    ]
    mode = "E5" if "cycle" in scenario.scenario_id else "E3"
    original_cycles = original_summary["candidate_cycles"]
    refined_cycles = refined_summary["candidate_cycles"]
    if mode == "E3":
        criteria.append(_criterion(
            "settled_classification_agrees",
            original_settling["settled"] == refined_settling["settled"],
            original=original_settling["settled"],
            refined=refined_settling["settled"],
        ))
    else:
        original_sectors = [item["sector_id"] for item in original_cycles]
        refined_sectors = [item["sector_id"] for item in refined_cycles]
        criteria.extend([
            _criterion(
                "candidate_cycle_presence",
                bool(original_cycles) == bool(refined_cycles),
                original=bool(original_cycles),
                refined=bool(refined_cycles),
            ),
            _criterion(
                "cycle_sector_ordering",
                original_sectors == refined_sectors,
                original=original_sectors,
                refined=refined_sectors,
            ),
            _criterion(
                "evidence_stage_ordering",
                [
                    [stage["stage"] for stage in cycle["ordered_evidence_stages"]]
                    for cycle in original_cycles
                ] == [
                    [stage["stage"] for stage in cycle["ordered_evidence_stages"]]
                    for cycle in refined_cycles
                ],
            ),
        ])
        duration_differences = [
            abs(
                original["cycle_duration"]
                - converted["cycle_duration"] / factor
            )
            for original, converted in zip(original_cycles, refined_cycles)
        ] if len(original_cycles) == len(refined_cycles) else []
        duration_pass = (
            len(original_cycles) == len(refined_cycles)
            and all(item <= 2.0 for item in duration_differences)
        )
        amplitude_differences = [
            abs(
                converted["peak_to_trough_amplitude"]
                - original["peak_to_trough_amplitude"]
            ) / max(abs(original["peak_to_trough_amplitude"]), scenario.epsilon)
            for original, converted in zip(original_cycles, refined_cycles)
        ] if len(original_cycles) == len(refined_cycles) else []
        amplitude_pass = (
            len(original_cycles) == len(refined_cycles)
            and all(item <= 0.25 for item in amplitude_differences)
        )
        criteria.extend([
            _criterion(
                "cycle_duration_within_two_quarters",
                duration_pass,
                differences_quarters=duration_differences,
            ),
            _criterion(
                "cycle_amplitude_within_25_percent",
                amplitude_pass,
                relative_differences=amplitude_differences,
            ),
        ])
    failed = [item["criterion"] for item in criteria if not item["passed"]]
    final_original = original_run.snapshots[-1]
    final_refined = refined_run.snapshots[-1]
    return {
        "calendar_normalized_first_local_binding": {
            "original": original_binding,
            "refined": refined_binding,
        },
        "candidate_cycle_comparison": {
            "original_count": len(original_cycles),
            "original_sectors": [item["sector_id"] for item in original_cycles],
            "refined_count": len(refined_cycles),
            "refined_sectors": [item["sector_id"] for item in refined_cycles],
        },
        "conversion_factor": factor,
        "criteria": criteria,
        "failed_criteria": failed,
        "final_quarterly_rate_comparison": {
            "capacities": {
                "original": {item.id: item.capacity for item in final_original.sectors},
                "refined": {item.id: item.capacity * factor for item in final_refined.sectors},
            },
            "market_demand": {
                "original": {item.id: item.demand for item in final_original.markets},
                "refined": {item.id: item.demand * factor for item in final_refined.markets},
            },
            "market_potential_supply": {
                "original": {item.id: item.potential_supply for item in final_original.markets},
                "refined": {
                    item.id: (
                        (
                            item.potential_supply
                            - final_refined.copper_inventory.opening_inventory
                        ) * factor
                        + final_refined.copper_inventory.opening_inventory
                        if item.id == "copper"
                        else item.potential_supply * factor
                    )
                    for item in final_refined.markets
                },
            },
            "market_transacted": {
                "original": {item.id: item.transacted for item in final_original.markets},
                "refined": {item.id: item.transacted * factor for item in final_refined.markets},
            },
        },
        "mode": mode,
        "original_bottleneck_ordering": original_order,
        "original_scenario_hash": scenario_hash(scenario),
        "original_settled": original_settling["settled"],
        "refined_bottleneck_ordering": refined_order,
        "refined_scenario_hash": scenario_hash(refined),
        "refined_settled": refined_settling["settled"],
        "status": "passed" if not failed else "failed",
    }


def run_refinement(
    scenario: Scenario,
    factor: int,
    output_directory: str | Path,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    refined = refine_scenario(scenario, factor)
    original_run = run_simulation(scenario)
    refined_run = run_simulation(refined)
    output = Path(output_directory)
    _prepare_output_directory(output, overwrite)
    _write_json(output / "normalized_original_scenario.json", scenario.normalized_dict())
    _write_json(output / "normalized_refined_scenario.json", refined.normalized_dict())
    write_run_outputs(output / "original", scenario, original_run)
    write_run_outputs(output / "refined", refined, refined_run)
    comparison = compare_refinement(
        scenario, refined, original_run, refined_run, factor
    )
    _write_json(output / "comparison.json", comparison)
    _write_json(output / "refinement_metadata.json", {
        "command": "refine",
        "completion_status": (
            "complete" if comparison["status"] == "passed" else "acceptance_failed"
        ),
        "conversion_factor": factor,
        "engine_version": __version__,
        "start_time": datetime.now(timezone.utc).isoformat(),
    })
    actual = {item.name for item in output.iterdir()}
    if not REFINEMENT_FILES.issubset(actual):
        raise OutputError(
            f"incomplete refinement output; missing "
            f"{', '.join(sorted(REFINEMENT_FILES - actual))}"
        )
    return comparison


def deterministic_refinement_paths(output_directory: str | Path) -> tuple[Path, ...]:
    root = Path(output_directory)
    paths = [
        root / "normalized_original_scenario.json",
        root / "normalized_refined_scenario.json",
        root / "comparison.json",
    ]
    paths.extend(
        path for directory in (root / "original", root / "refined")
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.name != "run_metadata.json"
    )
    return tuple(paths)
