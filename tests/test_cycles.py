from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from bottleneck_sim.cycles import (
    compare_e5_summaries,
    detect_candidate_cycles,
    scenario_economic_differences,
)
from bottleneck_sim.engine import run_simulation
from bottleneck_sim.reporting import build_summary
from bottleneck_sim.schema import AcceptanceConfig, load_scenario
from bottleneck_sim.state import ProjectEvent, SimulationRun

ROOT = Path(__file__).parents[1]


def evidence_run() -> tuple[object, SimulationRun]:
    base = load_scenario(ROOT / "scenarios" / "v0_constant.json")
    scenario = replace(
        base,
        horizon_ticks=12,
        reference_compute_demand=(68.0,) * 12,
        sectors=tuple(
            replace(item, build_lag=2) if item.id == "compute" else item
            for item in base.sectors
        ),
        acceptance=AcceptanceConfig(),
    )
    original = run_simulation(scenario)
    prices = (1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 2.0, 1.8, 1.5, 1.0, 1.1)
    snapshots = []
    diagnostics = []
    for tick, (snapshot, diagnostic) in enumerate(
        zip(original.snapshots, original.diagnostics, strict=True)
    ):
        markets = tuple(
            replace(
                item,
                price=prices[tick],
                pressure_signal=(1.0 if tick in (2, 3) else -1.0 if tick in (8, 9) else 0.0),
            ) if item.id == "compute" else item
            for item in snapshot.markets
        )
        sectors = tuple(
            replace(
                item,
                capacity=120.0 if tick >= 6 else 80.0,
                expected_demand=80.0,
            ) if item.id == "compute" else item
            for item in snapshot.sectors
        )
        attributions = tuple(
            replace(
                item,
                locally_binding=tick in (1, 2),
                service_shortage=tick in (1, 2),
                local_capacity_gap=10.0 if tick in (1, 2) else 0.0,
                local_required_quantity=90.0,
            ) if item.market_id == "compute" else item
            for item in diagnostic.market_attributions
        )
        events = ()
        if tick == 4:
            events = (
                ProjectEvent("project_approval", 4, "compute", "compute-000004-00", 40.0, 4, 4, 6, 38),
                ProjectEvent("project_start", 4, "compute", "compute-000004-00", 40.0, 4, 4, 6, 38),
            )
        elif tick == 6:
            events = (
                ProjectEvent("project_completion", 6, "compute", "compute-000004-00", 40.0, 4, 4, 6, 38),
            )
        snapshots.append(replace(snapshot, markets=markets, sectors=sectors))
        diagnostics.append(replace(
            diagnostic,
            project_events=events,
            market_attributions=attributions,
        ))
    return scenario, SimulationRun(tuple(snapshots), tuple(diagnostics))


def mutate(
    run: SimulationRun,
    *,
    local: bool = True,
    positive: bool = True,
    negative: bool = True,
    overcapacity: bool = True,
    falling: bool = True,
    start: bool = True,
    completion_tick: int = 6,
) -> SimulationRun:
    snapshots = []
    diagnostics = []
    for tick, (snapshot, diagnostic) in enumerate(zip(run.snapshots, run.diagnostics, strict=True)):
        markets = tuple(
            replace(
                item,
                pressure_signal=(
                    1.0 if positive and tick in (2, 3)
                    else -1.0 if negative and tick in (8, 9)
                    else 0.0
                ),
                price=(2.0 if not falling and tick >= 7 else item.price),
            ) if item.id == "compute" else item
            for item in snapshot.markets
        )
        sectors = tuple(
            replace(item, capacity=80.0) if item.id == "compute" and not overcapacity
            else item for item in snapshot.sectors
        )
        attrs = tuple(
            replace(item, locally_binding=local and tick in (1, 2))
            if item.market_id == "compute" else item
            for item in diagnostic.market_attributions
        )
        events = tuple(
            event for event in diagnostic.project_events
            if start or event.record_type != "project_start"
        )
        if completion_tick != 6:
            events = tuple(
                replace(event, tick=completion_tick, completion_tick=completion_tick)
                if event.record_type == "project_completion" else event
                for event in events
            )
            if tick == 6:
                events = tuple(event for event in events if event.record_type != "project_completion")
            if tick == completion_tick:
                events = (*events, ProjectEvent(
                    "project_completion", completion_tick, "compute",
                    "compute-000004-00", 40.0, 4, 4, completion_tick, 38,
                ))
        snapshots.append(replace(snapshot, markets=markets, sectors=sectors))
        diagnostics.append(replace(diagnostic, project_events=events, market_attributions=attrs))
    return SimulationRun(tuple(snapshots), tuple(diagnostics))


def rejection_reasons(scenario, run) -> set[str]:
    result = detect_candidate_cycles(scenario, run)
    return {
        reason
        for item in result["rejected_sequences"]
        for reason in item["reasons"]
    }


def test_complete_candidate_cycle_has_all_evidence_and_stable_order() -> None:
    scenario, run = evidence_run()
    result = detect_candidate_cycles(scenario, run)
    assert result["candidate_cycle_count"] == 1
    cycle = result["candidate_cycles"][0]
    assert cycle["sector_id"] == cycle["market_id"] == "compute"
    assert cycle["project_id"] == "compute-000004-00"
    assert cycle["configured_build_lag"] == 2
    assert cycle["project_completion_tick"] == 6
    assert cycle["first_overcapacity_tick"] == 6
    assert cycle["cycle_duration"] == 7
    assert cycle["peak_tick"] == 7 and cycle["trough_tick"] == 10
    assert [item["stage"] for item in cycle["ordered_evidence_stages"]] == [
        "local_binding", "positive_pressure", "project_approval", "project_start",
        "project_completion", "overcapacity", "negative_pressure", "price_fall_after_peak",
    ]
    assert result == detect_candidate_cycles(scenario, run)


def test_incomplete_evidence_stages_are_rejected() -> None:
    scenario, run = evidence_run()
    cases = [
        (mutate(run, local=False), "missing_local_bottleneck"),
        (mutate(run, positive=False), "missing_persistent_positive_pressure"),
        (mutate(run, start=False), "missing_project_start"),
        (mutate(run, completion_tick=5), "completion_before_valid_lag"),
        (mutate(run, overcapacity=False), "no_overcapacity_after_completion"),
        (mutate(run, negative=False), "missing_persistent_negative_pressure"),
        (mutate(run, falling=False), "price_never_falls_after_peak"),
    ]
    for broken, expected in cases:
        assert detect_candidate_cycles(scenario, broken)["candidate_cycles"] == []
        assert expected in rejection_reasons(scenario, broken)


def test_approval_before_binding_is_not_cycle_evidence() -> None:
    scenario, run = evidence_run()
    diagnostics = []
    for tick, diagnostic in enumerate(run.diagnostics):
        events = tuple(event for event in diagnostic.project_events if event.record_type not in {"project_approval", "project_start", "project_completion"})
        if tick == 0:
            events = (
                ProjectEvent("project_approval", 0, "compute", "early", 40, 0, 0, 2, 34),
                ProjectEvent("project_start", 0, "compute", "early", 40, 0, 0, 2, 34),
            )
        if tick == 2:
            events = (ProjectEvent("project_completion", 2, "compute", "early", 40, 0, 0, 2, 34),)
        diagnostics.append(replace(diagnostic, project_events=events))
    broken = replace(run, diagnostics=tuple(diagnostics))
    assert "approval_before_binding" in rejection_reasons(scenario, broken)


def test_multiple_qualifying_projects_select_earliest_then_stable_id() -> None:
    scenario, run = evidence_run()
    diagnostics = list(run.diagnostics)
    at_four = diagnostics[4]
    at_six = diagnostics[6]
    second = "compute-000004-01"
    diagnostics[4] = replace(at_four, project_events=(
        *at_four.project_events,
        ProjectEvent("project_approval", 4, "compute", second, 5, 4, 4, 6, 38),
        ProjectEvent("project_start", 4, "compute", second, 5, 4, 4, 6, 38),
    ))
    diagnostics[6] = replace(at_six, project_events=(
        *at_six.project_events,
        ProjectEvent("project_completion", 6, "compute", second, 5, 4, 4, 6, 38),
    ))
    result = detect_candidate_cycles(scenario, replace(run, diagnostics=tuple(diagnostics)))
    assert result["candidate_cycles"][0]["project_id"] == "compute-000004-00"
    assert any(
        item["project_id"] == second
        and item["reasons"] == ["later_qualifying_project_not_selected"]
        for item in result["rejected_sequences"]
    )


def test_upstream_service_shortage_without_local_binding_is_rejected() -> None:
    scenario, run = evidence_run()
    broken = mutate(run, local=False)
    assert detect_candidate_cycles(scenario, broken)["candidate_cycles"] == []
    assert "missing_local_bottleneck" in rejection_reasons(scenario, broken)


def test_e5_scenarios_differ_only_in_all_four_build_lags() -> None:
    canonical = load_scenario(ROOT / "scenarios" / "v0_cycle.json")
    minimum = load_scenario(ROOT / "scenarios" / "v0_cycle_min_lag.json")
    assert scenario_economic_differences(canonical, minimum) == [
        "$.sectors[0].build_lag", "$.sectors[1].build_lag",
        "$.sectors[2].build_lag", "$.sectors[3].build_lag",
    ]
    assert [item.build_lag for item in canonical.sectors] == [4, 40, 8, 20]
    assert all(item.build_lag == 1 for item in minimum.sectors)


def test_e5_comparison_preserves_canonical_failure() -> None:
    canonical = load_scenario(ROOT / "scenarios" / "v0_cycle.json")
    minimum = load_scenario(ROOT / "scenarios" / "v0_cycle_min_lag.json")
    result = compare_e5_summaries(
        build_summary(canonical, run_simulation(canonical)),
        build_summary(minimum, run_simulation(minimum)),
    )
    assert result["canonical"]["candidate_cycle_count"] == 0
    assert result["material_reduction_comparator"] == "A_zero_candidate_cycles"
    assert result["status"] == "failed"

