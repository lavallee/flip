"""Fast deterministic smoke tests for scripts/bench_token_efficiency.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "bench_token_efficiency.py"


def _load_bench_module():
    spec = importlib.util.spec_from_file_location("bench_token_efficiency", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_bench_cli_demo_json_and_reduction():
    """Benchmark CLI runs offline on the shipped demo notebook and emits valid JSON."""
    proc = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--suite", "demo", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)
    assert data["schema"] == "flip-token-efficiency-bench/1"
    assert "char/4" in data["token_estimator"]
    assert len(data["suites"]) == 1

    suite = data["suites"][0]
    assert suite["suite"] == "public-notebook-demo"
    assert suite["raw_file_count"] > 0
    assert suite["raw_utf8_bytes"] > 0
    assert suite["raw_est_tokens_char4"] > 0

    views = {v["name"]: v for v in suite["views"]}
    assert set(views) == {"flip next", "flip show", "flip show --claims", "flip snapshot"}

    for bounded in ("flip next", "flip show", "flip show --claims"):
        assert views[bounded]["utf8_bytes"] > 0
        assert views[bounded]["utf8_bytes"] < suite["raw_utf8_bytes"]
        assert views[bounded]["byte_reduction_pct"] >= 80.0
        assert views[bounded]["token_reduction_pct"] >= 80.0

    assert views["flip snapshot"]["utf8_bytes"] < suite["raw_utf8_bytes"]


def test_bench_cli_demo_markdown_output():
    """Benchmark CLI emits a readable Markdown report with char/4 labeling."""
    proc = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--suite", "demo"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    out = proc.stdout
    assert "# Flip Token-Efficiency Benchmark" in out
    assert "char/4" in out
    assert "`flip next`" in out
    assert "`flip show`" in out
    assert "`flip show --claims`" in out
    assert "`flip snapshot`" in out


def test_bench_synthetic_builder_offline_and_bounded(tmp_path: Path):
    """Synthetic multi-session notebook builder runs offline in tmp_path and shows large reductions."""
    bench = _load_bench_module()
    flip_home = tmp_path / "flip-home"
    flip_home.mkdir()

    synth_root = bench.build_synthetic_notebook(
        tmp_path / "synth",
        flip_home,
        num_sources=6,
        num_claims=10,
        num_sessions=2,
    )
    assert synth_root.is_dir()

    result = bench.benchmark_notebook(
        suite="synthetic-smoke",
        description="Small synthetic smoke notebook",
        root=synth_root,
        display_path="<tmp>/synthetic",
        flip_home=flip_home,
    )
    assert result.raw_file_count >= 25
    assert result.raw_utf8_bytes > 10_000

    views = {v.name: v for v in result.views}
    for bounded in ("flip next", "flip show", "flip show --claims"):
        assert views[bounded].byte_reduction_pct >= 80.0
        assert views[bounded].token_reduction_pct >= 80.0

    assert views["flip snapshot"].utf8_bytes < result.raw_utf8_bytes
