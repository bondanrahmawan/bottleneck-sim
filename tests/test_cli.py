from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "v0_no_activity.json"


def invoke(*args: object) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    prior = environment.get("PYTHONPATH")
    source = str(ROOT / "src")
    environment["PYTHONPATH"] = source if not prior else source + os.pathsep + prior
    return subprocess.run(
        [sys.executable, "-m", "bottleneck_sim", *(str(arg) for arg in args)],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_validate_status_codes_and_json_path(tmp_path: Path) -> None:
    valid = invoke("validate", FIXTURE)
    assert valid.returncode == 0
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    raw["markets"][0]["price"] = -1
    invalid_path = tmp_path / "invalid.json"
    invalid_path.write_text(json.dumps(raw), encoding="utf-8")
    invalid = invoke("validate", invalid_path)
    assert invalid.returncode != 0
    assert "$.markets[0].price" in invalid.stderr


def test_run_validates_before_creating_output(tmp_path: Path) -> None:
    invalid_path = tmp_path / "invalid.json"
    invalid_path.write_text("{}", encoding="utf-8")
    output = tmp_path / "result"
    result = invoke("run", invalid_path, "--output", output)
    assert result.returncode != 0
    assert not output.exists()


def test_run_refuses_non_empty_output_without_overwrite(tmp_path: Path) -> None:
    output = tmp_path / "result"
    output.mkdir()
    sentinel = output / "sentinel.txt"
    sentinel.write_text("keep", encoding="utf-8")
    result = invoke("run", FIXTURE, "--output", output)
    assert result.returncode != 0
    assert sentinel.read_text(encoding="utf-8") == "keep"


def test_overwrite_is_confined_to_exact_output_directory(tmp_path: Path) -> None:
    parent_sentinel = tmp_path / "parent-sentinel.txt"
    sibling = tmp_path / "sibling"
    output = tmp_path / "result"
    parent_sentinel.write_text("parent", encoding="utf-8")
    sibling.mkdir()
    (sibling / "keep.txt").write_text("sibling", encoding="utf-8")
    output.mkdir()
    (output / "replace.txt").write_text("old", encoding="utf-8")
    result = invoke("run", FIXTURE, "--output", output, "--overwrite")
    assert result.returncode == 0, result.stderr
    assert not (output / "replace.txt").exists()
    assert parent_sentinel.read_text(encoding="utf-8") == "parent"
    assert (sibling / "keep.txt").read_text(encoding="utf-8") == "sibling"
    assert (output / "summary.json").exists()


def test_sweep_command_is_available_and_requires_its_contract_arguments() -> None:
    result = invoke("sweep")
    assert result.returncode != 0
    assert "--matrix" in result.stderr and "--output" in result.stderr


def test_acceptance_failure_writes_evidence_and_returns_nonzero(tmp_path: Path) -> None:
    raw = json.loads((ROOT / "scenarios" / "v0_step.json").read_text(encoding="utf-8"))
    raw["acceptance"] = {"maximum_price_deviation": 0}
    scenario_path = tmp_path / "failing.json"
    scenario_path.write_text(json.dumps(raw), encoding="utf-8")
    output = tmp_path / "failed-run"
    result = invoke("run", scenario_path, "--output", output)
    assert result.returncode != 0
    assert "maximum_price_deviation" in result.stderr
    assert "actual" in result.stderr and "limit" in result.stderr
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["acceptance_status"] == "failed"
    assert summary["acceptance"]["criteria"][0]["passed"] is False


def test_wp2_at_least_acceptance_failure_returns_nonzero(tmp_path: Path) -> None:
    raw = json.loads((ROOT / "scenarios" / "v0_ramp.json").read_text(encoding="utf-8"))
    raw["acceptance"] = {"minimum_project_approvals": 999}
    scenario_path = tmp_path / "failing-wp2.json"
    scenario_path.write_text(json.dumps(raw), encoding="utf-8")
    output = tmp_path / "failed-wp2-run"
    result = invoke("run", scenario_path, "--output", output)
    assert result.returncode == 3
    assert "at_least" in result.stderr
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    criterion = summary["acceptance"]["criteria"][0]
    assert criterion["criterion"] == "minimum_project_approvals"
    assert criterion["actual"] < criterion["limit"] and criterion["passed"] is False


def test_e4_local_constraint_acceptance_returns_zero(tmp_path: Path) -> None:
    output = tmp_path / "e4-passing"
    result = invoke(
        "run", ROOT / "scenarios" / "v0_remove_constraint.json",
        "--output", output,
    )
    assert result.returncode == 0, result.stderr
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["acceptance_status"] == "passed"
    criterion = next(
        item for item in summary["acceptance"]["criteria"]
        if item["criterion"] == "maximum_original_local_binding_ticks_in_interval"
    )
    assert criterion["actual"] == criterion["limit"] == 0
    assert criterion["passed"] is True
