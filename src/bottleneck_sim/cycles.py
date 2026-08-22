"""Deterministic candidate-cycle evidence detection for Work Package 3."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Iterable

from .schema import Scenario
from .state import ProjectEvent, SimulationRun, TickSnapshot


def _intervals(ticks: Iterable[int]) -> list[dict[str, int]]:
    result: list[dict[str, int]] = []
    for tick in sorted(ticks):
        if not result or tick != result[-1]["end_tick"] + 1:
            result.append({"start_tick": tick, "end_tick": tick})
        else:
            result[-1]["end_tick"] = tick
    return result


def _persistent_intervals(
    run: SimulationRun,
    market_id: str,
    *,
    epsilon: float,
    positive: bool,
) -> list[dict[str, int]]:
    ticks: list[int] = []
    for snapshot in run.snapshots:
        market = next(item for item in snapshot.markets if item.id == market_id)
        qualifies = (
            market.pressure_signal > epsilon
            if positive
            else market.pressure_signal < -epsilon
        )
        if qualifies:
            ticks.append(snapshot.tick)
    return [
        interval for interval in _intervals(ticks)
        if interval["end_tick"] - interval["start_tick"] + 1 >= 2
    ]


def _local_binding_intervals(
    run: SimulationRun,
    market_id: str,
    scenario: Scenario,
) -> list[dict[str, int]]:
    ticks: list[int] = []
    for snapshot, diagnostic in zip(run.snapshots, run.diagnostics, strict=True):
        attribution = next(
            (
                item for item in diagnostic.market_attributions
                if item.market_id == market_id
            ),
            None,
        )
        if attribution is None:
            from .markets import local_bottleneck_attribution

            markets = {item.id: item for item in snapshot.markets}
            sectors = {item.id: item for item in snapshot.sectors}
            attribution = local_bottleneck_attribution(
                {item.id: item.demand for item in snapshot.markets},
                opening_inventory=snapshot.copper_inventory.opening_inventory,
                copper_capacity=sectors["copper"].capacity,
                grid_capacity=sectors["grid"].capacity,
                data_center_capacity=sectors["data_center"].capacity,
                compute_capacity=sectors["compute"].capacity,
                data_center_grid_input_per_output=sectors["data_center"].operating_input_per_output,
                compute_data_center_input_per_output=sectors["compute"].operating_input_per_output,
                epsilon=scenario.epsilon,
            )[market_id]
        if attribution.locally_binding:
            ticks.append(snapshot.tick)
    return _intervals(ticks)


def _events(run: SimulationRun, record_type: str, sector_id: str) -> list[ProjectEvent]:
    return sorted(
        (
            event
            for diagnostic in run.diagnostics
            for event in diagnostic.project_events
            if event.record_type == record_type and event.sector_id == sector_id
        ),
        key=lambda item: (item.tick, item.project_id or ""),
    )


def _sector(snapshot: TickSnapshot, sector_id: str) -> Any:
    return next(item for item in snapshot.sectors if item.id == sector_id)


def _market(snapshot: TickSnapshot, market_id: str) -> Any:
    return next(item for item in snapshot.markets if item.id == market_id)


def _rejection(
    sector_id: str,
    market_id: str,
    episode: dict[str, int] | None,
    project_id: str | None,
    reasons: list[str],
) -> dict[str, Any]:
    return {
        "local_binding_interval": episode,
        "market_id": market_id,
        "project_id": project_id,
        "reasons": reasons,
        "sector_id": sector_id,
    }


def detect_candidate_cycles(scenario: Scenario, run: SimulationRun) -> dict[str, Any]:
    """Return complete candidate cycles plus auditable rejected sequences.

    Project approval and start may share a tick because the preserved WP2
    lifecycle starts projects without modeled construction input immediately.
    Their order is still deterministic: approval precedes start within that
    tick. Every other evidence transition is chronological in tick time.
    """
    if len(run.snapshots) != scenario.horizon_ticks:
        raise ValueError("cycle detection requires a complete simulation run")
    configured_by_id = {item.id: item for item in scenario.sectors}
    used_projects: set[str] = set()
    cycles: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []

    for sector_id in sorted(configured_by_id):
        configured = configured_by_id[sector_id]
        market_id = configured.market_id
        episodes = _local_binding_intervals(run, market_id, scenario)
        approvals = _events(run, "project_approval", sector_id)
        starts = {item.project_id: item for item in _events(run, "project_start", sector_id)}
        completions = {
            item.project_id: item for item in _events(run, "project_completion", sector_id)
        }
        positive_intervals = _persistent_intervals(
            run, market_id, epsilon=scenario.epsilon, positive=True
        )
        negative_intervals = _persistent_intervals(
            run, market_id, epsilon=scenario.epsilon, positive=False
        )
        if not episodes:
            for approval in approvals:
                rejections.append(_rejection(
                    sector_id, market_id, None, approval.project_id,
                    ["missing_local_bottleneck"],
                ))
            continue

        for episode in episodes:
            possible: list[tuple[tuple[int, str], dict[str, Any]]] = []
            episode_rejections: list[dict[str, Any]] = []
            relevant = [
                item for item in approvals
                if item.tick >= episode["start_tick"]
            ]
            earlier = [
                item for item in approvals
                if item.tick < episode["start_tick"] and item.project_id not in used_projects
            ]
            for approval in earlier:
                episode_rejections.append(_rejection(
                    sector_id, market_id, episode, approval.project_id,
                    ["approval_before_binding"],
                ))
            if not relevant:
                episode_rejections.append(_rejection(
                    sector_id, market_id, episode, None,
                    ["missing_project_approval"],
                ))

            for approval in relevant:
                project_id = approval.project_id
                assert project_id is not None
                reasons: list[str] = []
                if project_id in used_projects:
                    reasons.append("duplicate_project_reuse")
                qualifying_positive = [
                    interval for interval in positive_intervals
                    if interval["start_tick"] > episode["start_tick"]
                    and interval["end_tick"] <= approval.tick
                ]
                if not qualifying_positive:
                    reasons.append("missing_persistent_positive_pressure")
                start = starts.get(project_id)
                if start is None:
                    reasons.append("missing_project_start")
                elif start.tick < approval.tick:
                    reasons.append("project_start_before_approval")
                completion = completions.get(project_id)
                if completion is None:
                    reasons.append("missing_project_completion")
                if start is not None and completion is not None:
                    valid_completion = start.tick + configured.build_lag
                    if completion.tick < valid_completion:
                        reasons.append("completion_before_valid_lag")
                    elif completion.tick != valid_completion:
                        reasons.append("completion_after_configured_lag")

                first_overcapacity: int | None = None
                forecast_target: float | None = None
                if completion is not None:
                    for snapshot in run.snapshots[completion.tick:]:
                        sector = _sector(snapshot, sector_id)
                        target = sector.expected_demand / sector.planning_target_utilization
                        if sector.capacity > target + scenario.epsilon:
                            first_overcapacity = snapshot.tick
                            forecast_target = target
                            break
                if first_overcapacity is None:
                    reasons.append("no_overcapacity_after_completion")

                qualifying_negative = [] if first_overcapacity is None else [
                    interval for interval in negative_intervals
                    if interval["start_tick"] > first_overcapacity
                ]
                if not qualifying_negative:
                    reasons.append("missing_persistent_negative_pressure")

                peak_tick: int | None = None
                peak_price: float | None = None
                trough_tick: int | None = None
                trough_price: float | None = None
                if qualifying_negative:
                    negative_start = qualifying_negative[0]["start_tick"]
                    peak_candidates = [
                        (snapshot.tick, _market(snapshot, market_id).price)
                        for snapshot in run.snapshots
                        if episode["start_tick"] <= snapshot.tick < negative_start
                    ]
                    if peak_candidates:
                        peak_price = max(price for _, price in peak_candidates)
                        peak_tick = next(
                            tick for tick, price in peak_candidates if price == peak_price
                        )
                        trough_candidates = [
                            (snapshot.tick, _market(snapshot, market_id).price)
                            for snapshot in run.snapshots
                            if snapshot.tick > peak_tick
                        ]
                        if trough_candidates:
                            trough_price = min(price for _, price in trough_candidates)
                            trough_tick = next(
                                tick for tick, price in trough_candidates
                                if price == trough_price
                            )
                if (
                    peak_price is None or trough_price is None
                    or trough_price >= peak_price - scenario.epsilon
                ):
                    reasons.append("price_never_falls_after_peak")
                elif qualifying_negative and trough_tick <= qualifying_negative[0]["start_tick"]:
                    reasons.append("price_trough_before_negative_pressure")

                if reasons:
                    episode_rejections.append(_rejection(
                        sector_id, market_id, episode, project_id, reasons,
                    ))
                    continue

                assert start is not None and completion is not None
                assert first_overcapacity is not None and forecast_target is not None
                assert peak_tick is not None and peak_price is not None
                assert trough_tick is not None and trough_price is not None
                positive = qualifying_positive[0]
                negative = qualifying_negative[0]
                before_tick = max(0, completion.tick - 1)
                capacity_before = _sector(run.snapshots[before_tick], sector_id).capacity
                capacity_after = _sector(run.snapshots[completion.tick], sector_id).capacity
                cycle = {
                    "approval_tick": approval.tick,
                    "capacity_after_completion": capacity_after,
                    "capacity_before_completion": capacity_before,
                    "completion_tick": completion.tick,
                    "configured_build_lag": configured.build_lag,
                    "cycle_duration": negative["start_tick"] - episode["start_tick"],
                    "first_overcapacity_tick": first_overcapacity,
                    "forecast_target_capacity": forecast_target,
                    "local_binding_interval": dict(episode),
                    "market_id": market_id,
                    "negative_pressure_interval": dict(negative),
                    "ordered_evidence_stages": [
                        {"stage": "local_binding", "tick": episode["start_tick"]},
                        {"stage": "positive_pressure", "tick": positive["start_tick"], "end_tick": positive["end_tick"]},
                        {"stage": "project_approval", "tick": approval.tick},
                        {"stage": "project_start", "tick": start.tick},
                        {"stage": "project_completion", "tick": completion.tick},
                        {"stage": "overcapacity", "tick": first_overcapacity},
                        {"stage": "negative_pressure", "tick": negative["start_tick"], "end_tick": negative["end_tick"]},
                        {"stage": "price_fall_after_peak", "tick": trough_tick},
                    ],
                    "peak_price": peak_price,
                    "peak_tick": peak_tick,
                    "peak_to_trough_amplitude": peak_price / trough_price - 1.0,
                    "positive_pressure_interval": dict(positive),
                    "project_approval_tick": approval.tick,
                    "project_completion_tick": completion.tick,
                    "project_id": project_id,
                    "project_size": approval.capacity_affected,
                    "project_start_tick": start.tick,
                    "rejection_reasons": [],
                    "sector_id": sector_id,
                    "start_tick": start.tick,
                    "trough_price": trough_price,
                    "trough_tick": trough_tick,
                }
                possible.append(((approval.tick, project_id), cycle))

            if possible:
                possible.sort(key=lambda item: item[0])
                selected = possible[0][1]
                cycles.append(selected)
                used_projects.add(selected["project_id"])
                for _, candidate in possible[1:]:
                    episode_rejections.append(_rejection(
                        sector_id, market_id, episode, candidate["project_id"],
                        ["later_qualifying_project_not_selected"],
                    ))
            rejections.extend(episode_rejections)

    cycles.sort(key=lambda item: (
        item["local_binding_interval"]["start_tick"],
        item["sector_id"],
        item["project_approval_tick"],
        item["project_id"],
    ))
    rejections.sort(key=lambda item: (
        -1 if item["local_binding_interval"] is None else item["local_binding_interval"]["start_tick"],
        item["sector_id"],
        item["project_id"] or "",
        tuple(item["reasons"]),
    ))
    return {
        "candidate_cycles": cycles,
        "candidate_cycle_count": len(cycles),
        "candidate_cycle_sectors": sorted({item["sector_id"] for item in cycles}),
        "rejected_sequences": rejections,
    }


def _local_binding_duration(summary: dict[str, Any]) -> int:
    return sum(
        interval["end_tick"] - interval["start_tick"] + 1
        for intervals in summary["local_bottleneck_intervals"].values()
        for interval in intervals
    )


def compare_e5_summaries(
    canonical_summary: dict[str, Any],
    minimum_lag_summary: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate the prescribed canonical-lag versus minimum-lag E5 rule."""
    canonical_cycles = canonical_summary["candidate_cycles"]
    control_cycles = minimum_lag_summary["candidate_cycles"]
    canonical_amplitude = max(
        (item["peak_to_trough_amplitude"] for item in canonical_cycles),
        default=0.0,
    )
    control_amplitude = max(
        (item["peak_to_trough_amplitude"] for item in control_cycles),
        default=0.0,
    )
    canonical_duration = _local_binding_duration(canonical_summary)
    control_duration = _local_binding_duration(minimum_lag_summary)
    canonical_pass = bool(canonical_cycles)
    if not control_cycles:
        comparator = "A_zero_candidate_cycles"
        materially_reduced = True
        amplitude_pass = None
        duration_pass = None
    else:
        comparator = "B_amplitude_and_local_binding_duration"
        amplitude_pass = control_amplitude <= 0.5 * canonical_amplitude
        duration_pass = control_duration <= 0.5 * canonical_duration
        materially_reduced = amplitude_pass and duration_pass

    def first_binding(summary: dict[str, Any]) -> int | None:
        values = [
            interval["start_tick"]
            for intervals in summary["local_bottleneck_intervals"].values()
            for interval in intervals
        ]
        return min(values, default=None)

    result = {
        "canonical": {
            "candidate_cycle_count": len(canonical_cycles),
            "candidate_cycle_sectors": sorted({item["sector_id"] for item in canonical_cycles}),
            "first_approval_tick": canonical_summary["first_approval_tick"],
            "first_binding_tick": first_binding(canonical_summary),
            "first_completion_tick": canonical_summary["first_completion_tick"],
            "maximum_amplitude": canonical_amplitude,
            "total_local_binding_duration": canonical_duration,
        },
        "canonical_candidate_cycle_gate_passed": canonical_pass,
        "differences": {
            "candidate_cycle_count": len(control_cycles) - len(canonical_cycles),
            "maximum_amplitude": control_amplitude - canonical_amplitude,
            "total_local_binding_duration": control_duration - canonical_duration,
        },
        "material_reduction_comparator": comparator,
        "minimum_lag": {
            "candidate_cycle_count": len(control_cycles),
            "candidate_cycle_sectors": sorted({item["sector_id"] for item in control_cycles}),
            "first_approval_tick": minimum_lag_summary["first_approval_tick"],
            "first_binding_tick": first_binding(minimum_lag_summary),
            "first_completion_tick": minimum_lag_summary["first_completion_tick"],
            "maximum_amplitude": control_amplitude,
            "total_local_binding_duration": control_duration,
        },
        "minimum_lag_materially_reduced": materially_reduced,
        "rule_b_evidence": {
            "amplitude_at_most_half": amplitude_pass,
            "local_binding_duration_at_most_half": duration_pass,
        },
    }
    result["status"] = "passed" if canonical_pass and materially_reduced else "failed"
    return result


def scenario_economic_differences(
    canonical: Scenario,
    minimum_lag: Scenario,
) -> list[str]:
    """List normalized economic paths that differ, excluding labels."""
    left = canonical.normalized_dict()
    right = minimum_lag.normalized_dict()
    left.pop("scenario_id")
    right.pop("scenario_id")
    left.pop("description")
    right.pop("description")
    differences: list[str] = []

    def walk(a: Any, b: Any, path: str) -> None:
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(set(a) | set(b)):
                if key not in a or key not in b:
                    differences.append(f"{path}.{key}")
                else:
                    walk(a[key], b[key], f"{path}.{key}")
        elif isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                differences.append(path)
            else:
                for index, (left_item, right_item) in enumerate(zip(a, b, strict=True)):
                    walk(left_item, right_item, f"{path}[{index}]")
        elif a != b:
            differences.append(path)

    walk(left, right, "$")
    return differences
