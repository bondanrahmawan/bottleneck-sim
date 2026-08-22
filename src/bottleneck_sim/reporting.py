"""Deterministic run reporting and acceptance evaluation."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
from typing import Any, Iterable

from . import __version__
from .cycles import detect_candidate_cycles
from .markets import local_bottleneck_attribution
from .schema import Scenario
from .state import MarketAttribution, SimulationRun, TickDiagnostics, TickSnapshot

OUTPUT_FILES = frozenset({
    "run_metadata.json", "normalized_scenario.json", "snapshots.jsonl",
    "investment_decisions.jsonl", "projects.jsonl", "summary.json",
})
DETERMINISTIC_FILES = (
    "normalized_scenario.json", "snapshots.jsonl", "investment_decisions.jsonl",
    "projects.jsonl", "summary.json",
)


class OutputError(RuntimeError):
    """Raised when an output directory is unsafe or output is incomplete."""


def canonical_json_bytes(value: Any) -> bytes:
    text = json.dumps(value, allow_nan=False, ensure_ascii=False, indent=2, sort_keys=True)
    return (text + "\n").encode("utf-8")


def compact_json(value: Any) -> str:
    return json.dumps(value, allow_nan=False, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def scenario_hash(scenario: Scenario) -> str:
    return hashlib.sha256(canonical_json_bytes(scenario.normalized_dict())).hexdigest()


def _prepare_output_directory(path: Path, overwrite: bool) -> None:
    if path.is_symlink():
        raise OutputError(f"output path is a symlink: {path}")
    if path.exists() and not path.is_dir():
        raise OutputError(f"output path is not a directory: {path}")
    if path.exists():
        children = list(path.iterdir())
        if children and not overwrite:
            raise OutputError(f"output directory is not empty: {path}; use --overwrite")
        if overwrite:
            for child in children:
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
    else:
        path.mkdir(parents=True)


def _write_json(path: Path, value: Any) -> None:
    path.write_bytes(canonical_json_bytes(value))


def _write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(compact_json(record))
            handle.write("\n")


def _market(snapshot: TickSnapshot, identifier: str) -> Any:
    return next(item for item in snapshot.markets if item.id == identifier)


def _unmet_share(market: Any, epsilon: float) -> float:
    return market.unmet_demand / max(market.demand, epsilon)


def _tick_attributions(
    scenario: Scenario,
    snapshot: TickSnapshot,
    diagnostic: TickDiagnostics,
) -> dict[str, MarketAttribution]:
    if diagnostic.market_attributions:
        return {item.market_id: item for item in diagnostic.market_attributions}
    markets = {item.id: item for item in snapshot.markets}
    sectors = {item.id: item for item in snapshot.sectors}
    return local_bottleneck_attribution(
        {market_id: market.demand for market_id, market in markets.items()},
        opening_inventory=snapshot.copper_inventory.opening_inventory,
        copper_capacity=sectors["copper"].capacity,
        grid_capacity=sectors["grid"].capacity,
        data_center_capacity=sectors["data_center"].capacity,
        compute_capacity=sectors["compute"].capacity,
        data_center_grid_input_per_output=sectors["data_center"].operating_input_per_output,
        compute_data_center_input_per_output=sectors["compute"].operating_input_per_output,
        epsilon=scenario.epsilon,
    )


def _run_attributions(
    scenario: Scenario,
    run: SimulationRun,
) -> tuple[dict[str, MarketAttribution], ...]:
    return tuple(
        _tick_attributions(scenario, snapshot, diagnostic)
        for snapshot, diagnostic in zip(run.snapshots, run.diagnostics, strict=True)
    )


def evaluate_acceptance(scenario: Scenario, run: SimulationRun) -> dict[str, Any]:
    configured = scenario.acceptance.normalized_dict()
    if not configured:
        return {"criteria": [], "status": "not_configured"}
    snapshots = run.snapshots
    criteria: list[dict[str, Any]] = []

    def at_most(name: str, actual: float | int, limit: float | int, **evidence: Any) -> None:
        criteria.append({
            "actual": actual, "comparator": "at_most", "criterion": name,
            "limit": limit, "passed": actual <= limit, **evidence,
        })

    def at_least(name: str, actual: float | int, limit: float | int) -> None:
        criteria.append({
            "actual": actual, "comparator": "at_least", "criterion": name,
            "limit": limit, "passed": actual >= limit,
        })

    first, final = snapshots[0], snapshots[-1]
    if scenario.acceptance.maximum_quantity_deviation is not None:
        first_markets = {item.id: item for item in first.markets}
        deviations = [
            abs(getattr(market, field) - getattr(first_markets[market.id], field))
            for snapshot in snapshots for market in snapshot.markets
            for field in ("demand", "potential_supply", "transacted", "unmet_demand")
        ]
        at_most("maximum_quantity_deviation", max(deviations, default=0.0), scenario.acceptance.maximum_quantity_deviation)
    if scenario.acceptance.maximum_price_deviation is not None:
        first_prices = {item.id: item.price for item in first.markets}
        actual = max(abs(item.price - first_prices[item.id]) for snapshot in snapshots for item in snapshot.markets)
        at_most("maximum_price_deviation", actual, scenario.acceptance.maximum_price_deviation)
    if scenario.acceptance.maximum_project_count is not None:
        at_most("maximum_project_count", max(len(item.projects) for item in snapshots), scenario.acceptance.maximum_project_count)
    compute = _market(final, "compute")
    if scenario.acceptance.maximum_final_compute_price_relative_error is not None:
        if scenario.demand_elasticity == 0:
            raise OutputError("analytical compute-price acceptance requires positive demand elasticity")
        analytical = scenario.reference_compute_price * (
            scenario.reference_compute_demand[-1]
            / (compute.price_target_utilization * compute.potential_supply)
        ) ** (1.0 / scenario.demand_elasticity)
        actual = abs(compute.price - analytical) / max(abs(analytical), scenario.epsilon)
        at_most(
            "maximum_final_compute_price_relative_error", actual,
            scenario.acceptance.maximum_final_compute_price_relative_error,
            analytical_price=analytical, final_price=compute.price,
        )
    if scenario.acceptance.maximum_final_absolute_raw_compute_pressure is not None:
        at_most("maximum_final_absolute_raw_compute_pressure", abs(compute.raw_pressure), scenario.acceptance.maximum_final_absolute_raw_compute_pressure)
    if scenario.acceptance.maximum_final_compute_unmet_share is not None:
        at_most("maximum_final_compute_unmet_share", _unmet_share(compute, scenario.epsilon), scenario.acceptance.maximum_final_compute_unmet_share)
    if scenario.acceptance.maximum_single_tick_compute_price_increase is not None:
        prices = [_market(snapshot, "compute").price for snapshot in snapshots]
        actual = max((current / previous - 1.0 for previous, current in zip(prices, prices[1:])), default=0.0)
        at_most("maximum_single_tick_compute_price_increase", actual, scenario.acceptance.maximum_single_tick_compute_price_increase)

    event_counts = {
        name: sum(event.record_type == name for diagnostic in run.diagnostics for event in diagnostic.project_events)
        for name in ("project_approval", "project_start", "project_completion")
    }
    for field, record_type in (
        ("minimum_project_approvals", "project_approval"),
        ("minimum_project_starts", "project_start"),
        ("minimum_project_completions", "project_completion"),
    ):
        limit = getattr(scenario.acceptance, field)
        if limit is not None:
            at_least(field, event_counts[record_type], limit)

    window = scenario.acceptance.settling_window
    if window is not None:
        at_least("settling_window", len(snapshots), window)
        selected = snapshots[-window:] if window else ()
        start_index = max(1, len(snapshots) - window)
        if scenario.acceptance.maximum_settling_window_price_change is not None:
            changes = [
                abs(current.price / previous.price - 1.0)
                for index in range(start_index, len(snapshots))
                for previous, current in zip(snapshots[index - 1].markets, snapshots[index].markets)
            ]
            at_most(
                "maximum_settling_window_price_change", max(changes, default=0.0),
                scenario.acceptance.maximum_settling_window_price_change,
            )
        if scenario.acceptance.maximum_settling_window_unmet_share is not None:
            shares = [_unmet_share(market, scenario.epsilon) for snapshot in selected for market in snapshot.markets]
            at_most(
                "maximum_settling_window_unmet_share", max(shares, default=0.0),
                scenario.acceptance.maximum_settling_window_unmet_share,
            )
        if scenario.acceptance.maximum_settling_window_project_approvals is not None:
            first_tick = len(snapshots) - window
            approvals = sum(
                event.record_type == "project_approval" and event.tick >= first_tick
                for diagnostic in run.diagnostics for event in diagnostic.project_events
            )
            at_most(
                "maximum_settling_window_project_approvals", approvals,
                scenario.acceptance.maximum_settling_window_project_approvals,
            )
    if scenario.acceptance.calendar_time_tolerance is not None:
        criteria.append({
            "actual": "deferred_to_WP3", "comparator": "unsupported",
            "criterion": "calendar_time_tolerance",
            "limit": scenario.acceptance.calendar_time_tolerance, "passed": False,
        })
    if scenario.acceptance.remove_constraint_market is not None:
        market_id = scenario.acceptance.remove_constraint_market
        start = scenario.acceptance.remove_constraint_interval_start_tick
        end = scenario.acceptance.remove_constraint_interval_end_tick
        limit = scenario.acceptance.maximum_original_local_binding_ticks_in_interval
        assert start is not None and end is not None and limit is not None
        attributions = _run_attributions(scenario, run)
        binding_ticks = sum(
            attributions[tick][market_id].locally_binding
            for tick in range(start, end + 1)
        )
        at_most(
            "maximum_original_local_binding_ticks_in_interval", binding_ticks, limit,
            market_id=market_id,
            interval={"start_tick": start, "end_tick": end},
            interval_start_tick=start,
            interval_end_tick=end,
            local_attribution_rule=attributions[start][market_id].attribution_rule,
        )
    return {"criteria": criteria, "status": "passed" if all(item["passed"] for item in criteria) else "failed"}


def _intervals(ticks: Iterable[int]) -> list[dict[str, int]]:
    intervals: list[dict[str, int]] = []
    for tick in ticks:
        if not intervals or tick != intervals[-1]["end_tick"] + 1:
            intervals.append({"start_tick": tick, "end_tick": tick})
        else:
            intervals[-1]["end_tick"] = tick
    return intervals


def _transitions(
    primary: list[str | None],
    snapshots: tuple[TickSnapshot, ...],
    run: SimulationRun,
    attributions: tuple[dict[str, MarketAttribution], ...],
    *,
    local: bool,
) -> list[dict[str, Any]]:
    transitions: list[dict[str, Any]] = []
    for index in range(1, len(primary)):
        if primary[index] == primary[index - 1]:
            continue
        evidence = (
            {
                market_id: attribution.normalized_dict()
                for market_id, attribution in sorted(attributions[index].items())
            }
            if local else
            {
                item.id: {
                    "demand": item.demand,
                    "potential_supply": item.potential_supply,
                    "unmet_demand": item.unmet_demand,
                }
                for item in snapshots[index].markets
            }
        )
        transitions.append({
            "from_market": primary[index - 1],
            "to_market": primary[index],
            "tick": snapshots[index].tick,
            "snapshot_evidence": evidence,
            "project_event_evidence": [
                event.normalized_dict()
                for event in run.diagnostics[index].project_events
            ],
        })
    return transitions


def build_summary(scenario: Scenario, run: SimulationRun) -> dict[str, Any]:
    snapshots = run.snapshots
    final = snapshots[-1]
    attributions = _run_attributions(scenario, run)
    market_diagnostics: list[dict[str, Any]] = []
    service_intervals_by_market: dict[str, list[dict[str, int]]] = {}
    local_intervals_by_market: dict[str, list[dict[str, int]]] = {}
    for market_id in sorted(item.id for item in final.markets):
        series = [_market(snapshot, market_id) for snapshot in snapshots]
        shares = [_unmet_share(item, scenario.epsilon) for item in series]
        service_intervals = _intervals(
            snapshot.tick
            for snapshot, tick_attributions in zip(snapshots, attributions, strict=True)
            if tick_attributions[market_id].service_shortage
        )
        local_intervals = _intervals(
            snapshot.tick
            for snapshot, tick_attributions in zip(snapshots, attributions, strict=True)
            if tick_attributions[market_id].locally_binding
        )
        service_intervals_by_market[market_id] = service_intervals
        local_intervals_by_market[market_id] = local_intervals
        service_ticks = [
            tick for interval in service_intervals
            for tick in range(interval["start_tick"], interval["end_tick"] + 1)
        ]
        local_ticks = [
            tick for interval in local_intervals
            for tick in range(interval["start_tick"], interval["end_tick"] + 1)
        ]
        price_changes = [abs(current.price / previous.price - 1.0) for previous, current in zip(series, series[1:])]
        market_diagnostics.append({
            "average_unmet_share": sum(shares) / len(shares),
            "binding_duration": len(service_ticks),
            "binding_intervals": service_intervals,
            "final_damped_pressure": series[-1].pressure_signal,
            "final_raw_pressure": series[-1].raw_pressure,
            "first_binding_tick": service_ticks[0] if service_ticks else None,
            "first_local_bottleneck_tick": local_ticks[0] if local_ticks else None,
            "first_service_shortage_tick": service_ticks[0] if service_ticks else None,
            "local_bottleneck_duration": len(local_ticks),
            "local_bottleneck_intervals": local_intervals,
            "market_id": market_id,
            "maximum_single_tick_price_change": max(price_changes, default=0.0),
            "maximum_unmet_share": max(shares, default=0.0),
            "price_maximum": max(item.price for item in series),
            "price_minimum": min(item.price for item in series),
            "service_shortage_duration": len(service_ticks),
            "service_shortage_intervals": service_intervals,
        })

    service_primary: list[str | None] = []
    local_primary: list[str | None] = []
    for snapshot, tick_attributions in zip(snapshots, attributions, strict=True):
        binding = [item for item in snapshot.markets if item.demand > item.potential_supply + scenario.epsilon]
        service_primary.append(
            None if not binding else
            min(binding, key=lambda item: (-_unmet_share(item, scenario.epsilon), item.id)).id
        )
        local_binding = [item for item in tick_attributions.values() if item.locally_binding]
        local_primary.append(
            None if not local_binding else
            min(
                local_binding,
                key=lambda item: (
                    -item.local_capacity_gap / max(item.local_required_quantity, scenario.epsilon),
                    item.market_id,
                ),
            ).market_id
        )
    service_transitions = _transitions(
        service_primary, snapshots, run, attributions, local=False
    )
    local_transitions = _transitions(
        local_primary, snapshots, run, attributions, local=True
    )

    all_decisions = [item for diagnostic in run.diagnostics for item in diagnostic.investment_decisions]
    decision_counts = {"by_outcome": {}, "by_sector": {item.id: {} for item in final.sectors}}
    for decision in all_decisions:
        label = decision.outcome if decision.outcome == "approved" else decision.rejection_reason
        assert label is not None
        decision_counts["by_outcome"][label] = decision_counts["by_outcome"].get(label, 0) + 1
        sector_counts = decision_counts["by_sector"][decision.sector_id]
        sector_counts[label] = sector_counts.get(label, 0) + 1
    all_events = [item for diagnostic in run.diagnostics for item in diagnostic.project_events]
    event_labels = {
        "project_approval": "approvals", "project_start": "starts",
        "project_completion": "completions", "project_retirement": "retirements",
        "initial_capacity_retirement": "initial_capacity_retirements",
    }
    event_counts = {label: 0 for label in event_labels.values()}
    for event in all_events:
        if event.record_type in event_labels:
            event_counts[event_labels[event.record_type]] += 1
    approval_ticks = [event.tick for event in all_events if event.record_type == "project_approval"]
    start_ticks = [event.tick for event in all_events if event.record_type == "project_start"]
    completion_ticks = [event.tick for event in all_events if event.record_type == "project_completion"]
    acceptance = evaluate_acceptance(scenario, run)
    cycle_evidence = detect_candidate_cycles(scenario, run)
    first_binding_market = next((item for item in service_primary if item is not None), None)
    first_local_bottleneck = next((item for item in local_primary if item is not None), None)
    experiment_evidence: dict[str, Any] = {
        "scenario_acceptance": acceptance,
        "first_binding_market": first_binding_market,
        "first_binding_interval": (
            service_intervals_by_market[first_binding_market][0]
            if first_binding_market and service_intervals_by_market[first_binding_market] else None
        ),
        "first_local_bottleneck": first_local_bottleneck,
        "first_local_bottleneck_interval": (
            local_intervals_by_market[first_local_bottleneck][0]
            if first_local_bottleneck and local_intervals_by_market[first_local_bottleneck] else None
        ),
    }
    if scenario.scenario_id == "v0_remove_constraint":
        original_interval = {
            "start_tick": scenario.acceptance.remove_constraint_interval_start_tick,
            "end_tick": scenario.acceptance.remove_constraint_interval_end_tick,
        }
        original_market = scenario.acceptance.remove_constraint_market or "compute"
        local_overlap = [
            tick for interval in local_intervals_by_market[original_market]
            for tick in range(
                max(interval["start_tick"], original_interval["start_tick"]),
                min(interval["end_tick"], original_interval["end_tick"]) + 1,
            )
        ]
        experiment_evidence["remove_one_constraint"] = {
            "capacity_change": {"sector_id": "compute", "from": 80.0, "to": 100.0},
            "original_e3_local_bottleneck_interval": original_interval,
            "original_market_local_binding_ticks_in_original_interval": local_overlap,
            "replacement_local_bottleneck": (
                "data_center" if local_intervals_by_market["data_center"] else None
            ),
            "strict_comparative_status": "passed" if not local_overlap else "failed",
        }
    final_projects = [asdict(item) for item in final.projects]
    return {
        "acceptance": acceptance,
        "acceptance_status": acceptance["status"],
        "attribution_diagnostics": [
            {
                "markets": {
                    market_id: attribution.normalized_dict()
                    for market_id, attribution in sorted(tick_attributions.items())
                },
                "tick": snapshot.tick,
            }
            for snapshot, tick_attributions in zip(snapshots, attributions, strict=True)
        ],
        "bottleneck_intervals": service_intervals_by_market,
        "bottleneck_transitions": service_transitions,
        "local_bottleneck_intervals": local_intervals_by_market,
        "local_bottleneck_transitions": local_transitions,
        "service_shortage_intervals": service_intervals_by_market,
        "service_shortage_transitions": service_transitions,
        "candidate_cycles": cycle_evidence["candidate_cycles"],
        "candidate_cycle_rejections": cycle_evidence["rejected_sequences"],
        "candidate_cycle_status": (
            "detected" if cycle_evidence["candidate_cycle_count"] else "none_detected"
        ),
        "capacity_history": [
            {"capacities": {sector.id: sector.capacity for sector in snapshot.sectors}, "tick": snapshot.tick}
            for snapshot in snapshots
        ],
        "copper_totals": {
            "ending_inventory": final.copper_inventory.ending_inventory,
            "production": sum(item.copper_inventory.production for item in snapshots),
            "sales": sum(item.copper_inventory.sales for item in snapshots),
        },
        "experiment_acceptance_evidence": experiment_evidence,
        "final_capacity_by_sector": {item.id: item.capacity for item in final.sectors},
        "final_market_state": [asdict(item) for item in final.markets],
        "final_project_state": final_projects,
        "final_sector_state": [asdict(item) for item in final.sectors],
        "first_approval_tick": min(approval_ticks) if approval_ticks else None,
        "first_completion_tick": min(completion_ticks) if completion_ticks else None,
        "first_project_start_tick": min(start_ticks) if start_ticks else None,
        "invariant_check_count": sum(item.invariant_check_count for item in run.diagnostics),
        "investment_decision_counts": decision_counts,
        "last_approval_tick": max(approval_ticks) if approval_ticks else None,
        "market_diagnostics": market_diagnostics,
        "pipeline_capacity": {
            item.id: {
                "under_construction": sum(project.capacity_size for project in final.projects if project.sector_id == item.id and project.status == "under_construction"),
                "waiting_for_input": sum(project.capacity_size for project in final.projects if project.sector_id == item.id and project.status == "waiting_for_input"),
            } for item in final.sectors
        },
        "project_event_counts": event_counts,
        "project_input_reservations": [
            {
                "actual_input_cost": item.actual_input_cost,
                "construction_input_required": item.construction_input_required,
                "construction_input_reserved": item.construction_input_reserved,
                "project_id": item.id,
            } for item in final.projects
        ],
        "scenario_hash": scenario_hash(scenario),
        "snapshot_count": len(snapshots),
        "unimplemented": (
            "AI, additional sectors, substitution, "
            "monetary closure, UI, player, portfolio, and asset-market mechanics remain unimplemented."
        ),
        "work_package": "WP3_robustness_harness",
    }


def _initial_project_record(project: Any) -> dict[str, Any]:
    record = asdict(project)
    record["project_id"] = record.pop("id")
    record["capacity_affected"] = record["capacity_size"]
    record["record_type"] = "initial_project"
    record["tick"] = 0
    return record


def write_run_outputs(
    output_directory: str | Path,
    scenario: Scenario,
    run_or_snapshots: SimulationRun | tuple[TickSnapshot, ...],
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    if isinstance(run_or_snapshots, SimulationRun):
        run = run_or_snapshots
    else:
        run = SimulationRun(
            run_or_snapshots,
            tuple(TickDiagnostics((), (), (), 1) for _ in run_or_snapshots),
        )
    output = Path(output_directory)
    _prepare_output_directory(output, overwrite)
    summary = build_summary(scenario, run)
    _write_json(output / "normalized_scenario.json", scenario.normalized_dict())
    _write_jsonl(output / "snapshots.jsonl", (item.normalized_dict() for item in run.snapshots))
    _write_jsonl(output / "investment_decisions.jsonl", run.investment_decision_records)
    _write_jsonl(
        output / "projects.jsonl",
        (*(_initial_project_record(item) for item in scenario.initial_projects), *run.project_records),
    )
    _write_json(output / "summary.json", summary)
    metadata = {
        "command": "run",
        "completion_status": "complete" if summary["acceptance_status"] != "failed" else "acceptance_failed",
        "engine_version": __version__,
        "numeric_tolerances": {"epsilon": scenario.epsilon},
        "scenario_hash": scenario_hash(scenario),
        "schema_version": scenario.schema_version,
        "start_time": datetime.now(timezone.utc).isoformat(),
    }
    _write_json(output / "run_metadata.json", metadata)
    actual = {item.name for item in output.iterdir() if item.is_file()}
    if not OUTPUT_FILES.issubset(actual):
        raise OutputError(f"incomplete output; missing {', '.join(sorted(OUTPUT_FILES - actual))}")
    return summary
