"""Repository hygiene guards for llms.txt sync and derived notebook caches."""

from __future__ import annotations

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_website_llms_txt_matches_root_llms_txt() -> None:
    root_llms = REPO / "llms.txt"
    site_llms = REPO / "website" / "site" / "llms.txt"
    if not site_llms.exists():
        return
    assert root_llms.is_file(), f"missing root llms.txt: {root_llms}"
    assert site_llms.read_bytes() == root_llms.read_bytes(), (
        "website/site/llms.txt has drifted from root llms.txt — keep them byte-for-byte in sync"
    )


def test_no_viewcache_tracked_in_examples() -> None:
    examples_dir = REPO / "examples"
    assert examples_dir.is_dir(), f"missing examples dir: {examples_dir}"
    proc = subprocess.run(
        ["git", "ls-files", "--", "examples"],
        cwd=REPO,
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode == 0:
        tracked = [
            line
            for line in proc.stdout.splitlines()
            if line.endswith("/.flip/viewcache.json") or line == ".flip/viewcache.json"
        ]
        assert not tracked, (
            "derived machine-local .flip/viewcache.json must not be tracked in examples/: "
            + ", ".join(tracked)
        )
    else:
        found = [
            str(p.relative_to(REPO))
            for p in examples_dir.rglob("viewcache.json")
            if p.parent.name == ".flip"
        ]
        assert not found, (
            "derived machine-local .flip/viewcache.json found in examples/: " + ", ".join(found)
        )
