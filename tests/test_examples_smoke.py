"""Smoke-test checked-in examples/plugins/* so example bundles cannot rot."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from flip.cli import main

ROOT = Path(__file__).resolve().parent.parent
PLUGINS_DIR = ROOT / "examples" / "plugins"
PLUGIN_DIRS = sorted(p for p in PLUGINS_DIR.iterdir() if p.is_dir())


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
