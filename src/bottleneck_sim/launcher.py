"""Guided local launcher for the Bottleneck Economy Simulator."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from datetime import datetime
import json
from pathlib import Path
import sys
from typing import TextIO

from .cli import main as cli_main
from .schema import SWEEP_SCHEMA_VERSION


InputFunction = Callable[[str], str]
CliRunner = Callable[[Sequence[str]], int]


def _is_repository_root(path: Path) -> bool:
    return (path / "pyproject.toml").is_file() and (path / "scenarios").is_dir()


def resolve_repository_root(explicit: Path | None = None) -> Path:
    """Find the checkout that owns the bundled scenarios."""
    if explicit is not None:
        candidate = explicit.resolve()
        if not _is_repository_root(candidate):
            raise ValueError(f"not a bottleneck-sim repository: {candidate}")
        return candidate

    candidates = [Path.cwd(), *Path.cwd().parents, Path(__file__).resolve().parents[2]]
    checked: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved not in checked and _is_repository_root(resolved):
            return resolved
        checked.add(resolved)
    raise ValueError("could not find the bottleneck-sim repository")


def _is_sweep_matrix(path: Path) -> bool:
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(raw, dict) and raw.get("schema_version") == SWEEP_SCHEMA_VERSION


def scenario_files(repository: Path, *, include_sweep_matrix: bool) -> list[Path]:
    paths = sorted((repository / "scenarios").glob("*.json"), key=lambda item: item.name)
    if include_sweep_matrix:
        return paths
    return [path for path in paths if not _is_sweep_matrix(path)]


def next_output_directory(repository: Path, label: str, now: datetime | None = None) -> Path:
    """Return a readable, unused output directory without creating it."""
    timestamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    parent = repository / "outputs" / "launcher"
    candidate = parent / f"{label}-{timestamp}"
    sequence = 2
    while candidate.exists():
        candidate = parent / f"{label}-{timestamp}-{sequence:02d}"
        sequence += 1
    return candidate


def _read(input_fn: InputFunction, prompt: str) -> str | None:
    try:
        return input_fn(prompt)
    except (EOFError, KeyboardInterrupt):
        return None


def _choose_scenario(
    repository: Path,
    input_fn: InputFunction,
    output: TextIO,
    *,
    include_sweep_matrix: bool = False,
) -> Path | None:
    paths = scenario_files(repository, include_sweep_matrix=include_sweep_matrix)
    output.write("\nAvailable files:\n")
    for index, path in enumerate(paths, start=1):
        output.write(f"  {index}. {path.name}\n")
    output.write("  0. Cancel\n")

    while True:
        raw = _read(input_fn, "Choose a file: ")
        if raw is None or raw.strip() in {"", "0"}:
            return None
        try:
            index = int(raw)
        except ValueError:
            output.write("Enter one of the displayed numbers.\n")
            continue
        if 1 <= index <= len(paths):
            return paths[index - 1]
        output.write("Enter one of the displayed numbers.\n")


def _run_command(arguments: Sequence[str], cli_runner: CliRunner, output: TextIO) -> int:
    output.write("\nRunning: bottleneck-sim " + " ".join(arguments) + "\n\n")
    result = cli_runner(arguments)
    if result == 0:
        output.write("\nCompleted successfully.\n")
    elif result == 3:
        output.write(
            "\nCompleted with the expected preserved acceptance result (exit code 3).\n"
            "Evidence was written; this is not a launcher failure.\n"
        )
    else:
        output.write(f"\nThe command failed with exit code {result}.\n")
    return result


def _pause(input_fn: InputFunction) -> None:
    _read(input_fn, "\nPress Enter to return to the menu...")


def _show_help(output: TextIO) -> None:
    output.write(
        "\nWhat the commands do:\n"
        "  Validate   Check a scenario or sweep matrix without writing output.\n"
        "  Run        Simulate one scenario and write its reports.\n"
        "  E5         Compare canonical and minimum-lag cycle scenarios.\n"
        "  Sweep      Run the complete 108-case robustness matrix.\n"
        "  Refine     Compare quarterly and smaller time steps.\n\n"
        "Generated reports go to outputs/launcher/ and are ignored by Git.\n"
        "E5 and Sweep are expected to finish with exit code 3 in final V0.\n"
    )


def run_menu(
    repository: Path,
    *,
    input_fn: InputFunction = input,
    output: TextIO = sys.stdout,
    cli_runner: CliRunner = cli_main,
    now_fn: Callable[[], datetime] = datetime.now,
) -> int:
    """Run the guided menu and return only fatal launcher errors."""
    repository = repository.resolve()
    while True:
        output.write(
            "\nBottleneck Economy Simulator 0.4.0\n"
            "Guided launcher for the final experimental V0\n"
            "Development decision: Stop\n"
            f"Repository: {repository}\n\n"
            "  1. Validate a scenario or sweep matrix\n"
            "  2. Run one scenario\n"
            "  3. Compare canonical and minimum-lag E5\n"
            "  4. Run the complete 108-case sweep\n"
            "  5. Run factor-2 refinement\n"
            "  6. Help\n"
            "  0. Exit\n"
        )
        choice = _read(input_fn, "Choose an action: ")
        if choice is None or choice.strip() in {"0", "q", "quit", "exit"}:
            output.write("\nGoodbye.\n")
            return 0

        choice = choice.strip()
        if choice == "1":
            scenario = _choose_scenario(
                repository, input_fn, output, include_sweep_matrix=True
            )
            if scenario is not None:
                _run_command(["validate", str(scenario)], cli_runner, output)
                _pause(input_fn)
        elif choice == "2":
            scenario = _choose_scenario(repository, input_fn, output)
            if scenario is not None:
                destination = next_output_directory(repository, scenario.stem, now_fn())
                _run_command(
                    ["run", str(scenario), "--output", str(destination)], cli_runner, output
                )
                output.write(f"Output directory: {destination}\n")
                _pause(input_fn)
        elif choice == "3":
            destination = next_output_directory(repository, "e5", now_fn())
            _run_command(
                [
                    "e5",
                    str(repository / "scenarios" / "v0_cycle.json"),
                    str(repository / "scenarios" / "v0_cycle_min_lag.json"),
                    "--output",
                    str(destination),
                ],
                cli_runner,
                output,
            )
            output.write(f"Output directory: {destination}\n")
            _pause(input_fn)
        elif choice == "4":
            confirmed = _read(input_fn, "Run all 108 cases? This can take a while. [y/N]: ")
            if confirmed is not None and confirmed.strip().lower() in {"y", "yes"}:
                destination = next_output_directory(repository, "sweep", now_fn())
                _run_command(
                    [
                        "sweep",
                        str(repository / "scenarios" / "v0_cycle.json"),
                        "--matrix",
                        str(repository / "scenarios" / "v0_sweep.json"),
                        "--output",
                        str(destination),
                    ],
                    cli_runner,
                    output,
                )
                output.write(f"Output directory: {destination}\n")
                _pause(input_fn)
        elif choice == "5":
            scenario = _choose_scenario(repository, input_fn, output)
            if scenario is not None:
                destination = next_output_directory(
                    repository, f"{scenario.stem}-refinement", now_fn()
                )
                _run_command(
                    [
                        "refine",
                        str(scenario),
                        "--factor",
                        "2",
                        "--output",
                        str(destination),
                    ],
                    cli_runner,
                    output,
                )
                output.write(f"Output directory: {destination}\n")
                _pause(input_fn)
        elif choice == "6":
            _show_help(output)
            _pause(input_fn)
        else:
            output.write("Choose a number from 0 to 6.\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Guided Bottleneck Economy Simulator launcher")
    parser.add_argument(
        "--repository",
        type=Path,
        help="repository root containing pyproject.toml and scenarios/",
    )
    args = parser.parse_args(argv)
    try:
        repository = resolve_repository_root(args.repository)
    except ValueError as exc:
        print(f"launcher error: {exc}", file=sys.stderr)
        return 2
    return run_menu(repository)


if __name__ == "__main__":
    raise SystemExit(main())
