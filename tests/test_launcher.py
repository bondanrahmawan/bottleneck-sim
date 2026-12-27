from __future__ import annotations

from datetime import datetime
from io import StringIO
from pathlib import Path

from bottleneck_sim.launcher import (
    next_output_directory,
    resolve_repository_root,
    run_menu,
    scenario_files,
)


REPOSITORY = Path(__file__).resolve().parents[1]


def _inputs(*values: str):
    iterator = iter(values)
    return lambda _prompt: next(iterator)


def test_resolve_repository_root_from_explicit_path() -> None:
    assert resolve_repository_root(REPOSITORY) == REPOSITORY


def test_scenario_listing_excludes_sweep_matrix_from_simulation_choices() -> None:
    simulation_names = {
        path.name for path in scenario_files(REPOSITORY, include_sweep_matrix=False)
    }
    all_names = {path.name for path in scenario_files(REPOSITORY, include_sweep_matrix=True)}

    assert "v0_sweep.json" not in simulation_names
    assert "v0_sweep.json" in all_names
    assert "v0_constant.json" in simulation_names


def test_next_output_directory_is_readable_and_avoids_existing_path(tmp_path: Path) -> None:
    repository = tmp_path
    existing = repository / "outputs" / "launcher" / "sample-20260822-120000"
    existing.mkdir(parents=True)

    result = next_output_directory(repository, "sample", datetime(2026, 8, 22, 12, 0, 0))

    assert result == repository / "outputs" / "launcher" / "sample-20260822-120000-02"


def test_validate_menu_invokes_existing_cli() -> None:
    calls: list[list[str]] = []
    output = StringIO()

    result = run_menu(
        REPOSITORY,
        input_fn=_inputs("1", "1", "", "0"),
        output=output,
        cli_runner=lambda arguments: calls.append(list(arguments)) or 0,
    )

    assert result == 0
    assert calls == [["validate", str(REPOSITORY / "scenarios" / "v0_constant.json")]]
    assert "Completed successfully." in output.getvalue()


def test_e5_menu_explains_preserved_exit_three() -> None:
    calls: list[list[str]] = []
    output = StringIO()

    result = run_menu(
        REPOSITORY,
        input_fn=_inputs("3", "", "0"),
        output=output,
        cli_runner=lambda arguments: calls.append(list(arguments)) or 3,
        now_fn=lambda: datetime(2026, 8, 22, 12, 0, 0),
    )

    assert result == 0
    assert calls[0][0] == "e5"
    assert calls[0][-1].endswith("outputs\\launcher\\e5-20260822-120000")
    assert "expected preserved acceptance result (exit code 3)" in output.getvalue()
