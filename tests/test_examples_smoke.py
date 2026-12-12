"""Smoke-test checked-in examples/ so example bundles and demos cannot rot."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from flip.cli import main

ROOT = Path(__file__).resolve().parent.parent
PLUGINS_DIR = ROOT / "examples" / "plugins"
PLUGIN_DIRS = sorted(p for p in PLUGINS_DIR.iterdir() if p.is_dir())
PUBLIC_DEMO_DIR = ROOT / "examples" / "public-notebook-demo"
PUBLIC_DEMO_NOTEBOOK = PUBLIC_DEMO_DIR / "notebook"


def test_example_plugins_exist() -> None:
    names = [p.name for p in PLUGIN_DIRS]
    assert names == [
        "local-worklist-provider",
        "publication-readiness",
        "systematic-review-pack",
    ]


@pytest.mark.parametrize("plugin_dir", PLUGIN_DIRS, ids=lambda p: p.name)
def test_example_plugin_passes_doctor(plugin_dir: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(main, ["plugin", "doctor", str(plugin_dir)])
    assert result.exit_code == 0, f"flip plugin doctor failed for {plugin_dir}:\n{result.output}"
    assert "valid:" in result.output


def test_public_notebook_demo_passes_doctor_and_claim_inspection() -> None:
    runner = CliRunner()
    doctor = runner.invoke(main, ["--notebook", str(PUBLIC_DEMO_NOTEBOOK), "doctor"])
    assert doctor.exit_code == 0, f"demo doctor failed:\n{doctor.output}"
    assert "ok: no findings" in doctor.output

    claims = runner.invoke(main, ["--notebook", str(PUBLIC_DEMO_NOTEBOOK), "show", "--claims"])
    assert claims.exit_code == 0, f"demo show --claims failed:\n{claims.output}"
    assert "VERIFIED" in claims.output and "C1" in claims.output
    assert "ASSERTED" in claims.output and "C2" in claims.output

    resolved_claim = runner.invoke(main, ["--notebook", str(PUBLIC_DEMO_NOTEBOOK), "resolve", "C1"])
    assert resolved_claim.exit_code == 0, resolved_claim.output
    resolved_source = runner.invoke(main, ["--notebook", str(PUBLIC_DEMO_NOTEBOOK), "resolve", "F1"])
    assert resolved_source.exit_code == 0, resolved_source.output


def test_public_notebook_demo_run_script() -> None:
    script = PUBLIC_DEMO_DIR / "run.sh"
    assert script.is_file(), f"missing demo script: {script}"
    env = os.environ.copy()
    flip_exe = Path(sys.executable).with_name("flip")
    env["FLIP_BIN"] = str(flip_exe) if flip_exe.is_file() else "flip"
    result = subprocess.run(
        ["bash", str(script)],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, f"run.sh failed:\n{result.stdout}\n{result.stderr}"
    assert "ok: no findings" in result.stdout
    assert "C1" in result.stdout
    assert "F1 · grade A" in result.stdout
