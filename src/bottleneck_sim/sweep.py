"""Sequential deterministic parameter sweeps and stable-region analysis."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
from statistics import median
from typing import Any, Callable, Iterable

from . import __version__
from .engine import run_simulation
from .invariants import InvariantError
from .reporting import (
    OutputError,
    _prepare_output_directory,
    _write_json,
    _write_jsonl,
    build_summary,
    scenario_hash,
    write_run_outputs,
)
from .schema import AcceptanceConfig, Scenario, SweepMatrix
from .state import SimulationRun

ELASTICITY_ORDER = ("low", "baseline", "high")
CANONICAL_SWEEP_RUN_COUNT = 108
CANONICAL_ALPHA = (0.02, 0.05, 0.10, 0.20)
CANONICAL_BETA = (0.00, 0.50, 0.80)
CANONICAL_ELASTICITY = {"low": 0.25, "baseline": 0.50, "high": 1.00}
CANONICAL_TREND_WEIGHT = (0.00, 0.50, 1.00)
SWEEP_FILES = frozenset({
    "sweep_metadata.json",
    "normalized_base_scenario.json",
    "normalized_matrix.json",
    "runs.jsonl",
    "aggregate_summary.json",
})


def _number_token(value: float) -> str:
    text = format(value, ".12g")
    if "." not in text and "e" not in text:
        text += ".0"
    return text.replace("-", "m").replace(".", "p").replace("+", "")


def sweep_run_id(
    alpha: float,
    beta: float,
    elasticity_label: str,
    elasticity: float,
    trend_weight: float,
) -> str:
    return (
        f"a-{_number_token(alpha)}_b-{_number_token(beta)}_"
        f"e-{elasticity_label}-{_number_token(elasticity)}_"
        f"t-{_number_token(trend_weight)}"
    )


def sweep_combinations(matrix: SweepMatrix) -> tuple[dict[str, Any], ...]:
    combinations: list[dict[str, Any]] = []
    for alpha, beta, label, trend in product(
        matrix.alpha,
        matrix.beta,
        ELASTICITY_ORDER,
        matrix.trend_weight,
    ):
        elasticity = matrix.demand_elasticity[label]
        combinations.append({
            "alpha": alpha,
            "beta": beta,
            "demand_elasticity": elasticity,
            "elasticity_label": label,
            "run_id": sweep_run_id(alpha, beta, label, elasticity, trend),
            "trend_weight": trend,
        })
    identifiers = [item["run_id"] for item in combinations]
    if len(set(identifiers)) != len(identifiers):
        raise OutputError("sweep run IDs are not unique")
    return tuple(combinations)


def derive_sweep_scenario(base: Scenario, combination: dict[str, Any]) -> Scenario:
    """Apply one combination without mutating the base scenario or matrix."""
    return replace(
        base,
        scenario_id=f"{base.scenario_id}__{combination['run_id']}",
        description=f"Derived WP3 sweep run {combination['run_id']}.",
        demand_elasticity=combination["demand_elasticity"],
        markets=tuple(
            replace(
                item,
                adjustment_speed=combination["alpha"],
                damping_weight=combination["beta"],
            )
            for item in base.markets
        ),
        sectors=tuple(
            replace(item, trend_weight=combination["trend_weight"])
            for item in base.sectors
        ),
        acceptance=AcceptanceConfig(),
    )


def compressed_local_bottleneck_order(run: SimulationRun) -> list[str]:
    order: list[str] = []
    for diagnostic in run.diagnostics:
        local = [item for item in diagnostic.market_attributions if item.locally_binding]
        if not local:
            current = None
        else:
            current = min(
                local,
                key=lambda item: (
                    -item.local_capacity_gap
                    / max(item.local_required_quantity, 1e-300),
                    item.market_id,
                ),
            ).market_id
        if current is not None and (not order or current != order[-1]):
            order.append(current)
    return order


def classify_settled(
    scenario: Scenario,
    run: SimulationRun,
    *,
    quarterly_window: int = 8,
    refinement_factor: int = 1,
) -> dict[str, Any]:
    window = quarterly_window * refinement_factor
    snapshots = run.snapshots
    start = max(0, len(snapshots) - window)
    changes = [
        abs(current.price / previous.price - 1.0)
        for index in range(max(1, start), len(snapshots))
        for previous, current in zip(
            snapshots[index - 1].markets,
            snapshots[index].markets,
            strict=True,
        )
    ]
    shares = [
        market.unmet_demand / max(market.demand, scenario.epsilon)
        for snapshot in snapshots[start:]
        for market in snapshot.markets
    ]
    approvals = sum(
        event.record_type == "project_approval" and event.tick >= start
        for diagnostic in run.diagnostics
        for event in diagnostic.project_events
    )
    maximum_price_change = max(changes, default=0.0)
    maximum_unmet_share = max(shares, default=0.0)
    settled = (
        maximum_price_change <= 0.02
        and maximum_unmet_share <= 0.01
        and approvals == 0
    )
    return {
        "final_window_project_approvals": approvals,
        "final_window_start_tick": start,
        "maximum_absolute_price_change": maximum_price_change,
        "maximum_unmet_share": maximum_unmet_share,
        "quarterly_window": quarterly_window,
        "settled": settled,
        "window_ticks": window,
    }


def _run_record(
    scenario: Scenario,
    combination: dict[str, Any],
    run: SimulationRun,
    summary: dict[str, Any],
) -> dict[str, Any]:
    market_rows = {item["market_id"]: item for item in summary["market_diagnostics"]}
    settling = classify_settled(scenario, run)
    events = summary["project_event_counts"]
    first_local = min(
        (
            row["first_local_bottleneck_tick"]
            for row in market_rows.values()
            if row["first_local_bottleneck_tick"] is not None
        ),
        default=None,
    )
    first_local_market = None
    if first_local is not None:
        first_local_market = min(
            market_id for market_id, row in market_rows.items()
            if row["first_local_bottleneck_tick"] == first_local
        )
    cycles = summary["candidate_cycles"]
    cycle_sector_counts: dict[str, int] = {}
    for cycle in cycles:
        cycle_sector_counts[cycle["sector_id"]] = cycle_sector_counts.get(cycle["sector_id"], 0) + 1
    return {
        **combination,
        "candidate_cycle_count": len(cycles),
        "candidate_cycle_sectors": sorted({item["sector_id"] for item in cycles}),
        "candidate_cycle_sector_counts": dict(sorted(cycle_sector_counts.items())),
        "completion_status": "complete",
        "cycle_durations": [item["cycle_duration"] for item in cycles],
        "failure_reason": None,
        "final_capacities": summary["final_capacity_by_sector"],
        "final_window_price_change": settling["maximum_absolute_price_change"],
        "final_window_project_approvals": settling["final_window_project_approvals"],
        "final_window_unmet_share": settling["maximum_unmet_share"],
        "first_binding_tick_by_market": {
            key: value["first_service_shortage_tick"]
            for key, value in sorted(market_rows.items())
        },
        "first_local_binding_tick": first_local,
        "first_local_bottleneck": first_local_market,
        "invariant_status": "passed",
        "local_bottleneck_duration_by_market": {
            key: value["local_bottleneck_duration"]
            for key, value in sorted(market_rows.items())
        },
        "local_bottleneck_ordering": compressed_local_bottleneck_order(run),
        "maximum_cycle_amplitude": max(
            (item["peak_to_trough_amplitude"] for item in cycles), default=0.0
        ),
        "maximum_single_tick_price_change_by_market": {
            key: value["maximum_single_tick_price_change"]
            for key, value in sorted(market_rows.items())
        },
        "maximum_unmet_share_by_market": {
            key: value["maximum_unmet_share"]
            for key, value in sorted(market_rows.items())
        },
        "price_maximum_by_market": {
            key: value["price_maximum"] for key, value in sorted(market_rows.items())
        },
        "price_minimum_by_market": {
            key: value["price_minimum"] for key, value in sorted(market_rows.items())
        },
        "project_approvals": events["approvals"],
        "project_completions": events["completions"],
        "project_retirements": events["retirements"],
        "project_starts": events["starts"],
        "scenario_hash": scenario_hash(scenario),
        "service_shortage_duration_by_market": {
            key: value["service_shortage_duration"]
            for key, value in sorted(market_rows.items())
        },
        "settled": settling["settled"],
    }


def _rectangle_reason(records: list[dict[str, Any]]) -> list[str]:
    reasons: list[str] = []
    if any(item["completion_status"] != "complete" for item in records):
        reasons.append("incomplete_run")
    if any(item["invariant_status"] != "passed" for item in records):
        reasons.append("invariant_failure")
    if any(not item["settled"] for item in records):
        reasons.append("unsettled_run")
    orderings = {tuple(item["local_bottleneck_ordering"]) for item in records}
    if len(orderings) != 1:
        reasons.append("different_local_bottleneck_ordering")
    presence = {item["candidate_cycle_count"] > 0 for item in records}
    if len(presence) != 1:
        reasons.append("different_candidate_cycle_presence")
    binding = [item["first_local_binding_tick"] for item in records]
    if any(item is None for item in binding):
        if len(set(binding)) != 1:
            reasons.append("missing_or_different_first_local_binding")
    elif max(binding) - min(binding) > 2:
        reasons.append("first_local_binding_range_exceeds_two_quarters")
    if presence == {True}:
        durations = [
            max(item["cycle_durations"]) if item["cycle_durations"] else 0
            for item in records
        ]
        middle = median(durations)
        if middle <= 0 or any(abs(item - middle) > 0.25 * middle for item in durations):
            reasons.append("cycle_duration_outside_25_percent_of_median")
    return reasons


def analyze_stable_regions(
    records: Iterable[dict[str, Any]],
    matrix: SweepMatrix,
) -> dict[str, list[dict[str, Any]]]:
    by_key = {
        (
            item["alpha"], item["beta"], item["elasticity_label"],
            item["trend_weight"],
        ): item
        for item in records
    }
    qualifying: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for label in ELASTICITY_ORDER:
        for trend in matrix.trend_weight:
            for alpha_index in range(len(matrix.alpha) - 1):
                for beta_index in range(len(matrix.beta) - 1):
                    coordinates = [
                        (matrix.alpha[ai], matrix.beta[bi])
                        for ai in (alpha_index, alpha_index + 1)
                        for bi in (beta_index, beta_index + 1)
                    ]
                    selected = [
                        by_key.get((alpha, beta, label, trend))
                        for alpha, beta in coordinates
                    ]
                    missing = [
                        {"alpha": coordinates[index][0], "beta": coordinates[index][1]}
                        for index, item in enumerate(selected) if item is None
                    ]
                    reasons = ["missing_run"] if missing else _rectangle_reason(selected)  # type: ignore[arg-type]
                    row: dict[str, Any] = {
                        "combinations": [
                            {"alpha": alpha, "beta": beta} for alpha, beta in coordinates
                        ],
                        "elasticity_label": label,
                        "reasons": reasons,
                        "trend_weight": trend,
                    }
                    if missing:
                        row["missing_combinations"] = missing
                    else:
                        complete = selected  # type: ignore[assignment]
                        binding = [item["first_local_binding_tick"] for item in complete]
                        durations = [
                            duration
                            for item in complete for duration in item["cycle_durations"]
                        ]
                        row.update({
                            "cycle_duration_range": (
                                None if not durations else {"minimum": min(durations), "maximum": max(durations)}
                            ),
                            "cycle_presence": complete[0]["candidate_cycle_count"] > 0,
                            "first_binding_range": (
                                None if binding[0] is None else {"minimum": min(binding), "maximum": max(binding)}
                            ),
                            "shared_bottleneck_ordering": complete[0]["local_bottleneck_ordering"],
                        })
                    (qualifying if not reasons else rejected).append(row)
    return {"qualifying_rectangles": qualifying, "rejected_rectangles": rejected}


def _frequency(values: Iterable[str]) -> dict[str, int]:
    result: dict[str, int] = {}
    for value in values:
        result[value] = result.get(value, 0) + 1
    return dict(sorted(result.items()))


def _group_records(records: list[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    values: list[Any] = []
    for item in records:
        if item[field] not in values:
            values.append(item[field])
    return [
        {
            "candidate_cycle_runs": sum(item["candidate_cycle_count"] > 0 for item in records if item[field] == value),
            "completed_runs": sum(item["completion_status"] == "complete" for item in records if item[field] == value),
            "run_count": sum(item[field] == value for item in records),
            "settled_runs": sum(item["settled"] for item in records if item[field] == value),
            "value": value,
        }
        for value in values
    ]


def build_aggregate_summary(
    records: list[dict[str, Any]],
    matrix: SweepMatrix,
    *,
    e5_comparison: dict[str, Any] | None = None,
    require_canonical_matrix: bool = False,
) -> dict[str, Any]:
    expected = (
        len(matrix.alpha) * len(matrix.beta)
        * len(ELASTICITY_ORDER) * len(matrix.trend_weight)
    )
    stable = analyze_stable_regions(records, matrix)
    completed = sum(item["completion_status"] == "complete" for item in records)
    invariant_failures = sum(item["invariant_status"] != "passed" for item in records)
    settled = sum(item["settled"] for item in records)
    ordering_frequency = _frequency(
        ">".join(item["local_bottleneck_ordering"]) or "none"
        for item in records
    )
    cycle_frequency: dict[str, int] = {}
    for item in records:
        for sector_id, count in item.get("candidate_cycle_sector_counts", {}).items():
            cycle_frequency[sector_id] = cycle_frequency.get(sector_id, 0) + count
    binding_values = [
        item["first_local_binding_tick"] for item in records
        if item["first_local_binding_tick"] is not None
    ]
    cycle_durations = [
        duration for item in records for duration in item["cycle_durations"]
    ]
    exact_count = len(records) == expected
    unique_ids = len({item["run_id"] for item in records}) == len(records)
    combinations = {
        (item["alpha"], item["beta"], item["elasticity_label"], item["trend_weight"])
        for item in records
    }
    combinations_once = len(combinations) == expected == len(records)
    stable_pass = bool(stable["qualifying_rectangles"])
    e5_pass = e5_comparison is None or e5_comparison["status"] == "passed"
    canonical_count_pass = not require_canonical_matrix or expected == CANONICAL_SWEEP_RUN_COUNT
    overall = (
        exact_count and unique_ids and combinations_once and completed == expected
        and invariant_failures == 0 and stable_pass and e5_pass
        and canonical_count_pass
    )
    return {
        "bottleneck_order_frequency": ordering_frequency,
        "candidate_cycle_frequency_by_sector": dict(sorted(cycle_frequency.items())),
        "canonical_matrix_count_passed": canonical_count_pass,
        "cartesian_product_reconciliation": {
            "all_combinations_once": combinations_once,
            "exact_record_count": exact_count,
            "unique_run_ids": unique_ids,
        },
        "e5_comparison": e5_comparison,
        "grouped_results": {
            "alpha": _group_records(records, "alpha"),
            "beta": _group_records(records, "beta"),
            "elasticity": _group_records(records, "elasticity_label"),
            "trend_weight": _group_records(records, "trend_weight"),
        },
        "invariant_failures": invariant_failures,
        "overall_status": "passed" if overall else "failed",
        "sensitivity": {
            "bottleneck_ordering_frequency": ordering_frequency,
            "candidate_cycle_duration_range": (
                None if not cycle_durations else {"minimum": min(cycle_durations), "maximum": max(cycle_durations)}
            ),
            "candidate_cycle_present_runs": sum(item["candidate_cycle_count"] > 0 for item in records),
            "first_local_binding_tick_range": (
                None if not binding_values else {"minimum": min(binding_values), "maximum": max(binding_values)}
            ),
        },
        "settled_runs": settled,
        "stable_parameter_regions": stable["qualifying_rectangles"],
        "stable_region_gate_passed": stable_pass,
        "stable_region_rejections": stable["rejected_rectangles"],
        "total_completed_runs": completed,
        "total_expected_runs": expected,
        "total_recorded_runs": len(records),
        "unsettled_runs": len(records) - settled,
    }


def run_sweep(
    base: Scenario,
    matrix: SweepMatrix,
    output_directory: str | Path,
    *,
    overwrite: bool = False,
    e5_comparison: dict[str, Any] | None = None,
    require_canonical_matrix: bool = False,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    if require_canonical_matrix and not (
        matrix.alpha == CANONICAL_ALPHA
        and matrix.beta == CANONICAL_BETA
        and dict(matrix.demand_elasticity) == CANONICAL_ELASTICITY
        and matrix.trend_weight == CANONICAL_TREND_WEIGHT
    ):
        raise OutputError("sweep CLI requires the exact canonical 108-run matrix")
    output = Path(output_directory)
    _prepare_output_directory(output, overwrite)
    base_before = base.normalized_dict()
    matrix_before = matrix.normalized_dict()
    combinations = sweep_combinations(matrix)
    _write_json(output / "normalized_base_scenario.json", base_before)
    _write_json(output / "normalized_matrix.json", matrix_before)
    runs_directory = output / "runs"
    runs_directory.mkdir()
    records: list[dict[str, Any]] = []
    for index, combination in enumerate(combinations, start=1):
        if progress is not None:
            progress(index, len(combinations), combination["run_id"])
        derived = derive_sweep_scenario(base, combination)
        run_directory = runs_directory / combination["run_id"]
        try:
            run = run_simulation(derived)
            summary = build_summary(derived, run)
            write_run_outputs(run_directory, derived, run)
            records.append(_run_record(derived, combination, run, summary))
        except (InvariantError, ArithmeticError, RuntimeError, ValueError) as exc:
            run_directory.mkdir()
            _write_json(run_directory / "normalized_scenario.json", derived.normalized_dict())
            failure = {
                **combination,
                "candidate_cycle_count": 0,
                "candidate_cycle_sectors": [],
                "candidate_cycle_sector_counts": {},
                "completion_status": "failed",
                "cycle_durations": [],
                "failure_reason": str(exc),
                "final_capacities": {},
                "final_window_price_change": None,
                "final_window_project_approvals": None,
                "final_window_unmet_share": None,
                "first_binding_tick_by_market": {},
                "first_local_binding_tick": None,
                "first_local_bottleneck": None,
                "invariant_status": "failed" if isinstance(exc, InvariantError) else "not_completed",
                "local_bottleneck_duration_by_market": {},
                "local_bottleneck_ordering": [],
                "maximum_cycle_amplitude": 0.0,
                "maximum_single_tick_price_change_by_market": {},
                "maximum_unmet_share_by_market": {},
                "price_maximum_by_market": {},
                "price_minimum_by_market": {},
                "project_approvals": 0,
                "project_completions": 0,
                "project_retirements": 0,
                "project_starts": 0,
                "scenario_hash": scenario_hash(derived),
                "service_shortage_duration_by_market": {},
                "settled": False,
            }
            _write_json(run_directory / "summary.json", failure)
            records.append(failure)
    if base.normalized_dict() != base_before or matrix.normalized_dict() != matrix_before:
        raise OutputError("derived sweep runs mutated the loaded base scenario or matrix")
    aggregate = build_aggregate_summary(
        records,
        matrix,
        e5_comparison=e5_comparison,
        require_canonical_matrix=require_canonical_matrix,
    )
    _write_jsonl(output / "runs.jsonl", records)
    _write_json(output / "aggregate_summary.json", aggregate)
    _write_json(output / "sweep_metadata.json", {
        "command": "sweep",
        "completion_status": (
            "complete" if aggregate["overall_status"] == "passed" else "acceptance_failed"
        ),
        "engine_version": __version__,
        "run_count": len(records),
        "start_time": datetime.now(timezone.utc).isoformat(),
    })
    actual = {item.name for item in output.iterdir()}
    if not SWEEP_FILES.issubset(actual):
        raise OutputError(
            f"incomplete sweep output; missing {', '.join(sorted(SWEEP_FILES - actual))}"
        )
    return aggregate


def deterministic_sweep_paths(output_directory: str | Path) -> tuple[Path, ...]:
    root = Path(output_directory)
    paths = [
        root / "normalized_base_scenario.json",
        root / "normalized_matrix.json",
        root / "runs.jsonl",
        root / "aggregate_summary.json",
    ]
    paths.extend(
        path for path in sorted((root / "runs").rglob("*"))
        if path.is_file() and path.name != "run_metadata.json"
    )
    return tuple(paths)
