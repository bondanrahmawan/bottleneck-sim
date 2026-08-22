"""Command-line interface for the Work Package 3 robustness harness."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from .engine import run_simulation
from .invariants import InvariantError
from .refinement import run_refinement
from .reporting import OutputError, write_run_outputs
from .robustness import evaluate_e5, run_e5_comparison
from .schema import (
    SWEEP_SCHEMA_VERSION,
    Scenario,
    ScenarioValidationError,
    load_scenario,
    load_sweep_matrix,
)
from .sweep import run_sweep


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bottleneck_sim", description="Bottleneck Simulator Work Package 3")
    subcommands = parser.add_subparsers(dest="command", required=True)
    validate = subcommands.add_parser("validate", help="strictly validate a scenario or sweep matrix")
    validate.add_argument("scenario", type=Path)
    run = subcommands.add_parser("run", help="run one deterministic scenario with WP3 cycle reporting")
    run.add_argument("scenario", type=Path)
    run.add_argument("--output", required=True, type=Path)
    run.add_argument("--overwrite", action="store_true")
    e5 = subcommands.add_parser("e5", help="compare canonical and minimum-lag E5 scenarios")
    e5.add_argument("canonical", type=Path)
    e5.add_argument("minimum_lag", type=Path)
    e5.add_argument("--output", required=True, type=Path)
    e5.add_argument("--overwrite", action="store_true")
    sweep = subcommands.add_parser("sweep", help="run the sequential WP3 parameter matrix")
    sweep.add_argument("scenario", type=Path)
    sweep.add_argument("--matrix", required=True, type=Path)
    sweep.add_argument("--output", required=True, type=Path)
    sweep.add_argument("--overwrite", action="store_true")
    refine = subcommands.add_parser("refine", help="compare quarterly and refined time steps")
    refine.add_argument("scenario", type=Path)
    refine.add_argument("--factor", required=True, type=int)
    refine.add_argument("--output", required=True, type=Path)
    refine.add_argument("--overwrite", action="store_true")
    return parser


def _schema_version(path: Path) -> str | None:
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None
    return raw.get("schema_version") if isinstance(raw, dict) else None


def _validate(path: Path) -> Scenario | None:
    if _schema_version(path) == SWEEP_SCHEMA_VERSION:
        load_sweep_matrix(path)
        return None
    return load_scenario(path)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "validate":
            _validate(args.scenario)
            print(f"valid: {args.scenario}")
            return 0
        if args.command == "e5":
            comparison = run_e5_comparison(
                load_scenario(args.canonical),
                load_scenario(args.minimum_lag),
                args.output,
                overwrite=args.overwrite,
            )
            if comparison["status"] != "passed":
                print("E5 acceptance failed; evidence was preserved", file=sys.stderr)
                return 3
            print(f"complete: E5 comparison passed and wrote {args.output}")
            return 0
        if args.command == "sweep":
            scenario = load_scenario(args.scenario)
            matrix = load_sweep_matrix(args.matrix)
            minimum_path = args.scenario.with_name("v0_cycle_min_lag.json")
            if not minimum_path.exists():
                raise OutputError(
                    f"E5 minimum-lag control is required beside the base scenario: {minimum_path}"
                )
            e5_comparison = evaluate_e5(scenario, load_scenario(minimum_path))
            aggregate = run_sweep(
                scenario,
                matrix,
                args.output,
                overwrite=args.overwrite,
                e5_comparison=e5_comparison,
                require_canonical_matrix=True,
                progress=lambda index, total, run_id: print(
                    f"[{index}/{total}] {run_id}", flush=True
                ),
            )
            if aggregate["overall_status"] != "passed":
                print("sweep acceptance failed; evidence was preserved", file=sys.stderr)
                return 3
            print(f"complete: WP3 sweep wrote {aggregate['total_recorded_runs']} runs to {args.output}")
            return 0
        if args.command == "refine":
            comparison = run_refinement(
                load_scenario(args.scenario),
                args.factor,
                args.output,
                overwrite=args.overwrite,
            )
            if comparison["status"] != "passed":
                details = ", ".join(comparison["failed_criteria"])
                print(f"refinement acceptance failed: {details}", file=sys.stderr)
                return 3
            print(f"complete: refinement comparison passed and wrote {args.output}")
            return 0
        scenario = load_scenario(args.scenario)
        run = run_simulation(scenario)
        summary = write_run_outputs(args.output, scenario, run, overwrite=args.overwrite)
        if summary["acceptance_status"] == "failed":
            failures = [item for item in summary["acceptance"]["criteria"] if not item["passed"]]
            details = "; ".join(
                f"{item['criterion']}: actual {item['actual']!r} fails "
                f"{item.get('comparator', 'at_most')} limit {item['limit']!r}"
                for item in failures
            )
            print(f"acceptance failed: {details}", file=sys.stderr)
            return 3
        print(f"complete: Work Package 3 wrote {len(run.snapshots)} snapshots to {args.output}")
        return 0
    except (ScenarioValidationError, InvariantError, OutputError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
