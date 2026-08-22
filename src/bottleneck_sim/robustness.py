"""E5 orchestration shared by the CLI and sweep acceptance gate."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .cycles import compare_e5_summaries, scenario_economic_differences
from .engine import run_simulation
from .reporting import (
    OutputError,
    _prepare_output_directory,
    _write_json,
    build_summary,
    scenario_hash,
    write_run_outputs,
)
from .schema import Scenario


def evaluate_e5(canonical: Scenario, minimum_lag: Scenario) -> dict[str, Any]:
    differences = scenario_economic_differences(canonical, minimum_lag)
    allowed = {f"$.sectors[{index}].build_lag" for index in range(len(canonical.sectors))}
    if set(differences) != allowed:
        raise OutputError(
            "E5 control must differ economically only in every sector build lag; "
            f"observed paths: {differences!r}"
        )
    if any(item.build_lag != 1 for item in minimum_lag.sectors):
        raise OutputError("E5 minimum-lag control must set every sector build lag to one")
    canonical_run = run_simulation(canonical)
    minimum_run = run_simulation(minimum_lag)
    comparison = compare_e5_summaries(
        build_summary(canonical, canonical_run),
        build_summary(minimum_lag, minimum_run),
    )
    comparison.update({
        "canonical_scenario_hash": scenario_hash(canonical),
        "economic_difference_paths": differences,
        "minimum_lag_scenario_hash": scenario_hash(minimum_lag),
    })
    return comparison


def run_e5_comparison(
    canonical: Scenario,
    minimum_lag: Scenario,
    output_directory: str | Path,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    output = Path(output_directory)
    _prepare_output_directory(output, overwrite)
    differences = scenario_economic_differences(canonical, minimum_lag)
    allowed = {f"$.sectors[{index}].build_lag" for index in range(len(canonical.sectors))}
    if set(differences) != allowed or any(item.build_lag != 1 for item in minimum_lag.sectors):
        raise OutputError(
            "E5 minimum-lag scenario must change only all four build lags to one tick"
        )
    canonical_run = run_simulation(canonical)
    minimum_run = run_simulation(minimum_lag)
    canonical_summary = write_run_outputs(output / "canonical", canonical, canonical_run)
    minimum_summary = write_run_outputs(
        output / "minimum_lag", minimum_lag, minimum_run
    )
    comparison = compare_e5_summaries(canonical_summary, minimum_summary)
    comparison.update({
        "canonical_scenario_hash": scenario_hash(canonical),
        "economic_difference_paths": differences,
        "minimum_lag_scenario_hash": scenario_hash(minimum_lag),
    })
    _write_json(output / "e5_comparison.json", comparison)
    _write_json(output / "e5_metadata.json", {
        "command": "e5",
        "completion_status": (
            "complete" if comparison["status"] == "passed" else "acceptance_failed"
        ),
        "engine_version": __version__,
        "start_time": datetime.now(timezone.utc).isoformat(),
    })
    required = {"canonical", "minimum_lag", "e5_comparison.json", "e5_metadata.json"}
    actual = {item.name for item in output.iterdir()}
    if not required.issubset(actual):
        raise OutputError(
            f"incomplete E5 output; missing {', '.join(sorted(required - actual))}"
        )
    return comparison

